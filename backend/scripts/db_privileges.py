#!/usr/bin/env python3
"""Verify or repair the runtime database privileges (ops-01).

Every ``alembic upgrade``/``downgrade`` run with ``GOATFARM_DB_API_ROLE``,
``GOATFARM_DB_WORKER_ROLE`` (and optionally ``GOATFARM_DB_BACKUP_ROLE``) set
already grants those roles what the schema needs, in the migration's own
transaction, and the API and the screening worker check their own login before
they serve. This command is for operators: after provisioning, after a restore,
or when a boot check has refused.

``verify --kind KIND`` checks the login of ``GOATFARM_DATABASE_URL`` (or
``GOATFARM_DATABASE_URL_FILE``) against what KIND (api, worker or backup)
needs: the same check the API and the worker run at boot. Run it as each
runtime login. ``verify`` without ``--kind``, or with ``--kind KIND --role
NAME``, connects as the migration (owner) login of
``GOATFARM_MIGRATION_DATABASE_URL`` and checks each configured role, or NAME,
by name. ``apply`` connects as the migration login and grants each configured
role exactly what it lacks (``--dry-run`` prints the GRANTs instead). It holds
the advisory lock that migrations and restore.sh take, so it never runs beside
them.

Exit status: 0 when nothing is missing (or after a successful apply), 1 when
a login lacks something, 2 for a usage, configuration or connection problem.

In the production Compose topology the owner commands run in the one-shot
``migrate`` service, which carries the migration URL and the role names, and
each runtime login checks itself from its own service::

    docker compose --env-file /secure/goatfarm.production.env \\
      -f docker-compose.production.yml run --rm --no-deps migrate \\
      python scripts/db_privileges.py verify
    docker compose --env-file /secure/goatfarm.production.env \\
      -f docker-compose.production.yml run --rm --no-deps backend \\
      python scripts/db_privileges.py verify --kind api

On the backup host, run it with the environment of /etc/goatfarm/backup.env:
``GOATFARM_DATABASE_URL`` there is the backup login's URL (``--kind backup``).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from functools import partial
from pathlib import Path
from typing import cast

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

# This is backend/ when run from a checkout and /app when copied into the
# production image, so the same command works in either operational context.
BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import (  # noqa: E402
    DbRoleKind,
    MigrationSettings,
    ScreeningWorkerSettings,
)
from app.db import database_ssl_connect_arg  # noqa: E402
from app.db_privileges import (  # noqa: E402
    RELEASE_WRITER_ADVISORY_LOCK_ID,
    ROLE_KINDS,
    ROLE_SETTING,
    RuntimeRoleError,
    apply_runtime_role_grants,
    check_runtime_roles,
    current_login,
    describe_gaps,
    grant_statements,
    privilege_gaps,
    privilege_problem,
    validate_role_name,
)

EXIT_OK = 0
EXIT_MISSING = 1
EXIT_UNUSABLE = 2
STATEMENT_TIMEOUT_MS = "60000"


class UsageProblem(Exception):
    """A configuration or usage problem: exit 2 with this message."""


def _engine(url: str, settings: MigrationSettings | ScreeningWorkerSettings) -> AsyncEngine:
    return create_async_engine(
        url,
        connect_args={
            "ssl": database_ssl_connect_arg(settings),
            "server_settings": {"statement_timeout": STATEMENT_TIMEOUT_MS},
        },
    )


def _self_settings() -> ScreeningWorkerSettings:
    """The runtime login's own database URL and TLS settings.

    The worker projection is the smallest one carrying a runtime database URL
    with its file delivery, TLS and typo guards, and it accepts the API's and
    the worker's whole environment, so the same command runs in either service.
    """
    return ScreeningWorkerSettings()


def _owner_settings() -> MigrationSettings:
    settings = MigrationSettings()
    if not settings.migration_database_url:
        raise UsageProblem(
            "set GOATFARM_MIGRATION_DATABASE_URL (or its _FILE) to the migration "
            "login's URL: checking a role by name and granting run as the owner"
        )
    return settings


def _configured_roles(
    settings: MigrationSettings, kind: DbRoleKind | None, role: str | None
) -> dict[DbRoleKind, str]:
    if role is not None:
        if kind is None:
            raise UsageProblem("--role needs --kind")
        return {kind: validate_role_name(role, setting="--role")}
    configured = settings.runtime_roles()
    if kind is not None:
        configured = {kind: configured[kind]} if kind in configured else {}
    if not configured:
        raise UsageProblem(
            "no runtime role is configured: set "
            + ", ".join(ROLE_SETTING[each] for each in ROLE_KINDS if kind in (None, each))
            + " (or pass --kind and --role)"
        )
    return configured


async def _verify_self(kind: DbRoleKind) -> int:
    settings = _self_settings()
    engine = _engine(settings.database_url, settings)
    try:
        async with engine.connect() as connection:
            login, gaps = await connection.run_sync(
                lambda sync: (current_login(sync), privilege_gaps(sync, kind))
            )
    finally:
        await engine.dispose()
    if gaps:
        print(privilege_problem(kind, login, gaps), file=sys.stderr)
        return EXIT_MISSING
    print(f"{login}: every privilege the {kind} login needs is granted")
    return EXIT_OK


async def _verify_roles(kind: DbRoleKind | None, role: str | None) -> int:
    settings = _owner_settings()
    roles = _configured_roles(settings, kind, role)
    engine = _engine(cast(str, settings.migration_database_url), settings)
    status = EXIT_OK
    try:
        async with engine.connect() as connection:
            await _checked(connection, roles)
            for each_kind, each_role in roles.items():
                gaps = await connection.run_sync(
                    partial(privilege_gaps, kind=each_kind, role=each_role)
                )
                if gaps:
                    status = EXIT_MISSING
                    print(
                        f"{ROLE_SETTING[each_kind]}={each_role} lacks: {describe_gaps(gaps)}. "
                        "Re-run the migration job, or run `python scripts/db_privileges.py "
                        "apply` as the migration login.",
                        file=sys.stderr,
                    )
                else:
                    print(f"{each_role} ({each_kind}): every privilege it needs is granted")
    finally:
        await engine.dispose()
    return status


async def _checked(connection: AsyncConnection, roles: dict[DbRoleKind, str]) -> None:
    try:
        warnings = await connection.run_sync(lambda sync: check_runtime_roles(sync, roles))
    except RuntimeRoleError as exc:
        raise UsageProblem(str(exc)) from exc
    for warning in warnings:
        print(f"WARNING: {warning}", file=sys.stderr)


async def _apply(dry_run: bool) -> int:
    settings = _owner_settings()
    roles = _configured_roles(settings, None, None)
    engine = _engine(cast(str, settings.migration_database_url), settings)
    try:
        async with engine.connect() as connection:
            acquired = await connection.scalar(
                text("SELECT pg_try_advisory_lock(:lock_id)"),
                {"lock_id": RELEASE_WRITER_ADVISORY_LOCK_ID},
            )
            await connection.commit()
            if acquired is not True:
                raise UsageProblem(
                    "another supported migration or restore writer owns the target "
                    "database; retry when it has finished"
                )
            await _checked(connection, roles)
            await connection.commit()
            async with connection.begin() as transaction:
                await connection.execute(text("SET LOCAL lock_timeout = '10s'"))
                if dry_run:
                    for each_kind, each_role in roles.items():
                        statements = await connection.run_sync(
                            partial(grant_statements, kind=each_kind, role=each_role)
                        )
                        for statement in statements:
                            print(statement)
                        print(f"-- {each_role} ({each_kind}): {len(statements)} GRANT(s) needed")
                    await transaction.rollback()
                    return EXIT_OK
                try:
                    results = await connection.run_sync(
                        lambda sync: apply_runtime_role_grants(sync, roles)
                    )
                except RuntimeRoleError as exc:
                    # All or nothing, like the migration: keep no partial grant.
                    await transaction.rollback()
                    print(str(exc), file=sys.stderr)
                    return EXIT_MISSING
            for result in results:
                for statement in result.statements:
                    print(statement)
                print(f"{result.role} ({result.kind}): {len(result.statements)} GRANT(s) issued")
    finally:
        await engine.dispose()
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify or repair the runtime database privileges (ops-01)."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    verify = commands.add_parser(
        "verify",
        help="check a runtime login (--kind, as itself) or the configured roles (as owner)",
    )
    verify.add_argument("--kind", choices=ROLE_KINDS)
    verify.add_argument("--role", help="check this role by name, connected as the owner")
    apply = commands.add_parser("apply", help="grant each configured role what it lacks")
    apply.add_argument("--dry-run", action="store_true", help="print the GRANTs only")
    args = parser.parse_args(argv)

    kind = cast(DbRoleKind | None, getattr(args, "kind", None))
    role = cast(str | None, getattr(args, "role", None))
    try:
        if args.command == "apply":
            return asyncio.run(_apply(bool(args.dry_run)))
        if kind is not None and role is None:
            return asyncio.run(_verify_self(kind))
        return asyncio.run(_verify_roles(kind, role))
    except UsageProblem as exc:
        print(f"db_privileges: {exc}", file=sys.stderr)
        return EXIT_UNUSABLE
    except ValidationError as exc:
        # The settings' own diagnostics, without echoing inputs (a URL's password).
        messages = "; ".join(str(error["msg"]) for error in exc.errors(include_input=False))
        print(f"db_privileges: invalid settings: {messages}", file=sys.stderr)
        return EXIT_UNUSABLE
    except (ValueError, OSError) as exc:
        print(f"db_privileges: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_UNUSABLE
    except Exception as exc:  # a database or driver error; never print the URL
        detail = str(getattr(exc, "orig", None) or exc).splitlines()
        print(
            f"db_privileges: {type(exc).__name__}: {detail[0] if detail else ''}",
            file=sys.stderr,
        )
        return EXIT_UNUSABLE


if __name__ == "__main__":
    raise SystemExit(main())
