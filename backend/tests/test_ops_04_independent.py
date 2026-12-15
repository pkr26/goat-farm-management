"""Independent tests for ops-04 (ops-backup-recovery-4).

The production backup refused to dump the database when its 26-hour recovery
inventory was stale, and nothing ever refreshed that file: from the second or
third night no database copy was made at all. ops-04 rebuilds the inventory
before every run (the unit's ExecStartPre ``capture-auto``), gives farms
without photo screening an honest "not configured" inventory, and publishes a
database-only (``-dbonly``) set with exit status 4 whenever the inventory is
unusable, instead of skipping the dump.

These tests drive the shipped pieces together the way a farm's backup host
runs them, night after night: the unit's own capture command line, backup.sh,
the freshness check and restore.sh. pg_dump, gpg and aws are the repo's mock
tools; two tests use the real psql against the migrated test database for the
not-configured inventory's screening-photo check.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import Settings, unknown_goatfarm_env_vars
from app.db import get_sessionmaker
from app.models import ScreeningImage
from scripts import recovery_inventory

from .conftest import TEST_URL, owner_with_farm
from .test_deployment_artifacts import (
    BACKUP,
    SIGNER_A,
    SIGNER_B,
    _base_env,
    _ephemeral_backup_state,
    _install_mock_tools,
    _log_text,
    _run_restore,
    _write_checksum,
    _write_executable,
    _write_recovery_inventory,
)
from .type_helpers import json_object, json_objects, json_string

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
RECOVERY = BACKEND_DIR / "scripts" / "recovery_inventory.py"
FRESHNESS = BACKEND_DIR / "scripts" / "check_backup_freshness.py"
UNIT = REPO_ROOT / "ops" / "systemd" / "goatfarm-backup.service"
EXAMPLE_CONFIG = REPO_ROOT / "ops" / "recovery-inventory.example.toml"
KEY_MATERIAL = (
    "backup_gpg",
    "database_ca",
    "idempotency_hmac",
    "jwt_private",
    "jwt_public",
    "totp_encryption",
)
NOT_CONFIGURED = {"status": "not_configured"}
SCREENING_BUCKET = "nizamabad-farm-screening"
S3_URI = "s3://farm-backups/goatfarm"
# The host paths the shipped unit names, mapped onto this test's directories.
UNIT_PYTHON = "/opt/goatfarm/backend/.venv/bin/python"
UNIT_CAPTURE_SCRIPT = "/opt/goatfarm/backend/scripts/recovery_inventory.py"
UNIT_CONFIG = "/etc/goatfarm/recovery-inventory.toml"
UNIT_STATE_FILE = "/var/lib/goatfarm-backup/recovery-unbound.json"
UNIT_TIMEOUT = "/usr/bin/timeout"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _write_config(
    path: Path,
    *,
    screening: bool = False,
    keep_days: int | None = None,
    database_ca_file: Path | None = None,
    endpoint_url: str | None = None,
    region: str | None = None,
) -> Path:
    """A filled-in /etc/goatfarm/recovery-inventory.toml."""
    lines: list[str] = []
    if keep_days is not None:
        lines.append(f"manifest_keep_days = {keep_days}")
    lines.append("[screening_objects]")
    if screening:
        lines += [
            "configured = true",
            f'bucket = "{SCREENING_BUCKET}"',
            'prefixes = ["raw/", "screening/"]',
            'restore_receipt = "object-restore-drill-2026-11"',
        ]
        if endpoint_url is not None:
            lines.append(f'endpoint_url = "{endpoint_url}"')
        if region is not None:
            lines.append(f'region = "{region}"')
    else:
        lines.append("configured = false")
    for name in KEY_MATERIAL:
        lines += ["", f"[key_material.{name}]"]
        if database_ca_file is not None and name == "database_ca":
            lines.append(f'file = "{database_ca_file}"')
        else:
            lines.append(f'identity = "secret-manager://goatfarm/{name}?version=7"')
        lines.append(f'escrow_receipt = "escrow-{name}-2026-11"')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    return path


def _production_env(tmp_path: Path, mock_bin: Path, *, s3: bool = True) -> dict[str, str]:
    env = _base_env(tmp_path, mock_bin)
    env.pop("GOATFARM_RECOVERY_INVENTORY_FILE", None)
    env.update(
        {
            "GOATFARM_ENVIRONMENT": "production",
            "GOATFARM_DB_SSLMODE": "verify-full",
            "GOATFARM_BACKUP_GPG_RECIPIENT": SIGNER_B,
            "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
        }
    )
    if s3:
        env["GOATFARM_BACKUP_S3_URI"] = S3_URI
    return env


def _backup(destination: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(BACKUP), str(destination)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )


def _python(*arguments: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *arguments],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def _archives(destination: Path) -> list[Path]:
    return sorted(
        [*destination.glob("goatfarm-*.dump"), *destination.glob("goatfarm-*.dump.gpg")],
        key=lambda path: path.name,
    )


def _single_archive(destination: Path) -> Path:
    archives = _archives(destination)
    assert len(archives) == 1, archives
    return archives[0]


def _calls(env: dict[str, str], tool: str) -> list[list[str]]:
    entries = [json_object(json.loads(line)) for line in _log_text(env).splitlines()]
    return [
        [json_string(argument) for argument in entry["argv"]]
        for entry in entries
        if entry["tool"] == tool
    ]


def _uploads(env: dict[str, str]) -> list[str]:
    return [argv[-1] for argv in _calls(env, "aws") if "cp" in argv]


def _unit_values(key: str) -> list[str]:
    values: list[str] = []
    for raw in UNIT.read_text().splitlines():
        line = raw.strip()
        if line.startswith(f"{key}="):
            values.append(line.split("=", 1)[1])
    return values


def _unit_capture_command(config: Path, state_file: Path) -> list[str]:
    """The unit's ExecStartPre= line, with its host paths mapped here."""
    [line] = _unit_values("ExecStartPre")
    assert line.startswith("-"), line
    host_paths = {
        UNIT_PYTHON: sys.executable,
        UNIT_CAPTURE_SCRIPT: str(RECOVERY),
        UNIT_CONFIG: str(config),
        UNIT_STATE_FILE: str(state_file),
    }
    argv = [host_paths.get(token, token) for token in shlex.split(line[1:])]
    unmapped = [
        token
        for token in argv
        if token.startswith("/") and token not in host_paths.values() and token != UNIT_TIMEOUT
    ]
    assert unmapped == [], f"the unit names a host path this test does not map: {unmapped}"
    if argv[0] == UNIT_TIMEOUT and not Path(UNIT_TIMEOUT).exists():
        # No coreutils timeout on this host: run the capture unbounded.
        argv = argv[argv.index(sys.executable) :]
    return argv


def _unit_inventory_file(state_file: Path) -> str:
    """The unit's Environment=GOATFARM_RECOVERY_INVENTORY_FILE, mapped here."""
    [value] = [
        entry.split("=", 1)[1]
        for entry in _unit_values("Environment")
        if entry.startswith("GOATFARM_RECOVERY_INVENTORY_FILE=")
    ]
    # The backup must read exactly the file the capture writes.
    assert value == UNIT_STATE_FILE
    return str(state_file)


def _night(
    env: dict[str, str], config: Path, state_file: Path, destination: Path
) -> tuple[subprocess.CompletedProcess[str], subprocess.CompletedProcess[str]]:
    """One timer run of goatfarm-backup.service: ExecStartPre, then ExecStart.

    The capture's status is ignored exactly like systemd's leading '-'.
    """
    capture = subprocess.run(
        _unit_capture_command(config, state_file),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    run_env = env | {"GOATFARM_RECOVERY_INVENTORY_FILE": _unit_inventory_file(state_file)}
    return capture, _backup(destination, run_env)


def _bound_inventory(archive: Path) -> dict[str, Any]:
    return json_object(json.loads(archive.with_name(f"{archive.name}.recovery.json").read_text()))


def _freshness(
    directory: Path, env: dict[str, str], metric: Path
) -> tuple[subprocess.CompletedProcess[str], dict[str, float]]:
    result = subprocess.run(
        [
            sys.executable,
            str(FRESHNESS),
            str(directory),
            "--signer",
            SIGNER_A,
            "--textfile",
            str(metric),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    values: dict[str, float] = {}
    for line in metric.read_text().splitlines():
        if line and not line.startswith("#"):
            name, value = line.split()
            values[name] = float(value)
    return result, values


def _bind(
    source: Path,
    archive: Path,
    *,
    database_recovered_at: datetime,
    env: dict[str, str],
    confirm_no_screening_images: bool = True,
) -> Path:
    bound = archive.with_name(f"{archive.name}.recovery.json")
    arguments = [
        str(RECOVERY),
        "bind",
        "--inventory",
        str(source),
        "--output",
        str(bound),
        "--archive-name",
        archive.name,
        "--archive-sha256",
        hashlib.sha256(archive.read_bytes()).hexdigest(),
        "--database-recovered-at",
        database_recovered_at.isoformat(),
        "--signer",
        SIGNER_A,
        "--max-age-hours",
        "744",
    ]
    if confirm_no_screening_images:
        arguments.append("--confirm-no-screening-images")
    result = _python(*arguments, env=env)
    assert result.returncode == 0, result.stderr
    return bound


def _pin_archive_timestamp(mock_bin: Path) -> None:
    """Pin only the archive-name timestamp so runs sort in run order; every
    recovery timestamp stays real (the inventory checks its age)."""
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


def _existing_set(destination: Path, name: str, *, complete: bool) -> Path:
    archive = destination / name
    archive.write_bytes(f"retained {name}".encode())
    _write_checksum(archive)
    if complete:
        _write_recovery_inventory(
            archive.with_name(f"{archive.name}.recovery.json"), archive=archive
        )
    return archive


def _set_files(destination: Path) -> set[str]:
    return {path.name for path in destination.glob("goatfarm-*")}


# ---------------------------------------------------------------------------
# The finding's failure scenario, through the shipped unit's own command lines
# ---------------------------------------------------------------------------
def test_the_shipped_unit_makes_a_complete_backup_every_night_after_a_stale_capture(
    tmp_path: Path,
) -> None:
    """Monday's hand capture (the old README's flow) is 27 hours old by the
    next run. Before ops-04 that run, and every one after it, exited 2 before
    pg_dump. Now every timer run captures its own inventory first, so night
    after night a complete, bound, uploaded set is published."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_env(tmp_path, mock_bin)
    config = _write_config(tmp_path / "etc-goatfarm" / "recovery-inventory.toml")
    state = tmp_path / "var-lib-goatfarm-backup"
    state.mkdir(mode=0o700)
    state_file = state / "recovery-unbound.json"
    _write_recovery_inventory(state_file, age_hours=27, screening=False)
    destination = tmp_path / "backups"

    for night in range(1, 4):
        capture, backup = _night(env, config, state_file, destination)

        assert capture.returncode == 0, capture.stderr
        assert "photo screening not configured" in capture.stdout
        assert backup.returncode == 0, (night, backup.stderr)
        assert "DATABASE-ONLY" not in backup.stderr
        assert "backup complete" in backup.stdout
        archives = _archives(destination)
        assert len(archives) == night
        assert all("-dbonly" not in archive.name for archive in archives)

    log = _log_text(env)
    assert log.count('"tool": "pg_dump"') == 3
    for archive in _archives(destination):
        bound = _bound_inventory(archive)
        assert bound["screening_objects"] == NOT_CONFIGURED
        assert json_object(bound["database_artifact"])["name"] == archive.name
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        assert json_object(bound["database_artifact"])["sha256"] == digest
        remote = f"{S3_URI}/{archive.name}"
        assert remote in _uploads(env)
        assert f"{remote}.recovery.json" in _uploads(env)
    assert not _ephemeral_backup_state(destination)


def test_a_failed_capture_still_backs_up_the_database_alerts_and_then_recovers(
    tmp_path: Path,
) -> None:
    """A capture that fails (here an unedited placeholder) must never block
    the dump, and must never let the previous night's inventory be bound."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_env(tmp_path, mock_bin)
    config = _write_config(tmp_path / "etc-goatfarm" / "recovery-inventory.toml")
    good_config = config.read_text()
    state = tmp_path / "var-lib-goatfarm-backup"
    state.mkdir(mode=0o700)
    state_file = state / "recovery-unbound.json"
    destination = tmp_path / "backups"

    capture, backup = _night(env, config, state_file, destination)
    assert (capture.returncode, backup.returncode) == (0, 0), backup.stderr
    # Last night's inventory is fresh and valid; tonight's capture fails.
    assert state_file.is_file()
    config.write_text(good_config.replace("escrow-jwt_private-2026-11", "escrow-REPLACE"))

    capture, backup = _night(env, config, state_file, destination)

    assert capture.returncode == 2
    [error_line] = capture.stderr.strip().splitlines()
    assert "placeholder REPLACE" in error_line
    assert not state_file.exists(), "a failed capture must not leave yesterday's inventory"
    assert backup.returncode == 4, backup.stderr
    assert f"no recovery inventory at {state_file}" in backup.stderr
    [database_only] = [path for path in _archives(destination) if "-dbonly" in path.name]
    assert database_only.name.endswith("-dbonly.dump.gpg")
    assert not database_only.with_name(f"{database_only.name}.recovery.json").exists()
    digest = hashlib.sha256(database_only.read_bytes()).hexdigest()
    sidecar = database_only.with_name(f"{database_only.name}.sha256")
    assert sidecar.read_text() == f"{digest}  {database_only.name}\n"
    [summary] = [line for line in backup.stderr.splitlines() if "DATABASE-ONLY BACKUP" in line]
    assert database_only.name in summary
    remote = f"{S3_URI}/{database_only.name}"
    assert _uploads(env)[-2:] == [f"{remote}.sha256", remote]
    assert f"{remote}.recovery.json" not in _uploads(env)

    config.write_text(good_config)
    capture, backup = _night(env, config, state_file, destination)
    assert (capture.returncode, backup.returncode) == (0, 0), backup.stderr

    archives = _archives(destination)
    assert len(archives) == 3
    assert sum("-dbonly" in archive.name for archive in archives) == 1
    result, metric = _freshness(destination, env, tmp_path / "metrics" / "backup.prom")
    assert result.returncode == 0, result.stderr
    assert metric["goatfarm_backup_fresh"] == 1
    assert metric["goatfarm_backup_invalid_sets"] == 0
    assert metric["goatfarm_backup_database_only_sets"] == 1


# ---------------------------------------------------------------------------
# A farm that uses photo screening: the configured capture, bound end to end
# ---------------------------------------------------------------------------
class _ScreeningBucket:
    """A real boto3 S3 client answered by a botocore Stubber."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import boto3
        from botocore.stub import Stubber

        self.client = boto3.client(
            "s3",
            region_name="ap-south-1",
            aws_access_key_id="fixture-read-only",
            aws_secret_access_key="fixture-read-only",
        )
        self.stubber = Stubber(self.client)
        self.client_settings: list[dict[str, object]] = []

        def factory(**settings: object) -> object:
            self.client_settings.append(settings)
            return self.client

        monkeypatch.setattr(recovery_inventory, "_screening_s3_client", factory)

    def versioning(self, status: str | None) -> None:
        response: dict[str, str] = {} if status is None else {"Status": status}
        self.stubber.add_response("get_bucket_versioning", response, {"Bucket": SCREENING_BUCKET})

    def listing(self, prefix: str, versions: list[dict[str, object]]) -> None:
        from botocore.stub import ANY

        self.stubber.add_response(
            "list_object_versions",
            {"IsTruncated": False, "Versions": versions},
            {"Bucket": SCREENING_BUCKET, "Prefix": prefix, "MaxKeys": ANY},
        )

    def activate(self) -> None:
        self.stubber.activate()


def _object_version(key: str, version_id: str, *, latest: bool) -> dict[str, object]:
    return {
        "Key": key,
        "VersionId": version_id,
        "IsLatest": latest,
        "LastModified": datetime(2026, 12, 1, 6, 30, tzinfo=UTC),
        "ETag": f'"{version_id}"',
        "Size": 2048,
    }


def test_a_screening_farm_binds_its_object_manifest_and_the_listing_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With screening configured, the bound set carries the manifest capture
    wrote, and its whole-system recovery point is the (earlier) listing time,
    not the dump time. No database screening check is needed."""
    monkeypatch.setenv("GOATFARM_S3_SECRET_ACCESS_KEY", "never-written-anywhere-7c1f")
    bucket = _ScreeningBucket(monkeypatch)
    bucket.versioning("Enabled")
    bucket.listing(
        "raw/",
        [
            _object_version("raw/3/2026-12-01/BREEDING/doe-17.jpg", "v2", latest=True),
            _object_version("raw/3/2026-12-01/BREEDING/doe-17.jpg", "v1", latest=False),
        ],
    )
    bucket.listing(
        "screening/",
        [_object_version("screening/3/2026-12-01/v2/images/9/ab.jpg", "null", latest=True)],
    )
    bucket.activate()
    config = _write_config(tmp_path / "recovery-inventory.toml", screening=True)
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    state_file = state / "recovery-unbound.json"

    captured = recovery_inventory.capture_auto(config, state_file, replace=True, max_age_hours=26)

    bucket.stubber.assert_no_pending_responses()
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_env(tmp_path, mock_bin)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(state_file)
    destination = tmp_path / "backups"
    result = _backup(destination, env)

    assert result.returncode == 0, result.stderr
    assert _calls(env, "psql") == []
    archive = _single_archive(destination)
    assert "-dbonly" not in archive.name
    bound = _bound_inventory(archive)
    objects = json_object(bound["screening_objects"])
    assert objects == captured["screening_objects"]
    manifest = json_object(objects["manifest"])
    written = state / "screening-manifests" / json_string(manifest["name"])
    assert hashlib.sha256(written.read_bytes()).hexdigest() == manifest["sha256"]
    header, *entries = json_objects([json.loads(line) for line in written.read_text().splitlines()])
    assert header["objects"] == 2
    assert [(entry["key"], entry["version_id"]) for entry in entries] == [
        ("raw/3/2026-12-01/BREEDING/doe-17.jpg", "v2"),
        ("screening/3/2026-12-01/v2/images/9/ab.jpg", "null"),
    ]
    for path in (state_file, written, archive.with_name(f"{archive.name}.recovery.json")):
        assert "never-written-anywhere-7c1f" not in path.read_text()

    listed_at = datetime.fromisoformat(json_string(objects["recovered_at"]))
    dumped_at = datetime.fromisoformat(
        json_string(json_object(bound["database_artifact"])["recovered_at"]).replace("Z", "+00:00")
    )
    # The dump-start time is whole seconds; the listing came before it.
    assert listed_at < dumped_at + timedelta(seconds=1)
    fresh, metric = _freshness(destination, env, tmp_path / "metrics" / "backup.prom")
    assert fresh.returncode == 0, fresh.stderr
    assert metric["goatfarm_backup_recovery_timestamp_seconds"] == int(listed_at.timestamp())


def test_capture_auto_passes_the_configured_endpoint_and_region_else_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOATFARM_S3_ENDPOINT_URL", "https://minio.farm.example")
    monkeypatch.setenv("GOATFARM_S3_REGION", "ap-south-2")
    expected: list[tuple[str | None, str]] = []
    bucket = _ScreeningBucket(monkeypatch)
    for configured in (True, False):
        bucket.versioning("Enabled")
        bucket.listing("raw/", [])
        bucket.listing("screening/", [])
        if configured:
            expected.append(("https://s3.ap-south-1.amazonaws.com", "ap-south-1"))
        else:
            expected.append(("https://minio.farm.example", "ap-south-2"))
    bucket.activate()

    for index, configured in enumerate((True, False)):
        config = _write_config(
            tmp_path / f"config-{index}.toml",
            screening=True,
            endpoint_url="https://s3.ap-south-1.amazonaws.com" if configured else None,
            region="ap-south-1" if configured else None,
        )
        recovery_inventory.capture_auto(
            config, tmp_path / f"state-{index}" / "inventory.json", replace=True, max_age_hours=26
        )

    assert [
        (settings["endpoint_url"], settings["region"]) for settings in bucket.client_settings
    ] == expected


def test_capture_auto_s3_listing_failure_leaves_no_inventory_and_no_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A credential without s3:ListBucketVersions fails the capture in one
    line, and the previous night's inventory is gone, so the backup goes
    database-only instead of binding a stale object recovery point."""
    bucket = _ScreeningBucket(monkeypatch)
    bucket.versioning("Enabled")
    bucket.stubber.add_client_error(
        "list_object_versions",
        service_error_code="AccessDenied",
        service_message="Access Denied",
        http_status_code=403,
    )
    bucket.activate()
    config = _write_config(tmp_path / "recovery-inventory.toml", screening=True)
    state = tmp_path / "state"
    state.mkdir()
    state_file = state / "recovery-unbound.json"
    _write_recovery_inventory(state_file)

    with pytest.raises(recovery_inventory.InventoryError, match="cannot list screening bucket"):
        recovery_inventory.capture_auto(config, state_file, replace=True, max_age_hours=26)

    assert not state_file.exists()
    manifests = state / "screening-manifests"
    assert not manifests.exists() or not list(manifests.iterdir())
    assert not [path for path in state.iterdir() if path.name.startswith(".")]


def test_a_capture_stopped_by_the_unit_timeout_leaves_no_inventory_behind(
    tmp_path: Path,
) -> None:
    """The unit's `timeout` sends SIGTERM to a capture stuck on the object
    store. It must exit at once and leave neither the previous inventory nor
    a temporary file, so that night's backup is database-only, never bound to
    yesterday's inventory."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    request_seen = threading.Event()
    connections: list[socket.socket] = []

    def never_answer() -> None:
        with contextlib.suppress(OSError):
            connection, _address = server.accept()
            connections.append(connection)
            connection.recv(65536)
            request_seen.set()

    threading.Thread(target=never_answer, daemon=True).start()
    config = _write_config(
        tmp_path / "recovery-inventory.toml",
        screening=True,
        endpoint_url=f"http://127.0.0.1:{port}",
        region="us-east-1",
    )
    state = tmp_path / "state"
    state.mkdir()
    state_file = state / "recovery-unbound.json"
    _write_recovery_inventory(state_file)
    env = {
        name: value
        for name, value in os.environ.items()
        if name.lower() not in {"http_proxy", "https_proxy", "all_proxy"}
    } | {
        "GOATFARM_S3_ACCESS_KEY_ID": "fixture-read-only",
        "GOATFARM_S3_SECRET_ACCESS_KEY": "fixture-read-only",
        "AWS_EC2_METADATA_DISABLED": "true",
        "NO_PROXY": "127.0.0.1,localhost",
    }
    process = subprocess.Popen(
        [
            sys.executable,
            str(RECOVERY),
            "capture-auto",
            "--config",
            str(config),
            "--output",
            str(state_file),
            "--replace",
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert request_seen.wait(timeout=60), "the capture never reached the object store"
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        for connection in connections:
            connection.close()
        server.close()

    assert process.returncode == 128 + signal.SIGTERM
    assert not state_file.exists()
    assert not [path for path in state.rglob("*") if path.name.startswith(".")]
    manifests = state / "screening-manifests"
    assert not manifests.exists() or not list(manifests.iterdir())


def test_two_screening_captures_each_reference_their_own_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bucket = _ScreeningBucket(monkeypatch)
    for version in ("v1", "v2"):
        bucket.versioning("Enabled")
        bucket.listing("raw/", [_object_version("raw/3/2026-12-01/a.jpg", version, latest=True)])
        bucket.listing("screening/", [])
    bucket.activate()
    config = _write_config(tmp_path / "recovery-inventory.toml", screening=True)
    state_file = tmp_path / "state" / "recovery-unbound.json"

    first = recovery_inventory.capture_auto(config, state_file, replace=True, max_age_hours=26)
    second = recovery_inventory.capture_auto(config, state_file, replace=True, max_age_hours=26)

    first_manifest = json_object(json_object(first["screening_objects"])["manifest"])
    second_manifest = json_object(json_object(second["screening_objects"])["manifest"])
    assert first_manifest["name"] != second_manifest["name"]
    assert json.loads(state_file.read_text()) == second
    manifests = tmp_path / "state" / "screening-manifests"
    # Both are kept: manifests are pruned by age (35 days), never by count.
    assert {path.name for path in manifests.iterdir()} == {
        first_manifest["name"],
        second_manifest["name"],
    }
    latest = (manifests / json_string(second_manifest["name"])).read_text()
    assert '"version_id":"v2"' in latest


# ---------------------------------------------------------------------------
# A farm without photo screening: the not-configured inventory, real psql
# ---------------------------------------------------------------------------
def _real_psql_env(tmp_path: Path, inventory: Path) -> dict[str, str]:
    """Development backup against the migrated test database, with the real
    psql answering backup.sh's screening check (pg_dump/gpg stay mocked)."""
    mock_bin = _install_mock_tools(tmp_path)
    (mock_bin / "psql").unlink()
    env = _base_env(tmp_path, mock_bin)
    real_psql = shutil.which("psql", path=env["PATH"])
    if real_psql is None:
        pytest.skip("psql is not installed")
    assert Path(real_psql).parent != mock_bin
    env.update(
        {
            "GOATFARM_DATABASE_URL": TEST_URL,
            "GOATFARM_BACKUP_GPG_RECIPIENT": SIGNER_B,
            "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT": SIGNER_A,
            "GOATFARM_RECOVERY_INVENTORY_FILE": str(inventory),
        }
    )
    return env


def _not_configured_inventory(tmp_path: Path) -> Path:
    config = _write_config(tmp_path / "recovery-inventory.toml")
    output = tmp_path / "state" / "recovery-unbound.json"
    recovery_inventory.capture_auto(config, output, replace=True, max_age_hours=26)
    return output


def test_real_psql_finds_no_screening_photos_in_the_migrated_schema(tmp_path: Path) -> None:
    """The check's exact SQL runs against the real head schema as written
    (public.screening_images exists, real psql output parses as 'f')."""
    env = _real_psql_env(tmp_path, _not_configured_inventory(tmp_path))
    destination = tmp_path / "backups"

    result = _backup(destination, env)

    assert result.returncode == 0, result.stderr
    archive = _single_archive(destination)
    assert "-dbonly" not in archive.name
    assert _bound_inventory(archive)["screening_objects"] == NOT_CONFIGURED


async def test_real_psql_sees_one_pending_screening_upload_and_keeps_the_set_database_only(
    client: httpx.AsyncClient, tmp_path: Path
) -> None:
    """One registered photo upload on any farm in the database means the
    not-configured inventory would under-describe it: database-only, exit 4."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                s3_bucket=SCREENING_BUCKET,
                s3_key=f"raw/{farm_id}/2026-12-01/BREEDING/doe-17.jpg",
                status="PENDING",
            )
        )
        await db.commit()
    env = _real_psql_env(tmp_path, _not_configured_inventory(tmp_path))
    destination = tmp_path / "backups"

    result = await asyncio.to_thread(_backup, destination, env)

    assert result.returncode == 4, result.stderr
    assert "screening_images has rows" in result.stderr
    archive = _single_archive(destination)
    assert archive.name.endswith("-dbonly.dump.gpg")
    assert not list(destination.glob("*.recovery.json"))


# ---------------------------------------------------------------------------
# backup.sh: what still counts as a complete set, and what never does
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("age_hours", "max_age_hours", "complete"),
    [(25.5, None, True), (26.5, None, False), (30.0, "48", True)],
    ids=["just-inside-26h", "just-past-26h", "operator-raised-limit"],
)
def test_the_inventory_age_limit_decides_complete_or_database_only(
    tmp_path: Path, age_hours: float, max_age_hours: str | None, complete: bool
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, age_hours=age_hours)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(source)
    if max_age_hours is not None:
        env["GOATFARM_RECOVERY_INVENTORY_MAX_AGE_HOURS"] = max_age_hours
    destination = tmp_path / "backups"

    result = _backup(destination, env)

    archive = _single_archive(destination)
    assert _log_text(env).count('"tool": "pg_dump"') == 1
    if complete:
        assert result.returncode == 0, result.stderr
        assert "-dbonly" not in archive.name
        assert archive.with_name(f"{archive.name}.recovery.json").is_file()
    else:
        assert result.returncode == 4, result.stderr
        assert "older than the 26-hour limit" in result.stderr
        assert archive.name.endswith("-dbonly.dump.gpg")


def _inventory_case(tmp_path: Path, case: str) -> str:
    source = tmp_path / "state" / "recovery-unbound.json"
    source.parent.mkdir(parents=True, exist_ok=True)
    if case == "already-bound":
        bound_to = tmp_path / "other.dump.gpg"
        bound_to.write_bytes(b"another archive")
        _write_recovery_inventory(source, archive=bound_to)
    elif case == "future":
        _write_recovery_inventory(source, age_hours=-2)
    elif case == "directory":
        source.mkdir()
    elif case == "fifo":
        os.mkfifo(source)
    elif case == "empty-path":
        return ""
    elif case == "unreadable":
        _write_recovery_inventory(source)
        source.chmod(0)
    elif case == "validator-crash":
        source.write_text("[" * 200_000 + "]" * 200_000)
    elif case == "bad-not-configured":
        _write_recovery_inventory(source, screening=False)
        payload = json_object(json.loads(source.read_text()))
        payload["screening_objects"] = {"status": "not_configured", "bucket": "placeholder"}
        source.write_text(json.dumps(payload))
    return str(source)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("already-bound", "must not already be database-bound"),
        ("future", "in the future"),
        ("directory", "does not name a regular, non-symlink file"),
        ("fifo", "does not name a regular, non-symlink file"),
        ("empty-path", "GOATFARM_RECOVERY_INVENTORY_FILE is not set"),
        ("unreadable", "cannot read"),
        ("validator-crash", "RecursionError"),
        ("bad-not-configured", "must carry no other fields"),
    ],
    ids=[
        "already-bound",
        "future",
        "directory",
        "fifo",
        "empty-path",
        "unreadable",
        "validator-crash",
        "bad-not-configured",
    ],
)
def test_every_unusable_inventory_still_dumps_and_names_its_reason_on_one_line(
    tmp_path: Path, case: str, reason: str
) -> None:
    if case == "unreadable" and os.geteuid() == 0:
        pytest.skip("root reads a mode-0000 file")
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_env(tmp_path, mock_bin)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = _inventory_case(tmp_path, case)
    destination = tmp_path / "backups"

    result = _backup(destination, env)

    assert result.returncode == 4, result.stderr
    archive = _single_archive(destination)
    assert archive.name.endswith("-dbonly.dump.gpg")
    assert not list(destination.glob("*.recovery.json"))
    # The journal's summary line names the reason, on one line.
    [summary] = [line for line in result.stderr.splitlines() if "DATABASE-ONLY BACKUP" in line]
    assert reason in summary
    assert _uploads(env) == [f"{S3_URI}/{archive.name}.sha256", f"{S3_URI}/{archive.name}"]
    assert not _ephemeral_backup_state(destination)


def test_an_inventory_replaced_while_the_dump_runs_never_changes_what_is_bound(
    tmp_path: Path,
) -> None:
    """The next capture (or an operator) may rewrite the state file while
    pg_dump runs. The set must bind the inventory this run validated."""
    mock_bin = _install_mock_tools(tmp_path)
    racing_dump = (mock_bin / "pg_dump").read_text() + (
        '\nPath(os.environ["MOCK_REPLACE_INVENTORY"]).write_text("{replaced mid-run")\n'
    )
    _write_executable(mock_bin / "pg_dump", racing_dump)
    env = _production_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, age_hours=1)
    validated = json_object(json.loads(source.read_text()))
    env.update(
        {"GOATFARM_RECOVERY_INVENTORY_FILE": str(source), "MOCK_REPLACE_INVENTORY": str(source)}
    )
    destination = tmp_path / "backups"

    result = _backup(destination, env)

    assert result.returncode == 0, result.stderr
    assert source.read_text() == "{replaced mid-run"
    archive = _single_archive(destination)
    assert "-dbonly" not in archive.name
    bound = _bound_inventory(archive)
    assert bound["generated_at"] == validated["generated_at"]
    assert bound["key_material"] == validated["key_material"]
    assert bound["screening_objects"] == validated["screening_objects"]


def test_an_unexpected_screening_check_answer_keeps_the_set_database_only(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, screening=False)
    env.update({"GOATFARM_RECOVERY_INVENTORY_FILE": str(source), "MOCK_SCREENING_IMAGES": "1"})
    destination = tmp_path / "backups"

    result = _backup(destination, env)

    assert result.returncode == 4, result.stderr
    assert "unexpected answer" in result.stderr
    assert _single_archive(destination).name.endswith("-dbonly.dump.gpg")


def test_a_configured_inventory_never_needs_a_database_screening_check(tmp_path: Path) -> None:
    """A screening farm's backup host need not even have psql."""
    mock_bin = _install_mock_tools(tmp_path)
    _write_executable(
        mock_bin / "psql",
        "#!/usr/bin/env bash\necho 'psql: command not found' >&2\nexit 127\n",
    )
    env = _production_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(source)
    destination = tmp_path / "backups"

    result = _backup(destination, env)

    assert result.returncode == 0, result.stderr
    archive = _single_archive(destination)
    assert "-dbonly" not in archive.name
    assert archive.with_name(f"{archive.name}.recovery.json").is_file()


def test_a_development_backup_without_an_inventory_is_unchanged(tmp_path: Path) -> None:
    """Outside production with no inventory supplied nothing is database-only:
    a plain complete set exactly as before ops-04."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env.pop("GOATFARM_RECOVERY_INVENTORY_FILE", None)
    destination = tmp_path / "backups"

    result = _backup(destination, env)

    assert result.returncode == 0, result.stderr
    archive = _single_archive(destination)
    assert archive.name.endswith(".dump")
    assert "-dbonly" not in archive.name
    assert not list(destination.glob("*.recovery.json"))
    assert _calls(env, "psql") == []
    assert "Recovery inventory problem" not in result.stderr
    assert "backup complete" in result.stdout


@pytest.mark.parametrize("tool", ["pg_dump", "gpg"])
def test_a_child_failing_with_status_4_on_a_database_only_run_never_reads_as_published(
    tmp_path: Path, tool: str
) -> None:
    """Exit 4 means 'a database-only set was published'. A dump or encryption
    that itself fails with status 4 publishes nothing and must say 1."""
    mock_bin = _install_mock_tools(tmp_path)
    _write_executable(mock_bin / tool, "#!/usr/bin/env bash\nexit 4\n")
    env = _production_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, age_hours=27)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(source)
    destination = tmp_path / "backups"

    result = _backup(destination, env)

    assert result.returncode == 1, result.stderr
    assert "DATABASE-ONLY BACKUP" not in result.stderr
    assert _set_files(destination) == set()
    assert _uploads(env) == []
    assert not _ephemeral_backup_state(destination)


def test_a_database_only_set_whose_upload_fails_keeps_its_local_copy(tmp_path: Path) -> None:
    """The local database-only copy stays; the run fails with the upload's
    own status, and the half-uploaded checksum is removed off-site."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, age_hours=27)
    env.update({"GOATFARM_RECOVERY_INVENTORY_FILE": str(source), "MOCK_AWS_FAIL_ARCHIVE": "1"})
    destination = tmp_path / "backups"

    result = _backup(destination, env)

    assert result.returncode == 5, result.stderr
    archive = _single_archive(destination)
    assert archive.name.endswith("-dbonly.dump.gpg")
    assert archive.with_name(f"{archive.name}.sha256").is_file()
    removed = [argv[-1] for argv in _calls(env, "aws") if "rm" in argv]
    assert removed == [f"{S3_URI}/{archive.name}.sha256"]


# ---------------------------------------------------------------------------
# Pruning: database-only nights never cost the last complete set
# ---------------------------------------------------------------------------
def test_a_run_of_database_only_nights_prunes_down_to_the_newest_complete_set(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    _pin_archive_timestamp(mock_bin)
    env = _production_env(tmp_path, mock_bin, s3=False)
    env["GOATFARM_BACKUP_KEEP"] = "2"
    destination = tmp_path / "backups"
    destination.mkdir(mode=0o700)
    older_complete = _existing_set(
        destination, "goatfarm-2026-12-01T02-17-00Z-aaaaaaaaaaaa.dump.gpg", complete=True
    )
    newest_complete = _existing_set(
        destination, "goatfarm-2026-12-02T02-17-00Z-bbbbbbbbbbbb.dump.gpg", complete=True
    )
    first_database_only = _existing_set(
        destination, "goatfarm-2026-12-03T02-17-00Z-cccccccccccc-dbonly.dump.gpg", complete=False
    )
    second_database_only = _existing_set(
        destination, "goatfarm-2026-12-04T02-17-00Z-dddddddddddd-dbonly.dump.gpg", complete=False
    )
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, age_hours=27)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(source)

    env["MOCK_BACKUP_TIMESTAMP"] = "2026-12-05T02-17-00Z"
    assert _backup(destination, env).returncode == 4
    env["MOCK_BACKUP_TIMESTAMP"] = "2026-12-06T02-17-00Z"
    assert _backup(destination, env).returncode == 4

    names = [archive.name for archive in _archives(destination)]
    assert names[0] == newest_complete.name
    assert [name[:29] for name in names[1:]] == [
        "goatfarm-2026-12-05T02-17-00Z",
        "goatfarm-2026-12-06T02-17-00Z",
    ]
    assert all(name.endswith("-dbonly.dump.gpg") for name in names[1:])
    # The protected set keeps every sidecar; pruned sets leave none behind.
    assert newest_complete.with_name(f"{newest_complete.name}.recovery.json").is_file()
    assert newest_complete.with_name(f"{newest_complete.name}.sha256").is_file()
    for pruned in (older_complete, first_database_only, second_database_only):
        assert not [path for path in destination.iterdir() if path.name.startswith(pruned.name)]


def test_a_database_only_name_with_a_planted_sidecar_is_never_kept_as_complete(
    tmp_path: Path,
) -> None:
    """Only a set backup.sh could have bound is protected from pruning; a
    -dbonly archive someone gave a .recovery.json is not that set."""
    mock_bin = _install_mock_tools(tmp_path)
    _pin_archive_timestamp(mock_bin)
    env = _production_env(tmp_path, mock_bin, s3=False)
    env["GOATFARM_BACKUP_KEEP"] = "1"
    destination = tmp_path / "backups"
    destination.mkdir(mode=0o700)
    complete = _existing_set(
        destination, "goatfarm-2026-12-01T02-17-00Z-aaaaaaaaaaaa.dump.gpg", complete=True
    )
    planted = _existing_set(
        destination, "goatfarm-2026-12-02T02-17-00Z-bbbbbbbbbbbb-dbonly.dump.gpg", complete=True
    )
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, age_hours=27)
    env.update(
        {
            "GOATFARM_RECOVERY_INVENTORY_FILE": str(source),
            "MOCK_BACKUP_TIMESTAMP": "2026-12-03T02-17-00Z",
        }
    )

    result = _backup(destination, env)

    assert result.returncode == 4, result.stderr
    names = {archive.name for archive in _archives(destination)}
    assert complete.name in names
    assert planted.name not in names
    assert not [path for path in destination.iterdir() if path.name.startswith(planted.name)]


# ---------------------------------------------------------------------------
# Freshness: a database-only set is never a whole-system recovery point
# ---------------------------------------------------------------------------
def test_freshness_goes_red_when_the_only_new_sets_are_database_only(tmp_path: Path) -> None:
    """GoatFarmBackupMissingOrStale must follow once the last complete set is
    older than 26 hours, however many database-only copies are newer."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    config = _write_config(tmp_path / "recovery-inventory.toml")
    source = tmp_path / "state" / "recovery-unbound.json"
    recovery_inventory.capture_auto(config, source, replace=True, max_age_hours=26)
    destination = tmp_path / "backups"
    destination.mkdir()
    complete = destination / "goatfarm-2026-12-10T02-17-00Z-aaaaaaaaaaaa.dump.gpg"
    complete.write_bytes(b"complete set from a day and a half ago")
    _write_checksum(complete)
    recovered_at = (datetime.now(UTC) - timedelta(hours=30)).replace(microsecond=0)
    _bind(source, complete, database_recovered_at=recovered_at, env=env)
    for night in ("2026-12-11T02-17-00Z", "2026-12-12T02-17-00Z"):
        database_only = destination / f"goatfarm-{night}-bbbbbbbbbbbb-dbonly.dump.gpg"
        database_only.write_bytes(f"database copy {night}".encode())
        _write_checksum(database_only)

    result, metric = _freshness(destination, env, tmp_path / "metrics" / "backup.prom")

    assert result.returncode == 2
    assert re.search(r"is 30\.\dh old; policy is 26h", result.stderr), result.stderr
    assert metric["goatfarm_backup_fresh"] == 0
    assert metric["goatfarm_backup_invalid_sets"] == 0
    assert metric["goatfarm_backup_database_only_sets"] == 2
    assert metric["goatfarm_backup_recovery_timestamp_seconds"] == int(recovered_at.timestamp())


def test_a_database_only_archive_with_a_signed_sidecar_is_never_counted_fresh(
    tmp_path: Path,
) -> None:
    """restore.sh refuses such a set, so the monitor must not call it a
    recovery point either."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    config = _write_config(tmp_path / "recovery-inventory.toml")
    source = tmp_path / "state" / "recovery-unbound.json"
    recovery_inventory.capture_auto(config, source, replace=True, max_age_hours=26)
    destination = tmp_path / "backups"
    destination.mkdir()
    archive = destination / "goatfarm-2026-12-12T02-17-00Z-abcdefabcdef-dbonly.dump.gpg"
    archive.write_bytes(b"database-only copy")
    _write_checksum(archive)
    _bind(source, archive, database_recovered_at=datetime.now(UTC), env=env)

    result, metric = _freshness(destination, env, tmp_path / "metrics" / "backup.prom")

    assert result.returncode == 2
    assert "is absent" in result.stderr
    assert metric["goatfarm_backup_fresh"] == 0


def test_freshness_counts_plain_and_encrypted_database_only_sets_but_not_links(
    tmp_path: Path,
) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    destination = tmp_path / "backups"
    destination.mkdir()
    for name in (
        "goatfarm-2026-12-10T02-17-00Z-aaaaaaaaaaaa-dbonly.dump",
        "goatfarm-2026-12-11T02-17-00Z-bbbbbbbbbbbb-dbonly.dump.gpg",
    ):
        (destination / name).write_bytes(b"database copy")
        _write_checksum(destination / name)
    elsewhere = tmp_path / "elsewhere.dump.gpg"
    elsewhere.write_bytes(b"not here")
    (destination / "goatfarm-2026-12-12T02-17-00Z-cccccccccccc-dbonly.dump.gpg").symlink_to(
        elsewhere
    )

    _result, metric = _freshness(destination, env, tmp_path / "metrics" / "backup.prom")

    assert metric["goatfarm_backup_database_only_sets"] == 2


# ---------------------------------------------------------------------------
# restore.sh: sets backup.sh produced, restored the way an operator would
# ---------------------------------------------------------------------------
def _restore_env(tmp_path: Path, *, production: bool = True) -> dict[str, str]:
    mock_bin = tmp_path / "mock-bin"
    if not mock_bin.exists():
        mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    env["GOATFARM_RESTORE_GPG_SIGNER_FINGERPRINT"] = SIGNER_A
    if production:
        env.update({"GOATFARM_ENVIRONMENT": "production", "GOATFARM_DB_SSLMODE": "verify-full"})
    return env


def test_production_restores_the_complete_not_configured_set_backup_made(
    tmp_path: Path,
) -> None:
    """validate, bind and verify all accept the not-configured shape: the set
    a farm without photo screening publishes restores in production with no
    override and no database-only warning."""
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_env(tmp_path, mock_bin)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(_not_configured_inventory(tmp_path))
    destination = tmp_path / "backups"
    assert _backup(destination, env).returncode == 0
    archive = _single_archive(destination)
    Path(env["MOCK_LOG"]).unlink()

    result = _run_restore(archive, _restore_env(tmp_path))

    assert result.returncode == 0, result.stderr
    assert "Restore complete" in result.stdout
    assert "database-only" not in result.stderr


def test_production_restore_of_the_database_only_set_backup_made(tmp_path: Path) -> None:
    mock_bin = _install_mock_tools(tmp_path)
    env = _production_env(tmp_path, mock_bin)
    source = tmp_path / "state" / "recovery-unbound.json"
    _write_recovery_inventory(source, age_hours=27)
    env["GOATFARM_RECOVERY_INVENTORY_FILE"] = str(source)
    destination = tmp_path / "backups"
    assert _backup(destination, env).returncode == 4
    archive = _single_archive(destination)
    Path(env["MOCK_LOG"]).unlink()
    restore_env = _restore_env(tmp_path)

    refused = _run_restore(archive, restore_env)

    assert refused.returncode == 2
    assert "GOATFARM_RESTORE_ALLOW_DATABASE_ONLY=true" in refused.stderr
    assert _log_text(restore_env) == ""
    restore_env["GOATFARM_RESTORE_ALLOW_DATABASE_ONLY"] = "true"

    restored = _run_restore(archive, restore_env)

    assert restored.returncode == 0, restored.stderr
    assert "Restore complete" in restored.stdout
    # Warned before it touched the database and again at the end.
    assert restored.stderr.count("WARNING: database-only restore") == 2
    log = _log_text(restore_env)
    assert '"--decrypt"' in log


def test_the_override_never_admits_a_plaintext_database_only_archive_in_production(
    tmp_path: Path,
) -> None:
    env = _restore_env(tmp_path)
    env["GOATFARM_RESTORE_ALLOW_DATABASE_ONLY"] = "true"
    archive = tmp_path / "goatfarm-2026-12-12T02-17-00Z-abcdefabcdef-dbonly.dump"
    archive.write_bytes(b"plaintext database-only archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "require an authenticated GPG backup" in result.stderr
    assert _log_text(env) == ""


def test_production_refuses_a_database_only_archive_when_the_override_says_false(
    tmp_path: Path,
) -> None:
    env = _restore_env(tmp_path)
    env["GOATFARM_RESTORE_ALLOW_DATABASE_ONLY"] = "false"
    archive = tmp_path / "goatfarm-2026-12-12T02-17-00Z-abcdefabcdef-dbonly.dump.gpg"
    archive.write_bytes(b"signed and encrypted database-only archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "is a database-only backup" in result.stderr
    assert _log_text(env) == ""


def test_outside_production_a_database_only_archive_restores_with_a_warning(
    tmp_path: Path,
) -> None:
    env = _restore_env(tmp_path, production=False)
    archive = tmp_path / "goatfarm-2026-12-12T02-17-00Z-abcdefabcdef-dbonly.dump.gpg"
    archive.write_bytes(b"signed and encrypted database-only archive")
    _write_checksum(archive)

    result = _run_restore(archive, env)

    assert result.returncode == 0, result.stderr
    assert "WARNING: database-only restore" in result.stderr


def test_a_database_only_archive_whose_checksum_names_another_archive_is_refused(
    tmp_path: Path,
) -> None:
    """Renaming a set to (or from) -dbonly breaks its checksum record."""
    env = _restore_env(tmp_path)
    env["GOATFARM_RESTORE_ALLOW_DATABASE_ONLY"] = "true"
    archive = tmp_path / "goatfarm-2026-12-12T02-17-00Z-abcdefabcdef-dbonly.dump.gpg"
    archive.write_bytes(b"renamed complete archive")
    _write_checksum(archive, recorded_name="goatfarm-2026-12-12T02-17-00Z-abcdefabcdef.dump.gpg")

    result = _run_restore(archive, env)

    assert result.returncode == 2
    assert "checksum record does not name" in result.stderr
    assert '"tool": "psql"' not in _log_text(env)


# ---------------------------------------------------------------------------
# capture-auto: the CLI the unit runs, and its config
# ---------------------------------------------------------------------------
def test_capture_auto_and_the_manual_capture_agree_on_key_identities(tmp_path: Path) -> None:
    """Switching from the old one-off capture to capture-auto must not change
    any key-ring identity a farm's restore drill compares against."""
    bundle = tmp_path / "database-ca-bundle.json"
    bundle.write_text('{"ca": "-----BEGIN CERTIFICATE----- private bytes"}\n')
    config = _write_config(tmp_path / "recovery-inventory.toml", database_ca_file=bundle)
    auto_output = tmp_path / "auto" / "recovery-unbound.json"
    recovery_inventory.capture_auto(config, auto_output, replace=True, max_age_hours=26)
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text('{"key":"raw/1/a.jpg"}\n')
    manual_output = tmp_path / "manual" / "recovery-unbound.json"
    command = [
        str(RECOVERY),
        "capture",
        "--output",
        str(manual_output),
        "--object-bucket",
        SCREENING_BUCKET,
        "--object-prefix",
        "raw/",
        "--object-recovery-point",
        "replica-snapshot",
        "--object-recovered-at",
        datetime.now(UTC).isoformat(),
        "--object-restore-receipt",
        "drill",
        "--object-manifest",
        str(manifest),
        "--key-file",
        f"database_ca={bundle}",
    ]
    for name in KEY_MATERIAL:
        if name != "database_ca":
            command += ["--identity", f"{name}=secret-manager://goatfarm/{name}?version=7"]
        command += ["--escrow-receipt", f"{name}=escrow-{name}-2026-11"]

    manual = _python(*command)

    assert manual.returncode == 0, manual.stderr
    auto = json_object(json.loads(auto_output.read_text()))
    manual_inventory = json_object(json.loads(manual_output.read_text()))
    assert auto["key_material"] == manual_inventory["key_material"]
    assert json_object(auto["key_material"])["database_ca"] == {
        "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
        "escrow_receipt": "escrow-database_ca-2026-11",
    }
    assert "private bytes" not in auto_output.read_text()
    assert "secret-manager://" not in auto_output.read_text()


def test_capture_auto_inventory_is_private_whatever_the_umask(tmp_path: Path) -> None:
    config = _write_config(tmp_path / "recovery-inventory.toml")
    state = tmp_path / "state"
    state.mkdir()
    output = state / "recovery-unbound.json"
    command = shlex.join(
        [
            sys.executable,
            str(RECOVERY),
            "capture-auto",
            "--config",
            str(config),
            "--output",
            str(output),
            "--replace",
        ]
    )

    result = subprocess.run(
        ["bash", "-c", f"umask 000 && exec {command}"],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    assert output.stat().st_mode & 0o777 == 0o600
    assert json_object(json.loads(output.read_text()))["screening_objects"] == NOT_CONFIGURED


def test_capture_auto_replace_unlinks_a_symlinked_output_but_never_its_target(
    tmp_path: Path,
) -> None:
    config = _write_config(tmp_path / "recovery-inventory.toml")
    target = tmp_path / "operator-notes.txt"
    target.write_text("do not touch\n")
    output = tmp_path / "state" / "recovery-unbound.json"
    output.parent.mkdir()
    output.symlink_to(target)

    result = _python(
        str(RECOVERY), "capture-auto", "--config", str(config), "--output", str(output), "--replace"
    )

    assert result.returncode == 0, result.stderr
    assert target.read_text() == "do not touch\n"
    assert not output.is_symlink()
    assert json_object(json.loads(output.read_text()))["screening_objects"] == NOT_CONFIGURED


def test_capture_auto_prunes_only_its_own_expired_manifests(tmp_path: Path) -> None:
    """A farm that switches screening off keeps its manifests until they age
    out; files the tool did not write, and links, are never removed."""
    config = _write_config(tmp_path / "recovery-inventory.toml", keep_days=7)
    state = tmp_path / "state"
    manifests = state / "screening-manifests"
    manifests.mkdir(parents=True)
    now = datetime.now(UTC)

    def manifest_name(age: timedelta, token: str) -> str:
        return f"screening-objects-{now - age:%Y%m%dT%H%M%SZ}-{token}.jsonl"

    expired = manifests / manifest_name(timedelta(days=10), "0000000a")
    recent = manifests / manifest_name(timedelta(days=3), "0000000b")
    foreign = manifests / "operator-notes.txt"
    for path in (expired, recent, foreign):
        path.write_text("{}\n")
    link_target = tmp_path / "kept-elsewhere.jsonl"
    link_target.write_text("{}\n")
    expired_link = manifests / manifest_name(timedelta(days=20), "0000000c")
    expired_link.symlink_to(link_target)

    recovery_inventory.capture_auto(
        config, state / "recovery-unbound.json", replace=True, max_age_hours=26
    )

    assert not expired.exists()
    assert recent.exists()
    assert foreign.exists()
    assert expired_link.is_symlink()
    assert link_target.read_text() == "{}\n"


def test_capture_auto_refuses_a_non_positive_age_limit(tmp_path: Path) -> None:
    config = _write_config(tmp_path / "recovery-inventory.toml")
    output = tmp_path / "recovery-unbound.json"

    result = _python(
        str(RECOVERY),
        "capture-auto",
        "--config",
        str(config),
        "--output",
        str(output),
        "--max-age-hours",
        "0",
    )

    assert result.returncode == 2
    assert "must be positive" in result.stderr
    assert not output.exists()


def test_the_example_says_how_a_farm_without_screening_fills_it_and_that_works(
    tmp_path: Path,
) -> None:
    """Follow the example's own comment for a farm without photo screening:
    [screening_objects] with only configured = false."""
    example = EXAMPLE_CONFIG.read_text()
    assert "configured = false" in example
    without_screening, replaced = re.subn(
        r"(?ms)^configured = true$.*?(?=^\[key_material\.)",
        "configured = false\n\n",
        example,
    )
    assert replaced == 1
    filled = tmp_path / "recovery-inventory.toml"
    filled.write_text(without_screening.replace("REPLACE", "v7"))

    loaded = recovery_inventory.load_capture_config(filled)
    output = tmp_path / "state" / "recovery-unbound.json"
    inventory = recovery_inventory.capture_auto(filled, output, replace=True, max_age_hours=26)

    assert loaded.screening is None
    assert inventory["screening_objects"] == NOT_CONFIGURED


def test_the_restore_override_is_tolerated_by_the_api_unknown_variable_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOATFARM_RESTORE_ALLOW_DATABASE_ONLY", "true")
    monkeypatch.setenv("GOATFARM_RESTORE_ALLOW_DATABASE_ONLY_X", "true")

    unknown = unknown_goatfarm_env_vars(frozenset(Settings.model_fields))

    assert "GOATFARM_RESTORE_ALLOW_DATABASE_ONLY" not in unknown
    assert "GOATFARM_RESTORE_ALLOW_DATABASE_ONLY_X" in unknown
