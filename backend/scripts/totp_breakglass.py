#!/usr/bin/env python3
"""Break-glass: drop the lost second factor from exactly one account.

Run this when BOTH the authenticator device and every unused recovery code
are lost — the documented account-recovery path of last resort, and the one
an owner whose phone (authenticator AND a signed-in Herdly) was stolen needs.
Verify the requester's identity out of band and open a ticket first
(docs/security-operations.md). It runs against the privileged migration URL
(``GOATFARM_MIGRATION_DATABASE_URL``, falling back to
``GOATFARM_DATABASE_URL`` in development) because the production Compose
file has no ``db`` service by design (external PostgreSQL) and the backend
image deliberately ships no ``psql``. Dry-run by default; ``--apply`` with
``--ticket`` performs the reset:

    cd backend
    .venv/bin/python scripts/totp_breakglass.py --email owner@example.in
    .venv/bin/python scripts/totp_breakglass.py --email owner@example.in \\
      --apply --ticket INC-2026-0042

In the production Compose topology, borrow the one-shot ``migrate`` service —
the only container carrying the DDL-role URL and the database CA:

    docker compose --env-file /secure/goatfarm.production.env \\
      -f docker-compose.production.yml run --rm --no-deps migrate \\
      python scripts/totp_breakglass.py --email owner@example.in \\
      --apply --ticket INC-2026-0042

In ONE transaction the reset clears the factor and deletes every recovery
code; bumps ``token_version``, so bearer access tokens and any in-flight
login challenge stop working; revokes every refresh session of the account,
so the refresh cookie on every device (a stolen phone's included) is dead —
the version bump alone never reached them, because /api/auth/refresh mints
its new access token at the bumped version; and writes the append-only
``auth.totp.breakglass_reset`` security event with the ticket reference.
The event's ``security_event`` log line is printed after the commit.

Afterwards the owner signs in with the password, changes it at once if the
lost device had it saved, and re-enrolls TOTP: the account has no second
factor until then.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any, cast

from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import async_sessionmaker

# This is backend/ when run from a checkout and /app when copied into the
# production image, so the same command works in either operational context.
BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))
# The shared break-glass helpers sit next to this file. Running the file puts
# this folder first on sys.path already; loading it some other way (runpy in
# the tests) does not, so make sure it is there, last, shadowing nothing.
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.append(str(SCRIPTS_DIR))

from _breakglass_common import (  # noqa: E402
    TICKET_RULE,
    BreakglassRefused,
    configure_operator_logging,
    count_live_sessions,
    lock_single_live_account,
    migration_engine,
    revoke_all_refresh_sessions,
    valid_ticket,
)

from app.audit import security_event  # noqa: E402
from app.core.config import get_migration_settings  # noqa: E402
from app.models import TotpRecoveryCode, User  # noqa: E402

BREAKGLASS_EVENT = "auth.totp.breakglass_reset"


async def _breakglass(email: str, *, apply: bool, ticket: str | None = None) -> int:
    checked_ticket = valid_ticket(ticket)
    if (apply or ticket is not None) and checked_ticket is None:
        # Refused before the database is even opened: nothing is locked or
        # changed, and no malformed reference can reach an append-only row.
        print(TICKET_RULE, file=sys.stderr)
        return 2
    settings = get_migration_settings()
    engine = migration_engine(settings)
    sessions = async_sessionmaker(engine, autoflush=False, expire_on_commit=False)
    try:
        async with sessions() as db:
            try:
                user = await lock_single_live_account(db, email)
            except BreakglassRefused as refusal:
                print(str(refusal), file=sys.stderr)
                return 2
            unused_codes = (
                await db.execute(
                    select(func.count())
                    .select_from(TotpRecoveryCode)
                    .where(
                        TotpRecoveryCode.user_id == user.id,
                        TotpRecoveryCode.used_at.is_(None),
                    )
                )
            ).scalar_one()
            live_sessions = await count_live_sessions(db, user.id)
            print(
                f"account: user_id={user.id} email={user.email} "
                f"totp_state={user.totp_state!r} unused_recovery_codes={unused_codes} "
                f"live_sessions={live_sessions}"
            )
            has_second_factor = (
                user.totp_state is not None or user.totp_secret_enc is not None or unused_codes > 0
            )
            if not has_second_factor:
                print("No second factor present — nothing to break.")
                return 0
            # --apply always carries a checked ticket (refused above
            # otherwise); the second test only narrows the type.
            if not apply or checked_ticket is None:
                print(
                    "Dry run only: rerun with --apply --ticket <reference> to drop the "
                    "second factor and sign out every session of this account (the "
                    "refresh cookie on every device included). Verify the requester's "
                    "identity out of band and open the ticket first "
                    "(docs/security-operations.md).",
                    file=sys.stderr,
                )
                # A dry run that finds break-glass work is not a success
                # result: automation that treats 0 as "recovered" would strand
                # the operator mid-incident (same convention as
                # rekey_totp_secrets.py).
                return 2
            totp_state_before = user.totp_state
            reset = cast(
                CursorResult[Any],
                await db.execute(
                    update(User)
                    .where(User.id == user.id)
                    .values(
                        totp_secret_enc=None,
                        totp_state=None,
                        totp_last_step=None,
                        token_version=User.token_version + 1,
                    )
                ),
            )
            wiped_codes = cast(
                CursorResult[Any],
                await db.execute(
                    delete(TotpRecoveryCode).where(TotpRecoveryCode.user_id == user.id)
                ),
            )
            revoked = await revoke_all_refresh_sessions(db, user.id)
            security_event(
                BREAKGLASS_EVENT,
                "operator break-glass removed the TOTP second factor and signed out every session",
                session=db,
                user_id=user.id,
                totp_state_before=totp_state_before,
                revoked_sessions=revoked.sessions,
                revoked_session_rows=revoked.rows,
                recovery_codes_deleted=wiped_codes.rowcount,
                ticket=checked_ticket,
            )
            await db.commit()
            print(
                f"applied (ticket={checked_ticket}): second factor dropped for "
                f"user_id={user.id} (users rows updated={reset.rowcount}, recovery codes "
                f"deleted={wiped_codes.rowcount}); token_version bumped and every session "
                f"of this account signed out (sessions signed out={revoked.sessions}, "
                f"refresh-token rows revoked={revoked.rows}); security event "
                f"{BREAKGLASS_EVENT} recorded. The owner should sign in, change the "
                "password at once if the lost device had it saved, and re-enroll TOTP "
                "immediately."
            )
            return 0
    finally:
        await engine.dispose()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Break-glass reset: drop the lost TOTP second factor from one "
            "account and sign out every session, via the migration database URL."
        )
    )
    parser.add_argument("--email", required=True, help="exact account email to recover")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="perform the reset (requires --ticket); without this flag the command is a dry-run",
    )
    parser.add_argument(
        "--ticket",
        help=(
            "required with --apply: the reference of the ticket recording the request and "
            "the out-of-band identity check, e.g. INC-2026-0042 (3-64 letters, digits, "
            "'.', '_', ':' or '-'); stored in the append-only security event"
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if (args.apply or args.ticket is not None) and valid_ticket(args.ticket) is None:
        print(TICKET_RULE, file=sys.stderr)
        return 2
    configure_operator_logging()
    try:
        return asyncio.run(_breakglass(args.email, apply=args.apply, ticket=args.ticket))
    except (OSError, ValueError, RuntimeError) as exc:
        # Configuration/URL/TLS problems are operator-actionable: print the
        # cause instead of a traceback mid-incident.
        print(f"TOTP break-glass did not start: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
