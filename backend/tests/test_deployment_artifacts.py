"""Executable regression tests for deployment and disaster-recovery artifacts.

Private mock executables exercise the shell scripts' real ordering, cleanup,
argument, and failure behavior. The migration-timeout integration test alone
uses an owned disposable PostgreSQL database and the real Alembic engine.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import configparser
import errno
import hashlib
import http.client
import importlib.util
import ipaddress
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
import yaml
from dotenv import dotenv_values
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from app.core.config import ScreeningWorkerSettings, Settings
from app.worker import _await_cycle_with_heartbeats
from app.worker.heartbeat import write_heartbeat
from scripts import (
    backup_legacy_lock,
    dotenv_value,
    healthcheck,
    pinned_copy,
    screening_worker_healthcheck,
)

from .conftest import _admin_sql, database_direct_url
from .nginx_grammar import nginx_map_blocks, nginx_statements
from .type_helpers import json_object, json_objects, json_string

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKUP = REPO_ROOT / "backend" / "scripts" / "backup.sh"
RESTORE = REPO_ROOT / "backend" / "scripts" / "restore.sh"
URL_HELPER = REPO_ROOT / "backend" / "scripts" / "libpq_url.py"
DOTENV_HELPER = REPO_ROOT / "backend" / "scripts" / "dotenv_value.py"
FLOCK_HELPER = REPO_ROOT / "backend" / "scripts" / "backup_flock.py"
LEGACY_LOCK_HELPER = REPO_ROOT / "backend" / "scripts" / "backup_legacy_lock.py"
PINNED_COPY_HELPER = REPO_ROOT / "backend" / "scripts" / "pinned_copy.py"
RECOVERY_HELPER = REPO_ROOT / "backend" / "scripts" / "recovery_inventory.py"
BACKUP_FRESHNESS_HELPER = REPO_ROOT / "backend" / "scripts" / "check_backup_freshness.py"
ENV_LIB = REPO_ROOT / "backend" / "scripts" / "backup_env.sh"
COMPOSE_ENV_GUARD = REPO_ROOT / "backend" / "scripts" / "compose_env_guard.py"
DEPLOYMENT_ENV_RENDERER = REPO_ROOT / ".github" / "scripts" / "render_deployment_env.py"
SIGNER_A = "A" * 40
SIGNER_B = "B" * 40


@pytest.fixture(scope="session", autouse=True)
def _database() -> None:
    """Skip the shared schema; the migration probe owns its disposable database."""


@pytest.fixture(autouse=True)
def _clean_tables() -> None:
    """Override the global per-test truncation fixture for this artifact-only module."""


async def _no_worker_privilege_gaps(_sessionmaker: object) -> tuple[str, list[object]]:
    """Stand-in for the worker's boot privilege check (ops-01): nothing missing."""
    return "goatfarm_worker", []


def _write_executable(path: Path, source: str) -> None:
    path.write_text(source)
    path.chmod(0o755)


def _install_mock_tools(tmp_path: Path) -> Path:
    mock_bin = tmp_path / "mock-bin"
    mock_bin.mkdir()
    common = """
import json
import os
import stat
import sys
from pathlib import Path

def record(tool):
    passfile = os.environ.get("PGPASSFILE")
    passfile_mode = "missing"
    if passfile and Path(passfile).exists():
        passfile_mode = oct(stat.S_IMODE(Path(passfile).stat().st_mode))
    entry = {
        "tool": tool,
        "argv": sys.argv[1:],
        "database_env": os.environ.get("GOATFARM_DATABASE_URL", "<unset>"),
        "pgpassword_env": os.environ.get("PGPASSWORD", "<unset>"),
        "restore_database_env": os.environ.get(
            "GOATFARM_RESTORE_DATABASE_URL", "<unset>"
        ),
        "passfile_mode": passfile_mode,
    }
    with Path(os.environ["MOCK_LOG"]).open("a") as stream:
        stream.write(json.dumps(entry, sort_keys=True) + "\\n")
"""
    _write_executable(
        mock_bin / "pg_dump",
        f"""#!/usr/bin/env python3
{common}
import time

record("pg_dump")
output = next(arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("--file="))
Path(output).write_bytes(b"mock custom archive")
ready = os.environ.get("MOCK_DUMP_READY")
release = os.environ.get("MOCK_DUMP_RELEASE")
if ready:
    Path(ready).touch()
if release:
    deadline = time.monotonic() + 10
    while not Path(release).exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    if not Path(release).exists():
        raise SystemExit(98)
if os.environ.get("MOCK_PG_DUMP_FAIL") == "1":
    raise SystemExit(9)
""",
    )
    _write_executable(
        mock_bin / "pg_restore",
        f"""#!/usr/bin/env python3
{common}
record("pg_restore")
if "--list" in sys.argv and os.environ.get("MOCK_PG_RESTORE_LIST_FAIL") == "1":
    raise SystemExit(8)
if "--table=alembic_version" in sys.argv:
    # Pre-flight revision extraction: emit the marker row the restore floor
    # parses. Default is the CURRENT head — an allowed revision (the old
    # default, f7d8c9b0a1e2, pre-dates the purge floor and only passed the
    # old lexicographic comparison by accident).
    output = next(
        (
            argument.split("=", 1)[1]
            for argument in sys.argv
            if argument.startswith("--file=")
        ),
        None,
    )
    if output is None:
        print("mock pg_restore expected a marker output file", file=sys.stderr)
        raise SystemExit(7)
    marker = os.environ.get("MOCK_BACKUP_ALEMBIC_REVISION", "d0f1a2b3c4d6")
    Path(output).write_text(marker + "\\n")
elif "--list" not in sys.argv:
    output = next(
        (
            argument.split("=", 1)[1]
            for argument in sys.argv
            if argument.startswith("--file=")
        ),
        None,
    )
    if output is None:
        print("mock pg_restore expected a private SQL output file", file=sys.stderr)
        raise SystemExit(7)
    Path(output).write_text("-- mock restore SQL\\n")
""",
    )
    _write_executable(
        mock_bin / "psql",
        f"""#!/usr/bin/env python3
{common}
record("psql")
commands = [
    argument.split("=", 1)[1]
    for argument in sys.argv[1:]
    if argument.startswith("--command=")
]
for index, argument in enumerate(sys.argv):
    if argument == "--command" and index + 1 < len(sys.argv):
        commands.append(sys.argv[index + 1])
command = "\\n".join(commands)
if "atomic_restore_guard" in command:
    if os.environ.get("MOCK_ATOMIC_USER_OBJECT_COUNT", "0") != "0":
        print(
            "target database acquired user schema objects before the atomic restore",
            file=sys.stderr,
        )
        raise SystemExit(6)
    if os.environ.get("MOCK_PG_RESTORE_FAIL") == "1":
        print("mock restore SQL failed", file=sys.stderr)
        raise SystemExit(7)
elif "user_namespaces" in command:
    print(os.environ.get("MOCK_USER_OBJECT_COUNT", "0"))
elif "FROM alembic_version" in command:
    print(os.environ.get("MOCK_ALEMBIC_REVISION", "d0f1a2b3c4d6"))
elif "screening_images" in command:
    # ops-04: backup.sh's check that a not-configured inventory describes a
    # database without screening photos ("t" = rows exist).
    if os.environ.get("MOCK_SCREENING_CHECK_FAIL") == "1":
        print("permission denied for table screening_images", file=sys.stderr)
        raise SystemExit(2)
    # A comma-separated MOCK_SCREENING_IMAGES answers successive checks.
    answers = os.environ.get("MOCK_SCREENING_IMAGES", "f").split(",")
    counter = Path(os.environ["MOCK_LOG"] + ".screening-checks")
    index = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(index + 1))
    print(answers[min(index, len(answers) - 1)])
else:
    print("unexpected psql command", file=sys.stderr)
    raise SystemExit(6)
""",
    )
    _write_executable(
        mock_bin / "gpg",
        f"""#!/usr/bin/env python3
{common}
record("gpg")
arguments = sys.argv[1:]
if "--detach-sign" in arguments:
    import hashlib
    payload = sys.stdin.buffer.read()
    if os.environ.get("MOCK_GPG_DETACH_SIGN_FAIL") == "1":
        print("gpg: signing failed: No secret key", file=sys.stderr)
        raise SystemExit(2)
    sys.stdout.buffer.write(hashlib.sha256(payload).digest())
    raise SystemExit(5 if os.environ.get("MOCK_GPG_FAIL") == "1" else 0)
if "--verify" in arguments:
    import hashlib, time
    signature, content = (Path(value) for value in arguments[-2:])
    if signature.read_bytes() != hashlib.sha256(content.read_bytes()).digest():
        print("[GNUPG:] BADSIG tampered")
        raise SystemExit(1)
    stamp = str(int(time.time()))
    print("[GNUPG:] VALIDSIG {SIGNER_A} 2026-10-04 " + stamp
          + " 0 4 0 1 10 00 {SIGNER_A}")
    raise SystemExit(0)
output = arguments[arguments.index("--output") + 1]
if "--decrypt" in arguments:
    Path(output).write_bytes(b"mock decrypted custom archive")
    fingerprint = os.environ.get("MOCK_GPG_STATUS_FINGERPRINT", "{SIGNER_A}")
    status = os.environ.get(
        "MOCK_GPG_STATUS",
        f"[GNUPG:] VALIDSIG {{fingerprint}} 0 0 0 0 0 0 0 00 {{fingerprint}}\\n",
    )
    os.write(3, status.encode())
else:
    Path(output).write_bytes(b"mock signed encrypted archive")
if os.environ.get("MOCK_GPG_FAIL") == "1":
    raise SystemExit(5)
""",
    )
    _write_executable(
        mock_bin / "aws",
        f"""#!/usr/bin/env python3
{common}
record("aws")
if "list-objects-v2" in sys.argv:
    if os.environ.get("MOCK_AWS_LIST_FAIL") == "1":
        raise SystemExit(3)
    print(os.environ.get("MOCK_REMOTE_LIST", "None"))
if (
    os.environ.get("MOCK_AWS_FAIL_CHECKSUM") == "1"
    and "cp" in sys.argv
    and any(argument.endswith(".sha256") for argument in sys.argv)
):
    raise SystemExit(4)
if (
    os.environ.get("MOCK_AWS_FAIL_ARCHIVE") == "1"
    and "cp" in sys.argv
    and any(argument.endswith((".dump", ".dump.gpg")) for argument in sys.argv)
):
    raise SystemExit(5)
if os.environ.get("MOCK_AWS_FAIL_RM") == "1" and "rm" in sys.argv:
    raise SystemExit(6)
""",
    )
    return mock_bin


def _base_env(tmp_path: Path, mock_bin: Path) -> dict[str, str]:
    env = os.environ.copy()
    for key in (
        "GOATFARM_BACKUP_GPG_RECIPIENT",
        "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT",
        "GOATFARM_BACKUP_S3_URI",
        "GOATFARM_RESTORE_GPG_SIGNER_FINGERPRINT",
        "GOATFARM_RESTORE_DATABASE_URL",
        "GOATFARM_RESTORE_CONFIRM",
        "PGPASSWORD",
        "PGPASSFILE",
        "PGSERVICE",
        "PGSERVICEFILE",
    ):
        env.pop(key, None)
    env.update(
        {
            "GOATFARM_DATABASE_URL": (
                "postgresql+asyncpg://backup_user:super%3Asecret@db.invalid:5432/goatfarm"
            ),
            "GOATFARM_DB_SSLMODE": "disable",
            "GOATFARM_ENVIRONMENT": "development",
            "MOCK_LOG": str(tmp_path / "calls.jsonl"),
            "PATH": f"{mock_bin}{os.pathsep}{env['PATH']}",
        }
    )
    return env


def _run_backup(
    destination: Path, env: dict[str, str], *, auto_inventory: bool = True
) -> subprocess.CompletedProcess[str]:
    run_env = env.copy()
    if (
        auto_inventory
        and run_env.get("GOATFARM_ENVIRONMENT") == "production"
        and "GOATFARM_RECOVERY_INVENTORY_FILE" not in run_env
    ):
        inventory = destination.parent / "recovery-unbound.json"
        _write_recovery_inventory(inventory)
        run_env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(inventory)
    return subprocess.run(
        ["bash", str(BACKUP), str(destination)],
        env=run_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def _write_checksum(
    archive: Path,
    *,
    recorded_name: str | None = None,
    extra_record: str | None = None,
) -> None:
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    content = f"{digest}  {recorded_name or archive.name}\n"
    if extra_record is not None:
        content += f"{extra_record}\n"
    archive.with_name(f"{archive.name}.sha256").write_text(content)


def _write_recovery_inventory(
    path: Path,
    archive: Path | None = None,
    *,
    age_hours: float = 0.0,
    screening: bool = True,
) -> None:
    """An unbound (or, with ``archive``, a bound and signed) inventory.

    ``age_hours`` backdates its capture and object recovery point;
    ``screening=False`` is ops-04's explicit not-configured shape for a farm
    without photo screening."""
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"sha256": "a" * 64, "escrow_receipt": "vault-receipt-1"}
    captured_at = datetime.now(UTC) - timedelta(hours=age_hours)
    screening_objects: dict[str, object] = (
        {
            "bucket": "goatfarm-screening",
            "prefix": "raw",
            "versioning": "Enabled",
            "recovery_point": "replica-snapshot-1",
            "recovered_at": captured_at.isoformat(),
            "restore_receipt": "quarterly-drill-1",
            "manifest": {"name": "inventory.csv", "bytes": 10, "sha256": "b" * 64},
        }
        if screening
        else {"status": "not_configured"}
    )
    payload: dict[str, object] = {
        "schema_version": 2,
        "generated_at": captured_at.isoformat().replace("+00:00", "Z"),
        "screening_objects": screening_objects,
        "key_material": {
            name: entry.copy()
            for name in (
                "jwt_private",
                "jwt_public",
                "totp_encryption",
                "idempotency_hmac",
                "database_ca",
                "backup_gpg",
            )
        },
    }
    if archive is not None:
        payload["database_artifact"] = {
            "name": archive.name,
            "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            "recovered_at": datetime.now(UTC).isoformat(),
        }
        canonical = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
        payload["authentication"] = {
            "format": "openpgp-detached",
            "signature": base64.b64encode(hashlib.sha256(canonical).digest()).decode(),
        }
    path.write_text(json.dumps(payload))


def _run_restore(
    archive: Path,
    env: dict[str, str],
    *,
    target_url: str = (
        "postgresql://restore_user:restore%3Asecret@db.invalid:5432/goatfarm_restore_test"
    ),
) -> subprocess.CompletedProcess[str]:
    restore_env = env.copy()
    restore_env["GOATFARM_RESTORE_CONFIRM"] = "goatfarm_restore_test"
    restore_env["GOATFARM_RESTORE_DATABASE_URL"] = target_url
    if (
        restore_env.get("GOATFARM_ENVIRONMENT") == "production"
        and not archive.with_name(f"{archive.name}.recovery.json").exists()
        # ops-04: a database-only archive never has a whole-system sidecar.
        and not archive.name.endswith(("-dbonly.dump", "-dbonly.dump.gpg"))
    ):
        _write_recovery_inventory(
            archive.with_name(f"{archive.name}.recovery.json"), archive=archive
        )
    tmp_root = archive.parent / "restore-tmp"
    tmp_root.mkdir(exist_ok=True)
    restore_env["TMPDIR"] = str(tmp_root)
    return subprocess.run(
        ["bash", str(RESTORE), str(archive)],
        env=restore_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def _log_text(env: dict[str, str]) -> str:
    path = Path(env["MOCK_LOG"])
    return path.read_text() if path.exists() else ""


def _ephemeral_backup_state(destination: Path) -> list[Path]:
    """Private work products must vanish; the kernel-lock inode persists."""
    return [
        path
        for path in destination.glob(".goatfarm-backup.*")
        if path.name != ".goatfarm-backup.flock"
    ]


def test_backup_restore_and_url_helper_parse() -> None:
    for script in (BACKUP, RESTORE):
        result = subprocess.run(
            ["bash", "-n", str(script)], capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, result.stderr
    compile(URL_HELPER.read_text(), str(URL_HELPER), "exec")
    compile(DOTENV_HELPER.read_text(), str(DOTENV_HELPER), "exec")
    compile(FLOCK_HELPER.read_text(), str(FLOCK_HELPER), "exec")
    compile(LEGACY_LOCK_HELPER.read_text(), str(LEGACY_LOCK_HELPER), "exec")
    compile(PINNED_COPY_HELPER.read_text(), str(PINNED_COPY_HELPER), "exec")

    # The regular-file check and shell open are necessarily separate. A FIFO
    # raced into the name must not make the open block before the Python helper
    # can fstat and reject it; O_RDWR (`<>`) is nonblocking for a FIFO.
    backup_source = BACKUP.read_text()
    assert 'exec 9<> "${FLOCK_PATH}"' in backup_source
    assert 'exec 9>> "${FLOCK_PATH}"' not in backup_source


def test_pinned_copy_rejects_fifo_without_blocking(tmp_path: Path) -> None:
    source = tmp_path / "raced-source"
    destination = tmp_path / "private-copy"
    os.mkfifo(source)

    result = subprocess.run(
        [sys.executable, str(PINNED_COPY_HELPER), str(source), str(destination)],
        capture_output=True,
        text=True,
        check=False,
        timeout=2,
    )

    assert result.returncode == 2
    assert "not a regular file" in result.stderr
    assert not destination.exists()


def test_pinned_copy_bounds_and_rejects_a_growing_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "growing-source"
    destination = tmp_path / "private-copy"
    source.write_bytes(b"A" * (pinned_copy._COPY_CHUNK_BYTES + 1))
    real_read = os.read
    first_read = True

    def append_after_first_read(file_descriptor: int, size: int) -> bytes:
        nonlocal first_read
        content = real_read(file_descriptor, size)
        if first_read:
            first_read = False
            with source.open("ab") as stream:
                stream.write(b"raced growth")
        return content

    monkeypatch.setattr(os, "read", append_after_first_read)

    with pytest.raises(pinned_copy.PinnedCopyError, match="grew"):
        pinned_copy.copy_pinned_regular_file(source, destination)
    assert not destination.exists()


def test_url_helper_uses_stdin_and_writes_escaped_private_passfile(tmp_path: Path) -> None:
    passfile = tmp_path / "pgpass"
    database_url = "postgresql+asyncpg://db%3Auser:p%3Aass%5Cword@[2001:db8::1]:5432/goatfarm"

    result = subprocess.run(
        ["python3", str(URL_HELPER), str(passfile)],
        input=database_url,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "postgresql://db%3Auser@[2001:db8::1]:5432/goatfarm",
        "goatfarm",
    ]
    assert "p:ass" not in result.stdout
    assert passfile.read_text() == ("2001\\:db8\\:\\:1:5432:goatfarm:db\\:user:p\\:ass\\\\word\n")
    assert passfile.stat().st_mode & 0o777 == 0o600


def test_url_helper_preserves_allowed_query_parameters(tmp_path: Path) -> None:
    passfile = tmp_path / "pgpass"
    database_url = (
        "postgresql://db.invalid/goatfarm?application_name=goatfarm-backup&connect_timeout=15"
    )

    result = subprocess.run(
        ["python3", str(URL_HELPER), str(passfile)],
        input=database_url,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [database_url, "goatfarm"]
    assert passfile.exists()


@pytest.mark.parametrize(
    "query",
    [
        # libpq TLS-trust material: each of these redirects *what the enforced
        # verify-full gate verifies against* (RT-N-1) — a denylist missed them.
        "sslrootcert=/shared/attacker-ca.pem",
        "sslcert=/shared/client.pem&sslkey=/shared/client.key",
        "sslpassword=hunter2",
        "sslcrl=/shared/crl.pem",
        "sslcrldir=/shared/crls",
        "gssencmode=require",
        "channel_binding=require",
        "sslnegotiation=direct",
        "krbsrvname=evil",
        "requirepeer=postgres",
        # Original denylist members must stay rejected after the inversion.
        "sslmode=disable",
        "passfile=/etc/passwd",
        "service=prod",
        "servicefile=/etc/service.conf",
        "host=db.other.invalid",
        "hostaddr=10.0.0.1",
        "port=5433",
        "dbname=goatfarm_prod",
        "user=postgres",
        "password=secret",
        # libpq `options` can smuggle arbitrary -c settings, sslmode included.
        "options=-c%20sslmode%3Ddisable",
        # Anything unclassified fails closed rather than passing verbatim.
        "future_param=value",
    ],
)
def test_url_helper_rejects_every_query_key_outside_the_allowlist(
    tmp_path: Path, query: str
) -> None:
    passfile = tmp_path / "pgpass"

    result = subprocess.run(
        ["python3", str(URL_HELPER), str(passfile)],
        input=f"postgresql://user:secret@db.invalid:5432/goatfarm?{query}",
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "Invalid PostgreSQL URL" in result.stderr
    assert "is not permitted" in result.stderr
    assert not passfile.exists()


@pytest.mark.parametrize("failure", ["dump", "archive-list", "gpg"])
def test_backup_failure_never_publishes_and_cleans_private_state(
    tmp_path: Path, failure: str
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    if failure == "dump":
        env["MOCK_PG_DUMP_FAIL"] = "1"
    elif failure == "archive-list":
        env["MOCK_PG_RESTORE_LIST_FAIL"] = "1"
    else:
        env.update(
            {
                "GOATFARM_BACKUP_GPG_RECIPIENT": "backup@example.invalid",
                "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
                "MOCK_GPG_FAIL": "1",
            }
        )

    destination = tmp_path / "backups"
    result = _run_backup(destination, env)

    assert result.returncode != 0
    assert not list(destination.glob("goatfarm-*.dump*"))
    assert not _ephemeral_backup_state(destination)
    flock_path = destination / ".goatfarm-backup.flock"
    assert flock_path.is_file() and not flock_path.is_symlink()
    assert flock_path.stat().st_mode & 0o777 == 0o600


def test_backup_lock_serializes_concurrent_producers(tmp_path: Path) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    ready = tmp_path / "dump-ready"
    release = tmp_path / "dump-release"
    env.update({"MOCK_DUMP_READY": str(ready), "MOCK_DUMP_RELEASE": str(release)})
    destination = tmp_path / "backups"
    first = subprocess.Popen(
        ["bash", str(BACKUP), str(destination)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 5
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready.exists(), first.communicate(timeout=1)
    legacy_lock = destination / ".goatfarm-backup.lock"
    assert (legacy_lock / "pid").read_text() == f"{first.pid}\n"
    assert (legacy_lock / ".flock-owner").is_file()

    second = _run_backup(destination, env)
    assert second.returncode == 3
    assert "Backup already running" in second.stderr

    release.touch()
    first_stdout, first_stderr = first.communicate(timeout=10)
    assert first.returncode == 0, first_stdout + first_stderr
    assert len(list(destination.glob("goatfarm-*.dump"))) == 1
    assert not legacy_lock.exists()
    flock_path = destination / ".goatfarm-backup.flock"
    lock_inode = flock_path.stat().st_ino

    # The named inode is permanent and reusable; successful cleanup releases
    # only the kernel lock. Remove timestamped test artifacts so an immediate
    # second producer cannot collide on the same one-second archive name.
    for artifact in destination.glob("goatfarm-*.dump*"):
        artifact.unlink()
    third = _run_backup(destination, env)
    assert third.returncode == 0, third.stderr
    assert flock_path.stat().st_ino == lock_inode
    assert _log_text(env).count('"tool": "pg_dump"') == 2


def test_backup_kernel_lock_releases_after_crashed_process_group(tmp_path: Path) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    ready = tmp_path / "crash-dump-ready"
    never_release = tmp_path / "crash-dump-release"
    env.update({"MOCK_DUMP_READY": str(ready), "MOCK_DUMP_RELEASE": str(never_release)})
    destination = tmp_path / "backups"
    first = subprocess.Popen(
        ["bash", str(BACKUP), str(destination)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    deadline = time.monotonic() + 5
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready.exists(), first.communicate(timeout=1)
    flock_path = destination / ".goatfarm-backup.flock"
    lock_inode = flock_path.stat().st_ino
    legacy_lock = destination / ".goatfarm-backup.lock"
    assert (legacy_lock / "pid").read_text() == f"{first.pid}\n"

    os.killpg(first.pid, signal.SIGKILL)
    first.communicate(timeout=5)
    assert legacy_lock.is_dir()

    retry_env = _base_env(tmp_path, mock_bin)
    result = _run_backup(destination, retry_env)

    assert result.returncode == 0, result.stderr
    assert flock_path.stat().st_ino == lock_inode
    assert len(list(destination.glob("goatfarm-*.dump"))) == 1
    assert not legacy_lock.exists()


@pytest.mark.parametrize(
    ("pid_record", "expected_returncode", "message", "legacy_lock_remains"),
    [
        ("999999999\n", 3, "requires manual verification", True),
        (f"{os.getpid()}\n", 3, "live legacy lock", True),
        ("not-a-pid\n", 3, "malformed or has untrusted identity", True),
    ],
    ids=["dead", "live", "malformed"],
)
def test_backup_handles_legacy_directory_only_after_kernel_lock(
    tmp_path: Path,
    pid_record: str,
    expected_returncode: int,
    message: str,
    legacy_lock_remains: bool,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    destination = tmp_path / "backups"
    legacy_lock = destination / ".goatfarm-backup.lock"
    legacy_lock.mkdir(parents=True)
    (legacy_lock / "pid").write_text(pid_record)

    result = _run_backup(destination, env)

    assert result.returncode == expected_returncode, result.stderr
    assert message in result.stderr
    assert (destination / ".goatfarm-backup.flock").is_file()
    assert legacy_lock.exists() is legacy_lock_remains
    assert _log_text(env).count('"tool": "pg_dump"') == (1 if expected_returncode == 0 else 0)


def test_backup_reclaims_new_format_legacy_lock_despite_recycled_live_pid(
    tmp_path: Path,
) -> None:
    """Holding the flock proves a new-format producer's whole tree exited: its
    recorded PID being recycled by a live unrelated process (near-certain
    after a reboot) must not wedge every subsequent backup behind a lock
    nothing owns."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    destination = tmp_path / "backups"
    legacy_lock = destination / ".goatfarm-backup.lock"
    legacy_lock.mkdir(parents=True)
    live_pid = os.getpid()  # definitely alive, definitely not a backup producer
    (legacy_lock / "pid").write_text(f"{live_pid}\n")
    (legacy_lock / ".flock-owner").write_text(f"{live_pid}-1-2\n")

    result = _run_backup(destination, env)

    assert result.returncode == 0, result.stderr
    assert "Reclaiming complete new-format legacy backup lock" in result.stderr
    assert len(list(destination.glob("goatfarm-*.dump"))) == 1
    assert not legacy_lock.exists()
    assert not list(destination.glob(".goatfarm-backup.legacy-stale.*"))


def test_backup_fails_if_late_old_producer_wins_legacy_claim(tmp_path: Path) -> None:
    """A pre-flock snapshot cannot admit an old mkdir-lock-only producer."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    destination = tmp_path / "backups"
    legacy_lock = destination / ".goatfarm-backup.lock"
    legacy_lock.mkdir(parents=True)
    (legacy_lock / "pid").write_text("999999999\n")
    (legacy_lock / ".flock-owner").write_text("999999999-1-2\n")

    claim_ready = tmp_path / "new-producer-at-mkdir"
    old_ready = tmp_path / "old-producer-holds-lock"
    old_release = tmp_path / "release-old-producer"
    staged = _stage_scripts(tmp_path, None)
    env.update(
        {
            "MOCK_LEGACY_LOCK_DIR": str(legacy_lock),
            "MOCK_LEGACY_CLAIM_READY": str(claim_ready),
            "MOCK_LEGACY_OLD_READY": str(old_ready),
        }
    )
    _write_executable(
        staged / LEGACY_LOCK_HELPER.name,
        f"""#!/usr/bin/env python3
import os
import sys
import time
from pathlib import Path

if (
    sys.argv[1] == "move-verified"
    and ".legacy-claim." in Path(sys.argv[2]).name
    and Path(sys.argv[3]) == Path(os.environ["MOCK_LEGACY_LOCK_DIR"])
):
    Path(os.environ["MOCK_LEGACY_CLAIM_READY"]).touch()
    deadline = time.monotonic() + 5
    old_ready = Path(os.environ["MOCK_LEGACY_OLD_READY"])
    while not old_ready.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
os.execv(
    sys.executable,
    [sys.executable, {str(LEGACY_LOCK_HELPER)!r}, *sys.argv[1:]],
)
""",
    )
    old_producer = subprocess.Popen(
        [
            sys.executable,
            "-c",
            """
import os
import sys
import time
from pathlib import Path

claim_ready, old_ready, release, lock_dir = map(Path, sys.argv[1:])
deadline = time.monotonic() + 5
while not claim_ready.exists() and time.monotonic() < deadline:
    time.sleep(0.01)
if not claim_ready.exists():
    raise SystemExit(90)
lock_dir.mkdir()
(lock_dir / "pid").write_text(f"{os.getpid()}\\n")
old_ready.touch()
deadline = time.monotonic() + 10
while not release.exists() and time.monotonic() < deadline:
    time.sleep(0.01)
if not release.exists():
    raise SystemExit(91)
(lock_dir / "pid").unlink()
lock_dir.rmdir()
""",
            str(claim_ready),
            str(old_ready),
            str(old_release),
            str(legacy_lock),
        ]
    )
    try:
        result = subprocess.run(
            ["bash", str(staged / BACKUP.name), str(destination)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )

        assert result.returncode == 3, result.stderr
        assert "legacy lock claim was won concurrently" in result.stderr
        assert (legacy_lock / "pid").read_text() == f"{old_producer.pid}\n"
        assert old_producer.poll() is None
        assert '"tool": "pg_dump"' not in _log_text(env)
        assert (destination / ".goatfarm-backup.flock").is_file()
        assert not list(destination.glob(".goatfarm-backup.legacy-stale.*"))
    finally:
        old_release.touch()
        old_producer.wait(timeout=5)


def test_backup_rejects_legacy_identity_replacement_before_quarantine(
    tmp_path: Path,
) -> None:
    """The moved lock must be the exact dead inode/content that was checked."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    destination = tmp_path / "backups"
    legacy_lock = destination / ".goatfarm-backup.lock"
    legacy_lock.mkdir(parents=True)
    (legacy_lock / "pid").write_text("999999999\n")
    (legacy_lock / ".flock-owner").write_text("999999999-1-2\n")

    staged = _stage_scripts(tmp_path, None)
    injected = tmp_path / "legacy-replacement-injected"
    displaced_dead_lock = tmp_path / "original-dead-legacy-lock"
    env.update(
        {
            "MOCK_LEGACY_REPLACEMENT_INJECTED": str(injected),
            "MOCK_DISPLACED_DEAD_LOCK": str(displaced_dead_lock),
            "MOCK_LIVE_REPLACEMENT_PID": str(os.getpid()),
        }
    )
    _write_executable(
        staged / LEGACY_LOCK_HELPER.name,
        f"""#!/usr/bin/env python3
import os
import sys
from pathlib import Path

injected = Path(os.environ["MOCK_LEGACY_REPLACEMENT_INJECTED"])
if (
    sys.argv[1] == "move-verified"
    and Path(sys.argv[2]).name == ".goatfarm-backup.lock"
    and not injected.exists()
):
    source = Path(sys.argv[2])
    source.rename(Path(os.environ["MOCK_DISPLACED_DEAD_LOCK"]))
    source.mkdir()
    (source / "pid").write_text(os.environ["MOCK_LIVE_REPLACEMENT_PID"] + "\\n")
    injected.touch()
os.execv(
    sys.executable,
    [sys.executable, {str(LEGACY_LOCK_HELPER)!r}, *sys.argv[1:]],
)
""",
    )

    result = subprocess.run(
        ["bash", str(staged / BACKUP.name), str(destination)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )

    assert result.returncode == 3, result.stderr
    assert "identity changed during verified quarantine" in result.stderr
    assert (legacy_lock / "pid").read_text() == f"{os.getpid()}\n"
    assert displaced_dead_lock.is_dir()
    assert '"tool": "pg_dump"' not in _log_text(env)
    assert not list(destination.glob(".goatfarm-backup.legacy-stale.*"))
    assert (destination / ".goatfarm-backup.flock").is_file()


def test_legacy_helper_restores_replacement_raced_after_final_lstat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / ".goatfarm-backup.lock"
    quarantine = tmp_path / ".goatfarm-backup.legacy-stale"
    displaced = tmp_path / "verified-dead-lock"
    source.mkdir()
    (source / "pid").write_text("999999999\n")
    (source / ".flock-owner").write_text("999999999-1-2\n")
    token = backup_legacy_lock.encode_snapshot(backup_legacy_lock.snapshot(source))
    real_rename = backup_legacy_lock._platform_rename_noreplace
    replacement_injected = False

    def replace_after_lstat(move_source: Path, move_destination: Path) -> None:
        nonlocal replacement_injected
        if not replacement_injected:
            replacement_injected = True
            source.rename(displaced)
            source.mkdir()
            (source / "pid").write_text(f"{os.getpid()}\n")
        real_rename(move_source, move_destination)

    monkeypatch.setattr(
        backup_legacy_lock,
        "_platform_rename_noreplace",
        replace_after_lstat,
    )

    with pytest.raises(
        backup_legacy_lock.LegacyLockError,
        match="restored unexpected lock",
    ):
        backup_legacy_lock.move_verified(source, quarantine, token)

    assert (source / "pid").read_text() == f"{os.getpid()}\n"
    assert displaced.is_dir()
    assert not quarantine.exists()


def test_legacy_helper_never_degrades_to_racy_check_then_rename(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unsupported atomic rename must stop, never enter the racy fallback.

    A plain directory rename can replace an empty directory that a legacy
    producer just created.  That producer may populate its path only after our
    post-move verification, so re-reading the destination cannot close the
    race. Fail before moving anything when the filesystem lacks
    RENAME_NOREPLACE/RENAME_EXCL.
    """
    source = tmp_path / ".goatfarm-backup.legacy-claim.private"
    destination = tmp_path / ".goatfarm-backup.lock"
    source.mkdir()
    (source / "pid").write_text("999999999\n")
    (source / ".flock-owner").write_text("999999999-1-2\n")

    def unsupported(_source: bytes, _destination: bytes) -> None:
        raise OSError(errno.EINVAL, "exclusive rename unsupported")

    monkeypatch.setattr(backup_legacy_lock, "_rename_noreplace_darwin", unsupported)
    monkeypatch.setattr(sys, "platform", "darwin")

    with pytest.raises(OSError, match="exclusive rename unsupported"):
        backup_legacy_lock._platform_rename_noreplace(source, destination)

    assert source.is_dir()
    assert {path.name for path in source.iterdir()} == {"pid", ".flock-owner"}
    assert not destination.exists()


def test_legacy_helper_rejects_fifo_metadata_without_blocking(tmp_path: Path) -> None:
    lock_path = tmp_path / ".goatfarm-backup.lock"
    lock_path.mkdir()
    os.mkfifo(lock_path / "pid")

    result = subprocess.run(
        [sys.executable, str(LEGACY_LOCK_HELPER), "snapshot", str(lock_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=2,
    )

    assert result.returncode == 3
    assert "legacy PID file is not a regular file" in result.stderr


def test_backup_killed_while_private_claim_is_complete_never_publishes_partial(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    destination = tmp_path / "backups"
    staged = _stage_scripts(tmp_path, None)
    publish_ready = tmp_path / "private-claim-complete"
    env["MOCK_PRIVATE_CLAIM_READY"] = str(publish_ready)
    _write_executable(
        staged / LEGACY_LOCK_HELPER.name,
        f"""#!/usr/bin/env python3
import os
import sys
import time
from pathlib import Path

if sys.argv[1] == "move-verified" and ".legacy-claim." in Path(sys.argv[2]).name:
    Path(os.environ["MOCK_PRIVATE_CLAIM_READY"]).touch()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        time.sleep(0.05)
    raise SystemExit(98)
os.execv(
    sys.executable,
    [sys.executable, {str(LEGACY_LOCK_HELPER)!r}, *sys.argv[1:]],
)
""",
    )
    producer = subprocess.Popen(
        ["bash", str(staged / BACKUP.name), str(destination)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    deadline = time.monotonic() + 5
    while not publish_ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert publish_ready.exists(), producer.communicate(timeout=1)
    canonical = destination / ".goatfarm-backup.lock"
    private_claims = list(destination.glob(".goatfarm-backup.legacy-claim.*"))
    assert not canonical.exists()
    assert len(private_claims) == 1
    assert (private_claims[0] / "pid").read_text() == f"{producer.pid}\n"
    assert (private_claims[0] / "pid").stat().st_mode & 0o777 == 0o600
    assert (private_claims[0] / ".flock-owner").stat().st_mode & 0o777 == 0o600
    flock_path = destination / ".goatfarm-backup.flock"
    flock_inode = flock_path.stat().st_ino

    os.killpg(producer.pid, signal.SIGKILL)
    producer.communicate(timeout=5)
    assert not canonical.exists()

    retry = _run_backup(destination, _base_env(tmp_path, mock_bin))

    assert retry.returncode == 0, retry.stderr
    assert not canonical.exists()
    assert flock_path.stat().st_ino == flock_inode
    assert _log_text(env).count('"tool": "pg_dump"') == 1


def test_backup_cleanup_does_not_remove_replaced_legacy_claim(tmp_path: Path) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    ready = tmp_path / "cleanup-dump-ready"
    release = tmp_path / "cleanup-dump-release"
    env.update({"MOCK_DUMP_READY": str(ready), "MOCK_DUMP_RELEASE": str(release)})
    destination = tmp_path / "backups"
    legacy_lock = destination / ".goatfarm-backup.lock"
    displaced_lock = destination / ".goatfarm-backup.displaced-claim"
    producer = subprocess.Popen(
        ["bash", str(BACKUP), str(destination)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 5
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready.exists(), producer.communicate(timeout=1)

    legacy_lock.rename(displaced_lock)
    legacy_lock.mkdir()
    (legacy_lock / "pid").write_text(f"{os.getpid()}\n")
    (legacy_lock / ".flock-owner").write_text("replacement-owner\n")
    release.touch()
    stdout, stderr = producer.communicate(timeout=10)

    assert producer.returncode == 0, stdout + stderr
    assert "Refusing to clean a legacy lock not owned by this run" in stderr
    assert (legacy_lock / "pid").read_text() == f"{os.getpid()}\n"
    assert (legacy_lock / ".flock-owner").read_text() == "replacement-owner\n"
    assert displaced_lock.is_dir()


def test_backup_is_validated_signed_encrypted_and_hides_database_password(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.update(
        {
            "GOATFARM_BACKUP_GPG_RECIPIENT": "backup@example.invalid",
            "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
        }
    )
    destination = tmp_path / "backups"

    result = _run_backup(destination, env)

    assert result.returncode == 0, result.stderr
    archives = list(destination.glob("goatfarm-*.dump.gpg"))
    assert len(archives) == 1
    sidecar = archives[0].with_name(f"{archives[0].name}.sha256")
    assert sidecar.is_file()
    checksum_records = sidecar.read_text().splitlines()
    assert len(checksum_records) == 1
    assert checksum_records[0].endswith(f"  {archives[0].name}")
    assert not list(destination.glob("goatfarm-*.dump"))
    log = _log_text(env)
    assert log.index('"tool": "pg_dump"') < log.index('"tool": "pg_restore"')
    assert log.index('"tool": "pg_restore"') < log.index('"tool": "gpg"')
    assert '"--sign"' in log
    assert '"--encrypt"' in log
    assert SIGNER_A in log
    assert "super:secret" not in log
    assert "super%3Asecret" not in log
    assert '"database_env": "<unset>"' in log
    assert '"pgpassword_env": "<unset>"' in log
    assert '"passfile_mode": "0o600"' in log


def test_production_and_offsite_backup_require_authenticated_encryption(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    for updates, error in (
        (
            {"GOATFARM_BACKUP_S3_URI": "s3://example/goatfarm"},
            "authenticated GPG encryption",
        ),
        (
            {"GOATFARM_ENVIRONMENT": "production", "GOATFARM_DB_SSLMODE": "verify-full"},
            "authenticated GPG encryption",
        ),
        (
            {
                "GOATFARM_BACKUP_S3_URI": "s3://example/goatfarm",
                "GOATFARM_BACKUP_GPG_RECIPIENT": "mutable@example.invalid",
                "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
            },
            "complete fingerprint",
        ),
    ):
        env = _base_env(tmp_path, mock_bin)
        env.update(updates)
        result = _run_backup(tmp_path / "backups", env)
        assert result.returncode == 2
        assert error in result.stderr
    assert _log_text(env) == ""


@pytest.mark.parametrize("sslmode", ["require", "verify-ca"])
def test_production_database_jobs_require_hostname_verification(
    tmp_path: Path,
    sslmode: str,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.update(
        {
            "GOATFARM_ENVIRONMENT": "production",
            "GOATFARM_DB_SSLMODE": sslmode,
            "GOATFARM_BACKUP_GPG_RECIPIENT": SIGNER_B,
            "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
            "GOATFARM_RESTORE_GPG_SIGNER_FINGERPRINT": SIGNER_A,
        }
    )

    backup = _run_backup(tmp_path / "backups", env)
    assert backup.returncode == 2
    assert "GOATFARM_DB_SSLMODE=verify-full" in backup.stderr

    archive = tmp_path / "goatfarm.dump.gpg"
    archive.write_bytes(b"encrypted archive")
    _write_checksum(archive)
    restore = _run_restore(archive, env)
    assert restore.returncode == 2
    assert "GOATFARM_DB_SSLMODE=verify-full" in restore.stderr
    assert _log_text(env) == ""


def test_production_alembic_refuses_unsafe_tls_before_engine_creation() -> None:
    env = os.environ.copy()
    env.update(
        {
            "GOATFARM_ENVIRONMENT": "production",
            "GOATFARM_DB_SSLMODE": "disable",
            "GOATFARM_MIGRATION_DATABASE_URL": (
                "postgresql+asyncpg://migrator@must-not-connect.invalid:5432/goatfarm"
            ),
        }
    )

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=REPO_ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode != 0
    assert "Refusing migration: GOATFARM_DB_SSLMODE='disable'" in result.stderr


def test_health_compliance_migration_renders_safe_offline_preflight_and_validation() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "a6c9e2f4b7d1:b7c8d9e0f1a2",
            "--sql",
        ],
        cwd=REPO_ROOT / "backend",
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert "DO $health_compliance_preflight$" in result.stdout
    assert "Sample health_event ids" in result.stdout
    assert "LIMIT 20" in result.stdout
    assert "ck_health_events_compliance_requires_suspicion" in result.stdout
    assert "NOT VALID" in result.stdout
    assert "VALIDATE CONSTRAINT ck_health_events_compliance_requires_suspicion" in result.stdout


def test_failed_first_offsite_sidecar_upload_leaves_no_remote_partial(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.update(
        {
            "GOATFARM_BACKUP_GPG_RECIPIENT": SIGNER_B,
            "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
            "GOATFARM_BACKUP_S3_URI": "s3://example/goatfarm",
            "MOCK_AWS_FAIL_CHECKSUM": "1",
        }
    )
    destination = tmp_path / "backups"

    result = _run_backup(destination, env)

    assert result.returncode != 0
    assert len(list(destination.glob("goatfarm-*.dump.gpg"))) == 1
    log = _log_text(env)
    # Collision check + failed checksum upload. The archive is the remote
    # commit marker and is uploaded last, so there is nothing to remove.
    assert log.count('"tool": "aws"') == 2
    assert '"rm"' not in log
    assert not (destination / ".goatfarm-backup.lock").exists()


def test_failed_offsite_cleanup_names_the_orphaned_object_keys(
    tmp_path: Path,
) -> None:
    """RT-N-2: when the rollback deletion of a half-published remote pair
    itself fails (e.g. credentials revoked mid-run), the run must say so on
    stderr with the exact object keys — a silent failure accumulates orphaned
    archive objects forever with no operator signal."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.update(
        {
            "GOATFARM_BACKUP_GPG_RECIPIENT": SIGNER_B,
            "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
            "GOATFARM_BACKUP_S3_URI": "s3://example/goatfarm",
            "MOCK_AWS_FAIL_ARCHIVE": "1",
            "MOCK_AWS_FAIL_RM": "1",
        }
    )
    destination = tmp_path / "backups"

    result = _run_backup(destination, env)

    assert result.returncode != 0
    # The checksum sidecar succeeded before the final archive/commit-marker
    # upload failed. A cleanup failure must name that orphaned sidecar.
    assert "failed to remove partially published remote object" in result.stderr
    assert "s3://example/goatfarm/goatfarm-" in result.stderr
    assert ".dump.gpg.sha256" in result.stderr


def test_offsite_backup_refuses_remote_key_collision_without_deleting(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.update(
        {
            "GOATFARM_BACKUP_GPG_RECIPIENT": SIGNER_B,
            "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
            "GOATFARM_BACKUP_S3_URI": "s3://example/goatfarm",
            "MOCK_REMOTE_LIST": "goatfarm/pre-existing-backup.dump.gpg",
        }
    )
    destination = tmp_path / "backups"

    result = _run_backup(destination, env)

    assert result.returncode == 2
    assert "Refusing to overwrite existing remote backup key" in result.stderr
    assert len(list(destination.glob("goatfarm-*.dump.gpg"))) == 1
    aws_calls = [
        json.loads(line)
        for line in _log_text(env).splitlines()
        if json.loads(line)["tool"] == "aws"
    ]
    assert len(aws_calls) == 1
    assert "list-objects-v2" in aws_calls[0]["argv"]
    assert "rm" not in aws_calls[0]["argv"]


def test_offsite_backups_use_distinct_remote_keys_for_same_second_producers(
    tmp_path: Path,
) -> None:
    """Independent destination locks must not make the same S3 object name.

    Both producers see an empty remote listing and deliberately receive the
    same UTC second.  The run suffix must still make their archive/checksum
    destinations distinct; otherwise two hosts would race the unconditional
    S3 PUTs and could leave a mismatched archive/sidecar pair.
    """
    mock_bin = _install_mock_tools(tmp_path)
    _write_executable(
        mock_bin / "date",
        """#!/usr/bin/env bash
if [[ "$1" == "-u" ]]; then
    echo "2026-08-17T12-00-00Z"
else
    echo "2026-08-17T12:00:00+00:00"
fi
""",
    )
    env = _base_env(tmp_path, mock_bin)
    env.update(
        {
            "GOATFARM_BACKUP_GPG_RECIPIENT": SIGNER_B,
            "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
            "GOATFARM_BACKUP_S3_URI": "s3://example/goatfarm",
        }
    )

    first = _run_backup(tmp_path / "producer-one", env)
    second = _run_backup(tmp_path / "producer-two", env)

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    aws_calls = [
        json.loads(line)
        for line in _log_text(env).splitlines()
        if json.loads(line)["tool"] == "aws" and "cp" in json.loads(line)["argv"]
    ]
    remote_archives = {
        call["argv"][-1] for call in aws_calls if not call["argv"][-1].endswith(".sha256")
    }
    remote_checksums = {
        call["argv"][-1] for call in aws_calls if call["argv"][-1].endswith(".sha256")
    }
    assert len(remote_archives) == 2
    assert {f"{archive}.sha256" for archive in remote_archives} == remote_checksums
    assert all("goatfarm-2026-08-17T12-00-00Z-" in archive for archive in remote_archives)


# ---------------------------------------------------------------------------
# ops-04: a recovery-inventory problem never skips the database dump
# ---------------------------------------------------------------------------
def _production_backup_env(tmp_path: Path, mock_bin: Path) -> dict[str, str]:
    env = _base_env(tmp_path, mock_bin)
    env.update(
        {
            "GOATFARM_ENVIRONMENT": "production",
            "GOATFARM_DB_SSLMODE": "verify-full",
            "GOATFARM_BACKUP_GPG_RECIPIENT": SIGNER_B,
            "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
            "GOATFARM_BACKUP_S3_URI": "s3://example/goatfarm",
        }
    )
    return env


def _tool_calls(env: dict[str, str], tool: str) -> list[list[str]]:
    calls = [json_object(json.loads(line)) for line in _log_text(env).splitlines()]
    return [
        [json_string(argument) for argument in call["argv"]]
        for call in calls
        if call["tool"] == tool
    ]


def _assert_database_only_set(
    destination: Path,
    env: dict[str, str],
    result: subprocess.CompletedProcess[str],
    reason: str,
) -> Path:
    """The run dumped, validated, signed and encrypted the database, published
    it locally and off-site as a -dbonly set, and exited 4 naming ``reason``."""
    assert result.returncode == 4, result.stderr
    assert reason in result.stderr
    assert "DATABASE-ONLY BACKUP" in result.stderr
    archives = list(destination.glob("goatfarm-*.dump.gpg"))
    assert len(archives) == 1, archives
    archive = archives[0]
    assert archive.name.endswith("-dbonly.dump.gpg")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum = archive.with_name(f"{archive.name}.sha256")
    assert checksum.read_text() == f"{digest}  {archive.name}\n"
    # No whole-system claim: no inventory sidecar, locally or off-site.
    assert not list(destination.glob("*.recovery.json"))
    log = _log_text(env)
    assert log.index('"tool": "pg_dump"') < log.index('"tool": "pg_restore"')
    assert log.index('"tool": "pg_restore"') < log.index('"--encrypt"')
    uploads = [argv[-1] for argv in _tool_calls(env, "aws") if "cp" in argv]
    remote = f"s3://example/goatfarm/{archive.name}"
    # The checksum first, the archive last: the remote commit marker.
    assert uploads == [f"{remote}.sha256", remote]
    assert not _ephemeral_backup_state(destination)
    return archive


@pytest.mark.parametrize(
    ("inventory", "reason"),
    [
        ("stale", "older than the 26-hour limit"),
        ("missing", "no recovery inventory at"),
        ("symlink", "does not name a regular, non-symlink file"),
        ("unset", "GOATFARM_RECOVERY_INVENTORY_FILE is not set"),
        ("invalid", "invalid recovery inventory JSON"),
    ],
)
def test_production_backup_never_skips_the_dump_for_an_inventory_problem(
    tmp_path: Path, inventory: str, reason: str
) -> None:
    """ops-backup-recovery-4: the inventory nothing refreshed used to stop the
    run before pg_dump (exit 2), so from the second night no database copy was
    made at all. The database is now always dumped; a run without a valid
    inventory publishes a database-only set and exits 4 so the unit alert fires
    while a fresh database copy exists."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_backup_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    if inventory == "stale":
        _write_recovery_inventory(source, age_hours=27)
    elif inventory == "invalid":
        source.parent.mkdir()
        source.write_text("{not json")
    elif inventory == "symlink":
        # A link to a perfectly fresh inventory is still refused.
        target = tmp_path / "elsewhere" / "recovery-unbound.json"
        _write_recovery_inventory(target)
        source.parent.mkdir()
        source.symlink_to(target)
    if inventory != "unset":
        env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(source)
    destination = tmp_path / "backups"

    result = _run_backup(destination, env, auto_inventory=False)

    _assert_database_only_set(destination, env, result, reason)


def test_a_supplied_inventory_problem_outside_production_also_keeps_the_dump(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_backup_env(tmp_path, mock_bin)
    env.update({"GOATFARM_ENVIRONMENT": "development", "GOATFARM_DB_SSLMODE": "disable"})
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, age_hours=30)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(source)
    destination = tmp_path / "backups"

    result = _run_backup(destination, env)

    _assert_database_only_set(destination, env, result, "older than the 26-hour limit")


@pytest.mark.parametrize(
    ("mock", "reason"),
    [
        ({"MOCK_SCREENING_IMAGES": "t"}, "screening_images has rows"),
        ({"MOCK_SCREENING_CHECK_FAIL": "1"}, "screening_images check failed"),
    ],
    ids=["screening-photos-present", "check-failed"],
)
def test_a_not_configured_inventory_never_describes_a_database_with_screening_photos(
    tmp_path: Path, mock: dict[str, str], reason: str
) -> None:
    """A farm without photo screening gets an honest inventory, but it may
    never be bound to a database that holds screening photos: the objects
    those rows point at would be missing from the recovery point."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_backup_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, screening=False)
    env.update({"GOATFARM_RECOVERY_INVENTORY_FILE": str(source), **mock})
    destination = tmp_path / "backups"

    result = _run_backup(destination, env)

    _assert_database_only_set(destination, env, result, reason)
    log = _log_text(env)
    # Checked against the database before the dump, never with the password.
    assert log.index('"tool": "psql"') < log.index('"tool": "pg_dump"')
    [check, *_] = _tool_calls(env, "psql")
    assert any("public.screening_images" in argument for argument in check)
    assert "super:secret" not in log
    assert "super%3Asecret" not in log


def test_screening_photos_that_appear_during_the_dump_are_caught_by_the_second_check(
    tmp_path: Path,
) -> None:
    """The check runs again after pg_dump, so a screening photo registered
    while the dump ran still keeps the not-configured inventory off the set."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_backup_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, screening=False)
    env.update({"GOATFARM_RECOVERY_INVENTORY_FILE": str(source), "MOCK_SCREENING_IMAGES": "f,t"})
    destination = tmp_path / "backups"

    result = _run_backup(destination, env)

    _assert_database_only_set(destination, env, result, "screening_images has rows")
    log = _log_text(env)
    first_check = log.index('"tool": "psql"')
    second_check = log.index('"tool": "psql"', first_check + 1)
    assert first_check < log.index('"tool": "pg_dump"') < second_check


def test_a_not_configured_inventory_binds_when_the_database_has_no_screening_photos(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_backup_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, screening=False)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(source)
    destination = tmp_path / "backups"

    result = _run_backup(destination, env)

    assert result.returncode == 0, result.stderr
    [archive] = destination.glob("goatfarm-*.dump.gpg")
    assert "-dbonly" not in archive.name
    bound = json_object(json.loads(archive.with_name(f"{archive.name}.recovery.json").read_text()))
    assert bound["screening_objects"] == {"status": "not_configured"}
    assert json_object(bound["database_artifact"])["name"] == archive.name
    # The screening check ran before and again after the dump.
    log = _log_text(env)
    assert log.count('"tool": "psql"') == 2
    first_check = log.index('"tool": "psql"')
    second_check = log.index('"tool": "psql"', first_check + 1)
    assert first_check < log.index('"tool": "pg_dump"') < second_check
    uploads = [argv[-1] for argv in _tool_calls(env, "aws") if "cp" in argv]
    remote = f"s3://example/goatfarm/{archive.name}"
    assert uploads == [f"{remote}.sha256", f"{remote}.recovery.json", remote]


def test_a_failed_inventory_binding_after_the_dump_still_publishes_the_database(
    tmp_path: Path,
) -> None:
    """Binding signs the inventory after the dump; if that fails, the dump that
    already exists is still published (as database-only), never thrown away."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_backup_env(tmp_path, mock_bin)
    env["MOCK_GPG_DETACH_SIGN_FAIL"] = "1"
    destination = tmp_path / "backups"

    result = _run_backup(destination, env)

    _assert_database_only_set(destination, env, result, "binding the recovery inventory failed")


def test_exit_status_4_is_reserved_for_a_published_database_only_set(
    tmp_path: Path,
) -> None:
    """A child that happens to fail with status 4 (here the off-site upload)
    must never read as 'database-only set published'."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_backup_env(tmp_path, mock_bin)
    env["MOCK_AWS_FAIL_CHECKSUM"] = "1"  # the mock aws exits 4
    destination = tmp_path / "backups"

    result = _run_backup(destination, env)

    assert result.returncode == 1, result.stderr
    assert "DATABASE-ONLY BACKUP" not in result.stderr


def _write_backup_set(destination: Path, name: str, *, complete: bool) -> Path:
    archive = destination / name
    archive.write_bytes(f"retained {name}".encode())
    _write_checksum(archive)
    if complete:
        _write_recovery_inventory(
            archive.with_name(f"{archive.name}.recovery.json"), archive=archive
        )
    return archive


def test_database_only_runs_never_prune_the_newest_complete_set(tmp_path: Path) -> None:
    """Database-only sets count towards GOATFARM_BACKUP_KEEP, but a run of
    them must not prune away the last complete whole-system set; the next
    complete set replaces it as usual."""
    mock_bin = _install_mock_tools(tmp_path)
    # Pin only the archive-name timestamp so the two runs sort in run order;
    # the recovery timestamps stay real (the inventory checks their age).
    _write_executable(
        mock_bin / "date",
        """#!/usr/bin/env bash
if [[ "$1" == "-u" && "$2" == "+%Y-%m-%dT%H-%M-%SZ" && -n "${MOCK_BACKUP_TIMESTAMP:-}" ]]; then
    echo "${MOCK_BACKUP_TIMESTAMP}"
else
    exec /bin/date "$@"
fi
""",
    )
    env = _production_backup_env(tmp_path, mock_bin)
    env.update({"GOATFARM_BACKUP_KEEP": "1", "MOCK_BACKUP_TIMESTAMP": "2026-12-11T02-17-00Z"})
    destination = tmp_path / "backups"
    destination.mkdir(mode=0o700)
    old_complete = _write_backup_set(
        destination, "goatfarm-2026-01-01T02-17-00Z-aaaaaaaaaaaa.dump.gpg", complete=True
    )
    older_database_only = _write_backup_set(
        destination,
        "goatfarm-2026-01-02T02-17-00Z-bbbbbbbbbbbb-dbonly.dump.gpg",
        complete=False,
    )
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, age_hours=27)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(source)

    result = _run_backup(destination, env)

    assert result.returncode == 4, result.stderr
    archives = sorted(path.name for path in destination.glob("goatfarm-*.dump.gpg"))
    assert len(archives) == 2
    assert archives[0] == old_complete.name
    assert archives[1].endswith("-dbonly.dump.gpg")
    assert archives[1] != older_database_only.name
    assert old_complete.with_name(f"{old_complete.name}.recovery.json").is_file()
    assert not older_database_only.with_name(f"{older_database_only.name}.sha256").exists()

    # The next complete set takes over and the old one is pruned normally.
    _write_recovery_inventory(source)
    env["MOCK_BACKUP_TIMESTAMP"] = "2026-12-12T02-17-00Z"
    result = _run_backup(destination, env)

    assert result.returncode == 0, result.stderr
    [newest] = destination.glob("goatfarm-*.dump.gpg")
    assert "-dbonly" not in newest.name
    assert newest.name != old_complete.name
    assert newest.with_name(f"{newest.name}.recovery.json").is_file()
    assert sorted(path.name for path in destination.glob("goatfarm-*")) == sorted(
        [newest.name, f"{newest.name}.sha256", f"{newest.name}.recovery.json"]
    )


@pytest.mark.parametrize(
    ("recorded_name", "extra_record"),
    [
        ("different.dump", None),
        ("../goatfarm.dump", None),
        (None, f"{'0' * 64}  injected.dump"),
    ],
)
def test_restore_rejects_non_exact_checksum_records_before_tools(
    tmp_path: Path, recorded_name: str | None, extra_record: str | None
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive, recorded_name=recorded_name, extra_record=extra_record)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "checksum" in result.stderr
    log = _log_text(env)
    assert '"tool": "gpg"' not in log
    assert '"tool": "pg_restore"' not in log
    assert '"tool": "psql"' not in log
    assert not list((tmp_path / "restore-tmp").iterdir())


def test_restore_rejects_checksum_tampering_before_archive_or_database_tools(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"original")
    _write_checksum(archive)
    archive.write_bytes(b"tampered")

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "checksum mismatch" in result.stderr
    log = _log_text(env)
    assert '"tool": "pg_restore"' not in log
    assert '"tool": "psql"' not in log


def test_restore_uses_private_snapshot_paths(tmp_path: Path) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"original verified archive")
    _write_checksum(archive)
    result = _run_restore(archive, env)

    assert result.returncode == 0, result.stderr
    calls = [json.loads(line) for line in _log_text(env).splitlines()]
    restore_calls = [call for call in calls if call["tool"] == "pg_restore"]
    # --list structure check, pre-flight alembic_version extraction, and the
    # private SQL render for the single-transaction restore.
    assert len(restore_calls) == 3
    assert all(str(archive) not in call["argv"] for call in restore_calls)
    assert all("/source/goatfarm.dump" in " ".join(call["argv"]) for call in restore_calls)


@pytest.mark.parametrize(
    "gpg_status",
    [
        {"MOCK_GPG_STATUS_FINGERPRINT": SIGNER_B},
        {"MOCK_GPG_STATUS": "[GNUPG:] BADSIG DEADBEEF attacker\n"},
    ],
    ids=["unexpected-signer", "bad-signature"],
)
def test_restore_rejects_invalid_gpg_authentication_and_removes_plaintext(
    tmp_path: Path, gpg_status: dict[str, str]
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.update({"GOATFARM_RESTORE_GPG_SIGNER_FINGERPRINT": SIGNER_A, **gpg_status})
    archive = tmp_path / "goatfarm.dump.gpg"
    archive.write_bytes(b"encrypted")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "unexpected signer" in result.stderr
    assert '"tool": "gpg"' in _log_text(env)
    assert '"tool": "pg_restore"' not in _log_text(env)
    assert not list((tmp_path / "restore-tmp").iterdir())


def test_restore_rejects_objects_in_any_user_schema_before_mutation(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env["MOCK_USER_OBJECT_COUNT"] = "1"
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "contains user schema objects" in result.stderr
    log = _log_text(env)
    assert "user_namespaces" in log
    # --list plus the pre-flight marker extraction (the SQL render never
    # happens: the emptiness refusal fires first).
    assert log.count('"tool": "pg_restore"') == 2
    assert '"--single-transaction"' not in log


def test_restore_rechecks_emptiness_under_release_lock_in_restore_transaction(
    tmp_path: Path,
) -> None:
    """A DDL writer racing the friendly preflight must not leave an extra
    object beside an otherwise successful restore."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env["MOCK_ATOMIC_USER_OBJECT_COUNT"] = "1"
    # ops-01: the owner switch happens inside the same transaction, before the
    # guard, so a raced object still aborts the restore with nothing applied.
    env["GOATFARM_RESTORE_OWNER_ROLE"] = "goatfarm_migrate"
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode != 0
    assert "acquired user schema objects" in result.stderr
    calls = [json.loads(line) for line in _log_text(env).splitlines()]
    transaction_calls = [
        call for call in calls if call["tool"] == "psql" and "--single-transaction" in call["argv"]
    ]
    assert len(transaction_calls) == 1
    transaction_args = "\n".join(transaction_calls[0]["argv"])
    assert "pg_try_advisory_xact_lock(718204614)" in transaction_args
    assert "atomic_restore_guard" in transaction_args
    assert "--file=" in transaction_args
    assert transaction_args.index('SET LOCAL ROLE "goatfarm_migrate"') < transaction_args.index(
        "atomic_restore_guard"
    )
    assert "FROM alembic_version" not in _log_text(env)
    assert not list((tmp_path / "restore-tmp").iterdir())


def test_restore_is_single_transaction_sanitizes_credentials_and_checks_alembic(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.update(
        {
            "GOATFARM_ENVIRONMENT": "production",
            "GOATFARM_DB_SSLMODE": "verify-full",
            "GOATFARM_RESTORE_GPG_SIGNER_FINGERPRINT": SIGNER_A,
        }
    )
    archive = tmp_path / "goatfarm.dump.gpg"
    archive.write_bytes(b"encrypted archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 0, result.stderr
    assert "Alembic revision d0f1a2b3c4d6" in result.stdout
    log = _log_text(env)
    assert '"--single-transaction"' in log
    assert '"--exit-on-error"' in log
    assert '"--no-password"' in log
    # ops-01: a dump's GRANTs name the source cluster's roles; they are never
    # replayed (the post-restore migration grants the runtime roles afresh).
    assert '"--no-privileges"' in log
    # Without GOATFARM_RESTORE_OWNER_ROLE the connecting login owns the objects.
    assert "SET LOCAL ROLE" not in log
    assert "objects owned by the restoring login" in result.stdout
    assert "restore:secret" not in log
    assert "restore%3Asecret" not in log
    assert all("restore:secret" not in argument for argument in result.args)
    assert all("restore%3Asecret" not in argument for argument in result.args)
    assert '"database_env": "<unset>"' in log
    assert '"pgpassword_env": "<unset>"' in log
    assert '"restore_database_env": "<unset>"' in log
    assert '"passfile_mode": "0o600"' in log
    assert "FROM alembic_version" in log
    assert '"tool": "gpg"' in log
    assert not list((tmp_path / "restore-tmp").iterdir())


def _restore_render_call(env: dict[str, str]) -> list[str]:
    """The pg_restore call that renders the archive to the private SQL file."""
    calls = [json.loads(line) for line in _log_text(env).splitlines()]
    [render] = [
        call["argv"]
        for call in calls
        if call["tool"] == "pg_restore"
        and "--list" not in call["argv"]
        and "--table=alembic_version" not in call["argv"]
    ]
    return [str(argument) for argument in render]


def test_restore_renders_the_archive_without_owners_or_grants(tmp_path: Path) -> None:
    """ops-backup-recovery-11: dumped GRANTs name roles that need not exist on a
    new cluster and aborted the single-transaction restore there."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 0, result.stderr
    render = _restore_render_call(env)
    assert {"--exit-on-error", "--no-owner", "--no-privileges", "--no-password"} <= set(render)


def test_restore_owner_role_owns_every_restored_object(tmp_path: Path) -> None:
    """GOATFARM_RESTORE_OWNER_ROLE switches the restore transaction to the
    migration login before anything is created, so a separate restore login
    leaves objects the next migration can alter."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env["GOATFARM_RESTORE_OWNER_ROLE"] = "goatfarm_migrate"
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith(
        "Alembic revision d0f1a2b3c4d6; objects owned by goatfarm_migrate"
    )
    calls = [json.loads(line) for line in _log_text(env).splitlines()]
    [transaction] = [
        [str(argument) for argument in call["argv"]]
        for call in calls
        if call["tool"] == "psql" and "--single-transaction" in call["argv"]
    ]
    commands = [argument for argument in transaction if argument.startswith("--command=")]
    assert commands[0] == "--command=SET LOCAL lock_timeout = '10s'"
    assert commands[1] == '--command=SET LOCAL ROLE "goatfarm_migrate"'
    assert "atomic_restore_guard" in commands[2]
    assert transaction.index(commands[2]) < next(
        index for index, argument in enumerate(transaction) if argument.startswith("--file=")
    )
    # Only the restore transaction switches role; the empty-target preflight
    # and the marker check run as the connecting login.
    switched = [
        call
        for call in calls
        if call["tool"] == "psql" and any("SET LOCAL ROLE" in str(a) for a in call["argv"])
    ]
    assert len(switched) == 1


@pytest.mark.parametrize(
    "owner",
    ["Goatfarm_migrate", 'goatfarm"migrate', "goatfarm_migrate; DROP TABLE users", "1migrate"],
)
def test_restore_refuses_an_unsafe_owner_role_before_touching_anything(
    tmp_path: Path, owner: str
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env["GOATFARM_RESTORE_OWNER_ROLE"] = owner
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "GOATFARM_RESTORE_OWNER_ROLE must be a plain lower-case role name" in result.stderr
    assert '"tool": "psql"' not in _log_text(env)
    assert '"tool": "pg_restore"' not in _log_text(env)


def test_restore_owner_role_is_a_known_script_only_setting() -> None:
    """The variable lives in the restore job's environment; the API and
    migration typo guards must not refuse a shell that exports it."""
    from app.core.config import NON_APP_ENV_VARS

    assert "GOATFARM_RESTORE_OWNER_ROLE" in NON_APP_ENV_VARS
    example = (REPO_ROOT / "backend" / ".env.example").read_text()
    assert "# GOATFARM_RESTORE_OWNER_ROLE=goatfarm_migrate" in example


# ---------------------------------------------------------------------------
# ops-04: restoring a database-only archive is an explicit operator decision
# ---------------------------------------------------------------------------
DATABASE_ONLY_ARCHIVE = "goatfarm-2026-12-12T02-17-00Z-abcdefabcdef-dbonly.dump.gpg"


def _production_restore_env(tmp_path: Path) -> dict[str, str]:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.update(
        {
            "GOATFARM_ENVIRONMENT": "production",
            "GOATFARM_DB_SSLMODE": "verify-full",
            "GOATFARM_RESTORE_GPG_SIGNER_FINGERPRINT": SIGNER_A,
        }
    )
    return env


def _database_only_archive(tmp_path: Path) -> Path:
    archive = tmp_path / DATABASE_ONLY_ARCHIVE
    archive.write_bytes(b"signed and encrypted database-only archive")
    _write_checksum(archive)
    return archive


def test_production_restore_refuses_a_database_only_archive_without_the_override(
    tmp_path: Path,
) -> None:
    env = _production_restore_env(tmp_path)
    archive = _database_only_archive(tmp_path)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "database-only backup" in result.stderr
    assert "GOATFARM_RESTORE_ALLOW_DATABASE_ONLY=true" in result.stderr
    assert _log_text(env) == ""  # nothing decrypted, nothing connected


def test_production_restore_of_a_database_only_archive_with_the_override(
    tmp_path: Path,
) -> None:
    env = _production_restore_env(tmp_path)
    env["GOATFARM_RESTORE_ALLOW_DATABASE_ONLY"] = "true"
    archive = _database_only_archive(tmp_path)

    result = _run_restore(archive, env)

    assert result.returncode == 0, result.stderr
    assert "Restore complete: goatfarm_restore_test" in result.stdout
    # The operator is told what this archive does not bring back.
    assert "screening photo objects" in result.stderr
    assert "key custody" in result.stderr
    log = _log_text(env)
    assert '"--decrypt"' in log  # the GPG signature was still checked
    assert log.index('"--decrypt"') < log.index('"tool": "psql"')
    assert not list((tmp_path / "restore-tmp").iterdir())


@pytest.mark.parametrize(
    "tamper",
    ["checksum", "unexpected-signer"],
)
def test_the_database_only_override_never_skips_authentication(tmp_path: Path, tamper: str) -> None:
    env = _production_restore_env(tmp_path)
    env["GOATFARM_RESTORE_ALLOW_DATABASE_ONLY"] = "true"
    archive = _database_only_archive(tmp_path)
    if tamper == "checksum":
        archive.write_bytes(b"substituted database bytes")
        message = "checksum mismatch"
    else:
        env["MOCK_GPG_STATUS_FINGERPRINT"] = SIGNER_B
        message = "unexpected signer"

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert message in result.stderr
    assert '"tool": "psql"' not in _log_text(env)


def test_a_database_only_archive_with_an_inventory_sidecar_is_refused(tmp_path: Path) -> None:
    """backup.sh never writes a .recovery.json beside a -dbonly archive; one
    found there means the set was altered after publication."""
    env = _production_restore_env(tmp_path)
    env["GOATFARM_RESTORE_ALLOW_DATABASE_ONLY"] = "true"
    archive = _database_only_archive(tmp_path)
    _write_recovery_inventory(archive.with_name(f"{archive.name}.recovery.json"), archive=archive)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "must not carry a .recovery.json" in result.stderr
    assert _log_text(env) == ""


@pytest.mark.parametrize("value", ["yes", "1", "TRUE", "true "])
def test_the_database_only_override_takes_only_true_or_false(tmp_path: Path, value: str) -> None:
    env = _production_restore_env(tmp_path)
    env["GOATFARM_RESTORE_ALLOW_DATABASE_ONLY"] = value
    archive = _database_only_archive(tmp_path)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "GOATFARM_RESTORE_ALLOW_DATABASE_ONLY must be true or false" in result.stderr
    assert _log_text(env) == ""


def test_a_complete_production_set_still_needs_its_inventory_with_the_override(
    tmp_path: Path,
) -> None:
    """The override only admits -dbonly archives: it never lets a complete
    archive's missing sidecar through."""
    env = _production_restore_env(tmp_path)
    env["GOATFARM_RESTORE_ALLOW_DATABASE_ONLY"] = "true"
    archive = tmp_path / "goatfarm-2026-12-12T02-17-00Z-abcdefabcdef.dump.gpg"
    archive.write_bytes(b"complete archive")
    _write_checksum(archive)
    env_without_sidecar = env.copy()
    tmp_root = tmp_path / "restore-tmp"
    tmp_root.mkdir()
    env_without_sidecar.update(
        {
            "GOATFARM_RESTORE_CONFIRM": "goatfarm_restore_test",
            "GOATFARM_RESTORE_DATABASE_URL": (
                "postgresql://restore_user:x@db.invalid:5432/goatfarm_restore_test"
            ),
            "TMPDIR": str(tmp_root),
        }
    )

    result = subprocess.run(
        ["bash", str(RESTORE), str(archive)],
        env=env_without_sidecar,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )

    assert result.returncode == 2
    assert "require a bound .recovery.json inventory sidecar" in result.stderr


def test_database_only_restore_override_is_a_known_script_only_setting() -> None:
    from app.core.config import NON_APP_ENV_VARS

    assert "GOATFARM_RESTORE_ALLOW_DATABASE_ONLY" in NON_APP_ENV_VARS
    example = (REPO_ROOT / "backend" / ".env.example").read_text()
    assert "# GOATFARM_RESTORE_ALLOW_DATABASE_ONLY=false" in example


def test_production_migrate_job_receives_the_runtime_role_names() -> None:
    """ops-01: the migration grants these roles; the API and worker never see them."""
    production = yaml.safe_load((REPO_ROOT / "docker-compose.production.yml").read_text())
    services = production["services"]
    migrate_env = services["migrate"]["environment"]
    assert migrate_env["GOATFARM_DB_API_ROLE"] == (
        "${GOATFARM_DB_API_ROLE:?set the API database role name (ops/db/provision_roles.sql)}"
    )
    assert migrate_env["GOATFARM_DB_WORKER_ROLE"] == (
        "${GOATFARM_DB_WORKER_ROLE:?set the screening worker database role name "
        "(ops/db/provision_roles.sql)}"
    )
    assert migrate_env["GOATFARM_DB_BACKUP_ROLE"] == "${GOATFARM_DB_BACKUP_ROLE:-}"
    for name in ("backend", "screening-worker", "config-guard", "frontend", "edge"):
        environment = json.dumps(services[name].get("environment") or {})
        assert "_ROLE" not in environment, name

    root_example = (REPO_ROOT / ".env.example").read_text()
    for line in (
        "# GOATFARM_DB_API_ROLE=goatfarm_api",
        "# GOATFARM_DB_WORKER_ROLE=goatfarm_worker",
        "# GOATFARM_DB_BACKUP_ROLE=goatfarm_backup",
    ):
        assert line in root_example
    assert "ops/db/provision_roles.sql" in root_example
    # The one-shot recipe that covered only the tables of its moment is gone.
    assert "ON ALL TABLES IN SCHEMA public TO goatfarm_api" not in root_example


def test_the_operator_privilege_cli_ships_in_the_backend_image() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    dockerignore = (REPO_ROOT / ".dockerignore").read_text().splitlines()
    assert "COPY backend/scripts/db_privileges.py ./scripts/db_privileges.py" in dockerfile
    assert "!backend/scripts/db_privileges.py" in dockerignore


def _ci_job(name: str) -> dict[str, Any]:
    workflow = json_object(
        yaml.load(
            (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
    )
    return dict(json_object(json_object(workflow["jobs"])[name]))


def test_ci_runs_the_app_under_the_split_database_roles() -> None:
    """ops-01: CI used to connect only as a superuser, so the documented
    production topology was never exercised. The split-role job provisions
    the four logins, migrates as the NOSUPERUSER owner across a release that
    adds tables, verifies each runtime login as itself, serves the API as the
    API login, backs up as the backup login, restores into a fresh database
    owned by the migration login, migrates and verifies again."""
    job = _ci_job("split-role-topology")
    backend_job = _ci_job("backend")
    postgres = json_object(json_object(job["services"])["postgres"])
    backend_postgres = json_object(json_object(backend_job["services"])["postgres"])
    assert postgres["image"] == backend_postgres["image"]

    steps = json_objects(job["steps"])
    script = "\n".join(json_string(step["run"]) for step in steps if "run" in step)
    environment = json_object(job["env"])
    assert environment["MIGRATE_ROLE"] == "goatfarm_migrate"
    assert environment["API_ROLE"] == "goatfarm_api"
    assert environment["WORKER_ROLE"] == "goatfarm_worker"
    assert environment["BACKUP_ROLE"] == "goatfarm_backup"

    ordered = [
        "-f ops/db/provision_roles.sql",
        "alembic upgrade f5b9d3e7a2c0",
        "alembic upgrade head",
        "scripts/db_privileges.py verify --kind api",
        "scripts/db_privileges.py verify --kind worker",
        "scripts/db_privileges.py verify --kind backup",
        "uvicorn app.main:app",
        ".github/scripts/split_role_smoke.py",
        "backend/scripts/backup.sh",
        "GOATFARM_RESTORE_OWNER_ROLE",
        "backend/scripts/restore.sh",
    ]
    positions = [script.index(marker) for marker in ordered]
    assert positions == sorted(positions), list(zip(ordered, positions, strict=True))
    # The intermediate stop is the revision just before f6c0e4f8b3d1, which
    # adds seven screening tables: the second upgrade must grant them.
    versions = REPO_ROOT / "backend" / "alembic" / "versions"
    [clinical] = list(versions.glob("f6c0e4f8b3d1_*.py"))
    assert 'down_revision: str | Sequence[str] | None = "f5b9d3e7a2c0"' in clinical.read_text()
    # Never a superuser for the migration, the API, the backup or the restore.
    assert "SUPERUSER" not in script.replace("NOSUPERUSER", "")
    assert "GOATFARM_DATABASE_URL=postgresql+asyncpg://${API_ROLE}@" in script
    assert "GOATFARM_DATABASE_URL=postgresql+asyncpg://${BACKUP_ROLE}@" in script
    assert "GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://${MIGRATE_ROLE}@" in script
    assert "GOATFARM_RESTORE_DATABASE_URL=postgresql+asyncpg://${RESTORE_LOGIN}@" in script
    # Restored objects belong to the migration login, and the post-restore
    # migration grants the runtime logins again before they are verified.
    after_restore = script[script.index("backend/scripts/restore.sh") :]
    assert "relowner" in after_restore
    assert after_restore.index("alembic upgrade head") < after_restore.index(
        "scripts/db_privileges.py verify --kind api"
    )


def test_restore_failure_uses_atomic_pg_restore_and_skips_success_sanity(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env["MOCK_PG_RESTORE_FAIL"] = "1"
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode != 0
    log = _log_text(env)
    assert '"--single-transaction"' in log
    assert '"--exit-on-error"' in log
    assert "FROM alembic_version" not in log
    assert not list((tmp_path / "restore-tmp").iterdir())


def test_restore_fails_closed_when_alembic_marker_is_invalid(tmp_path: Path) -> None:
    """An archive with no valid revision marker is refused PRE-FLIGHT — the
    pre-purge rows never reach the target database (2026-09-17 correction:
    the marker is read from the staged archive before anything connects)."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env["MOCK_BACKUP_ALEMBIC_REVISION"] = ""
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "0 Alembic revision markers" in result.stderr
    log = _log_text(env)
    assert '"--single-transaction"' not in log
    assert '"tool": "psql"' not in log


def test_restore_fails_closed_when_the_restored_database_reports_a_bad_marker(
    tmp_path: Path,
) -> None:
    """Defense in depth: an archive whose staged marker is fine but whose
    restored database reports garbage is still refused before success is
    declared."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env["MOCK_ALEMBIC_REVISION"] = ""
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 1
    assert "valid Alembic revision" in result.stderr
    assert '"--single-transaction"' in _log_text(env)


def test_restore_refuses_pre_purge_backup_before_touching_the_target(
    tmp_path: Path,
) -> None:
    """INFRA-3, end to end (2026-09-17 re-audit's HIGH finding): a backup
    stamped f7d8c9b0a1e2 PRE-DATES the purge floor yet sorts ABOVE it as a
    raw string — the original lexicographic comparison let exactly this
    restore through. The chain-membership floor must refuse it pre-flight."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env["MOCK_BACKUP_ALEMBIC_REVISION"] = "f7d8c9b0a1e2"
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    # The helper's message wraps across lines; match within one line.
    assert "restore-allowed set" in result.stderr
    log = _log_text(env)
    assert '"--single-transaction"' not in log
    assert '"tool": "psql"' not in log


def test_production_restore_requires_signed_encrypted_artifact(tmp_path: Path) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.update({"GOATFARM_ENVIRONMENT": "production", "GOATFARM_DB_SSLMODE": "verify-full"})
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "authenticated GPG backup" in result.stderr
    assert _log_text(env) == ""


def test_backend_container_separates_migration_and_readiness() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    dockerignore = (REPO_ROOT / ".dockerignore").read_text()
    assert "COPY backend/scripts/healthcheck.py ./healthcheck.py" in dockerfile
    assert (
        "COPY backend/scripts/screening_worker_healthcheck.py ./screening_worker_healthcheck.py"
        in dockerfile
    )
    assert "CMD python healthcheck.py" in dockerfile
    assert "backend/scripts/*" in dockerignore
    assert "!backend/scripts/healthcheck.py" in dockerignore
    assert "!backend/scripts/screening_worker_healthcheck.py" in dockerignore
    assert "!backend/scripts/rekey_totp_secrets.py" in dockerignore
    assert (
        "COPY backend/scripts/rekey_totp_secrets.py ./scripts/rekey_totp_secrets.py" in dockerfile
    )
    assert '"--no-proxy-headers"' in dockerfile
    assert '"--no-server-header"' in dockerfile
    assert "alembic upgrade head &&" not in dockerfile

    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    parsed_compose = yaml.safe_load(compose)
    for setting in (
        "GOATFARM_DATABASE_URL",
        "GOATFARM_MIGRATION_DATABASE_URL",
        "GOATFARM_COOKIE_SECURE",
        "GOATFARM_CORS_ORIGINS",
        "GOATFARM_ALLOWED_HOSTS",
        "GOATFARM_MIN_PASSWORD_LENGTH",
        "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET",
        "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_PREVIOUS_SECRETS",
        "GOATFARM_TOTP_ENCRYPTION_KEY",
        "GOATFARM_TOTP_ENCRYPTION_PREVIOUS_KEYS",
        "GOATFARM_TRUSTED_PROXY_HOSTS",
    ):
        assert setting in compose

    db_probe = parsed_compose["services"]["db"]["healthcheck"]["test"]
    assert db_probe[0] == "CMD-SHELL"
    assert "pg_isready -h 127.0.0.1" in db_probe[1]
    assert parsed_compose["services"]["backend"]["stop_grace_period"] == "40s"

    # The polling worker is deliberately given only database, object-store,
    # and provider credentials: it must not receive API cookie/JWT/HMAC
    # material merely to process a photo. Its healthcheck observes a durable
    # successful-cycle heartbeat rather than Python process liveness.
    worker = parsed_compose["services"]["screening-worker"]
    worker_env = worker["environment"]
    assert worker["healthcheck"]["test"] == ["CMD", "python", "screening_worker_healthcheck.py"]
    assert worker["healthcheck"]["interval"] == "30s"
    assert worker_env["GOATFARM_SCREENING_WORKER_HEARTBEAT_PATH"]
    assert worker_env["GOATFARM_SCREENING_WORKER_HEALTH_MAX_AGE_SECONDS"]
    assert worker_env["GOATFARM_SCREENING_WORKER_MAX_CONSECUTIVE_CYCLE_FAILURES"]
    for api_only_setting in (
        "GOATFARM_COOKIE_SECURE",
        "GOATFARM_CORS_ORIGINS",
        "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET",
        "GOATFARM_JWT_PRIVATE_KEY_PATH",
        "GOATFARM_TOTP_ENCRYPTION_KEY",
        "GOATFARM_TOTP_ENCRYPTION_PREVIOUS_KEYS",
    ):
        assert api_only_setting not in worker_env

    # Next's external rewrite sets changeOrigin, so the upstream Host is the
    # BACKEND_URL hostname. The Compose default must admit that internal name;
    # otherwise readiness stays green while every proxied browser API call is
    # rejected by Starlette's TrustedHostMiddleware.
    allowed_line = next(line for line in compose.splitlines() if "GOATFARM_ALLOWED_HOSTS:" in line)
    allowed_defaults = allowed_line.split(":-", 1)[1].split("}'", 1)[0]
    backend_line = next(line for line in compose.splitlines() if "BACKEND_URL:" in line)
    backend_url = backend_line.split("BACKEND_URL:", 1)[1].strip()
    backend_host = backend_url.split("://", 1)[1].split(":", 1)[0]
    assert backend_host in json.loads(allowed_defaults)


def test_screening_worker_settings_need_no_api_secrets() -> None:
    """The worker projection must remain independently bootable in production."""
    settings = ScreeningWorkerSettings(
        environment="production",
        database_url="postgresql+asyncpg://worker:worker@db/goatfarm",
        db_sslmode="verify-full",
        screening_enabled=True,
        s3_bucket="screening",
        s3_access_key_id=SecretStr("worker-access-key"),
        s3_secret_access_key=SecretStr("worker-secret-key"),
        screening_anthropic_api_key=SecretStr("provider-key"),
    )

    assert settings.screening_enabled is True
    assert settings.screening_worker_max_consecutive_cycle_failures == 3
    worker_fields = set(ScreeningWorkerSettings.model_fields)
    assert not worker_fields.intersection(
        {
            "cookie_secure",
            "cors_origins",
            "idempotency_request_hmac_secret",
            "jwt_private_key_path",
        }
    )


def test_screening_worker_healthcheck_requires_a_fresh_successful_heartbeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    heartbeat_path = tmp_path / "worker-heartbeat.json"
    monkeypatch.setenv("GOATFARM_SCREENING_WORKER_HEARTBEAT_PATH", str(heartbeat_path))
    monkeypatch.setenv("GOATFARM_SCREENING_WORKER_HEALTH_MAX_AGE_SECONDS", "60")
    monkeypatch.setenv("GOATFARM_SCREENING_ENABLED", "true")

    write_heartbeat(heartbeat_path, "ok")
    screening_worker_healthcheck.main()
    assert heartbeat_path.stat().st_mode & 0o777 == 0o600

    # A large but progressing batch renews a working lease before its final
    # successful-cycle state; it remains healthy rather than flapping.
    write_heartbeat(heartbeat_path, "working")
    screening_worker_healthcheck.main()

    # An error heartbeat inside the worker's own recovery window is healthy:
    # the loop caught a whole-cycle exception, is retrying at the next poll,
    # and its consecutive-failure count has not reached the shared threshold
    # at which the worker exits nonzero. The probe must not race that
    # decision and restart a worker that was about to recover.
    write_heartbeat(heartbeat_path, "error", consecutive_failures=1)
    screening_worker_healthcheck.main()

    write_heartbeat(heartbeat_path, "error", consecutive_failures=3)
    with pytest.raises(SystemExit, match="persistent cycle failures"):
        screening_worker_healthcheck.main()

    # A missing or malformed count must never be read as "recovering".
    heartbeat_path.write_text(json.dumps({"status": "error", "updated_at": time.time()}))
    with pytest.raises(SystemExit, match="malformed failure count"):
        screening_worker_healthcheck.main()

    heartbeat_path.write_text(
        json.dumps({"status": "error", "updated_at": time.time(), "consecutive_failures": True})
    )
    with pytest.raises(SystemExit, match="malformed failure count"):
        screening_worker_healthcheck.main()

    # The stdlib parser accepts NaN despite JSON's grammar. It must not bypass
    # stale-age comparisons (both comparisons against NaN return false).
    heartbeat_path.write_text('{"status":"ok","updated_at":NaN}')
    with pytest.raises(SystemExit, match="non-finite"):
        screening_worker_healthcheck.main()

    monkeypatch.setenv("GOATFARM_SCREENING_ENABLED", "false")
    heartbeat_path.write_text(json.dumps({"status": "disabled", "updated_at": time.time()}))
    screening_worker_healthcheck.main()


def test_screening_worker_healthcheck_fails_on_stale_future_and_missing_heartbeats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The probe's whole reason to exist over process-liveness: the age gate."""
    heartbeat_path = tmp_path / "worker-heartbeat.json"
    monkeypatch.setenv("GOATFARM_SCREENING_WORKER_HEARTBEAT_PATH", str(heartbeat_path))
    monkeypatch.setenv("GOATFARM_SCREENING_WORKER_HEALTH_MAX_AGE_SECONDS", "60")
    monkeypatch.setenv("GOATFARM_SCREENING_ENABLED", "true")

    # No file at all: a worker that never wrote a heartbeat is not healthy.
    with pytest.raises(SystemExit, match="unavailable"):
        screening_worker_healthcheck.main()

    def rewrite_updated_at(timestamp: float) -> None:
        payload = json.loads(heartbeat_path.read_text(encoding="utf-8"))
        payload["updated_at"] = timestamp
        heartbeat_path.write_text(json.dumps(payload), encoding="utf-8")

    write_heartbeat(heartbeat_path, "ok")

    # Aged past the configured window: stale.
    rewrite_updated_at(time.time() - 61)
    with pytest.raises(SystemExit, match="stale"):
        screening_worker_healthcheck.main()

    # Far future timestamps are rejected too (only ~5s of skew is forgiven).
    rewrite_updated_at(time.time() + 60)
    with pytest.raises(SystemExit, match="stale"):
        screening_worker_healthcheck.main()

    # Just inside the window on both sides passes.
    rewrite_updated_at(time.time() - 59)
    screening_worker_healthcheck.main()
    rewrite_updated_at(time.time() + 4)
    screening_worker_healthcheck.main()


def test_screening_worker_heartbeat_replaces_a_symlink_without_following_it(tmp_path: Path) -> None:
    """The public target may be replaced atomically but must never be opened.

    This models stale/malicious filesystem state left before worker boot. The
    heartbeat has no reason to follow it: the writer must replace the link
    with its own private same-directory inode and preserve the link target.
    """
    heartbeat_path = tmp_path / "worker-heartbeat.json"
    victim = tmp_path / "unrelated.txt"
    victim.write_text("leave me alone", encoding="utf-8")
    heartbeat_path.symlink_to(victim)

    write_heartbeat(heartbeat_path, "ok")

    assert victim.read_text(encoding="utf-8") == "leave me alone"
    assert heartbeat_path.is_symlink() is False
    assert json.loads(heartbeat_path.read_text(encoding="utf-8"))["status"] == "ok"
    assert heartbeat_path.stat().st_mode & 0o777 == 0o600
    assert not list(tmp_path.glob(".worker-heartbeat.json.*.tmp"))


@pytest.mark.asyncio
async def test_screening_worker_renews_heartbeat_during_a_long_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A valid provider batch must not become unhealthy before it completes."""
    from app import worker
    from app.services.screening import CycleSummary

    settings = ScreeningWorkerSettings(
        screening_poll_interval_seconds=30,
        screening_worker_health_max_age_seconds=60,
    )
    heartbeats: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()

    async def cycle() -> CycleSummary:
        entered.set()
        await release.wait()
        return CycleSummary()

    monkeypatch.setattr(worker, "_working_heartbeat_interval_seconds", lambda _settings: 0.001)
    monkeypatch.setattr(
        worker, "_publish_heartbeat", lambda _settings, status, **_kwargs: heartbeats.append(status)
    )
    waiter = asyncio.create_task(_await_cycle_with_heartbeats(cycle(), settings, asyncio.Event()))
    await entered.wait()
    await asyncio.sleep(0.01)
    release.set()
    assert await waiter == CycleSummary()
    assert heartbeats.count("working") >= 2


@pytest.mark.asyncio
async def test_screening_worker_cancels_an_active_cycle_on_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SIGTERM must not wait for a full provider batch before exiting."""
    from app import worker
    from app.services.screening import CycleSummary

    settings = ScreeningWorkerSettings(
        screening_poll_interval_seconds=30,
        screening_worker_health_max_age_seconds=60,
    )
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    stop = asyncio.Event()

    async def cycle() -> CycleSummary:
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        raise AssertionError("the shutdown test cycle should be cancelled")

    monkeypatch.setattr(worker, "_publish_heartbeat", lambda _settings, _status, **_kwargs: None)
    waiter = asyncio.create_task(_await_cycle_with_heartbeats(cycle(), settings, stop))
    await entered.wait()
    stop.set()
    assert await asyncio.wait_for(waiter, timeout=0.5) is None
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_screening_worker_restarts_after_only_consecutive_cycle_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A successful cycle clears the crash streak before the next failure."""
    from app import worker
    from app.services.screening import CycleSummary

    settings = ScreeningWorkerSettings(
        screening_enabled=True,
        s3_bucket="screening",
        s3_access_key_id=SecretStr("worker-access-key"),
        s3_secret_access_key=SecretStr("worker-secret-key"),
        screening_anthropic_api_key=SecretStr("provider-key"),
        screening_poll_interval_seconds=30,
        screening_worker_health_max_age_seconds=60,
        screening_worker_max_consecutive_cycle_failures=2,
    )
    heartbeats: list[str] = []
    attempts = 0

    class FakeSession:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *_args: object) -> None:
            return None

    class FakeRotation:
        @staticmethod
        def names() -> list[str]:
            return ["test"]

    outcomes: list[Exception | CycleSummary] = [
        RuntimeError("first outage"),
        CycleSummary(),
        RuntimeError("second outage"),
        RuntimeError("third outage"),
    ]

    async def cycle(*_args: object) -> CycleSummary:
        nonlocal attempts
        attempts += 1
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def skip_wait(_stop: asyncio.Event, _wait_seconds: int) -> None:
        return None

    monkeypatch.setattr(worker, "create_sessionmaker", lambda _settings: FakeSession)
    # The fake session models no database. The boot privilege check this loop
    # now runs first (ops-01) is exercised against PostgreSQL in
    # test_db_privileges.py; here it reports nothing missing.
    monkeypatch.setattr(worker, "_worker_privilege_gaps", _no_worker_privilege_gaps)
    monkeypatch.setattr(worker, "build_provider_rotation", lambda _settings: [object()])
    monkeypatch.setattr(worker, "ProviderRotation", lambda _providers: FakeRotation())
    monkeypatch.setattr(worker, "run_screening_cycle", cycle)
    monkeypatch.setattr(worker, "_wait_for_stop", skip_wait)
    monkeypatch.setattr(
        worker, "_publish_heartbeat", lambda _settings, status, **_kwargs: heartbeats.append(status)
    )

    assert await worker._run_loop(asyncio.Event(), settings) == 1
    # At a limit of two, the success between the first and second outage must
    # reset the streak: the worker reaches all four cycles before exiting on
    # the final two failures.
    assert attempts == 4
    assert heartbeats.count("error") == 3
    assert heartbeats.count("ok") == 1
    assert heartbeats[-1] == "error"


@pytest.mark.asyncio
async def test_screening_worker_shutdown_closes_owned_provider_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B-small (2026-09-21 audit): the worker's shutdown path closes every
    provider's owned httpx transport — each exit used to leak its pools."""
    from app import worker

    settings = ScreeningWorkerSettings(
        screening_enabled=True,
        s3_bucket="screening",
        s3_access_key_id=SecretStr("worker-access-key"),
        s3_secret_access_key=SecretStr("worker-secret-key"),
        screening_anthropic_api_key=SecretStr("provider-key"),
    )
    closed: list[str] = []

    class OwnedProvider:
        def __init__(self, name: str) -> None:
            self.name = name

        async def aclose(self) -> None:
            closed.append(self.name)

    class TransportlessDouble:
        # Test doubles without transports carry no aclose: the loop skips them.
        name = "double"

    providers: list[object] = [
        OwnedProvider("anthropic"),
        OwnedProvider("glm"),
        TransportlessDouble(),
    ]

    async def idle_cycles(*_args: object) -> int:
        return 0

    monkeypatch.setattr(worker, "create_sessionmaker", lambda _settings: object())
    monkeypatch.setattr(worker, "_worker_privilege_gaps", _no_worker_privilege_gaps)
    monkeypatch.setattr(worker, "build_provider_rotation", lambda _settings: providers)
    monkeypatch.setattr(worker, "_run_cycles", idle_cycles)
    monkeypatch.setattr(worker, "_publish_heartbeat", lambda *_args, **_kwargs: None)

    assert await worker._run_loop(asyncio.Event(), settings) == 0
    # Every transport-owning provider is closed exactly once, in rotation
    # order; the aclose-less double is skipped without error.
    assert closed == ["anthropic", "glm"]


@pytest.mark.asyncio
async def test_screening_worker_main_returns_nonzero_without_overwriting_error_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The package entrypoint forwards the restart-worthy worker status."""
    from app import worker

    settings = ScreeningWorkerSettings()
    writes: list[str] = []

    async def failed_loop(_stop: asyncio.Event, _settings: ScreeningWorkerSettings) -> int:
        return 1

    monkeypatch.setattr(worker, "get_screening_worker_settings", lambda: settings)
    monkeypatch.setattr(worker, "_run_loop", failed_loop)
    monkeypatch.setattr(
        worker,
        "write_heartbeat",
        lambda _path, status: writes.append(status),
    )

    assert await worker.main() == 1
    assert writes == []


@pytest.mark.parametrize(
    ("allowed_host", "expected_host"),
    [
        ("api.example.com", "api.example.com"),
        ("*.example.com", "healthcheck.example.com"),
    ],
)
def test_container_readiness_uses_an_allowed_virtual_host(
    monkeypatch: pytest.MonkeyPatch,
    allowed_host: str,
    expected_host: str,
) -> None:
    requests: list[tuple[str, str, dict[str, str]]] = []
    closed: list[bool] = []

    class Response:
        status = 200

        @staticmethod
        def read() -> bytes:
            return b"ready"

    class Connection:
        def __init__(self, host: str, port: int, timeout: int) -> None:
            assert (host, port, timeout) == ("127.0.0.1", 8000, 4)

        def request(self, method: str, path: str, *, headers: dict[str, str]) -> None:
            requests.append((method, path, headers))

        @staticmethod
        def getresponse() -> Response:
            return Response()

        @staticmethod
        def close() -> None:
            closed.append(True)

    monkeypatch.setattr(
        healthcheck, "get_settings", lambda: SimpleNamespace(allowed_hosts=[allowed_host])
    )
    monkeypatch.setattr(http.client, "HTTPConnection", Connection)

    healthcheck.main()

    assert requests == [("GET", "/readyz", {"Host": expected_host})]
    assert closed == [True]


def test_backend_docker_context_excludes_operator_secrets_and_backup_artifacts() -> None:
    """Docker sends its whole nonignored context to the builder before COPY.

    The backend image's narrow COPY instructions do not protect a root .env or
    the backup.sh default ./backups directory from a remote BuildKit context
    upload. Keep these exclusions explicit instead of relying on .gitignore.
    """
    patterns = {
        line.strip()
        for line in (REPO_ROOT / ".dockerignore").read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }

    assert {
        ".env",
        ".env.*",
        "backups/",
        "*.dump",
        "*.dump.gpg",
        "*.dump.sha256",
        "*.dump.gpg.sha256",
    } <= patterns


def test_frontend_is_a_standalone_node_container() -> None:
    config = (REPO_ROOT / "frontend" / "next.config.ts").read_text()
    dockerfile = (REPO_ROOT / "frontend" / "Dockerfile").read_text()
    assert 'output: "standalone"' in config
    assert "poweredByHeader: false" in config
    assert 'CMD ["node", "server.js"]' in dockerfile

    # The healthcheck must probe the IPv4 loopback literal: the standalone
    # server binds 0.0.0.0, and on musl (node:*-alpine) busybox wget resolves
    # "localhost" to ::1 first without falling back, so the name form never
    # reaches the listener and the container reports unhealthy forever
    # (found by actually running the compose stack, 2026-09-18).
    healthcheck = dockerfile[dockerfile.index("HEALTHCHECK") :].splitlines()[1]
    assert "http://127.0.0.1:3000/healthz" in healthcheck

    # npm is required while building, but not by Next's standalone runtime.
    # Shipping the base image's global npm tree needlessly exposed all of its
    # transitive packages to production image vulnerability scans.
    runner = dockerfile.split(" AS runner", maxsplit=1)[1]
    assert "/usr/local/lib/node_modules/npm" in runner
    assert "/usr/local/bin/npm" in runner
    assert "/usr/local/bin/npx" in runner
    assert runner.index("rm -rf /usr/local/lib/node_modules/npm") < runner.index(
        'CMD ["node", "server.js"]'
    )


def _stage_scripts(tmp_path: Path, env_file: str | None) -> Path:
    """Copy the scripts under a private backend/ tree so a test can control the
    backend/.env they read without touching the repository's own file."""
    staged = tmp_path / "staged-backend" / "scripts"
    staged.mkdir(parents=True)
    for source in (
        BACKUP,
        RESTORE,
        URL_HELPER,
        DOTENV_HELPER,
        FLOCK_HELPER,
        LEGACY_LOCK_HELPER,
        PINNED_COPY_HELPER,
        RECOVERY_HELPER,
        BACKUP_FRESHNESS_HELPER,
        ENV_LIB,
    ):
        shutil.copy(source, staged / source.name)
    if env_file is not None:
        (staged.parent / ".env").write_text(env_file)
    return staged


def test_dotenv_helper_parses_a_pinned_snapshot_across_path_removal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A name race must not silently downgrade deployment safety settings."""
    env_file = tmp_path / ".env"
    env_file.write_text("GOATFARM_ENVIRONMENT=production\n")
    real_dotenv_values = __import__("dotenv").dotenv_values

    def remove_name_before_parse(*args: object, **kwargs: object) -> object:
        env_file.unlink()
        return real_dotenv_values(*args, **kwargs)

    monkeypatch.setattr(__import__("dotenv"), "dotenv_values", remove_name_before_parse)
    monkeypatch.setattr(
        sys,
        "argv",
        ["dotenv_value.py", str(env_file), "GOATFARM_ENVIRONMENT"],
    )

    assert dotenv_value.main() == 0
    assert capsys.readouterr().out == "production"


def test_dotenv_helper_bounds_a_growing_or_oversized_config_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_bytes(b"A" * (dotenv_value._MAX_ENV_FILE_BYTES + 1))
    monkeypatch.setattr(
        sys,
        "argv",
        ["dotenv_value.py", str(env_file), "GOATFARM_ENVIRONMENT"],
    )

    assert dotenv_value.main() == 2
    assert "file exceeds" in capsys.readouterr().err


def test_dotenv_helper_rejects_fifo_without_blocking(tmp_path: Path) -> None:
    """Regular-file validation must happen without waiting for a FIFO writer."""
    env_file = tmp_path / ".env"
    os.mkfifo(env_file)

    result = subprocess.run(
        [sys.executable, str(DOTENV_HELPER), str(env_file), "GOATFARM_ENVIRONMENT"],
        capture_output=True,
        text=True,
        check=False,
        timeout=2,
    )

    assert result.returncode == 2
    assert "not a regular file" in result.stderr


@pytest.mark.parametrize(
    ("operation", "expected_error"),
    [
        ("backup", "authenticated GPG encryption"),
        ("restore", "authenticated GPG backup"),
    ],
)
def test_deployment_safety_settings_come_from_one_env_file_snapshot(
    tmp_path: Path,
    operation: str,
    expected_error: str,
) -> None:
    """Atomic replacement/removal cannot mix two .env generations.

    Before the safety settings were loaded together, the first helper could
    read ``verify-full`` from a production file that disappeared before the
    second helper. The second lookup then defaulted to ``development`` and both
    scripts permitted an unsigned artifact. This Python shim deterministically
    removes the pathname after the helper's first completed read: one snapshot
    retains both production values, while the old two-call implementation
    reproduced the unsafe mixed configuration.
    """
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.pop("GOATFARM_ENVIRONMENT")
    env.pop("GOATFARM_DB_SSLMODE")
    staged = _stage_scripts(
        tmp_path,
        "GOATFARM_ENVIRONMENT=production\nGOATFARM_DB_SSLMODE=verify-full\n",
    )
    env_file = staged.parent / ".env"
    marker = tmp_path / "dotenv-helper-returned"
    env.update(
        {
            "REAL_PYTHON": sys.executable,
            "RACE_ENV_FILE": str(env_file),
            "RACE_MARKER": str(marker),
        }
    )
    _write_executable(
        mock_bin / "python3",
        """#!/bin/sh
"${REAL_PYTHON}" "$@"
status=$?
if [ "${1##*/}" = "dotenv_value.py" ] && [ ! -e "${RACE_MARKER}" ]; then
    rm -f -- "${RACE_ENV_FILE}"
    : > "${RACE_MARKER}"
fi
exit "${status}"
""",
    )

    if operation == "backup":
        command = ["bash", str(staged / "backup.sh"), str(tmp_path / "dest")]
    else:
        archive = tmp_path / "goatfarm.dump"
        archive.write_bytes(b"archive")
        _write_checksum(archive)
        env["GOATFARM_RESTORE_DATABASE_URL"] = (
            "postgresql://restore_user:secret@db.invalid:5432/goatfarm_restore_test"
        )
        env["GOATFARM_RESTORE_CONFIRM"] = "goatfarm_restore_test"
        command = ["bash", str(staged / "restore.sh"), str(archive)]

    result = subprocess.run(
        command,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )

    assert result.returncode == 2
    assert expected_error in result.stderr
    assert marker.exists()
    assert _log_text(env) == ""  # the mixed snapshot never reaches a database tool


@pytest.mark.parametrize(
    "env_file",
    [
        "export GOATFARM_ENVIRONMENT=production\nexport GOATFARM_DB_SSLMODE=verify-full\n",
        'GOATFARM_ENVIRONMENT="production" # deployment mode\n'
        "GOATFARM_DB_SSLMODE='verify-full' # authenticated TLS\n",
        "GOATFARM_ENVIRONMENT=production # deployment mode\n"
        "GOATFARM_DB_SSLMODE=verify-full # authenticated TLS\n",
        "goatfarm_environment=production\ngoatfarm_db_sslmode=verify-full\n",
    ],
    ids=["export", "quoted-and-commented", "unquoted-comments", "case-insensitive"],
)
def test_backup_reads_the_application_env_file_for_its_safety_gates(
    tmp_path: Path,
    env_file: str,
) -> None:
    """The TLS and mandatory-GPG gates key off GOATFARM_ENVIRONMENT and
    GOATFARM_DB_SSLMODE, which config.py reads from backend/.env. A cron entry
    that exports only GOATFARM_DATABASE_URL used to silently degrade a
    production host to an unsigned plaintext dump over a connection this script
    then forces to `disable` — and exit 0."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.pop("GOATFARM_ENVIRONMENT")
    env.pop("GOATFARM_DB_SSLMODE")
    staged = _stage_scripts(tmp_path, env_file)

    result = subprocess.run(
        ["bash", str(staged / "backup.sh"), str(tmp_path / "dest")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )

    assert result.returncode == 2
    assert "authenticated GPG encryption" in result.stderr
    assert _log_text(env) == ""  # never connected to the database


@pytest.mark.parametrize(
    "env_file",
    [
        "export GOATFARM_ENVIRONMENT=production\nexport GOATFARM_DB_SSLMODE=verify-full\n",
        'GOATFARM_ENVIRONMENT="production" # deployment mode\n'
        "GOATFARM_DB_SSLMODE='verify-full' # authenticated TLS\n",
        "GOATFARM_ENVIRONMENT=production # deployment mode\n"
        "GOATFARM_DB_SSLMODE=verify-full # authenticated TLS\n",
        "goatfarm_environment=production\ngoatfarm_db_sslmode=verify-full\n",
    ],
    ids=["export", "quoted-and-commented", "unquoted-comments", "case-insensitive"],
)
def test_restore_reads_the_application_env_file_for_its_safety_gates(
    tmp_path: Path,
    env_file: str,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.pop("GOATFARM_ENVIRONMENT")
    env.pop("GOATFARM_DB_SSLMODE")
    staged = _stage_scripts(tmp_path, env_file)
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)
    restore_env = env.copy()
    restore_env["GOATFARM_RESTORE_CONFIRM"] = "goatfarm_restore_test"
    restore_env["GOATFARM_RESTORE_DATABASE_URL"] = (
        "postgresql://restore_user:restore%3Asecret@db.invalid:5432/goatfarm_restore_test"
    )
    tmp_root = tmp_path / "restore-tmp"
    tmp_root.mkdir()
    restore_env["TMPDIR"] = str(tmp_root)

    result = subprocess.run(
        ["bash", str(staged / "restore.sh"), str(archive)],
        env=restore_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )

    assert result.returncode == 2
    assert "authenticated GPG backup" in result.stderr
    assert _log_text(env) == ""


def test_exported_environment_still_wins_over_the_env_file(tmp_path: Path) -> None:
    """The documented production invocation passes both values on the command
    line; an explicit export must keep overriding backend/.env."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)  # development / disable
    staged = _stage_scripts(
        tmp_path, "GOATFARM_ENVIRONMENT=production\nGOATFARM_DB_SSLMODE=verify-full\n"
    )

    result = subprocess.run(
        ["bash", str(staged / "backup.sh"), str(tmp_path / "dest")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("operation", ["backup", "restore"])
def test_absent_env_file_requires_explicit_classification(tmp_path: Path, operation: str) -> None:
    """RT-N-4: with backend/.env absent and neither classification exported,
    the run must fail instead of silently declassifying itself to development
    (plaintext local backups of password hashes, no GPG, sslmode disable)."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.pop("GOATFARM_ENVIRONMENT")
    env.pop("GOATFARM_DB_SSLMODE")
    staged = _stage_scripts(tmp_path, None)

    if operation == "backup":
        command = ["bash", str(staged / "backup.sh"), str(tmp_path / "dest")]
    else:
        archive = tmp_path / "goatfarm.dump"
        archive.write_bytes(b"archive")
        _write_checksum(archive)
        env["GOATFARM_RESTORE_DATABASE_URL"] = (
            "postgresql://restore_user:secret@db.invalid:5432/goatfarm_restore_test"
        )
        env["GOATFARM_RESTORE_CONFIRM"] = "goatfarm_restore_test"
        command = ["bash", str(staged / "restore.sh"), str(archive)]

    result = subprocess.run(
        command,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )

    assert result.returncode == 2
    assert "backend/.env is missing" in result.stderr
    assert _log_text(env) == ""  # never reached a database tool


def test_env_file_removed_before_the_pinned_read_fails_closed(tmp_path: Path) -> None:
    """RT-N-4: the absence guard must not be a check-then-default race.  A
    file removed between the existence check and the pinned snapshot read
    resolves to the sentinel default, not to development."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.pop("GOATFARM_ENVIRONMENT")
    env.pop("GOATFARM_DB_SSLMODE")
    staged = _stage_scripts(tmp_path, "GOATFARM_ENVIRONMENT=production\n")
    env_file = staged.parent / ".env"
    env.update({"REAL_PYTHON": sys.executable, "RACE_ENV_FILE": str(env_file)})
    _write_executable(
        mock_bin / "python3",
        """#!/bin/sh
if [ "${1##*/}" = "dotenv_value.py" ]; then
    rm -f -- "${RACE_ENV_FILE}"
fi
"${REAL_PYTHON}" "$@"
""",
    )

    result = subprocess.run(
        ["bash", str(staged / "backup.sh"), str(tmp_path / "dest")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )

    assert result.returncode == 2
    assert "backend/.env is missing" in result.stderr
    assert _log_text(env) == ""


def test_present_env_file_without_classification_keys_keeps_defaults(
    tmp_path: Path,
) -> None:
    """Only absence fails closed: a present backend/.env that simply omits the
    classification keys keeps the documented development defaults (mirroring
    config.py), so ordinary dev boxes with a bare .env keep working."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.pop("GOATFARM_ENVIRONMENT")
    env.pop("GOATFARM_DB_SSLMODE")
    staged = _stage_scripts(tmp_path, "GOATFARM_DATABASE_URL=postgresql://x@db:5432/dev\n")

    result = subprocess.run(
        ["bash", str(staged / "backup.sh"), str(tmp_path / "dest")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )

    assert result.returncode == 0, result.stderr


def _render_compose_network(
    *,
    subnet: str = "198.18.243.0/24",
    edge_address: str = "198.18.243.10",
    public_scheme: str = "http",
    edge_bind_host: str = "127.0.0.1",
    trusted_proxy_hosts: str | None = None,
) -> dict[str, Any]:
    """Emulate Compose interpolation for the network variables.

    Inner defaults resolve first; the trusted-proxy value is the nested form
    `${GOATFARM_TRUSTED_PROXY_HOSTS:-${GOATFARM_EDGE_PROXY_IP:-...}}`, so an
    unset override falls back to the edge address and an explicit override
    (an outer load balancer's addresses) wins.
    """
    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    compose = compose.replace(
        "${GOATFARM_DOCKER_SUBNET:-198.18.243.0/24}",
        subnet,
    ).replace(
        "${GOATFARM_EDGE_PROXY_IP:-198.18.243.10}",
        edge_address,
    )
    compose = compose.replace(
        f"${{GOATFARM_TRUSTED_PROXY_HOSTS:-{edge_address}}}",
        trusted_proxy_hosts if trusted_proxy_hosts is not None else edge_address,
    )
    compose = compose.replace("${GOATFARM_EDGE_PUBLIC_SCHEME:-http}", public_scheme)
    compose = compose.replace("${GOATFARM_EDGE_BIND_HOST:-127.0.0.1}", edge_bind_host)
    return json_object(yaml.safe_load(compose))


def _dev_edge_proxy_template() -> str:
    """The dev edge proxy config is a file-based (non-interpolated) template,
    like the production manifest — file contents carry literal nginx `$`
    variables and bypass Compose interpolation entirely."""
    return (REPO_ROOT / "docker" / "edge-proxy.dev.conf.template").read_text()


def test_compose_publishes_only_one_edge_that_forwards_the_real_client_address() -> None:
    """Next's rewrite proxy never emits X-Forwarded-For, so routing browser
    /api traffic through the SPA container made every client share the Next
    container's address: the 11th signup in five minutes — from anyone — got
    429, and 100 bad logins locked the whole deployment out."""
    compose = _render_compose_network()
    services = compose["services"]

    # The SPA and API containers are internal-only entry points.
    assert "ports" not in services["frontend"]
    assert "ports" not in services["backend"]
    assert "8000" in services["backend"]["expose"]
    edge = services["edge"]
    assert "127.0.0.1:3000:3000" in edge["ports"]

    # File-based config: the template carries literal single-dollar variables.
    proxy_conf = _dev_edge_proxy_template()
    assert "proxy_set_header Host $http_host;" in proxy_conf
    assert "proxy_set_header Host $host;" not in proxy_conf
    assert "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;" in proxy_conf
    assert "proxy_set_header X-Forwarded-Proto __GOATFARM_EDGE_PUBLIC_SCHEME__;" in proxy_conf
    assert "$http_x_forwarded_proto" not in proxy_conf
    assert "$$" not in proxy_conf
    assert "location /api/" in proxy_conf
    # Both upstreams must be re-resolved per request. nginx caches a literal
    # proxy_pass hostname for the worker's lifetime, so a redeployed backend
    # (a new container IP that Docker's IPAM does not reissue) left this edge
    # — which compose does not recreate with its dependencies — 502'ing every
    # request until it was restarted by hand. A variable upstream plus the
    # embedded DNS resolver is what forces re-resolution, and a variable in
    # proxy_pass drops the automatic URI pass-through, so $request_uri has to
    # be restated or every path would collapse to "/".
    assert "resolver 127.0.0.11" in proxy_conf
    assert "proxy_pass http://backend:8000;" not in proxy_conf
    assert "proxy_pass http://frontend:3000;" not in proxy_conf
    assert "set $backend_upstream backend;" in proxy_conf
    assert "proxy_pass http://$backend_upstream:8000$request_uri;" in proxy_conf
    assert "set $frontend_upstream frontend;" in proxy_conf
    assert "proxy_pass http://$frontend_upstream:3000$request_uri;" in proxy_conf

    # The backend trusts exactly the edge's fixed address — not the bridge
    # range, which also covers the docker gateway and other containers.
    edge_address = edge["networks"]["goatfarm_app"]["ipv4_address"]
    trusted = services["backend"]["environment"]["GOATFARM_TRUSTED_PROXY_HOSTS"]
    assert trusted == edge_address
    subnet = compose["networks"]["goatfarm_app"]["ipam"]["config"][0]["subnet"]
    assert ipaddress.ip_address(edge_address) in ipaddress.ip_network(subnet)

    # RT-R-2: two segments — the database is reachable only from the backend
    # and the migration job; the edge and frontend cannot route to it.
    def _nets(name: str) -> set[str]:
        attached = services[name]["networks"]
        return set(attached)

    assert _nets("db") == {"goatfarm_data"}
    assert _nets("migrate") == {"goatfarm_data"}
    assert _nets("frontend") == {"goatfarm_app"}
    assert _nets("edge") == {"goatfarm_app"}
    assert _nets("backend") == {"goatfarm_app", "goatfarm_data"}
    assert compose["networks"]["goatfarm_data"]["ipam"]["config"][0]["subnet"] != subnet
    # And the value the compose file ships must satisfy the settings contract.
    assert Settings(trusted_proxy_hosts=edge_address).trusted_proxy_hosts == edge_address


def test_compose_production_edge_requires_an_asserted_https_terminator() -> None:
    """Avoid silently serving production bearer responses over raw HTTP.

    Compose cannot prove what an outer load balancer does, but it can make the
    required assertion explicit and refuse the dangerous production+HTTP
    default before nginx starts.  The loopback binding keeps the raw listener
    inaccessible from the network unless an operator deliberately overrides
    it for a documented TLS topology.
    """
    compose = _render_compose_network(public_scheme="https")
    edge = compose["services"]["edge"]
    command = "\n".join(edge["command"])

    assert edge["ports"] == ["127.0.0.1:3000:3000"]
    assert edge["environment"]["GOATFARM_ENVIRONMENT"] == (
        "${GOATFARM_ENVIRONMENT:?set GOATFARM_ENVIRONMENT explicitly (development or production)}"
    )
    assert edge["environment"]["GOATFARM_EDGE_PUBLIC_SCHEME"] == "https"
    assert command == "/bin/sh\n/edge-entrypoint.sh"
    edge_script = (REPO_ROOT / "docker" / "edge-entrypoint.sh").read_text()
    assert '[ "$environment" = "production" ] && [ "$public_scheme" != "https" ]' in edge_script
    assert "Refusing production edge without an asserted HTTPS terminator" in edge_script

    public = _render_compose_network(edge_bind_host="0.0.0.0", public_scheme="https")
    assert public["services"]["edge"]["ports"] == ["0.0.0.0:3000:3000"]

    # Execute the guard, don't just grep for it: production + http must
    # actually refuse startup with exit 2 even on the loopback bind, while
    # production + https validates cleanly.
    refused = _run_edge_config_validation(
        GOATFARM_ENVIRONMENT="production",
        GOATFARM_EDGE_PUBLIC_SCHEME="http",
        GOATFARM_EDGE_BIND_HOST="127.0.0.1",
    )
    assert refused.returncode == 2
    assert "Refusing production edge without an asserted HTTPS terminator" in refused.stderr

    accepted = _run_edge_config_validation(
        GOATFARM_ENVIRONMENT="production",
        GOATFARM_EDGE_PUBLIC_SCHEME="https",
        GOATFARM_EDGE_BIND_HOST="127.0.0.1",
    )
    assert accepted.returncode == 0, accepted.stderr


def test_edge_auth_flood_zone_is_scoped_and_explicit() -> None:
    """RT-R-1: the nginx auth flood shaping must stay scoped and explicit.

    The zone keys on the edge's own view of the client, applies only to the
    unauthenticated password endpoints, and answers 429 (nginx's default
    limit_req_status is 503, which clients and dashboards misread).
    """
    proxy_conf = _dev_edge_proxy_template()

    # Rate/burst are entrypoint-substituted operator knobs (2026-09-28 audit,
    # F2 — hard-coded literals silently discarded the compose-forwarded
    # GOATFARM_EDGE_AUTH_RATE/_BURST values).
    assert (
        "limit_req_zone $binary_remote_addr zone=auth_flood:10m "
        "rate=__GOATFARM_EDGE_AUTH_RATE__;" in proxy_conf
    )

    # Extract each location block and require exactly one throttled one.
    # L-1 (2026-09-20 audit): the location has no trailing slash so the
    # prefix matches /api/auth itself, not only deeper paths — the exact
    # parent path of every credential route must sit inside the flood zone.
    locations = re.findall(r"location (\S+) \{", proxy_conf)
    assert "/api/auth" in locations
    assert "/api/auth/" not in locations
    auth_block = re.search(r"location /api/auth \{(.*?)\n\s*\}", proxy_conf, re.DOTALL)
    assert auth_block is not None
    assert "limit_req zone=auth_flood burst=__GOATFARM_EDGE_AUTH_BURST__ nodelay;" in (
        auth_block.group(1)
    )
    assert "limit_req_status 429;" in auth_block.group(1)
    # F1 (2026-09-28 audit): the edge-generated 429 is error_page-routed into
    # a named location that owns the edge's minimal header set, so no
    # add_header sits on a proxied context (nginx would stamp it onto the
    # app's responses too — the duplicate/conflicting-headers bug).
    assert "error_page 429 = @auth_flood_rejected;" in auth_block.group(1)
    rejected_block = re.search(
        r"location @auth_flood_rejected \{(.*?)\n\s*\}", proxy_conf, re.DOTALL
    )
    assert rejected_block is not None
    assert "add_header X-Content-Type-Options nosniff always;" in rejected_block.group(1)
    assert "add_header Referrer-Policy no-referrer always;" in rejected_block.group(1)
    # 2026-09-29 audit: the backend's 429 convention always carries
    # Retry-After — the edge's own 429 must not be distinguishable by its
    # absence (nginx cannot compute the real hint, so a static conservative
    # value matching the auth window).
    assert "add_header Retry-After 300 always;" in rejected_block.group(1)
    # No other location may throttle: shaping the whole API would couple
    # normal traffic to the login-flood budget.
    for name in locations:
        if name == "/api/auth":
            continue
        other_block = re.search(
            rf"location {re.escape(name)} \{{(.*?)\n\s*\}}", proxy_conf, re.DOTALL
        )
        assert other_block is not None
        assert "limit_req " not in other_block.group(1), name


def test_edge_refuses_dev_public_bind_with_escape_hatch() -> None:
    """RT-R-4: a non-loopback bind outside production refuses with exit 2.

    The refusal names both remediations and honours the explicit
    GOATFARM_ALLOW_DEV_PUBLIC_BIND=true opt-out for firewalled staging boxes.
    """
    compose = _render_compose_network()
    command = "\n".join(compose["services"]["edge"]["command"])
    edge_script = (REPO_ROOT / "docker" / "edge-entrypoint.sh").read_text()

    # Loopback spellings pass the case-list without triggering the guard
    # (the renderer resolves the bind-host interpolation to its default).
    assert "127.0.0.1|localhost|::1) ;;" in edge_script
    # The guard itself: production-exempt, opt-out-aware, exit 2, loud.
    assert command == "/bin/sh\n/edge-entrypoint.sh"
    assert '[ "$environment" != "production" ]' in edge_script
    assert '"${GOATFARM_ALLOW_DEV_PUBLIC_BIND:-false}" != "true"' in edge_script
    assert "Refusing to bind the edge" in edge_script
    assert "GOATFARM_ALLOW_DEV_PUBLIC_BIND=true" in edge_script
    assert "exit 2" in edge_script

    # Execute the guard rather than only string-matching it: a development
    # public bind refuses, the documented opt-out validates, and loopback
    # never trips the refusal.
    refused = _run_edge_config_validation(GOATFARM_EDGE_BIND_HOST="0.0.0.0")
    assert refused.returncode == 2
    assert "Refusing to bind the edge" in refused.stderr

    opted_out = _run_edge_config_validation(
        GOATFARM_EDGE_BIND_HOST="0.0.0.0",
        GOATFARM_ALLOW_DEV_PUBLIC_BIND="true",
    )
    assert opted_out.returncode == 0, opted_out.stderr

    loopback = _run_edge_config_validation(GOATFARM_EDGE_BIND_HOST="localhost")
    assert loopback.returncode == 0, loopback.stderr


def test_edge_accepts_the_full_pydantic_boolean_vocabulary() -> None:
    """Any boolean spelling the API and worker boot with must not kill the edge.

    The edge is the single published listener; a stricter local parser (the
    old hardcoded true/TRUE/yes/YES list) turned a legal deployment value
    into an exit-2 startup failure (2026-09-18 audit LOW).
    """
    origins = {
        "GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.example.test",
        "GOATFARM_CSP_IMG_ORIGINS": "https://bucket.example.test",
    }
    for spelling in ("TRUE", "True", "yes", "on", "t", "y", "1"):
        result = _run_edge_config_validation(GOATFARM_SCREENING_ENABLED=spelling, **origins)
        assert result.returncode == 0, (spelling, result.stderr)
    for spelling in ("FALSE", "False", "no", "off", "f", "n", "0"):
        result = _run_edge_config_validation(GOATFARM_SCREENING_ENABLED=spelling)
        assert result.returncode == 0, (spelling, result.stderr)

    refused = _run_edge_config_validation(GOATFARM_SCREENING_ENABLED="garbage")
    assert refused.returncode == 2
    assert "must be a boolean" in refused.stderr


def test_compose_network_override_avoids_collision_without_weakening_proxy_trust() -> None:
    default = _render_compose_network()
    overridden = _render_compose_network(
        subnet="198.19.88.0/24",
        edge_address="198.19.88.37",
    )

    default_network = ipaddress.ip_network(
        default["networks"]["goatfarm_app"]["ipam"]["config"][0]["subnet"]
    )
    override_network = ipaddress.ip_network(
        overridden["networks"]["goatfarm_app"]["ipam"]["config"][0]["subnet"]
    )
    override_edge = overridden["services"]["edge"]["networks"]["goatfarm_app"]["ipv4_address"]
    override_trust = overridden["services"]["backend"]["environment"][
        "GOATFARM_TRUSTED_PROXY_HOSTS"
    ]

    assert not default_network.overlaps(override_network)
    assert ipaddress.ip_address(override_edge) in override_network
    assert override_trust == override_edge
    assert Settings(trusted_proxy_hosts=override_trust).trusted_proxy_hosts == override_edge

    # An explicit GOATFARM_TRUSTED_PROXY_HOSTS still wins over the edge-IP
    # default: deployments behind an additional outer proxy/load balancer
    # must be able to trust its address too, or every client keys the per-IP
    # auth ceilings as the balancer's single IP.
    lb = _render_compose_network(trusted_proxy_hosts="198.18.243.10,203.0.113.9")
    lb_trust = lb["services"]["backend"]["environment"]["GOATFARM_TRUSTED_PROXY_HOSTS"]
    assert lb_trust == "198.18.243.10,203.0.113.9"


def test_compose_public_scheme_is_static_and_operator_controlled() -> None:
    local = _render_compose_network(public_scheme="http")
    tls_terminated = _render_compose_network(public_scheme="https")

    local_proxy = _dev_edge_proxy_template()
    tls_proxy = local_proxy
    assert "proxy_set_header X-Forwarded-Proto __GOATFARM_EDGE_PUBLIC_SCHEME__;" in local_proxy
    assert "proxy_set_header X-Forwarded-Proto __GOATFARM_EDGE_PUBLIC_SCHEME__;" in tls_proxy
    assert local["services"]["edge"]["environment"]["GOATFARM_EDGE_PUBLIC_SCHEME"] == "http"
    assert (
        tls_terminated["services"]["edge"]["environment"]["GOATFARM_EDGE_PUBLIC_SCHEME"] == "https"
    )
    assert "$http_x_forwarded_proto" not in local_proxy + tls_proxy


def test_ci_cancels_only_superseded_pull_requests() -> None:
    for workflow_name in ("ci.yml", "security.yml"):
        workflow = (REPO_ROOT / ".github" / "workflows" / workflow_name).read_text()
        assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in workflow
        assert "cancel-in-progress: true" not in workflow


def test_ci_migrations_use_explicit_disposable_database_targets() -> None:
    workflow = json_object(
        yaml.load(
            (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
    )
    jobs = json_object(workflow["jobs"])

    backend = json_object(jobs["backend"])
    backend_steps = json_objects(backend["steps"])
    create_role = next(
        step for step in backend_steps if step.get("name") == "Create runner Postgres role"
    )
    migration = next(
        step
        for step in backend_steps
        if step.get("name") == "Migration round-trip and metadata drift check"
    )
    migration_env = json_object(migration["env"])
    application_url = json_string(migration_env["GOATFARM_DATABASE_URL"])
    assert application_url.endswith("/goatfarm_ci_migration_test")
    assert migration_env["GOATFARM_MIGRATION_DATABASE_URL"] == application_url
    assert "CREATE DATABASE goatfarm_ci_migration_test OWNER runner" in json_string(
        create_role["run"]
    )

    e2e = json_object(jobs["e2e"])
    e2e_env = json_object(e2e["env"])
    assert e2e_env["GOATFARM_MIGRATION_DATABASE_URL"] == e2e_env["GOATFARM_DATABASE_URL"]
    e2e_steps = json_objects(e2e["steps"])
    assert any(step.get("name") == "Apply migrations" for step in e2e_steps)

    docker = json_object(jobs["docker"])
    docker_steps = json_objects(docker["steps"])
    image_smoke = next(
        step
        for step in docker_steps
        if step.get("name") == "Exercise authentication in the built image"
    )
    image_smoke_command = json_string(image_smoke["run"])
    application_assignment = (
        "-e GOATFARM_DATABASE_URL=postgresql+asyncpg://postgres@localhost:5432/postgres"
    )
    migration_assignment = (
        "-e GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://postgres@localhost:5432/postgres"
    )
    assert application_assignment in image_smoke_command
    assert migration_assignment in image_smoke_command

    readme = (REPO_ROOT / "README.md").read_text()
    quick_start = readme.split("## Quick start", 1)[1].split("## ", 1)[0]
    assert (
        "GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://localhost:5432/goatfarm"
        in quick_start
    )
    assert "  ./.venv/bin/alembic upgrade head" in quick_start


def test_worker_roster_requires_an_explicit_deployment_opt_in() -> None:
    for compose_name in ("docker-compose.yml", "docker-compose.production.yml"):
        services = yaml.safe_load((REPO_ROOT / compose_name).read_text())["services"]
        assert services["backend"]["environment"]["GOATFARM_WORKER_ROSTER_ENABLED"] == (
            "${GOATFARM_WORKER_ROSTER_ENABLED:-false}"
        )

    root_example = (REPO_ROOT / ".env.example").read_text()
    backend_example = (REPO_ROOT / "backend" / ".env.example").read_text()
    assert "GOATFARM_WORKER_ROSTER_ENABLED=false" in root_example
    assert "GOATFARM_WORKER_ROSTER_ENABLED=false" in backend_example

    workflow = yaml.load(
        (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    e2e = json_object(json_object(workflow)["jobs"])["e2e"]
    assert json_object(json_object(e2e)["env"])["GOATFARM_WORKER_ROSTER_ENABLED"] == "true"


def test_changed_coverage_filters_assets_but_still_enforces_source_code(
    tmp_path: Path,
) -> None:
    repository = tmp_path / "coverage-repository"
    source = repository / "frontend" / "src"
    source.mkdir(parents=True)
    (source / "code.ts").write_text("export const original = 1;\n")
    (source / "styles.css").write_text(".original { color: black; }\n")
    (source / "copy.json").write_text('{"original": true}\n')
    subprocess.run(["git", "init", "-q"], cwd=repository, check=True)
    subprocess.run(
        ["git", "config", "user.email", "ci@example.invalid"], cwd=repository, check=True
    )
    subprocess.run(["git", "config", "user.name", "CI"], cwd=repository, check=True)
    subprocess.run(["git", "add", "."], cwd=repository, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=repository, check=True)
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    (source / "code.ts").write_text("export const original = 1;\nexport const added = 2;\n")
    (source / "styles.css").write_text(".changed { color: green; }\n")
    (source / "copy.json").write_text('{"changed": true}\n')
    subprocess.run(["git", "add", "."], cwd=repository, check=True)
    subprocess.run(["git", "commit", "-qm", "change"], cwd=repository, check=True)

    coverage_path = repository / "coverage.json"
    coverage: dict[str, Any] = {
        str(source / "code.ts"): {
            "statementMap": {
                "0": {
                    "start": {"line": 1, "column": 0},
                    "end": {"line": 1, "column": 26},
                },
                "1": {
                    "start": {"line": 2, "column": 0},
                    "end": {"line": 2, "column": 23},
                },
            },
            "s": {"0": 1, "1": 1},
        }
    }
    coverage_path.write_text(json.dumps(coverage))
    command = [
        sys.executable,
        str(REPO_ROOT / ".github" / "scripts" / "check_changed_coverage.py"),
        "--base",
        base,
        "--coverage",
        str(coverage_path),
        "--format",
        "istanbul",
        "--source-root",
        "frontend",
        "--root",
        "frontend/src",
        "--include-suffix",
        ".ts",
        "--include-suffix",
        ".tsx",
        "--changed-lines-min",
        "85",
        "--changed-file-min",
        "60",
    ]
    accepted = subprocess.run(command, cwd=repository, capture_output=True, text=True, check=False)
    assert accepted.returncode == 0, accepted.stderr

    coverage[str(source / "code.ts")]["s"]["1"] = 0
    coverage_path.write_text(json.dumps(coverage))
    rejected = subprocess.run(command, cwd=repository, capture_output=True, text=True, check=False)
    assert rejected.returncode == 1
    assert "changed executable-line coverage 0.00%" in rejected.stderr

    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "--include-suffix .py" in workflow
    assert "--include-suffix .ts" in workflow
    assert "--include-suffix .tsx" in workflow


def test_changed_backend_coverage_maps_app_relative_cobertura_paths(
    tmp_path: Path,
) -> None:
    repository = tmp_path / "cobertura-repository"
    source = repository / "backend" / "app"
    source.mkdir(parents=True)
    (source / "code.py").write_text("original = 1\n")
    subprocess.run(["git", "init", "-q"], cwd=repository, check=True)
    subprocess.run(
        ["git", "config", "user.email", "ci@example.invalid"], cwd=repository, check=True
    )
    subprocess.run(["git", "config", "user.name", "CI"], cwd=repository, check=True)
    subprocess.run(["git", "add", "."], cwd=repository, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=repository, check=True)
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    (source / "code.py").write_text("original = 1\nadded = 2\n")
    subprocess.run(["git", "add", "."], cwd=repository, check=True)
    subprocess.run(["git", "commit", "-qm", "change"], cwd=repository, check=True)

    coverage_path = repository / "coverage.xml"

    def write_coverage(hits: int) -> None:
        coverage_path.write_text(
            "<?xml version='1.0'?>"
            "<coverage><packages><package><classes>"
            "<class filename='code.py'><lines>"
            "<line number='1' hits='1'/>"
            f"<line number='2' hits='{hits}'/>"
            "</lines></class>"
            "</classes></package></packages></coverage>"
        )

    command = [
        sys.executable,
        str(REPO_ROOT / ".github" / "scripts" / "check_changed_coverage.py"),
        "--base",
        base,
        "--coverage",
        str(coverage_path),
        "--format",
        "cobertura",
        "--source-root",
        "backend/app",
        "--root",
        "backend/app",
        "--include-suffix",
        ".py",
        "--changed-lines-min",
        "85",
        "--changed-file-min",
        "60",
    ]
    write_coverage(0)
    rejected = subprocess.run(command, cwd=repository, capture_output=True, text=True, check=False)
    assert rejected.returncode == 1
    assert "changed executable-line coverage 0.00%" in rejected.stderr
    assert "absent from the coverage report" not in rejected.stderr

    write_coverage(1)
    accepted = subprocess.run(command, cwd=repository, capture_output=True, text=True, check=False)
    assert accepted.returncode == 0, accepted.stderr

    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "--source-root backend/app" in workflow


def test_changed_coverage_enforces_file_floor_without_statement_line_overlap(
    tmp_path: Path,
) -> None:
    repository = tmp_path / "multiline-coverage-repository"
    source = repository / "frontend" / "src"
    source.mkdir(parents=True)
    code_path = source / "code.ts"
    code_path.write_text(
        "const config = {\n  enabled: false,\n};\nexport const uncovered = () => 1;\n"
    )
    subprocess.run(["git", "init", "-q"], cwd=repository, check=True)
    subprocess.run(
        ["git", "config", "user.email", "ci@example.invalid"],
        cwd=repository,
        check=True,
    )
    subprocess.run(["git", "config", "user.name", "CI"], cwd=repository, check=True)
    subprocess.run(["git", "add", "."], cwd=repository, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=repository, check=True)
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    code_path.write_text(
        "const config = {\n  enabled: true,\n};\nexport const uncovered = () => 1;\n"
    )
    subprocess.run(["git", "add", "."], cwd=repository, check=True)
    subprocess.run(["git", "commit", "-qm", "change"], cwd=repository, check=True)

    coverage_path = repository / "coverage.json"
    coverage: dict[str, Any] = {
        str(code_path): {
            "statementMap": {
                "0": {
                    "start": {"line": 1, "column": 0},
                    "end": {"line": 3, "column": 2},
                },
                "1": {
                    "start": {"line": 4, "column": 0},
                    "end": {"line": 4, "column": 33},
                },
            },
            "s": {"0": 1, "1": 0},
        }
    }
    coverage_path.write_text(json.dumps(coverage))
    command = [
        sys.executable,
        str(REPO_ROOT / ".github" / "scripts" / "check_changed_coverage.py"),
        "--base",
        base,
        "--coverage",
        str(coverage_path),
        "--format",
        "istanbul",
        "--source-root",
        "frontend",
        "--root",
        "frontend/src",
        "--include-suffix",
        ".ts",
        "--changed-lines-min",
        "85",
        "--changed-file-min",
        "60",
    ]
    rejected = subprocess.run(command, cwd=repository, capture_output=True, text=True, check=False)
    assert rejected.returncode == 1
    assert "whole-file executable-line coverage 50.00%" in rejected.stderr
    assert '"changed_executable": 0' in rejected.stdout

    coverage[str(code_path)]["s"]["1"] = 1
    coverage_path.write_text(json.dumps(coverage))
    accepted = subprocess.run(command, cwd=repository, capture_output=True, text=True, check=False)
    assert accepted.returncode == 0, accepted.stderr


def test_bootstrap_tools_are_hash_pinned() -> None:
    """The tooling bootstraps that resolve from a registry at run time — uv
    before uv.lock exists, pip-audit's own environment, pnpm via Corepack —
    are hash-pinned, not merely version-pinned: TLS/registry integrity is
    deliberately not part of the trust model for anything else, so it cannot
    be for these either (2026-09-22 external audit, low #3)."""
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    uv_pin = (REPO_ROOT / "backend" / "pins" / "uv.txt").read_text()
    pip_audit_lock = (REPO_ROOT / "backend" / "pins" / "pip-audit.txt").read_text()
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    package_json = (REPO_ROOT / "frontend" / "package.json").read_text()

    # uv: pip's one remaining fetch installs with full artifact hashes.
    assert "pip install --no-cache-dir --require-hashes -r pins/uv.txt" in dockerfile
    assert "pip install uv==" not in dockerfile
    assert "uv==" in uv_pin
    assert uv_pin.count("--hash=sha256:") >= 2  # linux x86_64 + aarch64 wheels
    # Every CI job that installs the backend (backend, e2e and, since ops-01,
    # split-role-topology) bootstraps the same way, and the scheduled security
    # workflow matches them. No job installs uv any other way.
    security = (REPO_ROOT / ".github" / "workflows" / "security.yml").read_text()
    assert ci.count("--require-hashes -r pins/uv.txt") == 3
    assert ci.count("pins/uv.txt") == 3
    assert "--require-hashes -r pins/uv.txt" in security
    assert "uv==0.12.1" not in ci and "uv==0.12.1" not in security

    # pip-audit: a committed lock installed under --require-hashes, not a
    # run-time resolution. Every resolved dependency line ("# via"
    # annotations) must carry at least one artifact hash.
    assert "--require-hashes -r pins/pip-audit.txt" in ci
    assert "--require-hashes -r pins/pip-audit.txt" in security
    assert "pip-audit==" in pip_audit_lock
    assert pip_audit_lock.count("--hash=sha256:") >= pip_audit_lock.count("# via")
    assert "uvx --from pip-audit==" not in ci and "uvx --from pip-audit==" not in security

    # pnpm: Corepack verifies the +sha512 integrity suffix from packageManager.
    assert re.search(r'"packageManager": "pnpm@\d+\.\d+\.\d+\+sha512\.[0-9a-f]{128}"', package_json)


def test_every_app_service_runs_with_a_read_only_root_filesystem() -> None:
    """backend/migrate/screening-worker run read-only in both compose files
    (PYTHONDONTWRITEBYTECODE=1 removed the last justification for a writable
    FS); the frontend follows with its incremental/image cache on tmpfs, and
    CI's docker job boots the built frontend under exactly these flags
    (2026-09-22 external audit, low #4)."""
    for name in ("docker-compose.yml", "docker-compose.production.yml"):
        services = yaml.safe_load((REPO_ROOT / name).read_text())["services"]
        for service in ("backend", "migrate", "screening-worker", "frontend"):
            spec = services[service]
            assert spec.get("read_only") is True, (name, service)
            assert any(str(mount).startswith("/tmp") for mount in spec["tmpfs"]), (
                name,
                service,
            )
        frontend_mounts = [str(mount) for mount in services["frontend"]["tmpfs"]]
        assert any(mount.startswith("/app/.next/cache") for mount in frontend_mounts), name
        # The screening worker's heartbeat (default /tmp/goatfarm-screening-
        # worker.json) must stay writable wherever it defaults. Compose values
        # are raw interpolation strings: judge the default after ":-".
        worker_env = services["screening-worker"]["environment"]
        heartbeat = worker_env.get("GOATFARM_SCREENING_WORKER_HEARTBEAT_PATH")
        if heartbeat is not None:
            default = str(heartbeat).split(":-", 1)[-1].rstrip("}")
            assert default.startswith("/tmp"), (name, heartbeat)


def test_breakglass_runbook_targets_the_migration_service_not_a_missing_db() -> None:
    """The old runbook step (`exec db psql`) could only fail during a real
    lockout: the production Compose file has no db service by design and the
    backend image ships no psql. The documented path must be the shipped
    script through the one-shot migrate service (2026-09-22 external audit,
    low #5)."""
    runbook = (REPO_ROOT / "docs" / "security-operations.md").read_text()
    production_services = yaml.safe_load((REPO_ROOT / "docker-compose.production.yml").read_text())[
        "services"
    ]
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()

    assert "db" not in production_services  # why `exec db psql` fails
    assert "exec db psql" not in runbook
    assert "totp_breakglass.py --email" in runbook
    assert "run --rm --no-deps migrate" in runbook
    # The script ships in the image the migrate service runs.
    assert "COPY backend/scripts/totp_breakglass.py ./scripts/totp_breakglass.py" in dockerfile
    assert "!backend/scripts/totp_breakglass.py" in (REPO_ROOT / ".dockerignore").read_text()
    # …with the shared break-glass helpers it imports (security-03), or the
    # reset dies with ModuleNotFoundError in the middle of the incident.
    assert (
        "COPY backend/scripts/_breakglass_common.py ./scripts/_breakglass_common.py" in dockerfile
    )
    assert "!backend/scripts/_breakglass_common.py" in (REPO_ROOT / ".dockerignore").read_text()
    # security-03: the runbook documents the whole reset — every refresh
    # session revoked, the durable event, the ticket and the owner's
    # post-recovery steps — not just the token_version bump.
    assert "--apply --ticket" in runbook
    assert "UPDATE refresh_sessions SET revoked_at" in runbook
    assert "auth.totp.breakglass_reset" in runbook
    assert "out of band" in runbook
    assert "change their password" in runbook


def test_shipped_operator_scripts_ship_every_sibling_module_they_import() -> None:
    """A script copied into the image runs as ``python scripts/<name>.py``, so a
    sibling helper it imports (security-03's _breakglass_common.py) resolves
    from /app/scripts only if the Dockerfile copies it there and .dockerignore
    lets it into the build context. Missing either is invisible until an
    operator runs the script in production."""
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    dockerignore = (REPO_ROOT / ".dockerignore").read_text().splitlines()
    scripts_dir = REPO_ROOT / "backend" / "scripts"
    siblings = {path.stem for path in scripts_dir.glob("*.py")}
    shipped = re.findall(r"^COPY backend/scripts/(\S+)\.py \./scripts/\1\.py$", dockerfile, re.M)
    assert "totp_breakglass" in shipped

    checked: list[tuple[str, str]] = []
    for name in shipped:
        tree = ast.parse((scripts_dir / f"{name}.py").read_text())
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
        for module in sorted(imported & siblings):
            assert f"COPY backend/scripts/{module}.py ./scripts/{module}.py" in dockerfile, (
                name,
                module,
            )
            assert f"!backend/scripts/{module}.py" in dockerignore, (name, module)
            checked.append((name, module))
    assert ("totp_breakglass", "_breakglass_common") in checked


def test_release_requires_green_ci_and_security_for_a_tagged_main_commit() -> None:
    """A protected tag alone must not publish bits mandatory gates rejected."""
    workflow = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text()

    assert "fetch-depth: 0" in workflow
    assert "actions: read" in workflow
    assert "Require successful CI and Security for the tagged main commit" in workflow
    assert 'git merge-base --is-ancestor "$TAGGED_SHA" origin/main' in workflow
    assert "actions/workflows/ci.yml/runs?head_sha=${TAGGED_SHA}&status=completed" in workflow
    assert "actions/workflows/security.yml/runs?head_sha=${TAGGED_SHA}&status=completed" in workflow
    assert '.conclusion == "success" and .event == "push"' in workflow


def test_private_repository_codeql_keeps_results_without_unavailable_upload() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "security.yml").read_text()

    assert "actions: read" in workflow
    assert "github/codeql-action/init@24c7eb380a2dc368f2d129e4c65e51d172983a1e # v4" in workflow
    assert "github/codeql-action/analyze@24c7eb380a2dc368f2d129e4c65e51d172983a1e # v4" in workflow
    assert "upload: never" in workflow
    assert "upload-database: false" in workflow
    assert "output: codeql-results/${{ matrix.language }}" in workflow
    assert "name: codeql-${{ matrix.language }}-sarif" in workflow
    assert "path: ${{ steps.codeql-analyze.outputs.sarif-output }}" in workflow
    assert "if-no-files-found: error" in workflow


def test_scheduled_frontend_audit_installs_the_patched_dependency_chain() -> None:
    workflow = yaml.load(
        (REPO_ROOT / ".github" / "workflows" / "security.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    jobs = json_object(json_object(workflow)["jobs"])
    dependency_audit = json_object(jobs["dependency-audit"])
    steps = json_objects(dependency_audit["steps"])
    frontend_audit = next(
        step for step in steps if step.get("name") == "pnpm audit (frontend, lockfile)"
    )
    command = json_string(frontend_audit["run"])
    install = "pnpm install --frozen-lockfile --ignore-scripts"
    audit = "pnpm audit:verified"
    assert install in command
    assert command.index(install) < command.index(audit)


def test_compose_keeps_api_and_migration_credentials_separate_and_url_safe() -> None:
    compose_path = REPO_ROOT / "docker-compose.yml"
    compose_text = compose_path.read_text()
    services = yaml.safe_load(compose_text)["services"]
    migration_env = services["migrate"]["environment"]
    api_env = services["backend"]["environment"]

    assert "GOATFARM_DATABASE_URL" not in migration_env
    assert "GOATFARM_MIGRATION_DATABASE_URL" in migration_env
    required_environment = (
        "${GOATFARM_ENVIRONMENT:?set GOATFARM_ENVIRONMENT explicitly (development or production)}"
    )
    required_sslmode = (
        "${GOATFARM_DB_SSLMODE:?set GOATFARM_DB_SSLMODE explicitly (disable for local development)}"
    )
    assert migration_env["GOATFARM_ENVIRONMENT"] == required_environment
    assert migration_env["GOATFARM_DB_SSLMODE"] == required_sslmode
    assert api_env["GOATFARM_ENVIRONMENT"] == required_environment
    assert api_env["GOATFARM_DB_SSLMODE"] == required_sslmode
    assert "GOATFARM_DATABASE_URL" in api_env
    assert "GOATFARM_MIGRATION_DATABASE_URL" not in api_env
    assert "postgresql+asyncpg://${POSTGRES" not in compose_text
    assert "${POSTGRES_PASSWORD" not in migration_env["GOATFARM_MIGRATION_DATABASE_URL"]
    assert "${POSTGRES_PASSWORD" not in api_env["GOATFARM_DATABASE_URL"]

    # Full, percent-encoded URLs preserve reserved credential characters; raw
    # string concatenation in Compose did not.
    parsed = make_url("postgresql+asyncpg://api:p%40ss%3Aword%2Fmore@db:5432/goatfarm")
    assert parsed.username == "api"
    assert parsed.password == "p@ss:word/more"

    compose_example = (REPO_ROOT / ".env.example").read_text()
    assert "GOATFARM_DATABASE_URL=postgresql+asyncpg://" in compose_example
    assert "GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://" in compose_example
    assert "Percent-encode reserved characters" in compose_example


def test_local_compose_fails_closed_for_production_and_forwards_documented_knobs() -> None:
    """The bundled TLS-off PostgreSQL is intentionally dev-only.

    It must not look like a production topology merely because a root .env
    typo fell back to development, and Compose must not discard documented
    app settings such as JWT verification-key rotation or request limits.
    """
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())
    services = compose["services"]
    migrate_command = "\n".join(services["migrate"]["command"])
    assert '"$$GOATFARM_ENVIRONMENT" = "production"' in migrate_command
    assert "bundled docker-compose PostgreSQL service is development-only" in migrate_command
    assert "external verify-full PostgreSQL production deployment" in migrate_command

    required_environment = (
        "${GOATFARM_ENVIRONMENT:?set GOATFARM_ENVIRONMENT explicitly (development or production)}"
    )
    for service in ("migrate", "backend", "screening-worker", "edge"):
        assert services[service]["environment"]["GOATFARM_ENVIRONMENT"] == required_environment
    for service in ("migrate", "backend", "screening-worker"):
        assert (
            ":?set GOATFARM_DB_SSLMODE explicitly"
            in services[service]["environment"]["GOATFARM_DB_SSLMODE"]
        )

    api_env = services["backend"]["environment"]
    assert "GOATFARM_JWT_PREVIOUS_PUBLIC_KEY_PATHS" in api_env
    assert "GOATFARM_TOTP_ENCRYPTION_KEY" in api_env
    assert "GOATFARM_TOTP_ENCRYPTION_PREVIOUS_KEYS" in api_env
    assert "GOATFARM_MAX_REQUEST_BODY_BYTES" in api_env
    assert "GOATFARM_MAX_REQUEST_TARGET_BYTES" in api_env

    # 2026-09-28 audit F3: the screening provider-timeout/stale-horizon pair
    # is cross-validated at boot (the horizon must cover (2 x providers + 6)
    # x the timeout), so BOTH knobs must reach BOTH screening processes —
    # forwarding only the timeout to the worker made a raise an
    # unrecoverable boot refusal.
    worker_env = services["screening-worker"]["environment"]
    for env in (api_env, worker_env):
        assert env["GOATFARM_SCREENING_PROVIDER_TIMEOUT_SECONDS"] == (
            "${GOATFARM_SCREENING_PROVIDER_TIMEOUT_SECONDS:-120}"
        )
        assert env["GOATFARM_SCREENING_STALE_PROCESSING_AFTER_SECONDS"] == (
            "${GOATFARM_SCREENING_STALE_PROCESSING_AFTER_SECONDS:-1800}"
        )

    # 2026-09-28 audit F7: the dev stack forwards the same newer feature
    # knobs as the production compose so notifications/PIN tuning is
    # exercisable locally. Fallbacks stay the Settings defaults (production
    # deliberately pins MAX_FARMS_PER_USER=25 and WORKER_PIN_MIN_LENGTH=6).
    for knob in (
        "GOATFARM_SCREENING_DAILY_CALL_BUDGET_PER_FARM",
        "GOATFARM_MAX_FARMS_PER_USER",
        "GOATFARM_NOTIFICATIONS_ENABLED",
        "GOATFARM_NOTIFICATIONS_PROVIDER",
        "GOATFARM_MSG91_AUTH_KEY",
        "GOATFARM_MSG91_SENDER_ID",
        "GOATFARM_MSG91_TEMPLATE_ID",
        "GOATFARM_NOTIFICATIONS_DIGEST_HOUR",
        "GOATFARM_NOTIFICATIONS_DIGEST_MINUTE",
        "GOATFARM_NOTIFICATIONS_FARM_DAILY_CAP",
        "GOATFARM_NOTIFICATIONS_QUIET_START_HOUR",
        "GOATFARM_NOTIFICATIONS_QUIET_END_HOUR",
        "GOATFARM_NOTIFICATIONS_SEND_RETRY_ATTEMPTS",
        "GOATFARM_NOTIFICATIONS_SEND_RETRY_BACKOFF_SECONDS",
        "GOATFARM_NOTIFICATIONS_LOOP_BATCH_SIZE",
        "GOATFARM_WORKER_PIN_MIN_LENGTH",
        "GOATFARM_WORKER_PIN_RATE_LIMIT_MAX_ATTEMPTS",
        "GOATFARM_WORKER_PIN_RATE_LIMIT_WINDOW_SECONDS",
    ):
        assert knob in api_env, knob
    assert api_env["GOATFARM_MAX_FARMS_PER_USER"] == "${GOATFARM_MAX_FARMS_PER_USER:-10}"
    assert api_env["GOATFARM_WORKER_PIN_MIN_LENGTH"] == "${GOATFARM_WORKER_PIN_MIN_LENGTH:-4}"
    # The budget's sole enforcement point is the worker's pipeline claim path.
    assert worker_env["GOATFARM_SCREENING_DAILY_CALL_BUDGET_PER_FARM"] == (
        "${GOATFARM_SCREENING_DAILY_CALL_BUDGET_PER_FARM:-400}"
    )


def test_production_compose_is_a_standalone_external_tls_topology() -> None:
    """Production must not inherit the bundled, TLS-off development DB."""
    production_path = REPO_ROOT / "docker-compose.production.yml"
    production_text = production_path.read_text()
    production = yaml.safe_load(production_text)
    services = production["services"]

    assert set(services) == {
        "config-guard",
        "migrate",
        "backend",
        "screening-worker",
        "frontend",
        "edge",
    }
    assert "db:" not in production_text
    assert "postgres:" not in production_text
    assert "pgdata" not in production_text
    assert all("build" not in service for service in services.values())

    backend_image = (
        "${GOATFARM_BACKEND_IMAGE_REPOSITORY:?set the backend registry repository}"
        "@${GOATFARM_BACKEND_IMAGE_DIGEST:?set its sha256 digest}"
    )
    frontend_image = (
        "${GOATFARM_FRONTEND_IMAGE_REPOSITORY:?set the frontend registry repository}"
        "@${GOATFARM_FRONTEND_IMAGE_DIGEST:?set its sha256 digest}"
    )
    assert services["migrate"]["image"] == backend_image
    assert services["backend"]["image"] == backend_image
    assert services["screening-worker"]["image"] == backend_image
    assert services["config-guard"]["image"] == backend_image
    assert services["frontend"]["image"] == frontend_image

    guard = services["config-guard"]
    assert guard["command"] == [
        "python",
        "scripts/compose_env_guard.py",
        "/run/config/compose.env",
    ]
    assert guard["read_only"] is True
    assert guard["network_mode"] == "none"
    assert guard["volumes"][0]["target"] == "/run/config/compose.env"
    assert guard["volumes"][0]["read_only"] is True
    assert guard["volumes"][0]["bind"]["create_host_path"] is False
    # Precedence probes (2026-10-02 audit): every secret the guard's
    # exactly-one-of check names must be forwarded here with the same
    # optional interpolation the consuming services use, so the guard sees
    # what Compose would actually deliver when the shell beats the env file.
    guard_env = guard["environment"]
    for name in (
        "GOATFARM_DATABASE_URL",
        "GOATFARM_MIGRATION_DATABASE_URL",
        "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET",
        "GOATFARM_TOTP_ENCRYPTION_KEY",
    ):
        assert guard_env[name] == "${" + name + ":-}", name
        assert guard_env[f"{name}_FILE"] == "${" + name + "_FILE:-}", name

    migrate_env = services["migrate"]["environment"]
    api_env = services["backend"]["environment"]
    worker_env = services["screening-worker"]["environment"]
    assert "GOATFARM_DATABASE_URL" not in migrate_env
    assert "GOATFARM_MIGRATION_DATABASE_URL" in migrate_env
    assert "GOATFARM_MIGRATION_DATABASE_URL" not in api_env
    assert "GOATFARM_MIGRATION_DATABASE_URL" not in worker_env
    for env in (migrate_env, api_env, worker_env):
        assert env["GOATFARM_ENVIRONMENT"] == "production"
        assert env["GOATFARM_DB_SSLMODE"] == "verify-full"
        assert env["GOATFARM_DB_SSLROOTCERT_PATH"] == "/run/secrets/goatfarm-postgres-ca.pem"
    assert "GOATFARM_JWT_PRIVATE_KEY_PATH" not in migrate_env
    assert "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET" not in migrate_env
    assert "GOATFARM_TOTP_ENCRYPTION_KEY" not in migrate_env
    assert "GOATFARM_JWT_PRIVATE_KEY_PATH" not in worker_env
    assert "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET" not in worker_env
    assert "GOATFARM_TOTP_ENCRYPTION_KEY" not in worker_env
    assert "GOATFARM_TOTP_ENCRYPTION_KEY" in api_env
    assert "GOATFARM_TOTP_ENCRYPTION_PREVIOUS_KEYS" in api_env
    assert services["migrate"]["depends_on"]["config-guard"]["condition"] == (
        "service_completed_successfully"
    )

    # All database clients see the same read-only CA bind; only the API sees
    # the JWT directory. There is no writable secret/key volume in production.
    for service in (services["migrate"], services["backend"], services["screening-worker"]):
        assert any(
            volume["target"] == "/run/secrets/goatfarm-postgres-ca.pem"
            and volume["read_only"] is True
            for volume in service["volumes"]
        )
    assert any(
        volume["target"] == "/run/secrets/jwt" and volume["read_only"] is True
        for volume in services["backend"]["volumes"]
    )

    edge = services["edge"]
    assert edge["ports"] == ["127.0.0.1:3000:3000"]
    assert edge["environment"]["GOATFARM_EDGE_PUBLIC_SCHEME"] == "https"
    assert edge["environment"]["GOATFARM_ENVIRONMENT"] == "production"
    # P2-15: operator-tunable auth flood shaping reaches the production edge
    # through the same validated entrypoint rendering as every other knob.
    assert edge["environment"]["GOATFARM_EDGE_AUTH_RATE"] == "${GOATFARM_EDGE_AUTH_RATE:-5r/s}"
    assert edge["environment"]["GOATFARM_EDGE_AUTH_BURST"] == "${GOATFARM_EDGE_AUTH_BURST:-20}"
    assert edge["networks"]["goatfarm_app"]["ipv4_address"] == (
        "${GOATFARM_EDGE_PROXY_IP:?set an unused IP inside GOATFARM_DOCKER_SUBNET}"
    )
    # A production TLS terminator sits in front of edge.  The default trusts
    # only edge, while an explicit exact-hop list lets Uvicorn walk past the
    # terminator's appended X-Forwarded-For address and retain per-client
    # limits.  The nested interpolation must preserve the fixed-edge default.
    assert api_env["GOATFARM_TRUSTED_PROXY_HOSTS"] == (
        "${GOATFARM_TRUSTED_PROXY_HOSTS:-"
        "${GOATFARM_EDGE_PROXY_IP:?set an unused IP inside GOATFARM_DOCKER_SUBNET}}"
    )
    assert production["configs"]["edge_proxy"]["file"] == (
        "./docker/edge-proxy.production.conf.template"
    )
    template = (REPO_ROOT / "docker" / "edge-proxy.production.conf.template").read_text()
    # P2-15: the production topology's only ingress is the TLS terminator,
    # so the zone keys on the forwarded client via the map — keying on
    # $binary_remote_addr aggregated every user into one shared auth bucket.
    # The map captures the RIGHTMOST X-Forwarded-For entry: the terminator
    # appends the real client address, so a client can only inject entries
    # to its LEFT — keying on the first entry let an attacker rotate fresh
    # buckets or pin a victim's IP. The rate/burst are entrypoint-substituted
    # operator knobs, not hardcoded literals.
    assert (
        "limit_req_zone $auth_flood_key zone=auth_flood:10m rate=__GOATFARM_EDGE_AUTH_RATE__;"
        in template
    )
    assert "burst=__GOATFARM_EDGE_AUTH_BURST__ nodelay;" in template
    map_block = re.search(
        r"map \$http_x_forwarded_for \$auth_flood_key \{(.*?)\}", template, re.DOTALL
    )
    assert map_block is not None
    assert "default $binary_remote_addr;" in map_block.group(1)
    # Rightmost entry: an optional "everything up to the last comma," prefix
    # before the captured token — never the bare first-capture form.
    # ops-03: the key is quoted. Its character classes hold spaces, and nginx
    # ends an unquoted argument at a space, so the unquoted entry became five
    # arguments and nginx refused the whole file (test_every_edge_map_entry_*
    # below parses it with nginx's own grammar).
    map_entries = map_block.group(1)
    assert '"~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$" $client_addr;' in map_entries
    assert "~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$ $client_addr;" not in template
    assert "map $http_x_forwarded_for $auth_flood_key" in template
    assert "__GOATFARM_EDGE_PUBLIC_SCHEME__" in template
    assert "__GOATFARM_EDGE_MAX_BODY_SIZE__" in template
    # M-1 (2026-09-20 audit): CSP moved to the frontend's per-request nonce
    # policy (frontend/src/proxy.ts) — a nonce must be minted at the render
    # boundary so Next.js can stamp it on its own scripts, which the edge
    # cannot do. The template therefore carries NO CSP header and, with it,
    # no 'unsafe-inline' script-src escape hatch.
    assert "Content-Security-Policy" not in template
    assert "__GOATFARM_CSP_" not in template
    # F1 (2026-09-28 audit): the edge's minimal header set covers ONLY the
    # responses nginx itself generates. A server-level `add_header ... always`
    # also stamped proxied responses — duplicate X-Frame-Options/
    # X-Content-Type-Options and a Referrer-Policy conflicting with the app's
    # on every response. Pin the scoping: no add_header at server level or on
    # any proxied location; the two edge-generated response locations
    # (/edge-healthz, @auth_flood_rejected) own the set.
    server_directives = re.search(r"server \{(.*?)\n    location", template, re.DOTALL)
    assert server_directives is not None
    server_code = re.sub(r"^\s*#.*$", "", server_directives.group(1), flags=re.MULTILINE)
    assert "add_header" not in server_code
    for proxied in ("/api/auth", "/api/", "/"):
        block = re.search(rf"location {re.escape(proxied)} \{{(.*?)\n\s*\}}", template, re.DOTALL)
        assert block is not None
        proxied_code = re.sub(r"^\s*#.*$", "", block.group(1), flags=re.MULTILINE)
        assert "add_header" not in proxied_code, proxied
    healthz = re.search(r"location = /edge-healthz \{(.*?)\n\s*\}", template, re.DOTALL)
    assert healthz is not None
    assert "add_header X-Content-Type-Options nosniff always;" in healthz.group(1)
    rejected = re.search(r"location @auth_flood_rejected \{(.*?)\n\s*\}", template, re.DOTALL)
    assert rejected is not None
    assert "add_header X-Content-Type-Options nosniff always;" in rejected.group(1)
    assert "add_header Referrer-Policy no-referrer always;" in rejected.group(1)
    assert "add_header Strict-Transport-Security" in rejected.group(1)
    assert "error_page 429 = @auth_flood_rejected;" in template
    # The deployment-owned origins reach the frontend container instead.
    production_compose = yaml.safe_load((REPO_ROOT / "docker-compose.production.yml").read_text())
    frontend_env = production_compose["services"]["frontend"]["environment"]
    assert frontend_env["GOATFARM_CSP_IMG_ORIGINS"] == "${GOATFARM_CSP_IMG_ORIGINS:-}"
    assert frontend_env["GOATFARM_CSP_CONNECT_ORIGINS"] == "${GOATFARM_CSP_CONNECT_ORIGINS:-}"

    # A completed one-shot service can be reused by a later ``compose up``
    # even when its bind-mounted dotenv file changed. The runbook must execute
    # the guard explicitly on every rollout, not merely render Compose.
    runbook = (REPO_ROOT / "docs" / "deployment.md").read_text()
    assert "run --rm --no-deps config-guard" in runbook
    assert "config-guard:\n    build: !reset null" in runbook


def test_production_compose_delivers_secrets_by_read_only_file_mounts() -> None:
    """2026-10-01 audit, 09-1: environment-borne secrets become file-deliverable.

    The production manifest already mounted the JWT PEMs and the database CA
    as read-only binds; every remaining secret must now have the same
    *_FILE twin backed by the /run/secrets/app directory bind, so a deployment
    can keep the values out of ``docker inspect`` and /proc/<pid>/environ.
    The plain variables stay alongside (backward-compatible delivery); each
    *_FILE value must be optional interpolation (empty string = unset), never
    a hardcoded path an upgraded deployment's empty mount would fail on.
    """
    production = yaml.safe_load((REPO_ROOT / "docker-compose.production.yml").read_text())
    services = production["services"]
    api_env = services["backend"]["environment"]
    worker_env = services["screening-worker"]["environment"]
    migrate_env = services["migrate"]["environment"]

    def _assert_optional_file_twin(env: dict[str, object], name: str) -> None:
        assert f"{name}_FILE" in env, name
        assert env[f"{name}_FILE"] == "${" + name + "_FILE:-}", name
        # A plain twin must exist (or be explicitly absent for a secret the
        # service must never receive) — checked by the caller.

    # The API may receive every secret; the worker only the ones its
    # image-processing role needs; migrate only the DDL URL.
    for name in (
        "GOATFARM_DATABASE_URL",
        "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET",
        "GOATFARM_TOTP_ENCRYPTION_KEY",
        "GOATFARM_S3_ACCESS_KEY_ID",
        "GOATFARM_S3_SECRET_ACCESS_KEY",
        "GOATFARM_SCREENING_ANTHROPIC_API_KEY",
        "GOATFARM_SCREENING_OPENAI_API_KEY",
        "GOATFARM_MSG91_AUTH_KEY",
    ):
        _assert_optional_file_twin(api_env, name)
        assert name in api_env, name
    for name in (
        "GOATFARM_S3_ACCESS_KEY_ID",
        "GOATFARM_S3_SECRET_ACCESS_KEY",
        "GOATFARM_SCREENING_ANTHROPIC_API_KEY",
        "GOATFARM_SCREENING_OPENAI_API_KEY",
    ):
        _assert_optional_file_twin(worker_env, name)
        assert name in worker_env, name
    _assert_optional_file_twin(migrate_env, "GOATFARM_MIGRATION_DATABASE_URL")
    for api_only in (
        "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET_FILE",
        "GOATFARM_TOTP_ENCRYPTION_KEY_FILE",
        "GOATFARM_MSG91_AUTH_KEY_FILE",
    ):
        assert api_only not in worker_env
        assert api_only not in migrate_env

    assert worker_env["GOATFARM_DATABASE_URL"] == "${GOATFARM_WORKER_DATABASE_URL:-}"
    assert worker_env["GOATFARM_DATABASE_URL_FILE"] == "${GOATFARM_WORKER_DATABASE_URL_FILE:-}"
    expected = {
        "backend": "${GOATFARM_API_SECRET_DIR:-./secrets/api}",
        "migrate": "${GOATFARM_MIGRATION_SECRET_DIR:-./secrets/migration}",
        "screening-worker": "${GOATFARM_WORKER_SECRET_DIR:-./secrets/worker}",
    }
    for name, source in expected.items():
        mounts = [v for v in services[name]["volumes"] if v["target"] == "/run/secrets/app"]
        assert len(mounts) == 1
        assert mounts[0]["read_only"] is True
        assert mounts[0]["source"] == source
    assert len(set(expected.values())) == 3
    assert "secrets/" in (REPO_ROOT / ".gitignore").read_text()
    assert "secrets/" in (REPO_ROOT / ".dockerignore").read_text()


def test_compose_pins_capability_hardening_and_db_role_wiring() -> None:
    """Mutation-audit survivors (2026-09-18): the compose hardening and the
    API-vs-migration credential split were declared but never asserted.

    Name-level env checks (above) cannot see a value rewiring that points the
    API's ``GOATFARM_DATABASE_URL`` at the DDL-privileged migration role, and
    nothing referenced ``cap_drop``/``security_opt`` at all — dropping the
    production hardening anchor or a dev per-service block passed every test.
    Pin both: capability sets per service, and the exact interpolation string
    of every database URL so the roles can never silently cross.
    """
    production = yaml.safe_load((REPO_ROOT / "docker-compose.production.yml").read_text())
    api_env = production["services"]["backend"]["environment"]
    worker_env = production["services"]["screening-worker"]["environment"]
    migrate_env = production["services"]["migrate"]["environment"]

    api_url = "${GOATFARM_DATABASE_URL:-}"
    migration_url = "${GOATFARM_MIGRATION_DATABASE_URL:-}"
    # The long-running API and worker must interpolate the DDL-free role and
    # must not reference the migration credential in any env value. Since the
    # 2026-10-01 audit (09-1) each URL is deliverable as a plain value or via
    # a file mount, so the *_FILE twin must follow the same role split and
    # the config-guard preflight enforces exactly-one-of delivery.
    assert api_env["GOATFARM_DATABASE_URL"] == api_url
    assert api_env["GOATFARM_DATABASE_URL_FILE"] == "${GOATFARM_DATABASE_URL_FILE:-}"
    assert worker_env["GOATFARM_DATABASE_URL"] == "${GOATFARM_WORKER_DATABASE_URL:-}"
    assert worker_env["GOATFARM_DATABASE_URL_FILE"] == "${GOATFARM_WORKER_DATABASE_URL_FILE:-}"
    for env in (api_env, worker_env):
        assert "GOATFARM_MIGRATION_DATABASE_URL" not in env
        assert "GOATFARM_MIGRATION_DATABASE_URL_FILE" not in env
        assert not any("GOATFARM_MIGRATION_DATABASE_URL" in str(value) for value in env.values())
    # The one-shot migration job must interpolate the DDL role and must not
    # receive the API credential.
    assert migrate_env["GOATFARM_MIGRATION_DATABASE_URL"] == migration_url
    assert migrate_env["GOATFARM_MIGRATION_DATABASE_URL_FILE"] == (
        "${GOATFARM_MIGRATION_DATABASE_URL_FILE:-}"
    )
    assert "GOATFARM_DATABASE_URL" not in migrate_env
    assert "GOATFARM_DATABASE_URL_FILE" not in migrate_env

    # Every production service merges the x-service-hardening anchor: caps
    # fully dropped, privilege escalation refused. Only edge may add back the
    # three capabilities nginx needs to drop privileges to its worker user.
    for name, service in production["services"].items():
        assert service["cap_drop"] == ["ALL"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        expected_caps = ["CHOWN", "SETGID", "SETUID"] if name == "edge" else None
        assert service.get("cap_add") == expected_caps, name

    # The development file declares the same hardening per service. Postgres
    # additionally needs its documented ownership set; edge only the nginx trio.
    dev = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())
    for name, service in dev["services"].items():
        assert service["cap_drop"] == ["ALL"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        if name == "db":
            assert service["cap_add"] == ["CHOWN", "DAC_OVERRIDE", "FSETID", "SETGID", "SETUID"]
        elif name == "edge":
            assert service["cap_add"] == ["CHOWN", "SETGID", "SETUID"]
        else:
            assert service.get("cap_add") is None, name


def test_production_compose_forwards_every_new_playbook_knob() -> None:
    """The production compose interpolates env explicitly (no env_file:), so a
    knob defined in Settings and .env.example but absent here is silently
    untunable in production — the config-guard even validates its name, hiding
    the gap. Two sharp edges found in the 2026-09-22 verification:

    - GOATFARM_SCREENING_DAILY_CALL_BUDGET_PER_FARM was only on the API
      service while its sole enforcement point is the screening worker's
      pipeline claim path — an operator lowering the cap saw no effect.
    - The notifications/worker-PIN tunables (digest time, cap, quiet hours,
      retry/backoff, loop batch, PIN throttles, MSG91 template) existed in
      config but never reached any container.

    Pin every one of them to the service that actually reads them, with the
    compose fallback equal to the Settings default so behavior is identical
    whether or not the operator's env file sets them.
    """
    from app.core.config import Settings

    production = yaml.safe_load((REPO_ROOT / "docker-compose.production.yml").read_text())
    api_env = production["services"]["backend"]["environment"]
    worker_env = production["services"]["screening-worker"]["environment"]

    # The budget is enforced ONLY in the worker pipeline, so the worker must
    # receive it; keeping it on the API too is harmless documentation.
    settings = Settings()
    assert worker_env["GOATFARM_SCREENING_DAILY_CALL_BUDGET_PER_FARM"] == (
        "${GOATFARM_SCREENING_DAILY_CALL_BUDGET_PER_FARM:-"
        f"{settings.screening_daily_call_budget_per_farm}}}"
    )
    assert "GOATFARM_SCREENING_DAILY_CALL_BUDGET_PER_FARM" in api_env

    # 2026-09-28 audit F3: the provider-timeout/stale-horizon pair is
    # cross-validated at boot in BOTH processes (the horizon must cover
    # (2 x providers + 6) x the timeout), so both services must receive both
    # knobs with fallbacks equal to the Settings defaults.
    both_service_knobs = {
        "GOATFARM_SCREENING_PROVIDER_TIMEOUT_SECONDS": (
            settings.screening_provider_timeout_seconds
        ),
        "GOATFARM_SCREENING_STALE_PROCESSING_AFTER_SECONDS": (
            settings.screening_stale_processing_after_seconds
        ),
    }
    for knob, default in both_service_knobs.items():
        for env in (api_env, worker_env):
            assert env[knob] == "${" + knob + ":-" + str(default) + "}", knob

    api_only_knobs = {
        "GOATFARM_MSG91_TEMPLATE_ID": settings.msg91_template_id,
        "GOATFARM_NOTIFICATIONS_DIGEST_HOUR": settings.notifications_digest_hour,
        "GOATFARM_NOTIFICATIONS_DIGEST_MINUTE": settings.notifications_digest_minute,
        "GOATFARM_NOTIFICATIONS_FARM_DAILY_CAP": settings.notifications_farm_daily_cap,
        "GOATFARM_NOTIFICATIONS_QUIET_START_HOUR": settings.notifications_quiet_start_hour,
        "GOATFARM_NOTIFICATIONS_QUIET_END_HOUR": settings.notifications_quiet_end_hour,
        "GOATFARM_NOTIFICATIONS_SEND_RETRY_ATTEMPTS": settings.notifications_send_retry_attempts,
        "GOATFARM_NOTIFICATIONS_SEND_RETRY_BACKOFF_SECONDS": (
            settings.notifications_send_retry_backoff_seconds
        ),
        "GOATFARM_NOTIFICATIONS_LOOP_BATCH_SIZE": settings.notifications_loop_batch_size,
        "GOATFARM_NOTIFICATIONS_DELIVERY_CONCURRENCY": (
            settings.notifications_delivery_concurrency
        ),
        "GOATFARM_NOTIFICATIONS_PER_FARM_DELIVERY_CONCURRENCY": (
            settings.notifications_per_farm_delivery_concurrency
        ),
        "GOATFARM_WORKER_PIN_RATE_LIMIT_MAX_ATTEMPTS": (
            settings.worker_pin_rate_limit_max_attempts
        ),
        "GOATFARM_WORKER_PIN_RATE_LIMIT_WINDOW_SECONDS": (
            settings.worker_pin_rate_limit_window_seconds
        ),
    }
    for knob, api_default in api_only_knobs.items():
        assert knob in api_env, knob
        fallback = "" if api_default is None else str(api_default)
        assert api_env[knob] == "${" + knob + ":-" + fallback + "}", knob

    # Every GOATFARM_* knob documented in .env.example's notifications and
    # worker-PIN sections must be forwarded by the production compose.
    env_example = (REPO_ROOT / "backend" / ".env.example").read_text().splitlines()
    documented = {
        line.split("=")[0]
        for line in env_example
        if line.startswith(("GOATFARM_MSG91_", "GOATFARM_NOTIFICATIONS_", "GOATFARM_WORKER_PIN_"))
    }
    for knob in documented:
        assert knob in api_env, (
            f".env.example documents {knob} but the API service never receives it"
        )

    # platform-01: every idempotency tunable reaches the API with its Settings
    # default as the fallback. Production could not even raise the old weekly
    # record quota: the knob was never forwarded. (The HMAC secrets have their
    # own secret delivery, pinned elsewhere.)
    # The declared defaults, not a Settings instance: a developer's own
    # backend/.env may pin older values, and the fallbacks must be the shipped
    # defaults wherever this runs.
    idempotency_defaults = {
        f"GOATFARM_{name.upper()}": field.default
        for name, field in Settings.model_fields.items()
        if name.startswith("idempotency_") and "hmac" not in name
    }
    assert set(idempotency_defaults) == {
        "GOATFARM_IDEMPOTENCY_RETENTION_HOURS",
        "GOATFARM_IDEMPOTENCY_CLEANUP_INTERVAL_SECONDS",
        "GOATFARM_IDEMPOTENCY_CLEANUP_BATCH_SIZE",
        "GOATFARM_IDEMPOTENCY_CLEANUP_MAX_BATCHES",
        "GOATFARM_IDEMPOTENCY_CLAIM_RATE_WINDOW_SECONDS",
        "GOATFARM_IDEMPOTENCY_MAX_CLAIMS_PER_ACTOR_PER_WINDOW",
        "GOATFARM_IDEMPOTENCY_MAX_OPEN_RECORDS_PER_ACTOR",
    }
    for knob, default in idempotency_defaults.items():
        assert api_env[knob] == "${" + knob + ":-" + str(default) + "}", knob
        assert knob not in worker_env, knob
    # Both example files document each one at that same default, and neither
    # pins the old 1,000-record weekly quota any more.
    root_example = (REPO_ROOT / ".env.example").read_text().splitlines()
    for example, prefix in ((env_example, ""), (root_example, "# ")):
        documented_idempotency = {
            line.removeprefix(prefix).split("=")[0]: line.removeprefix(prefix).split("=", 1)[1]
            for line in example
            if line.startswith(f"{prefix}GOATFARM_IDEMPOTENCY_") and "HMAC" not in line
        }
        assert documented_idempotency == {
            knob: str(default) for knob, default in idempotency_defaults.items()
        }

    # The MSG91 sender default is the product name, not the HURDLY typo.
    assert api_env["GOATFARM_MSG91_SENDER_ID"] == "${GOATFARM_MSG91_SENDER_ID:-HERDLY}"
    assert settings.msg91_sender_id == "HERDLY"


def test_compose_env_guard_rejects_names_compose_would_otherwise_drop(tmp_path: Path) -> None:
    """The root deployment file gets a name check before migrations run."""
    guard = REPO_ROOT / "backend" / "scripts" / "compose_env_guard.py"
    valid_env = tmp_path / "valid.env"
    valid_env.write_text(
        "GOATFARM_ENVIRONMENT=production\n"
        "GOATFARM_DB_SSLMODE=verify-full\n"
        "GOATFARM_CSP_CONNECT_ORIGINS=https://bucket.example.test\n"
        "GOATFARM_EDGE_MAX_BODY_SIZE=1m\n"
        "GOATFARM_BACKEND_IMAGE_REPOSITORY=ghcr.io/example/backend\n"
        "GOATFARM_BACKEND_IMAGE_DIGEST=sha256:abc\n"
        "GOATFARM_FRONTEND_IMAGE_REPOSITORY=ghcr.io/example/frontend\n"
        "GOATFARM_FRONTEND_IMAGE_DIGEST=sha256:def\n"
        # ops-02: docker-compose.production.yml requires the edge image pair
        # too, so a real production env file always carries it.
        "GOATFARM_EDGE_IMAGE_REPOSITORY=ghcr.io/example/edge\n"
        "GOATFARM_EDGE_IMAGE_DIGEST=sha256:fed\n"
        "GOATFARM_DB_CA_FILE=/secure/ca.pem\n"
        "GOATFARM_JWT_SECRET_DIR=/secure/jwt\n"
        "GOATFARM_COMPOSE_ENV_FILE=/secure/production.env\n"
        "GOATFARM_WORKER_DATABASE_URL=postgresql+asyncpg://worker:pw@db:5432/goatfarm\n"
        "GOATFARM_DATABASE_URL=postgresql+asyncpg://api:pw@db:5432/goatfarm\n"
        "GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://mig:pw@db:5432/goatfarm\n"
        "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET=stable-secret-0000000000000001\n"
    )
    result = subprocess.run(
        [sys.executable, str(guard), str(valid_env)],
        cwd=REPO_ROOT / "backend",
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    invalid_env = tmp_path / "invalid.env"
    invalid_env.write_text(valid_env.read_text() + "GOATFARM_ENVIRONMNET=production\n")
    result = subprocess.run(
        [sys.executable, str(guard), str(invalid_env)],
        cwd=REPO_ROOT / "backend",
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "GOATFARM_ENVIRONMNET" in result.stderr

    local = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())
    assert local["services"]["config-guard"]["command"] == [
        "python",
        "scripts/compose_env_guard.py",
        "/run/config/compose.env",
    ]
    assert local["services"]["config-guard"]["network_mode"] == "none"
    assert local["services"]["migrate"]["depends_on"]["config-guard"]["condition"] == (
        "service_completed_successfully"
    )
    # The guard validates the file Compose actually interpolated whenever the
    # operator names one via GOATFARM_COMPOSE_ENV_FILE; the default remains
    # ./.env so plain `docker compose up` is unchanged.
    assert local["services"]["config-guard"]["volumes"][0]["source"] == (
        "${GOATFARM_COMPOSE_ENV_FILE:-.env}"
    )

    assert (
        "COPY backend/scripts/compose_env_guard.py ./scripts/compose_env_guard.py"
        in (REPO_ROOT / "Dockerfile").read_text()
    )
    assert "!backend/scripts/compose_env_guard.py" in (REPO_ROOT / ".dockerignore").read_text()


def test_compose_env_guard_enforces_exactly_one_delivery_route(tmp_path: Path) -> None:
    """2026-10-01 audit, 09-1: required secrets must arrive by file OR plain env.

    Compose's ``:?`` interpolation cannot express "one of two variables", so
    once the production secrets became file-deliverable the guard restores
    the fail-closed property: NEITHER route is a missing secret; BOTH routes
    is the dangerous residue of a half-done migration (a stale plain value
    that looks live while the app silently prefers the file). The TOTP key is
    required only in production, so its absence passes the guard and the
    application's boot validator decides by environment — but its ambiguity
    is still refused.
    """
    guard = REPO_ROOT / "backend" / "scripts" / "compose_env_guard.py"
    plain = {
        "GOATFARM_DATABASE_URL": "postgresql+asyncpg://api:pw@db:5432/goatfarm",
        "GOATFARM_WORKER_DATABASE_URL": "postgresql+asyncpg://worker:pw@db:5432/goatfarm",
        "GOATFARM_MIGRATION_DATABASE_URL": "postgresql+asyncpg://mig:pw@db:5432/goatfarm",
        "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET": "stable-secret-0000000000000001",
    }
    delivered_by_file = {f"{name}_FILE": f"/run/secrets/app/{name.lower()}" for name in plain}

    def _write_env(name: str, entries: Mapping[str, object]) -> Path:
        path = tmp_path / name
        path.write_text("".join(f"{key}={value}\n" for key, value in entries.items()))
        return path

    def _run(
        path: Path, extra_env: Mapping[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        # The guard consults the process environment alongside the file
        # (2026-10-02 audit: Compose interpolates shell env ahead of
        # --env-file), so the harness must control it — conftest exports
        # GOATFARM_DATABASE_URL into THIS process and the subprocess would
        # inherit it, failing every file-only scenario below.
        scrubbed = {k: v for k, v in os.environ.items() if not k.startswith("GOATFARM_")}
        scrubbed.update(extra_env or {})
        return subprocess.run(
            [sys.executable, str(guard), str(path)],
            cwd=REPO_ROOT / "backend",
            capture_output=True,
            text=True,
            check=False,
            env=scrubbed,
        )

    assert _run(_write_env("plain.env", plain)).returncode == 0
    assert _run(_write_env("file.env", delivered_by_file)).returncode == 0
    # Optional secret absent in development: fine for the guard.
    assert _run(_write_env("no_totp.env", plain)).returncode == 0

    both = _run(_write_env("both.env", {**plain, **delivered_by_file}))
    assert both.returncode == 2
    assert "GOATFARM_DATABASE_URL and GOATFARM_DATABASE_URL_FILE are both set" in both.stderr

    neither = _run(_write_env("neither.env", {}))
    assert neither.returncode == 2
    assert "neither GOATFARM_DATABASE_URL nor GOATFARM_DATABASE_URL_FILE is set" in neither.stderr

    # 2026-10-02 audit: the same ambiguity split across the TWO sources —
    # plain value exported in the operator's shell (Compose interpolation
    # precedence: shell beats --env-file) with the file route in the env
    # file. Compose forwards both to consumers while the file alone looks
    # single-route; the guard must refuse it exactly like the in-file case.
    shell_plain_file_route = _run(
        _write_env("file.env", delivered_by_file),
        extra_env={"GOATFARM_DATABASE_URL": "postgresql+asyncpg://api:stale@db:5432/goatfarm"},
    )
    assert shell_plain_file_route.returncode == 2
    assert "GOATFARM_DATABASE_URL and GOATFARM_DATABASE_URL_FILE are both set" in (
        shell_plain_file_route.stderr
    )
    # The converse is the legitimate mixed single-route delivery: each secret
    # arrives by exactly ONE source — two by shell, one by file — so the
    # guard passes.
    shell_only_plain = _run(
        _write_env(
            "shell_route.env",
            {
                "GOATFARM_MIGRATION_DATABASE_URL_FILE": "/run/secrets/app/migration_database_url",
            },
        ),
        extra_env={
            "GOATFARM_DATABASE_URL": "postgresql+asyncpg://api:pw@db:5432/goatfarm",
            "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET": "stable-secret-0000000000000001",
            "GOATFARM_WORKER_DATABASE_URL": "postgresql+asyncpg://worker:pw@db:5432/goatfarm",
        },
    )
    assert shell_only_plain.returncode == 0

    for optional_name in (
        "GOATFARM_TOTP_ENCRYPTION_KEY",
        "GOATFARM_METRICS_BEARER_TOKEN",
        "GOATFARM_S3_ACCESS_KEY_ID",
        "GOATFARM_S3_SECRET_ACCESS_KEY",
        "GOATFARM_SCREENING_ANTHROPIC_API_KEY",
        "GOATFARM_SCREENING_OPENAI_API_KEY",
        "GOATFARM_MSG91_AUTH_KEY",
    ):
        optional_both = _run(
            _write_env(
                f"{optional_name.lower()}_both.env",
                {
                    **plain,
                    optional_name: "stale-plain-secret-value",
                    f"{optional_name}_FILE": f"/run/secrets/app/{optional_name.lower()}",
                },
            )
        )
        assert optional_both.returncode == 2, optional_name
        assert f"{optional_name} and {optional_name}_FILE are both set" in (optional_both.stderr)


def test_compose_env_guard_imports_app_without_an_installed_project(
    tmp_path: Path,
) -> None:
    """The guard must boot in the production image, not only in CI.

    The image installs the locked dependencies but deliberately NOT the
    project (``uv sync --no-install-project``), and ``python
    scripts/compose_env_guard.py`` puts the script's directory — never the
    /app workdir — first on ``sys.path``. Locally and in CI an editable
    install masks exactly that difference (2026-09-18 audit CRITICAL-1).
    This test builds a throwaway interpreter environment with every real
    dependency present but the project absent — the container's import
    surface — and executes the actual script in it. The negative control
    (bootstrap neutralized) proves the harness reproduces the container's
    ``ModuleNotFoundError``.
    """
    import sysconfig

    guard = REPO_ROOT / "backend" / "scripts" / "compose_env_guard.py"
    env_file = tmp_path / "valid.env"
    env_file.write_text(
        "GOATFARM_ENVIRONMENT=production\n"
        # Required secrets since the guard began enforcing delivery routes
        # (2026-10-01 audit, 09-1) — this must remain a bootable env file.
        "GOATFARM_WORKER_DATABASE_URL=postgresql+asyncpg://worker:pw@db:5432/goatfarm\n"
        "GOATFARM_DATABASE_URL=postgresql+asyncpg://api:pw@db:5432/goatfarm\n"
        "GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://mig:pw@db:5432/goatfarm\n"
        "GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET=stable-secret-0000000000000001\n"
    )

    simulated = tmp_path / "simvenv"
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(simulated)],
        check=True,
        capture_output=True,
        timeout=120,
    )
    sim_site_packages = (
        simulated
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "site-packages"
    )
    real_site_packages = Path(sysconfig.get_paths()["purelib"])
    for entry in real_site_packages.iterdir():
        # Mirror every dependency into the simulated image environment —
        # except the local project install and its editable finder, which
        # the production image never has.
        if entry.name.startswith("__editable") or entry.name.startswith("goatfarm_backend"):
            continue
        (sim_site_packages / entry.name).symlink_to(entry)
    sim_python = simulated / "bin" / "python"
    assert sim_python.exists()

    scrubbed_env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}

    result = subprocess.run(
        [str(sim_python), str(guard), str(env_file)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env=scrubbed_env,
    )
    assert result.returncode == 0, result.stderr

    # Negative control: the same environment with the bootstrap neutralized
    # must fail with the exact ModuleNotFoundError the container saw.
    stripped = tmp_path / "stripped_guard.py"
    source = guard.read_text(encoding="utf-8")
    bootstrap = "sys.path.insert(0, str(BACKEND_ROOT))"
    assert bootstrap in source, "guard lost its sys.path bootstrap"
    stripped.write_text(source.replace(bootstrap, "pass"), encoding="utf-8")
    result = subprocess.run(
        [str(sim_python), str(stripped), str(env_file)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env=scrubbed_env,
    )
    assert result.returncode == 1
    assert "No module named 'app'" in result.stderr


# ops-02 (ops-containers-edge-1): the config-guard allowlist, the Compose
# interpolations and the deployment guide's env-file template are three lists
# kept by hand. The tests below tie them together: a Compose change that adds
# a GOATFARM_* name, or a guide change that sets one, fails here until the
# guard knows the name, instead of stopping an operator's documented deploy.


def _guard_known_names() -> set[str]:
    """Every GOATFARM_* name the config-guard preflight accepts."""
    from scripts import compose_env_guard

    return compose_env_guard.known_names()


def _run_compose_env_guard(env_file: Path) -> subprocess.CompletedProcess[str]:
    """Run the config-guard preflight from source on ``env_file``.

    GOATFARM_* names are scrubbed from the environment: the guard also reads
    shell overrides (Compose's precedence), and conftest exports a database
    URL into this process.
    """
    scrubbed = {key: value for key, value in os.environ.items() if not key.startswith("GOATFARM_")}
    return subprocess.run(
        [sys.executable, str(COMPOSE_ENV_GUARD), str(env_file)],
        cwd=REPO_ROOT / "backend",
        capture_output=True,
        text=True,
        check=False,
        env=scrubbed,
        timeout=60,
    )


def _deployment_env_renderer() -> ModuleType:
    """The renderer CI's docker job and these tests share."""
    spec = importlib.util.spec_from_file_location("render_deployment_env", DEPLOYMENT_ENV_RENDERER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# A Compose variable reference: ``$$`` is a literal dollar sign; otherwise
# ``${NAME...}`` or a bare ``$NAME``.
_COMPOSE_REFERENCE = re.compile(
    r"\$(?:\$|\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*)|(?P<bare>[A-Za-z_][A-Za-z0-9_]*))"
)


def _interpolations_in(text: str) -> Iterator[tuple[str, bool]]:
    """(name, required) for each variable Compose interpolates in ``text``.

    Required means ``${NAME:?...}`` or ``${NAME?...}``. A required reference
    nested in another variable's default counts as required, which is stricter
    than Compose; every such name in the production file is also required on
    its own elsewhere.
    """
    for match in _COMPOSE_REFERENCE.finditer(text):
        if braced := match.group("braced"):
            yield braced, text.startswith((":?", "?"), match.end())
        elif bare := match.group("bare"):
            yield bare, False


def _compose_values(node: object) -> Iterator[str]:
    """Every string value in a parsed compose file; Compose never interpolates keys."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, Mapping):
        for value in node.values():
            yield from _compose_values(value)
    elif isinstance(node, list):
        for item in node:
            yield from _compose_values(item)


def _compose_interpolations(compose_file: Path) -> tuple[set[str], set[str]]:
    """(every interpolated name, the names Compose refuses to render without)."""
    names: set[str] = set()
    required: set[str] = set()
    for text in _compose_values(yaml.safe_load(compose_file.read_text())):
        for name, is_required in _interpolations_in(text):
            names.add(name)
            if is_required:
                required.add(name)
    return names, required


def test_compose_interpolations_are_known_to_the_guard() -> None:
    """ops-02: every GOATFARM_* name a compose file interpolates passes config-guard.

    docker-compose.production.yml requires GOATFARM_EDGE_IMAGE_REPOSITORY and
    GOATFARM_EDGE_IMAGE_DIGEST, but the guard's allowlist never learned them,
    so the env file the deployment guide prescribes was refused and nothing
    started. Operators set these names in the same --env-file the guard
    validates, so each one must be a settings field or in NON_APP_ENV_VARS.
    """
    known = _guard_known_names()
    for compose_name in ("docker-compose.production.yml", "docker-compose.yml"):
        names, _ = _compose_interpolations(REPO_ROOT / compose_name)
        goatfarm = {name for name in names if name.startswith("GOATFARM_")}
        assert len(goatfarm) > 50, compose_name
        assert sorted(goatfarm - known) == [], compose_name

    names, required = _compose_interpolations(REPO_ROOT / "docker-compose.production.yml")
    assert {"GOATFARM_EDGE_IMAGE_REPOSITORY", "GOATFARM_EDGE_IMAGE_DIGEST"} <= required
    assert "GOATFARM_TRUSTED_PROXY_HOSTS" in names - required
    # The extractor follows nested defaults and bare references, and skips the
    # escaped $$ that Compose passes to a container's shell unchanged.
    sample = 'if [ "$$GOATFARM_ESCAPED" ]; then ${GOATFARM_A:-${GOATFARM_B:?set B}} $GOATFARM_C'
    assert list(_interpolations_in(sample)) == [
        ("GOATFARM_A", False),
        ("GOATFARM_B", True),
        ("GOATFARM_C", False),
    ]


def test_deployment_doc_dotenv_block_passes_config_guard(tmp_path: Path) -> None:
    """ops-02 (ops-containers-edge-1): the guide's env file passes the guide's first check.

    Following docs/deployment.md, config-guard exited 2 on the guide's own
    template (unknown GOATFARM_EDGE_IMAGE_*), so migrate and backend never ran;
    deleting the two lines only made Compose refuse instead. CI's docker job
    repeats this with the built image's guard and `docker compose config`;
    here the guard runs from source, and the required-variable check stands in
    for Compose.
    """
    renderer = _deployment_env_renderer()
    rendered: str = renderer.render((REPO_ROOT / "docs" / "deployment.md").read_text())
    env_file = tmp_path / "goatfarm.production.env"
    env_file.write_text(rendered)

    result = _run_compose_env_guard(env_file)
    assert result.returncode == 0, result.stderr

    # Compose renders the production file only when every ${NAME:?...} it
    # requires is set and not empty; the guide sets every one of them.
    _, required = _compose_interpolations(REPO_ROOT / "docker-compose.production.yml")
    values = dotenv_values(env_file)
    assert {"GOATFARM_EDGE_IMAGE_REPOSITORY", "GOATFARM_EDGE_IMAGE_DIGEST"} <= set(values)
    assert sorted(name for name in required if not values.get(name)) == []

    # The optional file-delivery lines the guide leaves commented out for an
    # operator to uncomment are spelled as the guard expects too.
    commented = set(re.findall(r"^# (GOATFARM_[A-Z0-9_]+)=\S*$", rendered, re.MULTILINE))
    assert "GOATFARM_DATABASE_URL_FILE" in commented
    assert sorted(commented - _guard_known_names()) == []

    # A misspelt name added to the guide's file is still refused.
    misspelt = tmp_path / "misspelt.env"
    misspelt.write_text(rendered + "GOATFARM_EDGE_IMAGE_DIGST=sha256:" + "0" * 64 + "\n")
    result = _run_compose_env_guard(misspelt)
    assert result.returncode == 2
    assert "GOATFARM_EDGE_IMAGE_DIGST" in result.stderr


def test_root_env_example_production_lines_pass_config_guard(tmp_path: Path) -> None:
    """ops-02: the root .env.example's production lines pass config-guard.

    Its commented production lines name the three release images and the
    env-file path. Uncommented (plus the two production-only host paths the
    compose file requires), the guard refused the edge pair, exactly like the
    guide's template.
    """
    example = (REPO_ROOT / ".env.example").read_text()
    production_line = re.compile(
        r"^# (GOATFARM_(?:(?:BACKEND|FRONTEND|EDGE)_IMAGE_(?:REPOSITORY|DIGEST)"
        r"|COMPOSE_ENV_FILE)=\S+)$",
        re.MULTILINE,
    )
    uncommented, count = production_line.subn(r"\1", example)
    assert count == 7, "the production image and env-file lines moved"
    env_file = tmp_path / "production.env"
    env_file.write_text(
        uncommented
        + "GOATFARM_DB_CA_FILE=/secure/goatfarm-postgres-ca.pem\n"
        + "GOATFARM_JWT_SECRET_DIR=/secure/goatfarm-jwt\n"
    )
    result = _run_compose_env_guard(env_file)
    assert result.returncode == 0, result.stderr

    # Every other commented setting an operator may uncomment is spelled as
    # the guard expects.
    commented = set(re.findall(r"^# (GOATFARM_[A-Z0-9_]+)=\S*$", example, re.MULTILINE))
    assert {"GOATFARM_EDGE_IMAGE_REPOSITORY", "GOATFARM_EDGE_IMAGE_DIGEST"} <= commented
    assert sorted(commented - _guard_known_names()) == []


def test_deployment_env_renderer_fills_every_placeholder(tmp_path: Path) -> None:
    """The renderer gives each placeholder a dummy of the right shape and
    refuses one it does not know, so CI never feeds the guard or Compose a
    literal ``<...>``."""
    renderer = _deployment_env_renderer()
    document = (REPO_ROOT / "docs" / "deployment.md").read_text()
    secure = (tmp_path / "secure").resolve()
    rendered: str = renderer.render(document, secure)
    settings = {
        name: value
        for name, _, value in (
            line.partition("=")
            for line in rendered.splitlines()
            if line.strip() and not line.startswith("#")
        )
    }
    assert [value for value in settings.values() if "<" in value or ">" in value] == []
    for image in ("backend", "frontend", "edge"):
        prefix = f"GOATFARM_{image.upper()}_IMAGE"
        assert settings[f"{prefix}_REPOSITORY"] == f"ghcr.io/example/goatfarm-{image}"
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", settings[f"{prefix}_DIGEST"])
    assert settings["GOATFARM_COMPOSE_ENV_FILE"] == str(secure / "goatfarm.production.env")
    assert settings["GOATFARM_DB_CA_FILE"] == str(secure / "goatfarm-postgres-ca.pem")
    assert settings["GOATFARM_JWT_SECRET_DIR"] == str(secure / "goatfarm-jwt")
    assert len(settings["GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET"]) >= 32
    totp_key = settings["GOATFARM_TOTP_ENCRYPTION_KEY"]
    assert len(base64.urlsafe_b64decode(totp_key + "=" * (-len(totp_key) % 4))) == 32
    # Comment lines, such as the optional *_FILE routes, are copied unchanged.
    assert "\n# GOATFARM_API_SECRET_DIR=/secure/goatfarm/api\n" in rendered

    with pytest.raises(ValueError, match="<release-tag>"):
        renderer.render("```dotenv\nGOATFARM_X=<release-tag>\n```\n")
    with pytest.raises(ValueError, match="exactly one"):
        renderer.render("```bash\nexport GOATFARM_X=1\n```\n")

    output = tmp_path / "cli.env"
    result = subprocess.run(
        [
            sys.executable,
            str(DEPLOYMENT_ENV_RENDERER),
            str(REPO_ROOT / "docs" / "deployment.md"),
            "--secure-dir",
            str(secure),
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert output.read_text() == rendered


def test_ci_docker_job_runs_the_built_guard_on_the_documented_env_file() -> None:
    """ops-02: CI checks the guide's env file against the guard that ships.

    The guard runs inside the signed backend image, so the source-level test
    is not enough on its own. The docker job renders the guide's template,
    runs the freshly built image's guard on it with the production service's
    exact command, mount and hardening, and lets Compose resolve the
    production file with it.
    """
    workflow = json_object(
        yaml.load(
            (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
    )
    steps = json_objects(json_object(json_object(workflow["jobs"])["docker"])["steps"])
    names = [step.get("name") for step in steps]
    check = "Check the guide's production env file with the built config-guard"
    assert names.index("Build backend image") < names.index(check)
    command = json_string(steps[names.index(check)]["run"])
    assert "python3 .github/scripts/render_deployment_env.py docs/deployment.md" in command

    production = yaml.safe_load((REPO_ROOT / "docker-compose.production.yml").read_text())
    guard = production["services"]["config-guard"]
    service_command = " ".join(guard["command"])
    assert service_command == "python scripts/compose_env_guard.py /run/config/compose.env"
    assert f"goatfarm-backend:ci {service_command}" in command
    assert ':/run/config/compose.env:ro"' in command
    assert guard["network_mode"] == "none" and guard["read_only"] is True
    assert (guard["mem_limit"], guard["cpus"]) == ("128m", 0.25)
    for flag in (
        "--network none",
        "--read-only",
        "--cap-drop ALL",
        "--security-opt no-new-privileges:true",
        "--memory 128m",
        "--cpus 0.25",
    ):
        assert flag in command, flag
    assert "docker compose -f docker-compose.production.yml --env-file" in command
    assert "config --quiet" in command


def test_deployment_guide_treats_a_guard_refusal_of_its_template_as_a_release_defect() -> None:
    """ops-02: an operator told to delete a refused template line only trades the
    guard's refusal for Compose's. The guide says to report it and links the
    workaround for a backend image whose guard predates the edge image pair."""
    runbook = (REPO_ROOT / "docs" / "deployment.md").read_text()
    preflight = runbook.split("Then render and execute the name preflight", 1)[1]
    preflight = preflight.split("\n## ", 1)[0]
    assert "release defect" in preflight
    assert "do not delete the line" in preflight
    assert "(#edge-image-settings-and-older-backend-images-ops-02)" in preflight
    notes = runbook.split("\n### Edge image settings and older backend images (ops-02)\n", 1)[1]
    notes = notes.split("\n## ", 1)[0].split("\n### ", 1)[0]
    assert "export GOATFARM_EDGE_IMAGE_REPOSITORY=" in notes
    assert "export GOATFARM_EDGE_IMAGE_DIGEST=" in notes
    # A shell value outlives the rollout and would override a later digest.
    assert "unset GOATFARM_EDGE_IMAGE_REPOSITORY GOATFARM_EDGE_IMAGE_DIGEST" in notes


def _run_edge_config_validation(**overrides: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(
        {
            "GOATFARM_EDGE_VALIDATE_ONLY": "true",
            "GOATFARM_ENVIRONMENT": "development",
            "GOATFARM_EDGE_PUBLIC_SCHEME": "http",
            "GOATFARM_EDGE_BIND_HOST": "127.0.0.1",
            "GOATFARM_SCREENING_ENABLED": "false",
            "GOATFARM_CSP_CONNECT_ORIGINS": "",
            "GOATFARM_CSP_IMG_ORIGINS": "",
        }
    )
    env.update(overrides)
    return subprocess.run(
        ["/bin/sh", str(REPO_ROOT / "docker" / "edge-entrypoint.sh")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )


def test_edge_runtime_csp_is_validated_before_the_template_is_rendered(tmp_path: Path) -> None:
    """Generic registry frontend images need exact, safe runtime S3 sources."""
    script = REPO_ROOT / "docker" / "edge-entrypoint.sh"
    assert subprocess.run(["/bin/sh", "-n", str(script)], check=False).returncode == 0

    valid = _run_edge_config_validation(
        GOATFARM_SCREENING_ENABLED="true",
        GOATFARM_CSP_CONNECT_ORIGINS="https://bucket.s3.example.test https://cdn.example.test",
        GOATFARM_CSP_IMG_ORIGINS="https://bucket.s3.example.test https://cdn.example.test",
    )
    assert valid.returncode == 0, valid.stderr

    ipv6_loopback = _run_edge_config_validation(
        GOATFARM_SCREENING_ENABLED="true",
        GOATFARM_CSP_CONNECT_ORIGINS="http://[::1]:9000",
        GOATFARM_CSP_IMG_ORIGINS="http://[::1]:9000",
    )
    assert ipv6_loopback.returncode == 0, ipv6_loopback.stderr

    for override, expected in (
        ({"GOATFARM_SCREENING_ENABLED": "true"}, "screening is enabled"),
        (
            {"GOATFARM_CSP_CONNECT_ORIGINS": "https://one.test,https://two.test"},
            "not comma-separated",
        ),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.test/path"}, "must be origins"),
        (
            {"GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.test; add_header X bad"},
            "unsafe for an nginx header",
        ),
        (
            {"GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.test&bad.example"},
            "unsafe for an nginx header",
        ),
        (
            {"GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.test|bad.example"},
            "unsafe for an nginx header",
        ),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "https://*.bucket.test"}, "unsafe for an nginx header"),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.test:abc"}, "non-numeric HTTPS port"),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.test:0"}, "out-of-range HTTPS port"),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.test:65536"}, "out-of-range HTTPS port"),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.test:12:34"}, "invalid HTTPS hostname"),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "https://foo_bar.test"}, "invalid HTTPS hostname"),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "https://[not-an-ip]"}, "invalid HTTPS IPv6 literal"),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "http://localhost:abc"}, "non-numeric HTTP port"),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "http://localhost:9000/path"}, "must be origins"),
        # Command substitution strips a trailing newline; the validator must
        # reject it before sed could render an extra nginx configuration line.
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.test\n"}, "literal ASCII spaces"),
        ({"GOATFARM_CSP_CONNECT_ORIGINS": "   "}, "must not contain only whitespace"),
        ({"GOATFARM_EDGE_MAX_BODY_SIZE": "1m; add_header X bad"}, "positive nginx byte size"),
        ({"GOATFARM_EDGE_PUBLIC_SCHEME": "https;bad"}, "must be http or https"),
    ):
        result = _run_edge_config_validation(**override)
        assert result.returncode == 2
        assert expected in result.stderr

    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())
    edge = compose["services"]["edge"]
    assert "/etc/nginx/conf.d:size=1m" in edge["tmpfs"]
    assert {entry["target"] for entry in edge["configs"]} == {
        "/edge-proxy.template",
        "/edge-entrypoint.sh",
    }
    assert compose["configs"]["edge_proxy"]["file"] == ("./docker/edge-proxy.dev.conf.template")
    proxy = _dev_edge_proxy_template()
    assert "__GOATFARM_EDGE_PUBLIC_SCHEME__" in proxy
    assert "__GOATFARM_EDGE_MAX_BODY_SIZE__" in proxy
    # M-1 (2026-09-20): no CSP at the edge (nonce policy lives in the
    # frontend proxy) and no unsafe-inline escape hatch anywhere.
    assert "Content-Security-Policy" not in proxy
    assert "__GOATFARM_CSP_" not in proxy
    # F1 (2026-09-28 audit): the dev edge scopes its minimal header set the
    # same way as production — nothing at server level or on the proxied
    # locations (nginx would stamp it onto the app's own header set).
    dev_server = re.search(r"server \{(.*?)\n    location", proxy, re.DOTALL)
    assert dev_server is not None
    assert "add_header" not in re.sub(r"^\s*#.*$", "", dev_server.group(1), flags=re.MULTILINE)
    for proxied in ("/api/auth", "/api/", "/"):
        block = re.search(rf"location {re.escape(proxied)} \{{(.*?)\n\s*\}}", proxy, re.DOTALL)
        assert block is not None
        assert "add_header" not in re.sub(r"^\s*#.*$", "", block.group(1), flags=re.MULTILINE), (
            proxied
        )
    assert "add_header X-Content-Type-Options nosniff always;" in proxy
    assert "add_header Referrer-Policy no-referrer always;" in proxy
    # The dev edge is deliberately HTTP: no HSTS header here.
    assert "Strict-Transport-Security" not in proxy
    # The deployment-owned origins reach the frontend container, whose
    # proxy.ts re-validates them before they enter a response header.
    frontend_env = compose["services"]["frontend"]["environment"]
    assert frontend_env["GOATFARM_CSP_IMG_ORIGINS"] == "${GOATFARM_CSP_IMG_ORIGINS:-}"
    assert frontend_env["GOATFARM_CSP_CONNECT_ORIGINS"] == "${GOATFARM_CSP_CONNECT_ORIGINS:-}"
    assert (
        edge["environment"]["GOATFARM_EDGE_MAX_BODY_SIZE"] == "${GOATFARM_EDGE_MAX_BODY_SIZE:-1m}"
    )
    # P2-15: the rate/burst knobs ride the same validated entrypoint path —
    # without the env entries an operator's .env override could never reach
    # the edge container.
    assert edge["environment"]["GOATFARM_EDGE_AUTH_RATE"] == "${GOATFARM_EDGE_AUTH_RATE:-5r/s}"
    assert edge["environment"]["GOATFARM_EDGE_AUTH_BURST"] == "${GOATFARM_EDGE_AUTH_BURST:-20}"
    # File-based configs are not Compose-interpolated, so the template pins
    # the literal nginx variable Compose would otherwise substitute to empty.
    assert "limit_req_zone $binary_remote_addr" in proxy

    template = tmp_path / "edge-proxy.template"
    # The standalone production manifest uses literal nginx variables in a
    # file config, so exercise the exact runtime-rendered template too.
    production_template = (REPO_ROOT / "docker" / "edge-proxy.production.conf.template").read_text()
    assert "limit_req_zone $auth_flood_key" in production_template
    assert "map $http_x_forwarded_for $auth_flood_key" in production_template
    template.write_text(production_template)
    rendered = tmp_path / "default.conf"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _write_executable(fake_bin / "nginx", "#!/bin/sh\nexit 0\n")
    render_env = os.environ.copy()
    render_env.update(
        {
            "GOATFARM_EDGE_VALIDATE_ONLY": "false",
            "GOATFARM_ENVIRONMENT": "development",
            "GOATFARM_EDGE_PUBLIC_SCHEME": "http",
            "GOATFARM_EDGE_BIND_HOST": "127.0.0.1",
            "GOATFARM_EDGE_MAX_BODY_SIZE": "2m",
            "GOATFARM_SCREENING_ENABLED": "true",
            "GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.s3.example.test https://cdn.example.test",
            "GOATFARM_CSP_IMG_ORIGINS": "https://bucket.s3.example.test https://cdn.example.test",
            "EDGE_TEMPLATE_PATH": str(template),
            "EDGE_RENDERED_CONFIG_PATH": str(rendered),
            "PATH": f"{fake_bin}:{render_env['PATH']}",
        }
    )
    rendered_result = subprocess.run(
        ["/bin/sh", str(script)],
        env=render_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert rendered_result.returncode == 0, rendered_result.stderr
    rendered_text = rendered.read_text()
    assert "__GOATFARM_CSP_" not in rendered_text
    assert "__GOATFARM_EDGE_" not in rendered_text
    # M-1 (2026-09-20): the rendered config ships no CSP at all (the
    # frontend's per-request nonce policy owns it) and no unsafe-inline
    # escape hatch; the edge contributes only the baseline headers for its
    # own generated responses.
    assert "Content-Security-Policy" not in rendered_text
    assert "add_header X-Content-Type-Options nosniff always;" in rendered_text
    assert "add_header Referrer-Policy no-referrer always;" in rendered_text
    # P2-15: the zone keys on the forwarded client (rightmost X-Forwarded-For
    # entry via the map — the address the trusted terminator appends), not
    # $binary_remote_addr (always the TLS terminator). Defaults render when
    # the operator sets no rate knobs.
    assert "limit_req_zone $auth_flood_key zone=auth_flood:10m rate=5r/s;" in rendered_text
    assert "map $http_x_forwarded_for $auth_flood_key" in rendered_text
    # ops-03: rendering leaves the quoted flood-key entry byte-for-byte, and
    # nginx's grammar still reads every map entry as exactly two arguments.
    assert (
        '    "~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$" $client_addr;\n' in rendered_text
    )
    assert [
        len(entry) for block in nginx_map_blocks(nginx_statements(rendered_text)) for entry in block
    ] == [2, 2]
    assert "burst=20 nodelay;" in rendered_text
    assert "proxy_set_header X-Forwarded-Proto http;" in rendered_text
    assert "client_max_body_size 2m;" in rendered_text

    # The rate/burst are operator-tunable through the same validated
    # rendering path (P2-15): a custom rate/burst renders verbatim, and a
    # malformed rate refuses at the entrypoint (exit 2) instead of reaching
    # nginx's boot.
    custom_env = dict(render_env)
    custom_env["GOATFARM_EDGE_AUTH_RATE"] = "10r/m"
    custom_env["GOATFARM_EDGE_AUTH_BURST"] = "44"
    custom_rendered = tmp_path / "custom-default.conf"
    custom_env["EDGE_RENDERED_CONFIG_PATH"] = str(custom_rendered)
    custom_result = subprocess.run(
        ["/bin/sh", str(script)],
        env=custom_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert custom_result.returncode == 0, custom_result.stderr
    custom_text = custom_rendered.read_text()
    assert "rate=10r/m;" in custom_text
    assert "burst=44 nodelay;" in custom_text

    for bad_rate in ("5r/ss", "5 r/s", "r/s", "0r/s", "5r/s;"):
        bad_env = dict(render_env)
        bad_env["GOATFARM_EDGE_AUTH_RATE"] = bad_rate
        bad_result = subprocess.run(
            ["/bin/sh", str(script)],
            env=bad_env,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        assert bad_result.returncode == 2, (bad_rate, bad_result.stdout, bad_result.stderr)
        assert "GOATFARM_EDGE_AUTH_RATE" in bad_result.stderr
    bad_burst_env = dict(render_env)
    bad_burst_env["GOATFARM_EDGE_AUTH_BURST"] = "20;"
    bad_burst_result = subprocess.run(
        ["/bin/sh", str(script)],
        env=bad_burst_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert bad_burst_result.returncode == 2, bad_burst_result.stderr
    assert "GOATFARM_EDGE_AUTH_BURST" in bad_burst_result.stderr

    # Local Compose carries the same unrendered template content, except it
    # escapes nginx variables with ``$$``. Render it through the exact same
    # entrypoint to prove Compose cannot inject an unvalidated edge size or
    # scheme directly into nginx.
    local_template = tmp_path / "local-edge-proxy.template"
    local_template.write_text(proxy.replace("$$", "$"))
    local_rendered = tmp_path / "local-default.conf"
    render_env["EDGE_TEMPLATE_PATH"] = str(local_template)
    render_env["EDGE_RENDERED_CONFIG_PATH"] = str(local_rendered)
    local_result = subprocess.run(
        ["/bin/sh", str(script)],
        env=render_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert local_result.returncode == 0, local_result.stderr
    local_text = local_rendered.read_text()
    assert "proxy_set_header X-Forwarded-Proto http;" in local_text
    assert "client_max_body_size 2m;" in local_text
    # F2 (2026-09-28 audit): the dev template carries the same rate/burst
    # placeholders as production, so the compose-forwarded knobs ride the
    # identical validated rendering path. No placeholder may survive, and
    # with no rate env set the documented defaults render verbatim.
    assert "__GOATFARM_EDGE_" not in local_text
    assert "limit_req_zone $binary_remote_addr zone=auth_flood:10m rate=5r/s;" in local_text
    assert "burst=20 nodelay;" in local_text
    assert "error_page 429 = @auth_flood_rejected;" in local_text


# ---------------------------------------------------------------------------
# ops-03: nginx's own configuration grammar for the edge templates
# ---------------------------------------------------------------------------
EDGE_TEMPLATES = ("edge-proxy.dev.conf.template", "edge-proxy.production.conf.template")
# The production flood key, as nginx hands it to PCRE: quotes removed and
# backslash-t turned into a real tab (so each class is "space or tab").
PRODUCTION_FLOOD_KEY_REGEX = "~^(?:.*,)?[ \t]*(?<client_addr>[^, \t]+)[ \t]*$"
# The entry as it shipped before ops-03: unquoted, so nginx split it.
UNQUOTED_FLOOD_KEY_ENTRY = "~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$ $client_addr;"


def test_nginx_grammar_port_splits_arguments_like_nginx() -> None:
    """The port behaves like ngx_conf_read_token on the shapes the templates use."""
    assert nginx_statements("a \"b c\" 'd\te' f\\ g $h ${i}j;\n") == [
        (["a", "b c", "d\te", "f\\ g", "$h", "${i}j"], ";")
    ]
    assert nginx_statements("x {\n  # a ; comment { }\n  y z; }\n") == [
        (["x"], "{"),
        (["y", "z"], ";"),
        ([], "}"),
    ]
    # Quoted arguments are unescaped: \t, \r, \n become control characters
    # and \", \' and \\ lose their backslash; other escapes keep it.
    assert nginx_statements('return 200 "ok\\n" "a\\"b" "\\d";') == [
        (["return", "200", "ok\n", 'a"b', "\\d"], ";")
    ]
    assert nginx_statements('if ($a = "b") { }') == [
        (["if", "($a", "=", "b", ")"], "{"),
        ([], "}"),
    ]
    for broken in ('a "b"c;', "a;}}", "a b", "; a;", 'a "b;'):
        with pytest.raises(ValueError):
            nginx_map_blocks(nginx_statements(broken))
    # The entry that shipped before ops-03: nginx reads five arguments, which
    # ngx_http_map refuses ("invalid number of the map parameters").
    (entries,) = nginx_map_blocks(nginx_statements(f"map $a $b {{\n{UNQUOTED_FLOOD_KEY_ENTRY}\n}}"))
    assert entries == [
        [
            "~^(?:.*,)?[",
            "\t]*(?<client_addr>[^,",
            "\t]+)[",
            "\t]*$",
            "$client_addr",
        ]
    ]


@pytest.mark.parametrize("template_name", EDGE_TEMPLATES)
def test_every_edge_map_entry_has_exactly_two_nginx_arguments(template_name: str) -> None:
    """ops-03: ngx_http_map refuses any entry that is not exactly two arguments.

    The production template's flood-key entry was an unquoted regex with
    spaces in its character classes. nginx split it into five arguments and
    stopped with "invalid number of the map parameters", so the production
    edge (the only published listener) restarted in a loop. Parse both
    templates with nginx's own argument rules.
    """
    template = (REPO_ROOT / "docker" / template_name).read_text()
    statements = nginx_statements(template)
    blocks = nginx_map_blocks(statements)
    for block in blocks:
        for entry in block:
            assert len(entry) == 2, (template_name, entry)
    if template_name == "edge-proxy.production.conf.template":
        assert blocks == [
            [["default", "$binary_remote_addr"], [PRODUCTION_FLOOD_KEY_REGEX, "$client_addr"]]
        ]
        assert ["map", "$http_x_forwarded_for", "$auth_flood_key"] in [
            args for args, terminator in statements if terminator == "{"
        ]
    else:
        assert blocks == []


def test_production_flood_key_regex_selects_the_rightmost_forwarded_address() -> None:
    """Quoting changes nothing nginx matches: the key is still the rightmost entry.

    The trusted TLS terminator appends the address it saw, so only the
    rightmost X-Forwarded-For entry is the client's; anything to its left came
    from the client. A header with no usable entry falls back to the map's
    default, the socket address.
    """
    template = (REPO_ROOT / "docker" / "edge-proxy.production.conf.template").read_text()
    ((_, (key, value)),) = nginx_map_blocks(nginx_statements(template))
    assert value == "$client_addr"
    assert key.startswith("~")
    # Python spells PCRE's named group (?<name>...) as (?P<name>...).
    pattern = re.compile(key.removeprefix("~").replace("(?<", "(?P<"))
    for forwarded_for, client in (
        ("203.0.113.7", "203.0.113.7"),
        ("198.51.100.9, 203.0.113.7", "203.0.113.7"),
        ("198.51.100.9,203.0.113.7", "203.0.113.7"),
        ("spoofed, 198.51.100.9,\t 203.0.113.7 \t", "203.0.113.7"),
        ("203.0.113.7, 192.0.2.44", "192.0.2.44"),
        ("2001:db8::7", "2001:db8::7"),
    ):
        match = pattern.match(forwarded_for)
        assert match is not None, forwarded_for
        assert match.group("client_addr") == client, forwarded_for
    assert pattern.match("") is None


def _run_edge_entrypoint(
    tmp_path: Path, template_name: str, **overrides: str
) -> tuple[subprocess.CompletedProcess[str], Path, list[str] | None]:
    """Run the real entrypoint against a stand-in nginx that records its arguments."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(exist_ok=True)
    nginx_argv = tmp_path / "nginx-argv"
    nginx_argv.unlink(missing_ok=True)
    _write_executable(
        fake_bin / "nginx",
        '#!/bin/sh\nprintf \'%s\\n\' "$@" > "$FAKE_NGINX_ARGV"\nexit "${FAKE_NGINX_STATUS:-0}"\n',
    )
    rendered = tmp_path / "default.conf"
    rendered.unlink(missing_ok=True)
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GOATFARM_", "EDGE_"))
    }
    env.update(
        {
            "PATH": f"{fake_bin}:{env.get('PATH', '/usr/bin:/bin')}",
            "FAKE_NGINX_ARGV": str(nginx_argv),
            "GOATFARM_ENVIRONMENT": "production",
            "GOATFARM_EDGE_PUBLIC_SCHEME": "https",
            "GOATFARM_EDGE_BIND_HOST": "127.0.0.1",
            "EDGE_TEMPLATE_PATH": str(REPO_ROOT / "docker" / template_name),
            "EDGE_RENDERED_CONFIG_PATH": str(rendered),
        }
    )
    env.update(overrides)
    result = subprocess.run(
        ["/bin/sh", str(REPO_ROOT / "docker" / "edge-entrypoint.sh")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    argv = nginx_argv.read_text().splitlines() if nginx_argv.exists() else None
    return result, rendered, argv


@pytest.mark.parametrize("template_name", EDGE_TEMPLATES)
def test_edge_config_test_mode_renders_the_template_then_runs_nginx_t(
    tmp_path: Path, template_name: str
) -> None:
    """ops-03: GOATFARM_EDGE_CONFIG_TEST=true hands the rendered file to ``nginx -t``.

    CI uses it to parse each template with the built image's own nginx, under
    the same entrypoint, rendering and global directives as a real start.
    """
    result, rendered, argv = _run_edge_entrypoint(
        tmp_path, template_name, GOATFARM_EDGE_CONFIG_TEST="true"
    )
    assert result.returncode == 0, result.stderr
    assert argv == ["-t", "-g", "daemon off;"]
    assert "nginx -t" in result.stderr
    rendered_text = rendered.read_text()
    assert "__GOATFARM_EDGE_" not in rendered_text
    assert "proxy_set_header X-Forwarded-Proto https;" in rendered_text

    # nginx's verdict is the container's exit status.
    failed, _, failed_argv = _run_edge_entrypoint(
        tmp_path, template_name, GOATFARM_EDGE_CONFIG_TEST="true", FAKE_NGINX_STATUS="1"
    )
    assert failed.returncode == 1
    assert failed_argv == ["-t", "-g", "daemon off;"]

    # Unset or false: the normal start, unchanged.
    for overrides in ({}, {"GOATFARM_EDGE_CONFIG_TEST": "false"}):
        started, started_rendered, started_argv = _run_edge_entrypoint(
            tmp_path, template_name, **overrides
        )
        assert started.returncode == 0, started.stderr
        assert started_argv == ["-g", "daemon off;"]
        assert started_rendered.read_text() == rendered_text

    # Anything else is refused before rendering, so a mistyped knob can never
    # start a serving edge that CI believes is only being tested.
    for value in ("yes", "1", "TRUE", "true "):
        refused, refused_rendered, refused_argv = _run_edge_entrypoint(
            tmp_path, template_name, GOATFARM_EDGE_CONFIG_TEST=value
        )
        assert refused.returncode == 2, value
        assert "GOATFARM_EDGE_CONFIG_TEST must be true or false" in refused.stderr
        assert refused_argv is None
        assert not refused_rendered.exists()


def test_compose_never_starts_the_edge_in_a_test_only_mode() -> None:
    """ops-03: the config-test (and validate-only) knobs are CI-only.

    A container started with either one exits instead of serving. Compose
    passes the edge only the variables its ``environment`` block names and
    gives it no ``env_file``, so an operator's env file cannot set them either.
    """
    for compose_name in ("docker-compose.yml", "docker-compose.production.yml"):
        text = (REPO_ROOT / compose_name).read_text()
        edge = yaml.safe_load(text)["services"]["edge"]
        assert edge["command"] == ["/bin/sh", "/edge-entrypoint.sh"], compose_name
        assert "env_file" not in edge, compose_name
        for knob in ("GOATFARM_EDGE_CONFIG_TEST", "GOATFARM_EDGE_VALIDATE_ONLY"):
            assert knob not in edge["environment"], (compose_name, knob)
            assert knob not in text, (compose_name, knob)


def test_deployment_guide_tells_operators_to_recreate_the_edge_for_the_quoted_map() -> None:
    """ops-03: the template ships with the checkout, so the image digest does not change.

    A container keeps the template it was created with, so updating the
    checkout alone leaves a crash-looping edge reading the old file.
    """
    runbook = (REPO_ROOT / "docs" / "deployment.md").read_text()
    upgrade_notes = runbook.split("\n## Upgrade notes\n", 1)[1].split("\n## ", 1)[0]
    heading = "\n### The production edge starts again (ops-03)\n"
    assert heading in upgrade_notes
    note = upgrade_notes.split(heading, 1)[1].split("\n### ", 1)[0]
    assert "invalid number of the map parameters" in note
    assert "docker/edge-proxy.production.conf.template" in note
    assert (
        "docker compose --env-file /secure/goatfarm.production.env \\\n"
        "  -f docker-compose.production.yml up -d --no-deps --force-recreate edge"
    ) in note
    assert "nginx -t" in note


def test_migrations_and_restores_share_the_same_release_writer_lock() -> None:
    alembic_env = (REPO_ROOT / "backend" / "alembic" / "env.py").read_text()
    restore = RESTORE.read_text()

    assert "RELEASE_WRITER_ADVISORY_LOCK_ID = 718204614" in alembic_env
    assert "pg_try_advisory_lock({RELEASE_WRITER_ADVISORY_LOCK_ID})" in alembic_env
    assert "pg_try_advisory_xact_lock(718204614)" in restore


def test_migrations_do_not_inherit_the_request_path_statement_timeout(tmp_path: Path) -> None:
    """`statement_timeout` is an OLTP backstop. Applying it to DDL cancels any
    table rewrite, constraint validation or CREATE INDEX CONCURRENTLY that runs
    longer than a request may, aborting the release job — and CONCURRENTLY
    builds wait for concurrent transactions to drain, so even a small table
    trips it."""
    assert Settings().migration_statement_timeout_ms == 900_000
    alembic_env = (REPO_ROOT / "backend" / "alembic" / "env.py").read_text()
    assert "get_migration_settings" in alembic_env
    assert "get_settings" not in alembic_env

    # Keep the actual env.py/engine, but give Alembic a private revision graph
    # ending in a controlled blocking statement rather than assuming any DDL
    # in the production history happens to run longer than one millisecond.
    versions = tmp_path / "versions"
    versions.mkdir()
    shutil.copy2(
        REPO_ROOT / "backend/alembic/versions/ed5efe13a516_initial_schema.py",
        versions / "ed5efe13a516_initial_schema.py",
    )
    (versions / "migration_timeout_probe.py").write_text(
        """import os
import sys

from alembic import op
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

revision = "migration_timeout_probe"
down_revision = "ed5efe13a516"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    effective_ms = connection.scalar(text(
        "SELECT (EXTRACT(EPOCH FROM current_setting('statement_timeout')::interval) "
        "* 1000)::bigint"
    ))
    expected_ms = int(os.environ["GOATFARM_MIGRATION_STATEMENT_TIMEOUT_MS"])
    assert effective_ms == expected_ms, (effective_ms, expected_ms)
    print(f"timeout-probe-start:{effective_ms}", file=sys.stderr, flush=True)
    try:
        connection.execute(text("SELECT pg_sleep(1)"))
    except DBAPIError as exc:
        print(f"timeout-probe-canceled:{exc.orig.sqlstate}", file=sys.stderr, flush=True)
        raise
    print("timeout-probe-complete", file=sys.stderr, flush=True)


def downgrade():
    pass
"""
    )
    config = configparser.ConfigParser(interpolation=None)
    config.read(REPO_ROOT / "backend/alembic.ini")
    config.set("alembic", "script_location", str(REPO_ROOT / "backend/alembic"))
    config.set("alembic", "version_locations", str(versions))
    config.set("alembic", "path_separator", "os")
    private_config = tmp_path / "alembic.ini"
    with private_config.open("w") as stream:
        config.write(stream)

    database = f"migration_timeout_{uuid4().hex}_test"
    _admin_sql(f'CREATE DATABASE "{database}"')
    try:
        env = os.environ.copy()
        target_url = database_direct_url(database).replace(
            "postgresql://", "postgresql+asyncpg://", 1
        )
        env["GOATFARM_DATABASE_URL"] = target_url
        env["GOATFARM_MIGRATION_DATABASE_URL"] = target_url
        env["GOATFARM_DB_STATEMENT_TIMEOUT_MS"] = "1"
        env["GOATFARM_MIGRATION_STATEMENT_TIMEOUT_MS"] = "900000"
        allowed = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "ed5efe13a516"],
            cwd=REPO_ROOT / "backend",
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert allowed.returncode == 0, allowed.stderr

        # ...and the migration-specific knob really is the one in force.
        env["GOATFARM_MIGRATION_STATEMENT_TIMEOUT_MS"] = "200"
        probe_command = [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(private_config),
            "upgrade",
            "migration_timeout_probe",
        ]
        capped = subprocess.run(
            probe_command,
            cwd=REPO_ROOT / "backend",
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert capped.returncode != 0, capped.stdout + capped.stderr
        assert "timeout-probe-start:200" in capped.stderr, capped.stderr
        assert "timeout-probe-canceled:57014" in capped.stderr, capped.stderr
        assert "statement timeout" in capped.stderr
        assert "timeout-probe-complete" not in capped.stderr

        # The failed upgrade must not mark its revision applied. Retrying the
        # same real probe with the migration-specific budget now completes,
        # although the request-path setting remains one millisecond.
        env["GOATFARM_MIGRATION_STATEMENT_TIMEOUT_MS"] = "5000"
        completed = subprocess.run(
            probe_command,
            cwd=REPO_ROOT / "backend",
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert "timeout-probe-start:5000" in completed.stderr, completed.stderr
        assert "timeout-probe-complete" in completed.stderr, completed.stderr
    finally:
        _admin_sql(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')


def test_edge_body_cap_and_version_disclosure_are_pinned() -> None:
    """INFRA-4/INFRA-7 (2026-09-16): the edge body cap is templated from the
    operator knob and nginx version disclosure is off. The two knobs remain
    independent (the edge cannot read the backend's bytes value), so pin the
    DEFAULTS to the same byte count — the one correspondence that can be
    tested without a live deployment."""
    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    edge_template = _dev_edge_proxy_template()
    assert "client_max_body_size __GOATFARM_EDGE_MAX_BODY_SIZE__;" in edge_template
    assert "server_tokens off;" in edge_template
    assert "GOATFARM_EDGE_MAX_BODY_SIZE" in (REPO_ROOT / ".env.example").read_text()

    nginx_default = re.search(
        r"GOATFARM_EDGE_MAX_BODY_SIZE:\s*\$\{GOATFARM_EDGE_MAX_BODY_SIZE:-(\d+[kKmMgG]?)\}",
        compose,
    )
    assert nginx_default, "templated client_max_body_size default not found in compose"
    nginx_bytes = _nginx_size_to_bytes(nginx_default.group(1))
    config_text = (REPO_ROOT / "backend" / "app" / "core" / "config.py").read_text()
    backend_default = re.search(
        r"max_request_body_bytes[^=]*=\s*Field\(\s*default=(\d[\d_]*)", config_text
    )
    assert backend_default, "GOATFARM_MAX_REQUEST_BODY_BYTES default not found"
    assert nginx_bytes == int(backend_default.group(1).replace("_", ""))


def _nginx_size_to_bytes(size: str) -> int:
    """nginx size units (client_max_body_size accepts 1024/10k/1m/1g)."""
    match = re.fullmatch(r"(\d+)([kKmMgG]?)", size)
    assert match, f"unparsable nginx size: {size!r}"
    value = int(match.group(1))
    return value * {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}[match.group(2).lower()]


RESTORE_FLOOR = REPO_ROOT / "backend" / "scripts" / "restore_floor.sh"
RESTORE_FLOOR_REVISION = "f4e5f6a7b8c9"


def _migration_graph() -> dict[str, tuple[str, ...]]:
    """Read Alembic's revision DAG without assuming every release is linear."""
    revisions: dict[str, tuple[str, ...]] = {}
    versions_dir = REPO_ROOT / "backend" / "alembic" / "versions"
    for path in sorted(versions_dir.glob("*.py")):
        values: dict[str, object] = {}
        for node in ast.parse(path.read_text(), filename=str(path)).body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                name, value = node.target.id, node.value
            elif (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                name, value = node.targets[0].id, node.value
            else:
                continue
            if name in {"revision", "down_revision"} and value is not None:
                values[name] = ast.literal_eval(value)
        revision = values.get("revision")
        parent_value = values.get("down_revision")
        assert isinstance(revision, str), f"missing revision id in {path.name}"
        if parent_value is None:
            parents: tuple[str, ...] = ()
        elif isinstance(parent_value, str):
            parents = (parent_value,)
        else:
            assert isinstance(parent_value, tuple), f"invalid parents in {path.name}"
            assert all(isinstance(parent, str) for parent in parent_value)
            parents = parent_value
        revisions[revision] = parents
    children = {parent for parents in revisions.values() for parent in parents}
    heads = [revision for revision in revisions if revision not in children]
    assert len(heads) == 1, f"migration chain has {len(heads)} heads: {heads}"
    return revisions


def _migration_revisions_from_floor() -> set[str]:
    """All descendants of the privacy floor, including merged branches."""
    revisions = _migration_graph()
    children: dict[str, list[str]] = {}
    for revision, parents in revisions.items():
        for parent in parents:
            children.setdefault(parent, []).append(revision)
    allowed: set[str] = set()
    pending = [RESTORE_FLOOR_REVISION]
    while pending:
        revision = pending.pop()
        if revision in allowed:
            continue
        allowed.add(revision)
        pending.extend(children.get(revision, []))
    return allowed


def _floor_allows(revision: str) -> bool:
    result = subprocess.run(
        ["bash", str(RESTORE_FLOOR), revision],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return result.returncode == 0


def test_restore_floor_allows_the_chain_from_the_purge_onward() -> None:
    """Every post-floor DAG node, including branch and merge nodes, is safe."""
    for revision in _migration_revisions_from_floor():
        assert _floor_allows(revision), f"current backup revision refused: {revision}"


def test_restore_floor_refuses_pre_purge_and_unknown_revisions() -> None:
    """Every pre-floor revision must be refused — especially the three whose
    random ids sort ABOVE the floor as raw strings, which the original
    lexicographic comparison let through (the 2026-09-17 re-audit's HIGH
    finding). Unknown-but-well-formed and malformed markers fail closed."""
    allowed = _migration_revisions_from_floor()
    for revision in _migration_graph():
        if revision in allowed:
            continue
        assert not _floor_allows(revision), f"pre-purge revision accepted: {revision}"
    assert not _floor_allows("000000000000")
    assert not _floor_allows("not-a-revision")
    assert not _floor_allows("")
    assert not _floor_allows("A19B2569D466")  # case-sensitive hex, fail closed


def test_restore_floor_allowlist_stays_in_sync_with_the_migration_graph() -> None:
    """The helper's allowlist must cover exactly the post-floor revision DAG.

    A merge revision has two parents, so a simple linear-chain parser would
    make a safe migration look like multiple heads. The list remains ordered
    topologically for operator readability, while membership is the actual
    restore safety property.
    """
    text = RESTORE_FLOOR.read_text()
    match = re.search(r"RESTORE_ALLOWED_REVISIONS=\(\s*(.*?)\)", text, re.S)
    assert match, "RESTORE_ALLOWED_REVISIONS array not found in restore_floor.sh"
    listed = re.findall(r'"([0-9a-f]+)"', match.group(1))
    assert len(listed) == len(set(listed)), "restore allowlist contains duplicates"
    assert set(listed) == _migration_revisions_from_floor()
    positions = {revision: index for index, revision in enumerate(listed)}
    for revision, parents in _migration_graph().items():
        if revision not in positions:
            continue
        for parent in parents:
            if parent in positions:
                assert positions[parent] < positions[revision]


def test_restore_runs_the_floor_check_before_touching_the_target_database() -> None:
    """The floor must fire pre-flight (the pre-f4e5f6a7b8c9 rows must never
    reach the target) and be re-checked against the restored database before
    success is declared."""
    restore_text = RESTORE.read_text()
    assert restore_text.count("restore_floor.sh") >= 2
    assert restore_text.index("restore_floor.sh") < restore_text.index("--single-transaction")
    assert restore_text.index("restore_floor.sh") < restore_text.index(
        "contains user schema objects"
    )


def test_trivy_ignore_freshness_gate_enforces_the_refresh_marker(tmp_path: Path) -> None:
    """L-5 (2026-09-20 audit): the compose-image ignore file must carry a
    `# refreshed:` marker, CI must run the gate, and the gate must fail on a
    missing, malformed, future, or stale marker instead of letting
    acknowledged-CVE debt accumulate indefinitely."""

    gate = REPO_ROOT / "backend" / "scripts" / "check_trivy_ignore_freshness.py"
    security_workflow = (REPO_ROOT / ".github" / "workflows" / "security.yml").read_text()
    assert "check_trivy_ignore_freshness.py" in security_workflow

    def run_gate(
        path: Path, *extra: str, env_age: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        if env_age is not None:
            env["GOATFARM_TRIVY_IGNORE_MAX_AGE_DAYS"] = env_age
        else:
            env.pop("GOATFARM_TRIVY_IGNORE_MAX_AGE_DAYS", None)
        return subprocess.run(
            [sys.executable, str(gate), "--ignore-file", str(path), *extra],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
            env=env,
        )

    # The real file passes against its own marker today.
    assert run_gate(REPO_ROOT / ".trivyignore.compose-images").returncode == 0

    ok = tmp_path / "ok.ignore"
    ok.write_text("# refreshed: 2026-09-14\nCVE-0000-0000\n")
    assert run_gate(ok, "--today", "2026-09-20").returncode == 0
    # Inside the window with an explicit max age.
    assert run_gate(ok, "--today", "2026-10-01").returncode == 0
    # Stale beyond the window fails with the runbook in the message.
    stale = run_gate(ok, "--today", "2026-10-20")
    assert stale.returncode == 1
    assert "docker pull" in stale.stderr

    missing = tmp_path / "missing.ignore"
    missing.write_text("CVE-0000-0000\n")
    result = run_gate(missing)
    assert result.returncode == 1
    assert "refreshed" in result.stderr

    malformed = tmp_path / "malformed.ignore"
    malformed.write_text("# refreshed: 2026-13-99\n")
    assert run_gate(malformed).returncode == 1

    future = tmp_path / "future.ignore"
    future.write_text("# refreshed: 2999-01-01\n")
    result = run_gate(future)
    assert result.returncode == 1
    assert "future" in result.stderr


def test_frontend_container_receives_frozen_patch_and_typecheck_inputs() -> None:
    """A clean context must include every patch and config import before use."""
    dockerfile = (REPO_ROOT / "frontend/Dockerfile").read_text()
    manifest = json.loads((REPO_ROOT / "frontend/package.json").read_text())
    lock = (REPO_ROOT / "frontend/pnpm-lock.yaml").read_text()
    for relative in manifest["pnpm"]["patchedDependencies"].values():
        patch = REPO_ROOT / "frontend" / relative
        assert patch.is_file()
        assert relative in lock
        parent = Path(relative).parent.as_posix()
        assert dockerfile.index(f"COPY {parent}/") < dockerfile.index(
            "pnpm install --frozen-lockfile"
        )
    # Next's production typecheck includes this config; ignore generated
    # mutation reports without omitting its source import from the context.
    config = (REPO_ROOT / "frontend/vitest.mutation.config.ts").read_text()
    dockerignore = (REPO_ROOT / "frontend/.dockerignore").read_text().splitlines()
    for relative in re.findall(r'from ["\']\./(mutation/[^"\']+)["\']', config):
        assert (REPO_ROOT / "frontend" / relative).is_file()
        assert f"!{relative}" in dockerignore
