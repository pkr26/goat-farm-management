"""Isolated evidence for database/deployment/recovery hardening.

These tests never connect to PostgreSQL, object storage, GitHub, or a container
registry. They exercise the recovery artifacts with temporary local files and
the production singleton lease with a fake SQLAlchemy connection.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import yaml
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncConnection

from app import main as main_module
from app.core.config import Settings
from scripts import recovery_inventory

from .test_deployment_artifacts import SIGNER_A, _install_mock_tools, _write_checksum
from .type_helpers import json_object, json_objects, json_string

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
RECOVERY_INVENTORY = BACKEND_DIR / "scripts" / "recovery_inventory.py"
BACKUP_FRESHNESS = BACKEND_DIR / "scripts" / "check_backup_freshness.py"
KEY_MATERIAL = (
    "jwt_private",
    "jwt_public",
    "totp_encryption",
    "idempotency_hmac",
    "database_ca",
    "backup_gpg",
)


@pytest.fixture(scope="session", autouse=True)
def _database() -> None:
    """Override the integration fixture: this module must never touch a DB."""


@pytest.fixture(autouse=True)
def _clean_tables() -> None:
    """Override the global per-test truncation fixture for this module."""


@pytest.fixture(autouse=True)
def _manifest_gpg_contract_double(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise manifest integrity plumbing; genuine GPG integration is separately retained."""
    mock_bin = _install_mock_tools(tmp_path)
    monkeypatch.setenv("PATH", f"{mock_bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("MOCK_LOG", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT", SIGNER_A)


def _run(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *arguments],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def _capture_inventory(tmp_path: Path) -> Path:
    manifest = tmp_path / "screening-object-manifest.jsonl"
    manifest.write_text('{"key":"raw/1/photo.jpg","version":"v1"}\n')
    inventory = tmp_path / "recovery-unbound.json"
    command = [
        str(RECOVERY_INVENTORY),
        "capture",
        "--output",
        str(inventory),
        "--object-bucket",
        "goatfarm-screening-replica",
        "--object-prefix",
        "raw/",
        "--object-recovered-at",
        datetime.now(UTC).isoformat(),
        "--object-recovery-point",
        "replica-snapshot-2026-10-04",
        "--object-restore-receipt",
        "quarterly-drill-2026-q4",
        "--object-manifest",
        str(manifest),
    ]
    for name in KEY_MATERIAL:
        command.extend(("--identity", f"{name}=secret-manager-version-{name}"))
        command.extend(("--escrow-receipt", f"{name}=vault-receipt-{name}"))
    result = _run(*command)
    assert result.returncode == 0, result.stderr
    assert inventory.stat().st_mode & 0o777 == 0o600
    return inventory


def _bind_inventory(source: Path, archive: Path) -> Path:
    bound = archive.with_name(f"{archive.name}.recovery.json")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    result = _run(
        str(RECOVERY_INVENTORY),
        "bind",
        "--inventory",
        str(source),
        "--output",
        str(bound),
        "--archive-name",
        archive.name,
        "--archive-sha256",
        digest,
        "--database-recovered-at",
        datetime.now(UTC).isoformat(),
        "--max-age-hours",
        "744",
    )
    assert result.returncode == 0, result.stderr
    return bound


def test_recovery_inventory_binds_database_objects_and_key_custody(tmp_path: Path) -> None:
    source = _capture_inventory(tmp_path)
    payload = json.loads(source.read_text())
    assert set(payload["key_material"]) == set(KEY_MATERIAL)
    assert "secret-manager-version" not in source.read_text()
    assert payload["screening_objects"]["versioning"] == "Enabled"

    archive = tmp_path / "goatfarm-2026-10-04T00-00-00Z-test.dump.gpg"
    archive.write_bytes(b"authenticated encrypted database artifact")
    bound = _bind_inventory(source, archive)
    verified = _run(
        str(RECOVERY_INVENTORY),
        "verify",
        "--inventory",
        str(bound),
        "--archive",
        str(archive),
    )
    assert verified.returncode == 0, verified.stderr

    archive.write_bytes(b"substituted database artifact")
    rejected = _run(
        str(RECOVERY_INVENTORY),
        "verify",
        "--inventory",
        str(bound),
        "--archive",
        str(archive),
    )
    assert rejected.returncode == 2
    assert "does not match" in rejected.stderr


def test_backup_freshness_requires_valid_checksum_and_inventory(tmp_path: Path) -> None:
    source = _capture_inventory(tmp_path)
    archive = tmp_path / "goatfarm-2026-10-04T00-00-00Z-test.dump.gpg"
    archive.write_bytes(b"fresh database artifact")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_name(f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n")
    _bind_inventory(source, archive)
    metric = tmp_path / "metrics" / "goatfarm_backup.prom"

    fresh = _run(
        str(BACKUP_FRESHNESS),
        str(tmp_path),
        "--max-age-hours",
        "26",
        "--textfile",
        str(metric),
    )
    assert fresh.returncode == 0, fresh.stderr
    assert "goatfarm_backup_fresh 1" in metric.read_text()
    assert "goatfarm_backup_recovery_timestamp_seconds " in metric.read_text()
    assert "goatfarm_backup_invalid_sets 0" in metric.read_text()

    archive.write_bytes(b"tampered after sidecars were published")
    invalid = _run(
        str(BACKUP_FRESHNESS),
        str(tmp_path),
        "--max-age-hours",
        "26",
        "--textfile",
        str(metric),
    )
    assert invalid.returncode == 2
    assert "archive checksum mismatch" in invalid.stderr
    assert "goatfarm_backup_fresh 0" in metric.read_text()
    assert "goatfarm_backup_invalid_sets 1" in metric.read_text()


def test_backup_freshness_ignores_a_touched_archive_mtime(tmp_path: Path) -> None:
    source = _capture_inventory(tmp_path)
    archive = tmp_path / "goatfarm-2026-10-02T00-00-00Z-old.dump.gpg"
    archive.write_bytes(b"old but otherwise valid database artifact")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_name(f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n")
    payload = json.loads(source.read_text())
    payload["screening_objects"]["recovered_at"] = (
        datetime.now(UTC) - timedelta(hours=30)
    ).isoformat()
    source.write_text(json.dumps(payload))
    _bind_inventory(source, archive)
    # This is the precise false-green regression: mutable filesystem metadata
    # says "now", while the verified recovery inventory says the set is old.
    os.utime(archive, None)

    metric = tmp_path / "metrics" / "goatfarm_backup.prom"
    stale = _run(
        str(BACKUP_FRESHNESS),
        str(tmp_path),
        "--max-age-hours",
        "26",
        "--textfile",
        str(metric),
    )

    assert stale.returncode == 2
    assert "30.0h old" in stale.stderr
    assert "goatfarm_backup_fresh 0" in metric.read_text()


class _LeaseConnection:
    def __init__(self, *answers: bool | int) -> None:
        self.answers = list(answers)
        self.statements: list[str] = []
        self.commits = 0
        self.closed = False

    async def scalar(self, statement: object, parameters: object = None) -> bool | int:
        self.statements.append(str(statement))
        return self.answers.pop(0)

    async def commit(self) -> None:
        self.commits += 1

    async def close(self) -> None:
        self.closed = True


class _LeaseEngine:
    def __init__(self, connection: _LeaseConnection) -> None:
        self.connection = connection

    async def connect(self) -> AsyncConnection:
        # The fake implements the narrow connection surface exercised here.
        return cast(AsyncConnection, self.connection)


async def test_production_singleton_lease_is_held_and_released(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _LeaseConnection(True, 4242, True)
    monkeypatch.setattr(main_module, "get_engine", lambda: _LeaseEngine(connection))
    settings = cast(Settings, SimpleNamespace(environment="production"))

    held = await main_module._acquire_production_singleton_lease(settings)
    assert held is not None
    assert cast(object, held.connection) is connection
    assert held.backend_pid == 4242
    assert "pg_try_advisory_lock" in connection.statements[0]
    assert "pg_backend_pid" in connection.statements[1]
    assert connection.closed is False

    await main_module._release_production_singleton_lease(held)
    assert "pg_advisory_unlock" in connection.statements[2]
    assert connection.commits == 2
    assert connection.closed is True


async def test_second_production_replica_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _LeaseConnection(False)
    monkeypatch.setattr(main_module, "get_engine", lambda: _LeaseEngine(connection))
    settings = cast(Settings, SimpleNamespace(environment="production"))

    with pytest.raises(RuntimeError, match="another production API replica"):
        await main_module._acquire_production_singleton_lease(settings)
    assert connection.closed is True


async def test_singleton_watchdog_terminates_when_the_original_session_loses_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _LeaseConnection(False)
    lease = main_module._ProductionSingletonLease(
        connection=cast(AsyncConnection, connection), backend_pid=4242
    )
    terminated: list[bool] = []
    monkeypatch.setattr(
        main_module,
        "_terminate_after_singleton_lease_loss",
        lambda: terminated.append(True),
    )
    monkeypatch.setattr(main_module, "_production_singleton_lease_healthy", True)

    await main_module._production_singleton_lease_watchdog(lease, interval_seconds=0)

    assert terminated == [True]
    assert main_module._production_singleton_lease_healthy is False
    assert "pg_locks" in connection.statements[0]


async def test_readiness_fails_closed_after_singleton_lease_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main_module, "_production_singleton_lease_healthy", False)

    response = await main_module.readyz()

    assert isinstance(response, JSONResponse)
    assert response.status_code == 503


def test_alembic_online_mode_requires_an_explicit_migration_target() -> None:
    env = os.environ.copy()
    env.pop("GOATFARM_MIGRATION_DATABASE_URL", None)
    env.pop("GOATFARM_MIGRATION_DATABASE_URL_FILE", None)
    env["GOATFARM_DATABASE_URL"] = (
        "postgresql+asyncpg://localhost:5432/goatfarm_test_must_not_be_contacted"
    )
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "current"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert result.returncode != 0
    assert "explicit GOATFARM_MIGRATION_DATABASE_URL" in result.stderr


def test_supported_deployment_and_release_artifacts_are_fail_closed() -> None:
    production = yaml.safe_load((REPO_ROOT / "docker-compose.production.yml").read_text())
    local = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())
    backend = production["services"]["backend"]
    edge = production["services"]["edge"]
    assert backend["deploy"]["replicas"] == 1
    assert edge["image"] == (
        "${GOATFARM_EDGE_IMAGE_REPOSITORY:?set the edge registry repository}"
        "@${GOATFARM_EDGE_IMAGE_DIGEST:?set its sha256 digest}"
    )
    assert local["services"]["edge"]["build"]["dockerfile"] == "docker/edge/Dockerfile"

    edge_dockerfile = (REPO_ROOT / "docker" / "edge" / "Dockerfile").read_text()
    assert "nginx:1.30.6-alpine3.24@sha256:" in edge_dockerfile
    assert "libexpat=2.10.0-r0" in edge_dockerfile
    assert "libxslt=1.1.43-r4" in edge_dockerfile
    assert "pcre2=10.49-r0" in edge_dockerfile
    security = (REPO_ROOT / ".github" / "workflows" / "security.yml").read_text()
    release = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert "file: docker/edge/Dockerfile" in security
    assert "actions/workflows/security.yml/runs?head_sha=${TAGGED_SHA}" in release
    assert release.count("cosign sign --yes") == 3
    assert "cosign sign-blob --yes" in release
    assert "--format '{{json .Manifest}}'" in release
    assert "goatfarm-release-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}-owned.jsonl" in release
    assert "cleanup_release_versions.py" in release
    assert "${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}" in release
    assert "--clobber" not in release
    assert "gh release create" in release


def test_operations_and_governance_baseline_is_shipped() -> None:
    required = (
        "LICENSE",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "THIRD_PARTY_NOTICES.md",
        ".github/CODEOWNERS",
        "ops/systemd/goatfarm-backup.service",
        "ops/systemd/goatfarm-backup.timer",
        "ops/systemd/goatfarm-backup-freshness.service",
        "ops/systemd/goatfarm-backup-freshness.timer",
        "ops/prometheus/prometheus.scrape.example.yml",
        "ops/prometheus/goatfarm.rules.yml",
    )
    for relative in required:
        assert (REPO_ROOT / relative).is_file(), relative
    assert "private" in (REPO_ROOT / "SECURITY.md").read_text().lower()
    assert '"license": "UNLICENSED"' in (REPO_ROOT / "frontend" / "package.json").read_text()
    assert (
        'license = { text = "Proprietary" }'
        in (REPO_ROOT / "backend" / "pyproject.toml").read_text()
    )
    backup_unit = (REPO_ROOT / "ops" / "systemd" / "goatfarm-backup.service").read_text()
    assert "StateDirectory=goatfarm-backup" in backup_unit
    assert "GNUPGHOME=/var/lib/goatfarm-backup/gnupg" in backup_unit
    assert "ReadOnlyPaths=/etc/goatfarm" in backup_unit
    freshness_unit = (
        REPO_ROOT / "ops" / "systemd" / "goatfarm-backup-freshness.service"
    ).read_text()
    assert "backend/.venv/bin/python" in freshness_unit
    rules = yaml.safe_load((REPO_ROOT / "ops" / "prometheus" / "goatfarm.rules.yml").read_text())
    alerts = {rule["alert"]: rule["expr"] for group in rules["groups"] for rule in group["rules"]}
    stale_expression = alerts["GoatFarmBackupMissingOrStale"]
    assert "time() - goatfarm_backup_recovery_timestamp_seconds > 93600" in stale_expression
    assert 'node_textfile_mtime_seconds{file="goatfarm_backup.prom"} > 7200' in stale_expression
    assert "GoatFarmBackupFreshnessUnitFailed" in alerts
    assert "GoatFarmBackupTimersInactive" in alerts


@pytest.mark.parametrize("field", ["generated_at", "objects", "database", "escrow", "signature"])
def test_recovery_manifest_rejects_metadata_tamper(tmp_path: Path, field: str) -> None:
    source = _capture_inventory(tmp_path)
    archive = tmp_path / "goatfarm-signed-fixture.dump.gpg"
    archive.write_bytes(b"authentic database fixture")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_name(f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n")
    bound = _bind_inventory(source, archive)
    data = json.loads(bound.read_text())
    if field == "generated_at":
        data[field] = (datetime.now(UTC) + timedelta(seconds=1)).isoformat()
    elif field == "objects":
        data["screening_objects"]["recovered_at"] = datetime.now(UTC).isoformat()
    elif field == "database":
        data["database_artifact"]["sha256"] = "0" * 64
    elif field == "escrow":
        data["key_material"]["jwt_private"]["escrow_receipt"] = "substituted-vault"
    else:
        del data["authentication"]
    bound.write_text(json.dumps(data))
    result = _run(str(BACKUP_FRESHNESS), str(tmp_path))
    assert result.returncode == 2
    assert "signature" in result.stderr
    assert "fresh complete backup" not in result.stdout


def test_recovery_manifest_rejects_unexpected_signer(tmp_path: Path) -> None:
    source = _capture_inventory(tmp_path)
    archive = tmp_path / "goatfarm-signed-fixture.dump.gpg"
    archive.write_bytes(b"authentic database fixture")
    bound = _bind_inventory(source, archive)
    result = _run(
        str(RECOVERY_INVENTORY),
        "verify",
        "--archive",
        str(archive),
        "--inventory",
        str(bound),
        "--signer",
        "B" * 40,
    )
    assert result.returncode == 2
    assert "unexpected signer" in result.stderr


# ---------------------------------------------------------------------------
# ops-04: capture-auto rebuilds the inventory before every backup
# ---------------------------------------------------------------------------
SCREENING_BUCKET = "goatfarm-screening"
LISTED_AT = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)


def _write_capture_config(path: Path, *, screening: bool) -> Path:
    lines = ["[screening_objects]"]
    if screening:
        lines += [
            "configured = true",
            f'bucket = "{SCREENING_BUCKET}"',
            'prefixes = ["raw/", "screening/"]',
            'restore_receipt = "object-restore-drill-2026-q4"',
        ]
    else:
        lines.append("configured = false")
    for name in KEY_MATERIAL:
        lines += [
            "",
            f"[key_material.{name}]",
            f'identity = "secret-manager-version-{name}"',
            f'escrow_receipt = "vault-receipt-{name}"',
        ]
    path.write_text("\n".join(lines) + "\n")
    return path


def _version(key: str, version_id: str, *, latest: bool, size: int = 10) -> dict[str, object]:
    return {
        "Key": key,
        "VersionId": version_id,
        "IsLatest": latest,
        "LastModified": LISTED_AT,
        "ETag": f'"{version_id}-etag"',
        "Size": size,
    }


def _stubbed_screening_bucket(
    monkeypatch: pytest.MonkeyPatch, *, versioning: dict[str, str]
) -> Any:
    """A real boto3 S3 client whose transport is a botocore Stubber."""
    import boto3
    from botocore.stub import ANY, Stubber

    client = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="fixture-read-only",
        aws_secret_access_key="fixture-read-only",
    )
    stubber = Stubber(client)
    stubber.add_response("get_bucket_versioning", versioning, {"Bucket": SCREENING_BUCKET})
    if versioning.get("Status") == "Enabled":
        # Two pages under raw/ (pagination must be followed), one under screening/.
        stubber.add_response(
            "list_object_versions",
            {
                "IsTruncated": True,
                "NextKeyMarker": "raw/1/2026-12-01/b.jpg",
                "NextVersionIdMarker": "b-1",
                "Versions": [
                    _version("raw/1/2026-12-01/a.jpg", "a-2", latest=True),
                    _version("raw/1/2026-12-01/a.jpg", "a-1", latest=False),
                ],
                "DeleteMarkers": [
                    {
                        "Key": "raw/1/2026-12-01/b.jpg",
                        "VersionId": "b-deleted",
                        "IsLatest": True,
                        "LastModified": LISTED_AT,
                    }
                ],
            },
            {"Bucket": SCREENING_BUCKET, "Prefix": "raw/", "MaxKeys": ANY},
        )
        stubber.add_response(
            "list_object_versions",
            {
                "IsTruncated": False,
                "Versions": [
                    _version("raw/1/2026-12-01/b.jpg", "b-1", latest=False),
                    _version("raw/1/2026-12-01/c.jpg", "c-1", latest=True, size=12),
                ],
            },
            {
                "Bucket": SCREENING_BUCKET,
                "Prefix": "raw/",
                "MaxKeys": ANY,
                "KeyMarker": "raw/1/2026-12-01/b.jpg",
                "VersionIdMarker": "b-1",
            },
        )
        stubber.add_response(
            "list_object_versions",
            {
                "IsTruncated": False,
                "Versions": [
                    _version("screening/1/2026-12-01/v2/images/7/d.jpg", "d-1", latest=True)
                ],
            },
            {"Bucket": SCREENING_BUCKET, "Prefix": "screening/", "MaxKeys": ANY},
        )
    stubber.activate()
    calls: list[dict[str, object]] = []

    def client_factory(**settings: object) -> object:
        calls.append(settings)
        return client

    monkeypatch.setattr(recovery_inventory, "_screening_s3_client", client_factory)
    return stubber


def test_capture_auto_lists_every_current_object_version_into_the_state_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _write_capture_config(tmp_path / "recovery-inventory.toml", screening=True)
    state = tmp_path / "var-lib-goatfarm-backup"
    state.mkdir(mode=0o700)
    output = state / "recovery-unbound.json"
    output.write_text('{"note": "the previous night\'s inventory"}\n')
    stubber = _stubbed_screening_bucket(monkeypatch, versioning={"Status": "Enabled"})

    inventory = recovery_inventory.capture_auto(config, output, replace=True, max_age_hours=26)

    stubber.assert_no_pending_responses()
    # Atomically replaced: the previous night's file is gone, no temp file is
    # left behind, and the new one is private.
    assert json.loads(output.read_text()) == inventory
    assert output.stat().st_mode & 0o777 == 0o600
    assert not [path for path in state.iterdir() if path.name.startswith(".")]
    objects = json_object(inventory["screening_objects"])
    assert objects["bucket"] == SCREENING_BUCKET
    assert objects["prefix"] == "raw/, screening/"
    assert objects["versioning"] == "Enabled"
    assert objects["restore_receipt"] == "object-restore-drill-2026-q4"
    recovered_at = datetime.fromisoformat(json_string(objects["recovered_at"]))
    generated_at = datetime.fromisoformat(json_string(inventory["generated_at"]))
    # The object recovery point is the listing time, never later than capture.
    assert recovered_at <= generated_at
    assert datetime.now(UTC) - recovered_at < timedelta(minutes=5)

    manifest = json_object(objects["manifest"])
    [written] = (state / "screening-manifests").iterdir()
    assert written.name == manifest["name"]
    assert objects["recovery_point"] == f"version-manifest:{written.name}"
    assert written.stat().st_mode & 0o777 == 0o600
    assert manifest["bytes"] == written.stat().st_size
    assert manifest["sha256"] == hashlib.sha256(written.read_bytes()).hexdigest()
    header, *entries = json_objects([json.loads(line) for line in written.read_text().splitlines()])
    assert header["format"] == "goatfarm-screening-object-versions/1"
    assert header["bucket"] == SCREENING_BUCKET
    assert header["prefixes"] == ["raw/", "screening/"]
    assert header["objects"] == 3
    # Exactly the current version of every key: never an older version, and
    # never a key whose current version is a delete marker.
    assert [(entry["key"], entry["version_id"]) for entry in entries] == [
        ("raw/1/2026-12-01/a.jpg", "a-2"),
        ("raw/1/2026-12-01/c.jpg", "c-1"),
        ("screening/1/2026-12-01/v2/images/7/d.jpg", "d-1"),
    ]
    assert entries[1]["size"] == 12
    assert entries[1]["etag"] == '"c-1-etag"'

    # Only identities and receipt ids, never the identity material itself.
    assert "secret-manager-version" not in output.read_text()
    validated = _run(
        str(RECOVERY_INVENTORY),
        "validate",
        "--inventory",
        str(output),
        "--binding",
        "unbound",
        "--print-screening-mode",
    )
    assert validated.returncode == 0, validated.stderr
    assert validated.stdout.strip() == "configured"


@pytest.mark.parametrize("versioning", [{"Status": "Suspended"}, {}], ids=["suspended", "never"])
def test_capture_auto_refuses_an_unversioned_bucket_and_leaves_no_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, versioning: dict[str, str]
) -> None:
    """Without version history the photos a restored database points at may
    be gone. The previous night's inventory must not survive a failed capture
    either: the backup then publishes a database-only set and alerts."""
    config = _write_capture_config(tmp_path / "recovery-inventory.toml", screening=True)
    output = tmp_path / "state" / "recovery-unbound.json"
    output.parent.mkdir()
    output.write_text("{}\n")
    _stubbed_screening_bucket(monkeypatch, versioning=versioning)

    with pytest.raises(recovery_inventory.InventoryError, match="versioning"):
        recovery_inventory.capture_auto(config, output, replace=True, max_age_hours=26)

    assert not output.exists()
    assert not (output.parent / "screening-manifests").exists()


@pytest.mark.parametrize("screening", [False, True], ids=["inventory", "manifest"])
def test_capture_auto_reports_an_unwritable_state_directory_in_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, screening: bool
) -> None:
    """A state directory root left unwritable (say, after a manual run as
    root) fails the capture with a plain reason for the journal, not a
    traceback, and leaves no inventory behind."""
    config = _write_capture_config(tmp_path / "recovery-inventory.toml", screening=screening)
    output = tmp_path / "state" / "recovery-unbound.json"
    output.parent.mkdir()
    output.write_text("{}\n")
    if screening:
        _stubbed_screening_bucket(monkeypatch, versioning={"Status": "Enabled"})

    def unwritable(path: Path, _data: bytes) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(recovery_inventory, "_write_private_atomically", unwritable)

    expected = "screening-object manifest" if screening else "cannot write the recovery inventory"
    with pytest.raises(recovery_inventory.InventoryError, match=expected):
        recovery_inventory.capture_auto(config, output, replace=True, max_age_hours=26)
    assert not output.exists()


def test_capture_auto_without_replace_never_overwrites(tmp_path: Path) -> None:
    config = _write_capture_config(tmp_path / "recovery-inventory.toml", screening=False)
    output = tmp_path / "recovery-unbound.json"
    output.write_text("operator's file\n")

    result = _run(
        str(RECOVERY_INVENTORY), "capture-auto", "--config", str(config), "--output", str(output)
    )

    assert result.returncode == 2
    assert "refusing to overwrite" in result.stderr
    assert output.read_text() == "operator's file\n"


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda text: "mistyped_key = 1\n" + text, "unknown recovery inventory config keys"),
        (
            lambda text: text + 'mistyped_key = "x"\n',
            "unknown keys in key_material.backup_gpg",
        ),
        (
            lambda text: text.replace("[key_material.backup_gpg]", "[key_material.backup_gpg_x]"),
            "key_material must name exactly",
        ),
        (
            lambda text: text.replace(
                'identity = "secret-manager-version-jwt_private"',
                'identity = "secret-manager-version-jwt_private"\nfile = "/etc/goatfarm/jwt.pem"',
            ),
            "exactly one of identity or file",
        ),
        (
            lambda text: text.replace('escrow_receipt = "vault-receipt-totp_encryption"', ""),
            "key_material.totp_encryption.escrow_receipt",
        ),
        (
            lambda text: text.replace(
                'identity = "secret-manager-version-database_ca"', 'file = "keys/ca-bundle.json"'
            ),
            "key_material.database_ca.file must be an absolute path",
        ),
        (lambda text: text.replace("configured = false", ""), "screening_objects.configured"),
        (
            lambda text: text.replace("configured = false", 'configured = false\nbucket = "b"'),
            "takes no other keys",
        ),
    ],
    ids=[
        "unknown-key",
        "unknown-key-in-table",
        "wrong-key-name",
        "identity-and-file",
        "no-receipt",
        "relative-file",
        "unsaid",
        "mixed",
    ],
)
def test_capture_auto_config_fails_closed(
    tmp_path: Path, edit: Callable[[str], str], message: str
) -> None:
    config = _write_capture_config(tmp_path / "recovery-inventory.toml", screening=False)
    config.write_text(edit(config.read_text()))

    with pytest.raises(recovery_inventory.InventoryError, match=message):
        recovery_inventory.load_capture_config(config)


def test_capture_auto_config_refuses_overlapping_or_blank_prefixes(tmp_path: Path) -> None:
    config = _write_capture_config(tmp_path / "recovery-inventory.toml", screening=True)
    text = config.read_text()
    for prefixes, message in (
        ('["raw/", "raw/1/"]', "overlap"),
        ('["raw/", " "]', "non-blank"),
        ("[]", "non-empty list"),
    ):
        config.write_text(text.replace('["raw/", "screening/"]', prefixes))
        with pytest.raises(recovery_inventory.InventoryError, match=message):
            recovery_inventory.load_capture_config(config)


def test_the_shipped_example_config_is_valid_capture_auto_input(tmp_path: Path) -> None:
    """Once its placeholders are filled in, the example is accepted as it
    stands; an unedited copy is refused, so it can never produce an inventory
    of placeholder identities and receipts."""
    example = REPO_ROOT / "ops" / "recovery-inventory.example.toml"
    with pytest.raises(recovery_inventory.InventoryError, match="example placeholder REPLACE"):
        recovery_inventory.load_capture_config(example)

    filled = tmp_path / "recovery-inventory.toml"
    filled.write_text(
        example.read_text()
        .replace("REPLACE-with-the-screening-bucket", "farm-screening")
        .replace("REPLACE", "v7")
    )
    config = recovery_inventory.load_capture_config(filled)
    assert set(config.key_material) == set(KEY_MATERIAL)
    assert all(source.identity for source in config.key_material.values())
    assert config.screening is not None
    assert config.screening.bucket == "farm-screening"
    assert config.screening.prefixes == ("raw/", "screening/")
    assert config.manifest_keep_days == 35


def test_a_farm_without_photo_screening_gets_an_honest_inventory_that_round_trips(
    tmp_path: Path,
) -> None:
    """screening_objects records 'not configured' instead of placeholder
    bucket values; bind (only with the caller's no-photos confirmation),
    verify and the freshness monitor accept that shape, and the recovery
    point is the database dump time alone."""
    config = _write_capture_config(tmp_path / "recovery-inventory.toml", screening=False)
    output = tmp_path / "state" / "recovery-unbound.json"

    captured = _run(
        str(RECOVERY_INVENTORY),
        "capture-auto",
        "--config",
        str(config),
        "--output",
        str(output),
        "--replace",
    )

    assert captured.returncode == 0, captured.stderr
    unbound = json_object(json.loads(output.read_text()))
    assert unbound["screening_objects"] == {"status": "not_configured"}
    assert output.stat().st_mode & 0o777 == 0o600
    assert not (output.parent / "screening-manifests").exists()
    mode = _run(
        str(RECOVERY_INVENTORY),
        "validate",
        "--inventory",
        str(output),
        "--binding",
        "unbound",
        "--print-screening-mode",
    )
    assert mode.returncode == 0, mode.stderr
    assert mode.stdout.strip() == "not_configured"

    archive = tmp_path / "goatfarm-2026-12-12T02-17-00Z-abcdefabcdef.dump.gpg"
    archive.write_bytes(b"database of a farm without photo screening")
    _write_checksum(archive)
    database_recovered_at = datetime.now(UTC).replace(microsecond=0)
    bind = [
        str(RECOVERY_INVENTORY),
        "bind",
        "--inventory",
        str(output),
        "--output",
        str(archive.with_name(f"{archive.name}.recovery.json")),
        "--archive-name",
        archive.name,
        "--archive-sha256",
        hashlib.sha256(archive.read_bytes()).hexdigest(),
        "--database-recovered-at",
        database_recovered_at.isoformat(),
    ]
    unconfirmed = _run(*bind)
    assert unconfirmed.returncode == 2
    assert "--confirm-no-screening-images" in unconfirmed.stderr
    assert not archive.with_name(f"{archive.name}.recovery.json").exists()
    bound = _run(*bind, "--confirm-no-screening-images")
    assert bound.returncode == 0, bound.stderr

    verified = _run(
        str(RECOVERY_INVENTORY),
        "verify",
        "--inventory",
        str(archive.with_name(f"{archive.name}.recovery.json")),
        "--archive",
        str(archive),
    )
    assert verified.returncode == 0, verified.stderr

    metric = tmp_path / "metrics" / "goatfarm_backup.prom"
    fresh = _run(str(BACKUP_FRESHNESS), str(tmp_path), "--textfile", str(metric))
    assert fresh.returncode == 0, fresh.stderr
    text = metric.read_text()
    assert "goatfarm_backup_fresh 1" in text
    assert "goatfarm_backup_invalid_sets 0" in text
    assert (
        f"goatfarm_backup_recovery_timestamp_seconds {int(database_recovered_at.timestamp())}"
        in text
    )


@pytest.mark.parametrize(
    "objects",
    [
        {"status": "not_configured", "bucket": "placeholder"},
        {"status": "disabled"},
        {"status": "configured"},
    ],
)
def test_the_not_configured_shape_is_exact(tmp_path: Path, objects: dict[str, str]) -> None:
    config = _write_capture_config(tmp_path / "recovery-inventory.toml", screening=False)
    output = tmp_path / "recovery-unbound.json"
    recovery_inventory.capture_auto(config, output, replace=True, max_age_hours=26)
    inventory = json_object(json.loads(output.read_text()))
    inventory["screening_objects"] = objects

    with pytest.raises(recovery_inventory.InventoryError, match="screening_objects"):
        recovery_inventory.validate_inventory(inventory, max_age_hours=26, require_bound=False)


def test_backup_freshness_leaves_database_only_sets_out_of_the_whole_system_answer(
    tmp_path: Path,
) -> None:
    """A database-only set is a database copy, not a recovery point: it never
    turns freshness green, it is not a rejected set either, and its count is
    exported so a dashboard can show that database copies exist."""
    database_only = tmp_path / "goatfarm-2026-12-12T02-17-00Z-abcdefabcdef-dbonly.dump.gpg"
    database_only.write_bytes(b"database-only artifact")
    _write_checksum(database_only)
    metric = tmp_path / "metrics" / "goatfarm_backup.prom"

    alone = _run(str(BACKUP_FRESHNESS), str(tmp_path), "--textfile", str(metric))

    assert alone.returncode == 2
    assert "newest complete whole-system backup is absent" in alone.stderr
    assert "database-only backup sets" in alone.stderr
    text = metric.read_text()
    assert "goatfarm_backup_fresh 0" in text
    assert "goatfarm_backup_invalid_sets 0" in text
    assert "goatfarm_backup_database_only_sets 1" in text

    source = _capture_inventory(tmp_path)
    complete = tmp_path / "goatfarm-2026-12-11T02-17-00Z-fedcbafedcba.dump.gpg"
    complete.write_bytes(b"complete artifact")
    _write_checksum(complete)
    _bind_inventory(source, complete)

    with_complete = _run(str(BACKUP_FRESHNESS), str(tmp_path), "--textfile", str(metric))

    assert with_complete.returncode == 0, with_complete.stderr
    text = metric.read_text()
    assert "goatfarm_backup_fresh 1" in text
    assert "goatfarm_backup_invalid_sets 0" in text
    assert "goatfarm_backup_database_only_sets 1" in text
