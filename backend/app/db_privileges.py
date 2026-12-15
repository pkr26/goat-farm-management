"""Runtime database privileges: one manifest, granted by every migration, checked at boot.

Production runs four database logins (docs/deployment.md, "Database roles and
privileges"): the migration login owns the schema, and three runtime logins
only read and write rows:

* ``api``: the FastAPI process. SELECT, INSERT, UPDATE and DELETE on every
  table of ``Base.metadata``, USAGE and SELECT on the sequences those tables
  own, and SELECT on ``alembic_version`` (so a backup taken with the API login
  still dumps the revision marker). Trigger functions run with the caller's
  rights (none is SECURITY DEFINER), so the API needs the tables its triggers
  touch too: every one of them is a metadata table.
* ``worker``: the screening worker. A default-deny allowlist of what one
  screening cycle reads and writes (``WORKER_TABLES``): SELECT on ``farms``
  (each farm's timezone sets its daily call budget) and SELECT, INSERT and
  UPDATE on the seven screening tables it claims, records and budgets in,
  plus their sequences. The cycle never deletes a row, and the triggers that
  fire on its writes read no other table. backend/tests/test_db_privileges.py
  runs a real cycle under this grant set and pins the list against the models
  the cycle uses.
* ``backup``: ``backup.sh``'s ``pg_dump``. SELECT on every table, view and
  sequence in schema ``public``, metadata or not, because a dump reads them all.

A PostgreSQL ``GRANT ... ON ALL TABLES`` covers only the tables that exist when
it runs, which is how the old one-shot recipe left every later table without
grants (be-migrations-1). Instead:

* ``alembic/env.py`` calls :func:`apply_runtime_role_grants` inside the
  migration's own transaction for every upgrade or downgrade run with
  ``GOATFARM_DB_*_ROLE`` configured. It grants exactly what is missing (a
  second run issues no GRANT) and skips tables a partial upgrade has not
  created yet, so a schema change and its grants commit or roll back together.
* The API (before it seeds reference data) and the screening worker (before
  its first cycle) call :func:`missing_privileges` for their own login and
  refuse to serve with the missing table and privilege named, instead of
  answering 500 to the first request that needs it.
* ``scripts/db_privileges.py`` runs the same checks and grants by hand.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.engine import Connection

from . import models as _models  # noqa: F401 - registers every table on Base.metadata
from .core.config import DB_ROLE_NAME_PATTERN, DB_ROLE_SETTINGS, DbRoleKind, validate_db_role_name
from .db import Base

RoleKind = DbRoleKind
ROLE_KINDS: Final[tuple[RoleKind, ...]] = ("api", "worker", "backup")
# The GOATFARM_* variable that names each runtime role for the migration job.
ROLE_SETTING: Final[Mapping[RoleKind, str]] = DB_ROLE_SETTINGS
ROLE_NAME_PATTERN: Final = DB_ROLE_NAME_PATTERN

SCHEMA: Final = "public"
VERSION_TABLE: Final = "alembic_version"
TABLE_DML: Final[tuple[str, ...]] = ("SELECT", "INSERT", "UPDATE", "DELETE")
SEQUENCE_PRIVILEGES: Final[tuple[str, ...]] = ("USAGE", "SELECT")
WORKER_WRITE_PRIVILEGES: Final[tuple[str, ...]] = ("SELECT", "INSERT", "UPDATE")

# The screening worker's allowlist: table -> privileges. Anything not named here
# (users, memberships with their PIN hashes, sessions, finance, herd records)
# stays out of the worker login's reach. A change that makes the worker touch
# another table must add it here; the worker then refuses to start until the
# next migration grants it.
WORKER_TABLES: Final[Mapping[str, tuple[str, ...]]] = {
    "farms": ("SELECT",),
    "screening_images": WORKER_WRITE_PRIVILEGES,
    "screening_runs": WORKER_WRITE_PRIVILEGES,
    "screening_crops": WORKER_WRITE_PRIVILEGES,
    "screening_findings": WORKER_WRITE_PRIVILEGES,
    "screening_content_claims": WORKER_WRITE_PRIVILEGES,
    "screening_daily_budgets": WORKER_WRITE_PRIVILEGES,
    "screening_call_reservations": WORKER_WRITE_PRIVILEGES,
}

# Shared with alembic/env.py and restore.sh: one supported schema writer at a time.
RELEASE_WRITER_ADVISORY_LOCK_ID: Final = 718204614

_TABLE_KINDS: Final = ("r", "p", "v", "m", "f")


class RuntimeRoleError(Exception):
    """A configured runtime role is unusable, or a grant did not take."""


def validate_role_name(name: str, *, setting: str = "role name") -> str:
    """Return ``name`` if it is a plain lower-case identifier, else raise ValueError."""
    return validate_db_role_name(name, setting=setting)


def metadata_tables() -> frozenset[str]:
    """Every table the application's models declare."""
    return frozenset(Base.metadata.tables)


@dataclass(frozen=True)
class PrivilegeGap:
    """Privileges a login lacks on one object, or an object that is missing."""

    object_type: Literal["schema", "table", "sequence"]
    name: str
    privileges: tuple[str, ...]
    absent: bool = False

    def describe(self) -> str:
        if self.absent:
            return f"{self.object_type} {self.name} does not exist"
        return f"{self.object_type} {self.name}: {', '.join(self.privileges)}"


@dataclass(frozen=True)
class _Requirement:
    object_type: Literal["table", "sequence"]
    name: str
    privileges: tuple[str, ...]
    # A metadata table the release cannot run without: its absence is a gap.
    must_exist: bool


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _relations(connection: Connection) -> dict[str, str]:
    """Every table, view and sequence in schema ``public``: name -> relkind."""
    rows = connection.execute(
        text(
            "SELECT c.relname, c.relkind::text FROM pg_class AS c "
            "JOIN pg_namespace AS n ON n.oid = c.relnamespace "
            "WHERE n.nspname = :schema AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')"
        ),
        {"schema": SCHEMA},
    )
    return {str(name): str(kind) for name, kind in rows}


def _owned_sequences(connection: Connection, tables: Sequence[str]) -> dict[str, list[str]]:
    """The sequences each of ``tables`` owns (serial and identity columns)."""
    if not tables:
        return {}
    rows = connection.execute(
        text(
            "SELECT t.relname, s.relname FROM pg_depend AS d "
            "JOIN pg_class AS s ON s.oid = d.objid AND s.relkind = 'S' "
            "JOIN pg_class AS t ON t.oid = d.refobjid "
            "JOIN pg_namespace AS n ON n.oid = t.relnamespace "
            "WHERE d.classid = 'pg_class'::regclass "
            "AND d.refclassid = 'pg_class'::regclass "
            "AND d.deptype IN ('a', 'i') "
            "AND n.nspname = :schema AND t.relname = ANY(CAST(:tables AS text[])) "
            "ORDER BY t.relname, s.relname"
        ),
        {"schema": SCHEMA, "tables": list(tables)},
    )
    owned: dict[str, list[str]] = {}
    for table, sequence in rows:
        owned.setdefault(str(table), []).append(str(sequence))
    return owned


def required_table_privileges(
    kind: RoleKind, relations: Mapping[str, str] | None = None
) -> dict[str, tuple[str, ...]]:
    """The table-level privileges ``kind`` needs: table -> privileges.

    ``relations`` (name -> relkind, as found in the database) adds, for the
    backup role, every other table and view a dump reads.
    """
    if kind == "api":
        wanted = dict.fromkeys(metadata_tables(), TABLE_DML)
        wanted[VERSION_TABLE] = ("SELECT",)
        return wanted
    if kind == "worker":
        return dict(WORKER_TABLES)
    if kind == "backup":
        wanted = dict.fromkeys(metadata_tables() | {VERSION_TABLE}, ("SELECT",))
        for name, relkind in (relations or {}).items():
            if relkind in _TABLE_KINDS:
                wanted.setdefault(name, ("SELECT",))
        return wanted
    raise ValueError(f"unknown runtime role kind {kind!r}")


def _requirements(
    connection: Connection, kind: RoleKind, relations: Mapping[str, str]
) -> list[_Requirement]:
    tables = required_table_privileges(kind, relations)
    requirements = [
        _Requirement(
            "table",
            name,
            privileges,
            must_exist=name in metadata_tables() or name == VERSION_TABLE,
        )
        for name, privileges in sorted(tables.items())
    ]
    if kind == "backup":
        requirements.extend(
            _Requirement("sequence", name, ("SELECT",), must_exist=False)
            for name, relkind in sorted(relations.items())
            if relkind == "S"
        )
        return requirements
    # A sequence is needed only to insert rows: SELECT-only tables never draw one.
    writers = sorted(
        name for name, privileges in tables.items() if "INSERT" in privileges and name in relations
    )
    for _table, sequences in sorted(_owned_sequences(connection, writers).items()):
        requirements.extend(
            _Requirement("sequence", sequence, SEQUENCE_PRIVILEGES, must_exist=False)
            for sequence in sequences
        )
    return requirements


def privilege_gaps(
    connection: Connection,
    kind: RoleKind,
    *,
    role: str | None = None,
    report_absent: bool = True,
) -> list[PrivilegeGap]:
    """What ``role`` (default: the connected login) lacks of ``kind``'s manifest.

    With ``report_absent`` a metadata table missing from the database is a gap
    too: the database is not migrated to the code that is about to use it.
    """
    if role is not None:
        validate_role_name(role)
    relations = _relations(connection)
    requirements = _requirements(connection, kind, relations)
    present = [req for req in requirements if req.name in relations]
    names: list[str] = []
    privileges: list[str] = []
    for requirement in present:
        for privilege in requirement.privileges:
            names.append(requirement.name)
            privileges.append(privilege)
    granted: dict[tuple[str, str], bool] = {}
    if names:
        rows = connection.execute(
            text(
                "SELECT w.relname, w.privilege, CASE WHEN c.relkind = 'S' "
                "THEN has_sequence_privilege(COALESCE(CAST(:role AS name), current_user), "
                "c.oid, w.privilege) "
                "ELSE has_table_privilege(COALESCE(CAST(:role AS name), current_user), "
                "c.oid, w.privilege) END "
                "FROM unnest(CAST(:names AS text[]), CAST(:privileges AS text[])) "
                "AS w(relname, privilege) "
                "JOIN pg_class AS c ON c.relname = w.relname "
                "JOIN pg_namespace AS n ON n.oid = c.relnamespace AND n.nspname = :schema"
            ),
            {"role": role, "names": names, "privileges": privileges, "schema": SCHEMA},
        )
        granted = {(str(name), str(privilege)): bool(ok) for name, privilege, ok in rows}
    gaps: list[PrivilegeGap] = []
    schema_usage = connection.scalar(
        text(
            "SELECT has_schema_privilege(COALESCE(CAST(:role AS name), current_user), "
            ":schema, 'USAGE')"
        ),
        {"role": role, "schema": SCHEMA},
    )
    if schema_usage is not True:
        gaps.append(PrivilegeGap("schema", SCHEMA, ("USAGE",)))
    for requirement in requirements:
        if requirement.name not in relations:
            if report_absent and requirement.must_exist:
                gaps.append(PrivilegeGap(requirement.object_type, requirement.name, (), True))
            continue
        missing = tuple(
            privilege
            for privilege in requirement.privileges
            if not granted.get((requirement.name, privilege), False)
        )
        if missing:
            gaps.append(PrivilegeGap(requirement.object_type, requirement.name, missing))
    return gaps


def missing_privileges(connection: Connection, kind: RoleKind) -> list[PrivilegeGap]:
    """What the connected login lacks to run as ``kind``, including missing tables."""
    return privilege_gaps(connection, kind)


def current_login(connection: Connection) -> str:
    return str(connection.scalar(text("SELECT current_user")))


def grant_statements(connection: Connection, kind: RoleKind, role: str) -> list[str]:
    """The GRANTs that give ``role`` exactly what it lacks of ``kind``'s manifest.

    Tables the current revision has not created yet are skipped; an empty list
    means nothing is missing.
    """
    validate_role_name(role)
    statements: list[str] = []
    for gap in privilege_gaps(connection, kind, role=role, report_absent=False):
        target = (
            f"SCHEMA {_quote(gap.name)}"
            if gap.object_type == "schema"
            else f"{gap.object_type.upper()} {_quote(SCHEMA)}.{_quote(gap.name)}"
        )
        statements.append(f"GRANT {', '.join(gap.privileges)} ON {target} TO {_quote(role)}")
    return statements


def describe_gaps(gaps: Sequence[PrivilegeGap], *, limit: int = 40) -> str:
    """One line naming each gap (the first ``limit`` of them)."""
    shown = [gap.describe() for gap in gaps[:limit]]
    if len(gaps) > limit:
        shown.append(f"and {len(gaps) - limit} more")
    return "; ".join(shown)


_PROCESS: Final[Mapping[RoleKind, str]] = {
    "api": "API",
    "worker": "screening worker",
    "backup": "backup",
}


def privilege_problem(kind: RoleKind, login: str, gaps: Sequence[PrivilegeGap]) -> str:
    """What ``login`` lacks to run as ``kind``, and how to fix it."""
    lines = [
        f"The {_PROCESS[kind]} database login {login!r} is missing what this release "
        f"needs: {describe_gaps(gaps)}."
    ]
    if any(gap.absent for gap in gaps):
        lines.append(
            "A table that does not exist means the database is not migrated to this "
            "release: run the migration job (alembic upgrade head) first."
        )
    if any(not gap.absent for gap in gaps):
        lines.append(
            f"Re-run the migration job with {ROLE_SETTING[kind]}={login} (it grants exactly "
            "what is missing, in the migration's own transaction), or run "
            f"`python scripts/db_privileges.py apply` as the migration login."
        )
    return " ".join(lines)


def refusal_message(kind: RoleKind, login: str, gaps: Sequence[PrivilegeGap]) -> str:
    """Why a runtime process refuses to start, and how to fix it."""
    return f"Refusing to start the {_PROCESS[kind]}. {privilege_problem(kind, login, gaps)}"


class MissingRuntimePrivilegesError(RuntimeError):
    """A runtime process's own login lacks part of its manifest: refuse to start."""


@dataclass(frozen=True)
class PrivilegeReport:
    """What the connected login lacks to run as one kind of runtime process."""

    kind: RoleKind
    login: str
    gaps: tuple[PrivilegeGap, ...]

    @property
    def complete(self) -> bool:
        return not self.gaps

    def message(self) -> str:
        return refusal_message(self.kind, self.login, self.gaps)

    def raise_if_incomplete(self) -> None:
        if self.gaps:
            raise MissingRuntimePrivilegesError(self.message())


def runtime_privilege_report(connection: Connection, kind: RoleKind) -> PrivilegeReport:
    """The connected login's gaps against ``kind``'s manifest (the boot check)."""
    return PrivilegeReport(
        kind, current_login(connection), tuple(missing_privileges(connection, kind))
    )


def check_runtime_roles(connection: Connection, roles: Mapping[RoleKind, str]) -> list[str]:
    """Refuse roles that do not exist or that are the connected (owner) login.

    Returns warnings for roles that work but defeat the split: a superuser, a
    member of the migration login (it inherits the owner's rights), or a role
    that may create objects in the schema (PostgreSQL 14 and older let PUBLIC
    do that unless provisioning revoked it).
    """
    for kind, role in roles.items():
        validate_role_name(role, setting=ROLE_SETTING[kind])
    login = current_login(connection)
    rows = connection.execute(
        text(
            "SELECT r.rolname, r.rolsuper, pg_has_role(r.oid, current_user, 'MEMBER'), "
            "has_schema_privilege(r.oid, :schema, 'CREATE') "
            "FROM pg_roles AS r WHERE r.rolname = ANY(CAST(:names AS text[]))"
        ),
        {"names": sorted(set(roles.values())), "schema": SCHEMA},
    )
    found: dict[str, tuple[bool, bool, bool]] = {
        str(name): (bool(superuser), bool(member), bool(create))
        for name, superuser, member, create in rows
    }
    problems: list[str] = []
    warnings: list[str] = []
    for kind, role in roles.items():
        setting = ROLE_SETTING[kind]
        if role == login:
            problems.append(
                f"{setting}={role} is the migration login itself; the runtime "
                "logins must be separate roles without DDL rights"
            )
        elif role not in found:
            problems.append(
                f"{setting}={role} names a role that does not exist on this server "
                "(create it first: ops/db/provision_roles.sql)"
            )
        else:
            superuser, member, create = found[role]
            if superuser:
                warnings.append(
                    f"{setting}={role} is a SUPERUSER, which bypasses every grant; "
                    "production runtime logins must not be superusers"
                )
            elif member:
                warnings.append(
                    f"{setting}={role} is a member of the migration login {login} and "
                    "inherits its ownership of every table; revoke that membership"
                )
            elif create:
                warnings.append(
                    f"{setting}={role} may create objects in schema {SCHEMA}; run "
                    f"REVOKE CREATE ON SCHEMA {SCHEMA} FROM PUBLIC as its owner "
                    "(ops/db/provision_roles.sql does)"
                )
    if problems:
        raise RuntimeRoleError("; ".join(problems))
    return warnings


@dataclass(frozen=True)
class GrantResult:
    """What one reconcile pass granted to one runtime role."""

    kind: RoleKind
    role: str
    statements: tuple[str, ...]


def apply_runtime_role_grants(
    connection: Connection, roles: Mapping[RoleKind, str]
) -> list[GrantResult]:
    """Grant each configured role what it lacks, then prove nothing is left.

    Runs in the caller's transaction (the migration's, in alembic/env.py), so a
    failed GRANT rolls the schema change back with it. A GRANT that PostgreSQL
    accepts with only a warning (the login holds the object without the right
    to grant on it) is caught by the re-check and raised.
    """
    results: list[GrantResult] = []
    for kind in ROLE_KINDS:
        role = roles.get(kind)
        if role is None:
            continue
        statements = grant_statements(connection, kind, role)
        for statement in statements:
            connection.execute(text(statement))
        remaining = privilege_gaps(connection, kind, role=role, report_absent=False)
        if remaining:
            raise RuntimeRoleError(
                f"{ROLE_SETTING[kind]}={role} still lacks {describe_gaps(remaining)} after "
                "the grants: the migration login must own these objects "
                "(after a restore made by another login, run REASSIGN OWNED BY "
                "<restore login> TO <migration login> as a superuser; see docs/migrations.md)"
            )
        results.append(GrantResult(kind, role, tuple(statements)))
    return results
