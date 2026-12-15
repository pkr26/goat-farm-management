#!/usr/bin/env python3
"""Create, validate, bind, and verify whole-system recovery inventories.

The inventory never contains secret bytes. It records one-way identities for
the complete stable material/key rings a recovered database depends on,
external escrow receipts, and a digest/receipt for the versioned
screening-object recovery point. Backup artifacts bind a validated inventory
to their exact name and SHA-256 digest.

``capture-auto`` (ops-04) rebuilds the unbound inventory before every backup
from a stable config file: the key identities and escrow receipts, plus the
screening bucket (whose current object versions it lists into a manifest) or
an explicit statement that the farm does not use photo screening.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import tomllib
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import FrameType
from typing import Any

REQUIRED_KEY_MATERIAL = frozenset(
    {
        "jwt_private",
        "jwt_public",
        "totp_encryption",
        "idempotency_hmac",
        "database_ca",
        "backup_gpg",
    }
)
HEX_SHA256 = re.compile(r"[0-9a-f]{64}")
SAFE_ARTIFACT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")
# ops-04: a farm that does not use photo screening records exactly
# {"status": "not_configured"} instead of placeholder bucket values. Its
# recovery point is then the database dump alone, and backup.sh binds it only
# after checking that the database holds no screening photos.
SCREENING_NOT_CONFIGURED = "not_configured"
SCREENING_CONFIGURED = "configured"
MANIFEST_FORMAT = "goatfarm-screening-object-versions/1"
MANIFEST_DIRECTORY = "screening-manifests"
_MANIFEST_NAME = re.compile(r"screening-objects-(\d{8}T\d{6}Z)-[0-9a-f]{8}\.jsonl")
DEFAULT_MANIFEST_KEEP_DAYS = 35
_CONFIG_KEYS = frozenset({"key_material", "screening_objects", "manifest_keep_days"})
# ops/recovery-inventory.example.toml marks every value to fill in with this.
# An unedited copy must never yield an inventory of placeholder identities.
CONFIG_PLACEHOLDER = "REPLACE"
_KEY_SOURCE_KEYS = frozenset({"identity", "file", "escrow_receipt"})
_SCREENING_KEYS = frozenset(
    {"configured", "bucket", "prefixes", "restore_receipt", "endpoint_url", "region"}
)
# A nightly job, not a request path: generous per-call bounds with a few
# retries. The unit also wraps the whole capture in a timeout.
_S3_CONNECT_TIMEOUT_SECONDS = 10
_S3_READ_TIMEOUT_SECONDS = 60
_S3_TOTAL_MAX_ATTEMPTS = 3
_S3_LIST_PAGE_SIZE = 1000


class InventoryError(ValueError):
    """A recovery inventory is incomplete, stale, or does not match."""


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _regular_readable(path: Path, label: str) -> Path:
    if path.is_symlink() or not path.is_file():
        raise InventoryError(f"{label} must be a regular, non-symlink file: {path}")
    try:
        with path.open("rb") as stream:
            stream.read(1)
    except OSError as exc:
        raise InventoryError(f"{label} is not readable: {path}: {exc}") from exc
    return path


def _parse_pairs(values: list[str], label: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for value in values:
        name, separator, payload = value.partition("=")
        if not separator or not name or not payload:
            raise InventoryError(f"{label} must use NAME=VALUE: {value!r}")
        if name in parsed:
            raise InventoryError(f"duplicate {label} name: {name}")
        parsed[name] = payload
    return parsed


def _load(path: Path) -> dict[str, Any]:
    _regular_readable(path, "recovery inventory")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InventoryError(f"invalid recovery inventory JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise InventoryError("recovery inventory root must be an object")
    return value


def _generated_at(value: object) -> datetime:
    if not isinstance(value, str):
        raise InventoryError("generated_at must be an RFC 3339 string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InventoryError("generated_at must be a valid RFC 3339 timestamp") from exc
    if parsed.tzinfo is None:
        raise InventoryError("generated_at must include a timezone")
    return parsed.astimezone(UTC)


def screening_objects_configured(objects: object) -> bool:
    """False only for the explicit not-configured shape (no photo screening).

    Anything else, including a malformed value, is treated as configured so
    the full screening-object validation applies to it and rejects it.
    """
    return not (isinstance(objects, dict) and objects.get("status") == SCREENING_NOT_CONFIGURED)


def inventory_generated_at(inventory: dict[str, Any]) -> datetime:
    """Whole-system recovery is only as recent as its oldest recovered component.

    A farm without photo screening has no object component: its recovery
    point is the database dump time alone.
    """
    database = inventory.get("database_artifact")
    if not isinstance(database, dict):
        raise InventoryError("recovery inventory is not bound to a database artifact")
    database_time = _generated_at(database.get("recovered_at"))
    objects = inventory.get("screening_objects")
    if not screening_objects_configured(objects):
        return database_time
    if not isinstance(objects, dict):
        raise InventoryError("screening_objects must be an object")
    return min(database_time, _generated_at(objects.get("recovered_at")))


def _canonical_payload(inventory: dict[str, Any]) -> bytes:
    unsigned = {key: value for key, value in inventory.items() if key != "authentication"}
    return json.dumps(unsigned, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _signer(value: str | None) -> str:
    value = (
        value
        or os.environ.get("GOATFARM_RESTORE_GPG_SIGNER_FINGERPRINT")
        or os.environ.get("GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT", "")
    )
    if not re.fullmatch(r"[0-9A-Fa-f]{40}([0-9A-Fa-f]{24})?", value):
        raise InventoryError("a trusted GPG signer fingerprint must be configured externally")
    return value.upper()


def authenticate_inventory(inventory: dict[str, Any], *, signer: str | None = None) -> None:
    """Verify exact manifest bytes against an external pinned signer, never a self-declared key."""
    expected = _signer(signer)
    auth = inventory.get("authentication")
    if not isinstance(auth, dict) or auth.get("format") != "openpgp-detached":
        raise InventoryError("recovery inventory has no authenticated manifest signature")
    try:
        signature = base64.b64decode(auth["signature"], validate=True)
        if not signature or len(signature) > 65536:
            raise ValueError("invalid signature length")
        payload = _canonical_payload(inventory)
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise InventoryError("invalid recovery manifest signature encoding") from exc
    with tempfile.TemporaryDirectory(prefix="goatfarm-recovery-verify-") as directory:
        content = Path(directory) / "manifest.json"
        sig = Path(directory) / "manifest.sig"
        content.write_bytes(payload)
        sig.write_bytes(signature)
        try:
            result = subprocess.run(
                ["gpg", "--batch", "--status-fd", "1", "--verify", str(sig), str(content)],
                capture_output=True,
                check=False,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise InventoryError("could not verify recovery manifest signature") from exc
    statuses = result.stdout.decode("utf-8", errors="replace").splitlines()
    valid = [line.split() for line in statuses if line.startswith("[GNUPG:] VALIDSIG ")]
    forbidden = ("BADSIG", "ERRSIG", "EXPSIG", "EXPKEYSIG", "REVKEYSIG", "NO_PUBKEY")
    if (
        result.returncode
        or len(valid) != 1
        or any(
            any(line.startswith(f"[GNUPG:] {status} ") for status in forbidden) for line in statuses
        )
    ):
        raise InventoryError("recovery manifest signature verification failed")
    fields = valid[0]
    if len(fields) < 12 or expected not in {fields[2].upper(), fields[11].upper()}:
        raise InventoryError("recovery manifest signature is from an unexpected signer")
    try:
        signed_at = datetime.fromtimestamp(int(fields[4]), UTC)
    except (ValueError, OverflowError, OSError) as exc:
        raise InventoryError("invalid manifest signature timestamp") from exc
    if signed_at > datetime.now(UTC) + timedelta(minutes=5):
        raise InventoryError("manifest signature timestamp is in the future")
    timestamps = [
        inventory.get("generated_at"),
        inventory.get("database_artifact", {}).get("recovered_at"),
    ]
    objects = inventory.get("screening_objects", {})
    if screening_objects_configured(objects):
        timestamps.append(objects.get("recovered_at") if isinstance(objects, dict) else None)
    for timestamp in timestamps:
        if _generated_at(timestamp) > signed_at + timedelta(minutes=5):
            raise InventoryError("recovery timestamp postdates its authenticated signature")


def validate_inventory(
    inventory: dict[str, Any], *, max_age_hours: int, require_bound: bool | None
) -> None:
    if inventory.get("schema_version") != 2:
        raise InventoryError("unsupported recovery inventory schema_version")
    generated = _generated_at(inventory.get("generated_at"))
    now = datetime.now(UTC)
    if generated > now + timedelta(minutes=5):
        raise InventoryError("recovery inventory timestamp is in the future")
    if now - generated > timedelta(hours=max_age_hours):
        raise InventoryError(f"recovery inventory is older than the {max_age_hours}-hour limit")

    objects = inventory.get("screening_objects")
    if not isinstance(objects, dict):
        raise InventoryError("screening_objects must be an object")
    if "status" in objects:
        if objects["status"] != SCREENING_NOT_CONFIGURED:
            raise InventoryError(
                f'screening_objects.status may only be "{SCREENING_NOT_CONFIGURED}"'
            )
        if set(objects) != {"status"}:
            raise InventoryError(
                "a not-configured screening_objects entry must carry no other fields"
            )
    else:
        _validate_screening_objects(
            objects, generated=generated, now=now, max_age_hours=max_age_hours
        )

    key_material = inventory.get("key_material")
    if not isinstance(key_material, dict):
        raise InventoryError("key_material must be an object")
    missing = sorted(REQUIRED_KEY_MATERIAL - key_material.keys())
    if missing:
        raise InventoryError(f"missing key material recovery entries: {', '.join(missing)}")
    for name in sorted(REQUIRED_KEY_MATERIAL):
        entry = key_material.get(name)
        if not isinstance(entry, dict):
            raise InventoryError(f"key_material.{name} must be an object")
        fingerprint = entry.get("sha256")
        receipt = entry.get("escrow_receipt")
        if not isinstance(fingerprint, str) or not HEX_SHA256.fullmatch(fingerprint):
            raise InventoryError(f"key_material.{name}.sha256 is invalid")
        if not isinstance(receipt, str) or not receipt.strip():
            raise InventoryError(f"key_material.{name}.escrow_receipt must be non-blank")

    binding = inventory.get("database_artifact")
    if require_bound is True and not isinstance(binding, dict):
        raise InventoryError("recovery inventory is not bound to a database artifact")
    if require_bound is False and binding is not None:
        raise InventoryError("source recovery inventory must not already be database-bound")
    if isinstance(binding, dict):
        database_time = _generated_at(binding.get("recovered_at"))
        if database_time > now + timedelta(minutes=5):
            raise InventoryError("database recovery timestamp is in the future")
        if now - database_time > timedelta(hours=max_age_hours):
            raise InventoryError("database recovery point is older than the age limit")
        if not isinstance(binding.get("name"), str) or not SAFE_ARTIFACT_NAME.fullmatch(
            binding["name"]
        ):
            raise InventoryError("database artifact name must be a safe basename")
        if not isinstance(binding.get("sha256"), str) or not HEX_SHA256.fullmatch(
            binding["sha256"]
        ):
            raise InventoryError("database artifact SHA-256 is invalid")


def _validate_screening_objects(
    objects: dict[str, Any], *, generated: datetime, now: datetime, max_age_hours: int
) -> None:
    """The versioned screening-object recovery point of a configured bucket."""
    for field in ("bucket", "prefix", "recovery_point", "restore_receipt"):
        if not isinstance(objects.get(field), str) or not objects[field].strip():
            raise InventoryError(f"screening_objects.{field} must be non-blank")
    if objects.get("versioning") != "Enabled":
        raise InventoryError("screening object bucket versioning must be Enabled")
    object_time = _generated_at(objects.get("recovered_at"))
    if object_time > generated + timedelta(minutes=5):
        raise InventoryError("object recovery timestamp postdates inventory capture")
    if now - object_time > timedelta(hours=max_age_hours):
        raise InventoryError("object recovery point is older than the age limit")
    manifest = objects.get("manifest")
    if not isinstance(manifest, dict):
        raise InventoryError("screening_objects.manifest must be an object")
    if not isinstance(manifest.get("name"), str) or not manifest["name"].strip():
        raise InventoryError("screening object manifest name must be non-blank")
    if not isinstance(manifest.get("bytes"), int) or manifest["bytes"] < 1:
        raise InventoryError("screening object manifest must be non-empty")
    if not isinstance(manifest.get("sha256"), str) or not HEX_SHA256.fullmatch(manifest["sha256"]):
        raise InventoryError("screening object manifest SHA-256 is invalid")


def _key_material(
    key_paths: dict[str, str], identities: dict[str, str], escrow: dict[str, str]
) -> dict[str, dict[str, str]]:
    """One-way identities plus escrow receipt ids: never the secret bytes."""
    key_material: dict[str, dict[str, str]] = {}
    for name in sorted(REQUIRED_KEY_MATERIAL):
        if name in key_paths:
            source = _regular_readable(Path(key_paths[name]), f"key material {name}")
            fingerprint = _sha256_path(source)
        else:
            fingerprint = hashlib.sha256(identities[name].encode("utf-8")).hexdigest()
        key_material[name] = {
            "sha256": fingerprint,
            "escrow_receipt": escrow[name],
        }
    return key_material


def _capture(args: argparse.Namespace) -> None:
    output = Path(args.output)
    if output.exists() or output.is_symlink():
        raise InventoryError(f"refusing to overwrite recovery inventory: {output}")
    manifest_path = _regular_readable(Path(args.object_manifest), "object manifest")
    key_paths = _parse_pairs(args.key_file, "--key-file")
    identities = _parse_pairs(args.identity, "--identity")
    escrow = _parse_pairs(args.escrow_receipt, "--escrow-receipt")
    overlap = sorted(set(key_paths) & set(identities))
    if overlap:
        raise InventoryError(
            "key material must use either --key-file or --identity, not both: " + ", ".join(overlap)
        )
    supplied = set(key_paths) | set(identities)
    if supplied != REQUIRED_KEY_MATERIAL:
        raise InventoryError(
            "key identities must be exactly: " + ", ".join(sorted(REQUIRED_KEY_MATERIAL))
        )
    if set(escrow) != REQUIRED_KEY_MATERIAL:
        raise InventoryError(
            "escrow receipts must be exactly: " + ", ".join(sorted(REQUIRED_KEY_MATERIAL))
        )

    versioning = args.object_versioning_status
    if args.check_s3_versioning:
        import boto3

        access_key = os.environ.get("GOATFARM_S3_ACCESS_KEY_ID") or None
        secret_key = os.environ.get("GOATFARM_S3_SECRET_ACCESS_KEY") or None
        client = boto3.client(
            "s3",
            endpoint_url=os.environ.get("GOATFARM_S3_ENDPOINT_URL") or None,
            region_name=os.environ.get("GOATFARM_S3_REGION", "us-east-1"),
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
        )
        versioning = client.get_bucket_versioning(Bucket=args.object_bucket).get("Status")
    if versioning != "Enabled":
        raise InventoryError("screening object bucket versioning is not Enabled")

    key_material = _key_material(key_paths, identities, escrow)

    inventory: dict[str, Any] = {
        "schema_version": 2,
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "screening_objects": {
            "bucket": args.object_bucket,
            "prefix": args.object_prefix,
            "versioning": versioning,
            "recovery_point": args.object_recovery_point,
            "recovered_at": args.object_recovered_at,
            "restore_receipt": args.object_restore_receipt,
            "manifest": {
                "name": manifest_path.name,
                "bytes": manifest_path.stat().st_size,
                "sha256": _sha256_path(manifest_path),
            },
        },
        "key_material": key_material,
    }
    validate_inventory(inventory, max_age_hours=args.max_age_hours, require_bound=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(inventory, stream, indent=2, sort_keys=True)
        stream.write("\n")


@dataclass(frozen=True)
class KeySource:
    """One required key ring: a version identity (preferred) or a bundle file."""

    identity: str | None
    file: str | None
    escrow_receipt: str


@dataclass(frozen=True)
class ScreeningBucket:
    """The versioned bucket whose current object versions back a restore."""

    bucket: str
    prefixes: tuple[str, ...]
    restore_receipt: str
    endpoint_url: str | None
    region: str | None


@dataclass(frozen=True)
class CaptureConfig:
    key_material: dict[str, KeySource]
    # None: the farm does not use photo screening (said explicitly).
    screening: ScreeningBucket | None
    manifest_keep_days: int


def _config_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InventoryError(f"{label} must be a non-blank string")
    if CONFIG_PLACEHOLDER in value:
        raise InventoryError(
            f"{label} still holds the example placeholder {CONFIG_PLACEHOLDER}: "
            "fill in the real value"
        )
    return value


def _optional_config_text(table: dict[str, Any], key: str, label: str) -> str | None:
    if key not in table:
        return None
    return _config_text(table[key], label)


def load_capture_config(path: Path) -> CaptureConfig:
    """Parse the stable capture inputs; every mistake fails closed."""
    _regular_readable(path, "recovery inventory config")
    try:
        with path.open("rb") as stream:
            raw = tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise InventoryError(f"invalid recovery inventory config {path}: {exc}") from exc
    unknown = sorted(set(raw) - _CONFIG_KEYS)
    if unknown:
        raise InventoryError(f"unknown recovery inventory config keys: {', '.join(unknown)}")

    keep_days = raw.get("manifest_keep_days", DEFAULT_MANIFEST_KEEP_DAYS)
    if isinstance(keep_days, bool) or not isinstance(keep_days, int) or keep_days < 1:
        raise InventoryError("manifest_keep_days must be a positive whole number of days")

    tables = raw.get("key_material")
    if not isinstance(tables, dict) or set(tables) != REQUIRED_KEY_MATERIAL:
        raise InventoryError(
            "key_material must name exactly: " + ", ".join(sorted(REQUIRED_KEY_MATERIAL))
        )
    key_material: dict[str, KeySource] = {}
    for name in sorted(REQUIRED_KEY_MATERIAL):
        entry = tables[name]
        if not isinstance(entry, dict):
            raise InventoryError(f"key_material.{name} must be a table")
        extra = sorted(set(entry) - _KEY_SOURCE_KEYS)
        if extra:
            raise InventoryError(f"unknown keys in key_material.{name}: {', '.join(extra)}")
        if ("identity" in entry) == ("file" in entry):
            raise InventoryError(f"key_material.{name} needs exactly one of identity or file")
        file = _optional_config_text(entry, "file", f"key_material.{name}.file")
        if file is not None and not Path(file).is_absolute():
            raise InventoryError(f"key_material.{name}.file must be an absolute path")
        key_material[name] = KeySource(
            identity=_optional_config_text(entry, "identity", f"key_material.{name}.identity"),
            file=file,
            escrow_receipt=_config_text(
                entry.get("escrow_receipt"), f"key_material.{name}.escrow_receipt"
            ),
        )

    table = raw.get("screening_objects")
    if not isinstance(table, dict):
        raise InventoryError(
            "the config needs a [screening_objects] table "
            "(configured = false on a farm without photo screening)"
        )
    configured = table.get("configured")
    if not isinstance(configured, bool):
        raise InventoryError("screening_objects.configured must be true or false")
    if not configured:
        if set(table) != {"configured"}:
            raise InventoryError("with configured = false, [screening_objects] takes no other keys")
        return CaptureConfig(key_material, None, keep_days)
    extra = sorted(set(table) - _SCREENING_KEYS)
    if extra:
        raise InventoryError(f"unknown keys in screening_objects: {', '.join(extra)}")
    prefixes = table.get("prefixes")
    if not isinstance(prefixes, list) or not prefixes:
        raise InventoryError("screening_objects.prefixes must be a non-empty list")
    checked = tuple(
        _config_text(prefix, "every screening_objects.prefixes entry") for prefix in prefixes
    )
    for prefix in checked:
        if prefix.strip() != prefix or prefix.startswith("/"):
            raise InventoryError(f"screening_objects prefix {prefix!r} must be a plain key prefix")
        if any(other != prefix and prefix.startswith(other) for other in checked):
            raise InventoryError(f"screening_objects prefixes overlap: {prefix!r}")
    if len(set(checked)) != len(checked):
        raise InventoryError("screening_objects prefixes overlap: a prefix is listed twice")
    bucket = ScreeningBucket(
        bucket=_config_text(table.get("bucket"), "screening_objects.bucket"),
        prefixes=checked,
        restore_receipt=_config_text(
            table.get("restore_receipt"), "screening_objects.restore_receipt"
        ),
        endpoint_url=_optional_config_text(table, "endpoint_url", "screening_objects.endpoint_url"),
        region=_optional_config_text(table, "region", "screening_objects.region"),
    )
    return CaptureConfig(key_material, bucket, keep_days)


def _rfc3339(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _fsync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_private_atomically(path: Path, data: bytes) -> None:
    """Write a mode-0600 file under a temporary name, then rename it into place.

    A reader sees the old name absent or the complete new file, never a
    partial one, and the bytes are on disk before the rename publishes them.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        Path(temporary).replace(path)
    except BaseException:
        with suppress(OSError):
            Path(temporary).unlink()
        raise
    _fsync_directory(path.parent)


def _screening_s3_client(*, endpoint_url: str | None, region: str) -> Any:
    """A read-only S3 client for the screening bucket.

    Credentials come from GOATFARM_S3_ACCESS_KEY_ID/GOATFARM_S3_SECRET_ACCESS_KEY,
    else boto3's default chain. Capture needs only s3:GetBucketVersioning and
    s3:ListBucketVersions on the configured prefixes.
    """
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        region_name=region,
        aws_access_key_id=os.environ.get("GOATFARM_S3_ACCESS_KEY_ID") or None,
        aws_secret_access_key=os.environ.get("GOATFARM_S3_SECRET_ACCESS_KEY") or None,
        config=Config(
            connect_timeout=_S3_CONNECT_TIMEOUT_SECONDS,
            read_timeout=_S3_READ_TIMEOUT_SECONDS,
            retries={"mode": "standard", "total_max_attempts": _S3_TOTAL_MAX_ATTEMPTS},
        ),
    )


def _listed_version(version: dict[str, Any]) -> dict[str, Any]:
    modified = version.get("LastModified")
    return {
        "key": version["Key"],
        "version_id": version["VersionId"],
        "etag": version.get("ETag"),
        "size": version.get("Size"),
        "last_modified": _rfc3339(modified) if isinstance(modified, datetime) else None,
    }


def _prune_manifests(directory: Path, *, keep_days: int, now: datetime, keep: str) -> None:
    """Best effort: drop this tool's own manifests older than keep_days."""
    if not directory.is_dir():
        return
    cutoff = now - timedelta(days=keep_days)
    for entry in directory.iterdir():
        match = _MANIFEST_NAME.fullmatch(entry.name)
        if match is None or entry.name == keep or entry.is_symlink() or not entry.is_file():
            continue
        listed = datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        if listed < cutoff:
            with suppress(OSError):
                entry.unlink()


def _capture_screening_objects(
    source: ScreeningBucket, manifest_directory: Path, *, keep_days: int
) -> dict[str, Any]:
    """Check versioning, then list every current object version into a manifest.

    The listing start is the (conservative) object recovery point. Derivative
    keys are content-addressed and raw keys are unique per upload, so a key
    rarely gains a version while the listing runs; one that does is recorded
    at its newer version, which is no older than the database dump that
    follows this capture.
    """
    from botocore.exceptions import BotoCoreError, ClientError

    started = datetime.now(UTC)
    client = _screening_s3_client(
        endpoint_url=source.endpoint_url or os.environ.get("GOATFARM_S3_ENDPOINT_URL") or None,
        region=source.region or os.environ.get("GOATFARM_S3_REGION") or "us-east-1",
    )
    try:
        versioning = client.get_bucket_versioning(Bucket=source.bucket).get("Status")
        if versioning != "Enabled":
            raise InventoryError(
                f"screening object bucket versioning is {versioning or 'never enabled'}, "
                "not Enabled: a restored database could point at photos that are gone"
            )
        entries: list[dict[str, Any]] = []
        paginator = client.get_paginator("list_object_versions")
        for prefix in source.prefixes:
            pages = paginator.paginate(
                Bucket=source.bucket,
                Prefix=prefix,
                PaginationConfig={"PageSize": _S3_LIST_PAGE_SIZE},
            )
            for page in pages:
                # Only the current version of each key; a key whose current
                # version is a delete marker no longer exists at this point.
                entries.extend(
                    _listed_version(version)
                    for version in page.get("Versions", [])
                    if version.get("IsLatest") is True
                )
    except (BotoCoreError, ClientError) as exc:
        raise InventoryError(f"cannot list screening bucket {source.bucket}: {exc}") from exc
    finished = datetime.now(UTC)
    entries.sort(key=lambda entry: (entry["key"], entry["version_id"]))
    header = {
        "format": MANIFEST_FORMAT,
        "bucket": source.bucket,
        "prefixes": list(source.prefixes),
        "listed_from": _rfc3339(started),
        "listed_until": _rfc3339(finished),
        "objects": len(entries),
    }
    data = "".join(
        json.dumps(line, sort_keys=True, separators=(",", ":")) + "\n"
        for line in (header, *entries)
    ).encode("utf-8")
    name = f"screening-objects-{started:%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}.jsonl"
    try:
        manifest_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_private_atomically(manifest_directory / name, data)
    except OSError as exc:
        raise InventoryError(
            f"cannot write the screening-object manifest in {manifest_directory}: {exc}"
        ) from exc
    _prune_manifests(manifest_directory, keep_days=keep_days, now=started, keep=name)
    return {
        "bucket": source.bucket,
        "prefix": ", ".join(source.prefixes),
        "versioning": versioning,
        "recovery_point": f"version-manifest:{name}",
        "recovered_at": _rfc3339(started),
        "restore_receipt": source.restore_receipt,
        "manifest": {
            "name": name,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        },
    }


def _discard_previous_inventory(output: Path) -> None:
    try:
        output.unlink()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise InventoryError(
            f"cannot remove the previous recovery inventory {output}: {exc}"
        ) from exc


def capture_auto(
    config_path: Path, output: Path, *, replace: bool, max_age_hours: int
) -> dict[str, Any]:
    """Build this run's unbound inventory from the config file.

    With ``replace`` the previous inventory is removed first, so a capture
    that fails (or is killed) leaves no inventory at all: the backup then
    publishes a database-only set and alerts, instead of binding an
    inventory this run never checked.
    """
    if replace:
        _discard_previous_inventory(output)
    elif output.exists() or output.is_symlink():
        raise InventoryError(f"refusing to overwrite recovery inventory: {output} (use --replace)")
    config = load_capture_config(config_path)
    key_paths = {name: s.file for name, s in config.key_material.items() if s.file is not None}
    identities = {
        name: s.identity for name, s in config.key_material.items() if s.identity is not None
    }
    escrow = {name: s.escrow_receipt for name, s in config.key_material.items()}
    key_material = _key_material(key_paths, identities, escrow)
    manifest_directory = output.parent / MANIFEST_DIRECTORY
    screening_objects: dict[str, Any]
    if config.screening is None:
        screening_objects = {"status": SCREENING_NOT_CONFIGURED}
        _prune_manifests(
            manifest_directory,
            keep_days=config.manifest_keep_days,
            now=datetime.now(UTC),
            keep="",
        )
    else:
        screening_objects = _capture_screening_objects(
            config.screening, manifest_directory, keep_days=config.manifest_keep_days
        )
    inventory: dict[str, Any] = {
        "schema_version": 2,
        "generated_at": _rfc3339(datetime.now(UTC)),
        "screening_objects": screening_objects,
        "key_material": key_material,
    }
    validate_inventory(inventory, max_age_hours=max_age_hours, require_bound=False)
    try:
        _write_private_atomically(
            output, (json.dumps(inventory, indent=2, sort_keys=True) + "\n").encode("utf-8")
        )
    except OSError as exc:
        raise InventoryError(f"cannot write the recovery inventory {output}: {exc}") from exc
    return inventory


def _terminate(signum: int, _frame: FrameType | None) -> None:
    # A timeout or stop must still run the cleanup below (no temp file left).
    raise SystemExit(128 + signum)


def _capture_auto(args: argparse.Namespace) -> None:
    signal.signal(signal.SIGTERM, _terminate)
    inventory = capture_auto(
        Path(args.config),
        Path(args.output),
        replace=args.replace,
        max_age_hours=args.max_age_hours,
    )
    objects = inventory["screening_objects"]
    if screening_objects_configured(objects):
        described = (
            f"object versions in {objects['bucket']} listed into {objects['manifest']['name']}"
        )
    else:
        described = "photo screening not configured"
    print(f"recovery inventory captured: {args.output} ({described})")


def _validate(args: argparse.Namespace) -> None:
    inventory = _load(Path(args.inventory))
    require_bound = {"bound": True, "unbound": False, "either": None}[args.binding]
    validate_inventory(inventory, max_age_hours=args.max_age_hours, require_bound=require_bound)
    if args.print_screening_mode:
        configured = screening_objects_configured(inventory.get("screening_objects"))
        print(SCREENING_CONFIGURED if configured else SCREENING_NOT_CONFIGURED)


def _bind(args: argparse.Namespace) -> None:
    source = _load(Path(args.inventory))
    validate_inventory(source, max_age_hours=args.max_age_hours, require_bound=False)
    if (
        not screening_objects_configured(source.get("screening_objects"))
        and not args.confirm_no_screening_images
    ):
        # The caller must have checked the database it binds: a not-configured
        # inventory may never describe one that holds screening photos.
        raise InventoryError(
            "this inventory says photo screening is not configured; bind it only after "
            "checking the database has no screening_images rows, with "
            "--confirm-no-screening-images"
        )
    if not HEX_SHA256.fullmatch(args.archive_sha256):
        raise InventoryError("archive SHA-256 is invalid")
    if not SAFE_ARTIFACT_NAME.fullmatch(args.archive_name):
        raise InventoryError("archive name must be a safe basename")
    output = Path(args.output)
    if output.exists() or output.is_symlink():
        raise InventoryError(f"refusing to overwrite bound recovery inventory: {output}")
    source["database_artifact"] = {
        "name": args.archive_name,
        "sha256": args.archive_sha256,
        "recovered_at": args.database_recovered_at,
    }
    validate_inventory(source, max_age_hours=args.max_age_hours, require_bound=True)
    signer = _signer(args.signer)
    try:
        result = subprocess.run(
            ["gpg", "--batch", "--yes", "--local-user", signer, "--detach-sign", "--output", "-"],
            input=_canonical_payload(source),
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InventoryError("could not sign recovery manifest") from exc
    if result.returncode or not result.stdout:
        raise InventoryError("GPG failed to sign recovery manifest")
    source["authentication"] = {
        "format": "openpgp-detached",
        "signature": base64.b64encode(result.stdout).decode("ascii"),
    }
    authenticate_inventory(source, signer=signer)
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(source, stream, indent=2, sort_keys=True)
        stream.write("\n")


def _verify(args: argparse.Namespace) -> None:
    verify_bound_inventory(
        Path(args.inventory),
        Path(args.archive),
        max_age_hours=args.max_age_hours,
        signer=args.signer,
    )


def verify_bound_inventory(
    inventory_path: Path,
    archive_path: Path,
    *,
    max_age_hours: int,
    signer: str | None = None,
) -> dict[str, Any]:
    """Validate a bound inventory and its exact archive, returning its data.

    The public helper lets the backup-freshness monitor apply the same schema,
    age, and archive-binding rules as the restore path. Keeping one verifier
    prevents a set of merely present sidecar filenames from being reported as
    recoverable when either sidecar is stale or names different bytes.
    """
    inventory = _load(inventory_path)
    authenticate_inventory(inventory, signer=signer)
    validate_inventory(inventory, max_age_hours=max_age_hours, require_bound=True)
    archive = _regular_readable(archive_path, "database backup artifact")
    binding = inventory["database_artifact"]
    if binding["name"] != archive.name:
        raise InventoryError(f"inventory names {binding['name']!r}, not archive {archive.name!r}")
    if binding["sha256"] != _sha256_path(archive):
        raise InventoryError("database backup artifact does not match recovery inventory")
    return inventory


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    capture = subparsers.add_parser("capture")
    capture.add_argument("--output", required=True)
    capture.add_argument("--object-bucket", required=True)
    capture.add_argument("--object-prefix", required=True)
    capture.add_argument("--object-recovery-point", required=True)
    capture.add_argument("--object-recovered-at", required=True)
    capture.add_argument("--object-restore-receipt", required=True)
    capture.add_argument("--object-manifest", required=True)
    capture.add_argument("--object-versioning-status", default="Enabled")
    capture.add_argument("--check-s3-versioning", action="store_true")
    capture.add_argument("--key-file", action="append", default=[])
    capture.add_argument("--identity", action="append", default=[])
    capture.add_argument("--escrow-receipt", action="append", default=[])
    capture.add_argument("--max-age-hours", type=int, default=26)
    capture.set_defaults(handler=_capture)

    capture_auto = subparsers.add_parser(
        "capture-auto",
        help="rebuild this run's unbound inventory from a config file (run before every backup)",
    )
    capture_auto.add_argument(
        "--config", required=True, help="e.g. /etc/goatfarm/recovery-inventory.toml"
    )
    capture_auto.add_argument("--output", required=True)
    capture_auto.add_argument(
        "--replace",
        action="store_true",
        help="remove the previous inventory first; a failed capture then leaves none",
    )
    capture_auto.add_argument("--max-age-hours", type=int, default=26)
    capture_auto.set_defaults(handler=_capture_auto)

    validate = subparsers.add_parser("validate")
    validate.add_argument("--inventory", required=True)
    validate.add_argument("--max-age-hours", type=int, default=26)
    validate.add_argument("--binding", choices=("bound", "unbound", "either"), default="either")
    validate.add_argument(
        "--print-screening-mode",
        action="store_true",
        help=f"print {SCREENING_CONFIGURED} or {SCREENING_NOT_CONFIGURED} after validating",
    )
    validate.set_defaults(handler=_validate)

    bind = subparsers.add_parser("bind")
    bind.add_argument("--inventory", required=True)
    bind.add_argument("--output", required=True)
    bind.add_argument("--archive-name", required=True)
    bind.add_argument("--archive-sha256", required=True)
    bind.add_argument("--database-recovered-at", required=True)
    bind.add_argument("--signer")
    bind.add_argument("--max-age-hours", type=int, default=26)
    bind.add_argument(
        "--confirm-no-screening-images",
        action="store_true",
        help="required to bind a not-configured inventory: the database was checked",
    )
    bind.set_defaults(handler=_bind)

    verify = subparsers.add_parser("verify")
    verify.add_argument("--inventory", required=True)
    verify.add_argument("--archive", required=True)
    verify.add_argument("--signer")
    verify.add_argument("--max-age-hours", type=int, default=24 * 31)
    verify.set_defaults(handler=_verify)
    return parser


def main() -> int:
    args = _parser().parse_args()
    if getattr(args, "max_age_hours", 1) < 1:
        raise InventoryError("--max-age-hours must be positive")
    args.handler(args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except InventoryError as exc:
        print(f"recovery inventory error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
