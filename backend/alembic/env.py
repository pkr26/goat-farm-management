"""Alembic environment — async (asyncpg) engine, URL from app settings.

Zero-downtime posture:
- ``lock_timeout`` is set on the migration connection so a DDL statement
  that can't grab its lock fails fast instead of queueing behind (or
  stalling) live traffic.
- ``statement_timeout`` comes from ``migration_statement_timeout_ms`` (default
  15 minutes), never from the API's request-path backstop. DDL is not OLTP:
  a table rewrite, a constraint validation, or a CREATE INDEX CONCURRENTLY —
  which waits twice for every concurrent transaction to drain — legitimately
  runs for minutes, and cancelling one mid-flight aborts the release and can
  leave an invalid index behind.
- Migrations run inside a transaction (safe DDL rollback). A future
  revision that adds an index to a large/hot table should instead build it
  with ``op.create_index(..., postgresql_concurrently=True)`` from a
  revision that calls ``context.configure(transactional_ddl=False)`` —
  CREATE INDEX CONCURRENTLY cannot run inside a transaction. Existing
  revisions keep plain create_index: they already run on every provisioned
  database and their tables are small enough that builds take milliseconds.
  Since ops-01, such an autocommit block also commits every earlier revision
  of the same run before the runtime-role grants below are applied, so a
  grant that then fails can no longer roll those back. Prefer a plain index
  inside the transaction while its build is short (platform-01's
  f6b8d0a2c4e9 measured about 0.5 s for a million idempotency records), and
  give a concurrent build a release of its own.

Runtime role grants (ops-01): with ``GOATFARM_DB_API_ROLE``,
``GOATFARM_DB_WORKER_ROLE`` and optionally ``GOATFARM_DB_BACKUP_ROLE`` set,
every online upgrade or downgrade first checks that those roles exist and are
not this (owner) login, then, after the revisions and in the same transaction,
grants each role exactly the privileges of app/db_privileges.py that it lacks
on the tables the revision left in place. A schema change and the grants its
new tables need therefore commit, or roll back, together. A production
migration refuses to run without the API and worker names. Inspection commands
(``current``, ``check``) and offline ``--sql`` rendering grant nothing.
"""

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from logging.config import fileConfig

from alembic.script.revision import RangeNotAncestorError, RevisionError
from sqlalchemy import text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context, util
from app.core.config import DbRoleKind, get_migration_settings
from app.db import Base, database_ssl_connect_arg
from app.db_privileges import (
    RuntimeRoleError,
    apply_runtime_role_grants,
    check_runtime_roles,
)
from app.models import *  # noqa: F403 — register all tables on Base.metadata

config = context.config
if config.config_file_name is not None:
    # disable_existing_loggers=False: the default True silences every logger
    # the host process (or the app's own logging config) had already wired —
    # running `alembic` from a shell that imported app logging then lost all
    # its output (P3, 2026-09-20 audit).
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata
# DELIBERATELY no naming_convention retrofit on this MetaData (2026-09-20
# audit P3, investigated and rejected): early revisions create tables with
# UNNAMED ForeignKeyConstraints and later revisions drop them by their
# PostgreSQL default names (e.g. farm_memberships_user_id_fkey). Alembic's
# runtime op.create_table resolves unnamed constraint names through this
# metadata, so attaching a convention renames those constraints at replay
# time and aborts the chain with UndefinedObjectError — verified on a fresh
# database. A convention can only arrive together with a chain-wide rename
# revision (or a from-scratch chain), not as a retrofit.

# DDL that can't acquire its lock within this window aborts the migration
# (loud, retryable) rather than piling up blocked sessions behind it.
LOCK_TIMEOUT = "10s"
# Serialize every supported schema writer with restore.sh. A session lock
# survives the SET transaction commit below and is released automatically when
# this one-shot Alembic connection closes, including after a failed migration.
RELEASE_WRITER_ADVISORY_LOCK_ID = 718204614

# f9 takes an EXCLUSIVE findings lock while preserving legacy review evidence.
# fd adds/backfills privacy-cleanup state across the hot screening image queue,
# replaces its lease-refresh trigger, and validates new invariants. A populated
# upgrade crossing either step must be a deliberate write-quiesced cutover.
QUIESCENCE_REQUIRED_REVISIONS = frozenset({"f9a3b7c1d5e2", "fd4e5f6a7b8c"})

# These applied revisions consume live query results. Preserve their exact
# preflights and immutable history: offline ranges crossing them are explicitly
# online-only until an equivalent, independently reviewed SQL adapter exists.
ONLINE_ONLY_OFFLINE_STEPS = {
    "upgrade": frozenset({"c3d4e5f6a7b1", "cad1e2f3a4b5"}),
    "downgrade": frozenset({"d4e5f6a7b8c9", "f3d4e5f6a7b8"}),
}


def preflight_offline_range() -> None:
    """Reject unsupported historical walks before emitting any SQL."""
    start = context.get_starting_revision_argument() or "base"
    destination = context.get_revision_argument() or "base"
    try:
        revisions = list(context.script.iterate_revisions(destination, start))
        direction = "upgrade"
    except RangeNotAncestorError:
        revisions = list(context.script.iterate_revisions(start, destination))
        direction = "downgrade"
    blocked = sorted(
        revision.revision
        for revision in revisions
        if revision.revision in ONLINE_ONLY_OFFLINE_STEPS[direction]
    )
    if blocked:
        raise util.CommandError(
            f"Offline {direction} range is online-only because applied revision(s) "
            f"{', '.join(blocked)} require live-data preflights. No SQL was emitted. "
            "Rehearse and run this range online against a disposable restored "
            "database; see README's offline migration support boundary."
        )


def run_migrations_offline() -> None:
    settings = get_migration_settings()
    preflight_offline_range()
    context.configure(
        url=settings.migration_database_url or settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _check_runtime_roles(connection: Connection, roles: Mapping[DbRoleKind, str]) -> None:
    """Refuse missing or owner-login roles before any revision runs."""
    try:
        warnings = check_runtime_roles(connection, roles)
    except (RuntimeRoleError, ValueError) as exc:
        raise util.CommandError(
            f"Refusing migration: {exc}. Nothing was changed. See docs/deployment.md "
            "(Database roles and privileges)."
        ) from exc
    for warning in warnings:
        util.msg(f"WARNING: {warning}")


def _grant_runtime_roles(connection: Connection, roles: Mapping[DbRoleKind, str]) -> None:
    """Grant each runtime role what it lacks, in the migration's transaction."""
    try:
        results = apply_runtime_role_grants(connection, roles)
    except (RuntimeRoleError, DBAPIError) as exc:
        detail = str(getattr(exc, "orig", None) or exc).splitlines()[0]
        raise util.CommandError(
            f"Runtime role grants failed, so the whole migration was rolled back: {detail}. "
            "The migration login must own every table and sequence in schema public. If a "
            "restore ran as another login, run REASSIGN OWNED BY <restore login> TO "
            "<migration login> as a superuser and migrate again (docs/migrations.md)."
        ) from exc
    summary = ", ".join(
        f"{result.kind} {result.role} +{len(result.statements)}" for result in results
    )
    util.msg(f"Runtime role grants: {summary} (statements issued for missing privileges)")


def do_run_migrations(
    connection: Connection, runtime_roles: Mapping[DbRoleKind, str] | None = None
) -> None:
    context.configure(
        connection=connection, target_metadata=target_metadata, compare_server_default=True
    )
    with context.begin_transaction():
        if runtime_roles:
            _check_runtime_roles(connection, runtime_roles)
        context.run_migrations()
        if runtime_roles:
            _grant_runtime_roles(connection, runtime_roles)


def _requested_target() -> str | tuple[str, ...] | None:
    """The command's destination revision; None for inspection and for base.

    Inspection/autogenerate commands (notably ``current`` and ``check``) do
    not install ``destination_rev`` in Alembic's EnvironmentContext at all, and
    ``get_revision_argument()`` raises KeyError for them; None is also
    Alembic's resolved spelling of ``base``.
    """
    try:
        target: str | tuple[str, ...] | None = context.get_revision_argument()
    except KeyError:
        return None
    return target


async def run_migrations_online() -> None:
    settings = get_migration_settings()
    if not settings.migration_database_url:
        raise util.CommandError(
            "Online migrations require an explicit GOATFARM_MIGRATION_DATABASE_URL "
            "(or GOATFARM_MIGRATION_DATABASE_URL_FILE); refusing the implicit "
            "development database target"
        )
    # A run that changes the schema reconciles the runtime roles' grants; a
    # production run must name the API and worker roles (refused before any
    # connection is made). Inspection commands never need or use them.
    requested_target = _requested_target()
    runtime_roles: dict[DbRoleKind, str] = {}
    if requested_target is not None:
        if missing_roles := settings.missing_production_runtime_roles():
            raise util.CommandError(
                f"Refusing production migration: set {', '.join(missing_roles)} so every "
                "migration grants the runtime logins the tables it creates "
                "(docs/deployment.md, Database roles and privileges)"
            )
        runtime_roles = settings.runtime_roles()
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = settings.migration_database_url
    # Alembic is a separate engine from app.db. Carry the same wire-TLS
    # guarantee across instead of silently falling back to the asyncpg/libpq
    # default during the most privileged database operation. The per-statement
    # budget is migration-specific (see the module docstring).
    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        connect_args={
            "ssl": database_ssl_connect_arg(settings),
            "server_settings": {"statement_timeout": str(settings.migration_statement_timeout_ms)},
        },
    )
    try:
        async with connectable.connect() as connection:
            marker_exists = await connection.scalar(
                text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
            )
            current_revisions: tuple[str, ...] = ()
            if marker_exists:
                current_revisions = tuple(
                    (
                        await connection.execute(
                            text("SELECT version_num FROM alembic_version ORDER BY version_num")
                        )
                    ).scalars()
                )
            # ``get_revision_argument`` resolves symbolic targets such as
            # ``head`` to concrete revision ids.  Do not silently substitute
            # the repository head here: operators and migration regression
            # tests routinely walk to an intermediate revision, and a
            # preflight for a *later* migration must not inspect columns that
            # do not exist at that requested stop point.  Commands such as
            # ``current``/``check`` have no destination and therefore have no
            # migration range to preflight (see _requested_target).
            if requested_target is None:
                target_revisions: tuple[str, ...] = ()
            elif isinstance(requested_target, tuple):
                target_revisions = requested_target
            else:
                target_revisions = (requested_target,)
            parsed_target = make_url(settings.migration_database_url)
            host = parsed_target.host or "local-socket"
            port = f":{parsed_target.port}" if parsed_target.port is not None else ""
            database = parsed_target.database or "<missing-database>"
            util.msg(
                "Migration target "
                f"{host}{port}/{database}; current="
                f"{','.join(current_revisions) if current_revisions else 'base'}; "
                f"target={','.join(target_revisions) if target_revisions else 'base/inspection'}"
            )

            pending: set[str] = set()
            if requested_target is not None:
                # A downgrade (or branch-to-branch walk) has no
                # upgrade-only write-quiescence step pending.
                # Absolute downgrades raise RangeNotAncestorError here.
                # Relative downgrades (``-1``, ``-2``) are parsed as an
                # impossible relative *upgrade* by iterate_revisions and raise
                # RevisionError instead.  In either case no upgrade-only
                # quiescence step is pending; Alembic's actual command
                # callback validates and executes the downgrade afterwards.
                with suppress(RangeNotAncestorError, RevisionError):
                    pending = {
                        candidate.revision
                        for candidate in context.script.iterate_revisions(
                            requested_target, current_revisions or "base"
                        )
                    }
            quiescence_steps = sorted(pending & QUIESCENCE_REQUIRED_REVISIONS)
            # A brand-new database has no application writers to drain. Any
            # populated/previously stamped database crossing a flagged step
            # needs an explicit release-procedure acknowledgement.
            if current_revisions and quiescence_steps:
                findings_exists = await connection.scalar(
                    text("SELECT to_regclass('public.screening_findings') IS NOT NULL")
                )
                review_revision_exists = False
                if findings_exists:
                    review_revision_exists = bool(
                        await connection.scalar(
                            text(
                                "SELECT EXISTS ("
                                "SELECT 1 FROM pg_attribute "
                                "WHERE attrelid = 'public.screening_findings'::regclass "
                                "AND attname = 'review_revision' "
                                "AND attnum > 0 AND NOT attisdropped)"
                            )
                        )
                    )
                legacy_rows: int | None = None
                if review_revision_exists:
                    legacy_rows = int(
                        await connection.scalar(
                            text(
                                "SELECT count(*) FROM screening_findings "
                                "WHERE review_revision = 0 "
                                "AND status IN ('CONFIRMED', 'REJECTED') "
                                "AND reviewed_by_id IS NOT NULL AND reviewed_at IS NOT NULL"
                            )
                        )
                        or 0
                    )
                util.msg(
                    "Write-quiescence migration rehearsal: revisions="
                    f"{','.join(quiescence_steps)} eligible_legacy_review_rows="
                    f"{legacy_rows if legacy_rows is not None else 'not-yet-queryable'}"
                )
                if not settings.migration_writes_quiesced:
                    raise util.CommandError(
                        "Pending migration(s) "
                        f"{', '.join(quiescence_steps)} require application writes to be "
                        "drained. Rehearse against a restored disposable database, stop "
                        "API/worker writers, then set GOATFARM_MIGRATION_WRITES_QUIESCED=true "
                        "for the one-shot migration job."
                    )
            release_lock_acquired = await connection.scalar(
                text(f"SELECT pg_try_advisory_lock({RELEASE_WRITER_ADVISORY_LOCK_ID})")
            )
            if release_lock_acquired is not True:
                raise RuntimeError(
                    "Another supported migration or restore writer owns the target database"
                )
            # Session-level SET autobegins a transaction in SQLAlchemy 2.0 —
            # commit it, or Alembic would join that outer transaction and every
            # migration would roll back when the connection closes.
            await connection.execute(text(f"SET lock_timeout = '{LOCK_TIMEOUT}'"))
            await connection.commit()
            await connection.run_sync(do_run_migrations, runtime_roles)
    finally:
        # Physically close the pooled connection on every failure path too, so
        # the session advisory lock never survives in an embedded invocation.
        await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
