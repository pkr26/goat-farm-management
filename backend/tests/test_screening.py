"""Disease-screening pipeline tests.

The unit section (gate/specialist contracts, key parsing, normalization,
rotation resolver, provider adapters against a mocked transport) needs no
database and runs everywhere. The integration section drives the full
cascade and the review API through the same real-PostgreSQL fixtures as
the rest of the suite.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import datetime as dt
import hashlib
import io
import json
import logging
import struct
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import httpx
import pytest
from botocore.exceptions import ClientError
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import (
    ScreeningRotationProvider,
    ScreeningWorkerSettings,
    Settings,
    get_settings,
)
from app.db import get_sessionmaker
from app.models import (
    Farm,
    NotificationOutbox,
    ScreeningBatch,
    ScreeningContentClaim,
    ScreeningCrop,
    ScreeningDailyBudget,
    ScreeningFinding,
    ScreeningImage,
    ScreeningRetentionDeletion,
    ScreeningRun,
)
from app.schemas.screening import MAX_SCREENING_UPLOAD_BYTES, ScreeningFindingReviewIn
from app.services.screening.budget import (
    CUTOVER_HOLD_CALLS,
    ScreeningBudgetExhausted,
    reserve_provider_attempt,
)
from app.services.screening.detect import (
    DetectionBox,
    DetectionParseError,
    parse_detection_response,
)
from app.services.screening.gate import (
    GateParseError,
    parse_gate_response,
)
from app.services.screening.images import (
    CropError,
    ImageNormalizationError,
    crop_image,
    normalize_image,
)
from app.services.screening.pipeline import (
    ERROR_RETRY_AFTER,
    MAX_DOWNLOAD_BYTES,
    MAX_SCREENING_ATTEMPTS,
    PENDING_OBJECT_RETRY_AFTER,
    CycleSummary,
    _add_finding,
    cropped_derivative_key,
    normalized_derivative_key,
    parse_raw_key,
    pending_upload_abandoned_after,
    run_screening_cycle,
)
from app.services.screening.providers import (
    AnthropicProvider,
    GateCallResult,
    OpenAICompatibleProvider,
    ProviderAnswer,
    ProviderError,
    _post_with_one_retry,
)
from app.services.screening.providers import (
    gate as run_gate,
)
from app.services.screening.raw_cleanup import raw_cleanup_deadline, run_raw_cleanup_batch
from app.services.screening.rotation import GateExhaustedError, ProviderRotation
from app.services.screening.s3 import (
    _S3_CONNECT_TIMEOUT_SECONDS,
    _S3_DELETE_CONNECT_TIMEOUT_SECONDS,
    _S3_DELETE_READ_TIMEOUT_SECONDS,
    _S3_PERMANENT_DELETE_MAX_NETWORK_CALLS,
    _S3_PERMANENT_DELETE_TIMEOUT_BUDGET_SECONDS,
    _S3_READ_TIMEOUT_SECONDS,
    _S3_TOTAL_MAX_ATTEMPTS,
    POST_MULTIPART_OVERHEAD_BYTES,
    ScreeningObjectChangedError,
    ScreeningObjectInfo,
    ScreeningObjectMissingError,
    ScreeningObjectTooLargeError,
    ScreeningStorage,
    ScreeningStorageError,
)
from app.services.screening.specialists import (
    SpecialistKind,
    SpecialistParseError,
    parse_specialist_response,
    specialist_for_region,
)
from app.utils import today, utcnow

from .conftest import owner_with_farm, provisioned_worker_login
from .test_screening_never_arrived_report import _report
from .type_helpers import Headers

# Owner-provisioned worker accounts (see _role_worker_headers) share this
# first password across the suite; the login helper rotates it immediately.
WORKER_PW = "workerpass123"

# --------------------------------------------------------------------------
# Unit: gate JSON contract
# --------------------------------------------------------------------------

HEALTHY_ANSWER = json.dumps(
    {"flagged": False, "confidence": 0.93, "quality_problem": False, "observations": []}
)

FLAGGED_ANSWER = json.dumps(
    {
        "flagged": True,
        "confidence": 0.71,
        "quality_problem": False,
        "observations": [
            {
                "region": "mouth",
                "label": "crusty scabs near lips",
                "confidence": 0.66,
                "note": "raised crusty lesions consistent with orf",
            }
        ],
    }
)


def test_gate_parse_plain_json() -> None:
    parsed = parse_gate_response(FLAGGED_ANSWER)
    assert parsed.flagged is True
    assert parsed.confidence == pytest.approx(0.71)
    assert parsed.observations[0].region == "mouth"


def test_gate_parse_strips_markdown_fences_and_prose() -> None:
    chatty = f"Here is my assessment:\n```json\n{FLAGGED_ANSWER}\n```\nHope this helps."
    assert parse_gate_response(chatty).flagged is True


def test_gate_parse_healthy_drops_stray_observations() -> None:
    # A "healthy" verdict with observations would deadlock the review queue;
    # the contract normalizes instead of rejecting.
    contradictory = json.dumps(
        {
            "flagged": False,
            "confidence": 0.8,
            "quality_problem": False,
            "observations": [
                {"region": "eye", "label": "something", "confidence": 0.5, "note": "n"}
            ],
        }
    )
    assert parse_gate_response(contradictory).observations == []


def test_gate_parse_garbage_raises() -> None:
    with pytest.raises(GateParseError):
        parse_gate_response("no json here at all")


def test_gate_parse_out_of_range_confidence_rejected() -> None:
    with pytest.raises(GateParseError):
        parse_gate_response(json.dumps({"flagged": True, "confidence": 7.5}))


# --------------------------------------------------------------------------
# Unit: specialist contract
# --------------------------------------------------------------------------

SKIN_ANSWER = json.dumps(
    {
        "conditions": [
            {
                "disease": "ORF",
                "confidence": 0.72,
                "severity": "moderate",
                "note": "raised crusty lesions on the lips",
            }
        ]
    }
)


def test_specialist_parse_valid_answer() -> None:
    parsed = parse_specialist_response(SKIN_ANSWER, SpecialistKind.SKIN)
    assert parsed.conditions[0].disease == "ORF"
    assert parsed.conditions[0].severity == "moderate"


def test_specialist_parse_coerces_unknown_disease_to_other() -> None:
    # Unknown codes are kept (as OTHER, original guess preserved in the
    # note) rather than silently renamed or dropped.
    chatty = json.dumps(
        {
            "conditions": [
                {
                    "disease": "BLUE_TONGUE_SUSPECT",
                    "confidence": 0.5,
                    "severity": "mild",
                    "note": "swollen face",
                }
            ]
        }
    )
    parsed = parse_specialist_response(chatty, SpecialistKind.SKIN)
    assert parsed.conditions[0].disease == "OTHER"
    assert "BLUE_TONGUE_SUSPECT" in (parsed.conditions[0].note or "")


def test_specialist_parse_rejects_partial_malformed_conditions() -> None:
    mixed = json.dumps(
        {
            "conditions": [
                {"disease": "MANGE", "confidence": 0.6, "severity": "severe"},
                {"disease": "NOT_A_REAL_COLUMN", "confidence": 9, "severity": "nope"},
            ]
        }
    )
    with pytest.raises(SpecialistParseError, match="invalid condition"):
        parse_specialist_response(mixed, SpecialistKind.SKIN)


def test_specialist_parse_garbage_raises() -> None:
    with pytest.raises(SpecialistParseError):
        parse_specialist_response("no json at all", SpecialistKind.EYE)


# 2026-09-20 audit P1-2: providers answer malformed-but-valid-JSON shapes
# ("nothing found" spelled as {"conditions": null}, the key omitted, the list
# wrapped in an object, or a bare scalar/array answer). Every one of those
# used to surface as a raw TypeError/KeyError inside the parser — which
# detonates the per-image handler — instead of this contract's own error.


@pytest.mark.parametrize(
    "answer",
    [
        json.dumps({"conditions": []}),  # explicit structured negative assessment
    ],
)
def test_specialist_parse_tolerates_degenerate_but_valid_json(answer: str) -> None:
    assert parse_specialist_response(answer, SpecialistKind.EYE).conditions == []


@pytest.mark.parametrize(
    "answer",
    [
        json.dumps({"unrelated": True}),  # missing assessment is not a negative
        json.dumps({"conditions": None}),
        json.dumps({"conditions": {}}),
        json.dumps({"conditions": False}),
        json.dumps({"conditions": 0}),
        json.dumps({"conditions": ""}),
        json.dumps({"conditions": 3}),  # scalar number value
        json.dumps({"conditions": [7, "sick", None]}),  # malformed positives are not negatives
        json.dumps({"conditions": "none visible"}),  # scalar string value
        json.dumps({"conditions": {"disease": "ORF"}}),  # non-empty wrapper object
        "42",  # top-level number
        '"nothing abnormal"',  # top-level string
    ],
)
def test_specialist_parse_rejects_non_list_shapes_with_controlled_error(answer: str) -> None:
    with pytest.raises(SpecialistParseError):
        parse_specialist_response(answer, SpecialistKind.EYE)


@pytest.mark.parametrize(
    ("region", "expected"),
    [
        ("mouth", SpecialistKind.SKIN),
        ("MOUTH", SpecialistKind.SKIN),
        ("eye", SpecialistKind.EYE),
        ("hoof", SpecialistKind.HOOF),
        ("legs", SpecialistKind.HOOF),
        ("udder", SpecialistKind.UDDER),
        ("general", SpecialistKind.GENERAL),
        (None, SpecialistKind.GENERAL),
        ("tail-fluff", SpecialistKind.GENERAL),
    ],
)
def test_specialist_for_region(region: str | None, expected: SpecialistKind) -> None:
    assert specialist_for_region(region) is expected


# --------------------------------------------------------------------------
# Unit: rotation resolver
# --------------------------------------------------------------------------


@dataclass
class CountingProvider:
    """Fake vision provider: gate answers keyed by image aspect ratio,
    specialist answers keyed by prompt type, detection answers from a
    settable box list; counts every call."""

    name: str
    model: str = "fake-gate-1"
    fail: bool = False
    calls: int = field(default=0)
    detect_boxes: list[list[int]] = field(default_factory=lambda: [[80, 80, 840, 840]])

    async def complete(self, image_jpeg: bytes, system_prompt: str) -> ProviderAnswer:
        self.calls += 1
        if self.fail:
            raise ProviderError(f"{self.name} outage")
        with Image.open(io.BytesIO(image_jpeg)) as decoded:
            landscape = decoded.width > decoded.height
        if "Find every goat" in system_prompt:
            text = json.dumps({"goats": [{"box": box} for box in self.detect_boxes]})
        elif "veterinary specialist" in system_prompt:
            text = SKIN_ANSWER if "skin, lips" in system_prompt else json.dumps({"conditions": []})
        else:
            text = FLAGGED_ANSWER if landscape else HEALTHY_ANSWER
        return ProviderAnswer(text=text, provider=self.name, model=self.model, latency_ms=1)


def test_rotation_primary_is_deterministic_and_wraps() -> None:
    a, b = CountingProvider(name="a"), CountingProvider(name="b")
    rotation = ProviderRotation([a, b])
    day1 = rotation.primary_for(dt.date(2026, 9, 14))
    # Same date → same provider, every call, no stored state.
    assert rotation.primary_for(dt.date(2026, 9, 14)) is day1
    # Consecutive ordinals alternate — Monday/Tuesday round-robin.
    ordinals = [dt.date(2026, 9, day).toordinal() for day in range(14, 18)]
    primaries = [rotation.primary_for(dt.date.fromordinal(o)).name for o in ordinals]
    assert primaries[0] != primaries[1]
    assert primaries[0] == primaries[2]


def test_rotation_secondary_follows_primary() -> None:
    a, b, c = (CountingProvider(name=n) for n in "abc")
    rotation = ProviderRotation([a, b, c])
    primary = rotation.primary_for(dt.date(2026, 9, 17))
    secondary = rotation.secondary_for(dt.date(2026, 9, 17))
    assert secondary is not None
    assert secondary is not primary
    assert secondary is rotation.primary_for(dt.date(2026, 9, 18))


def test_rotation_single_provider_has_no_secondary() -> None:
    rotation = ProviderRotation([CountingProvider(name="solo")])
    assert rotation.secondary_for(dt.date(2026, 9, 17)) is None


def test_rotation_rejects_empty() -> None:
    with pytest.raises(ValueError):
        ProviderRotation([])


def test_rotation_gate_falls_back_on_primary_failure() -> None:
    failing = CountingProvider(name="primary-down", fail=True)
    healthy_provider = CountingProvider(name="backup")
    rotation = ProviderRotation([failing, healthy_provider])

    async def call() -> Any:
        return await rotation.gate_with_fallback(failing, _jpeg_bytes(100, 50))

    outcome = asyncio.run(call())
    assert outcome.served_by == "backup"
    assert outcome.failed_providers == ("primary-down",)
    assert outcome.result.response.flagged is True  # landscape


def test_rotation_gate_exhausted_when_all_fail() -> None:
    providers = [CountingProvider(name="a", fail=True), CountingProvider(name="b", fail=True)]
    rotation = ProviderRotation(providers)

    async def call() -> Any:
        return await rotation.gate_with_fallback(providers[0], _jpeg_bytes(100, 50))

    with pytest.raises(GateExhaustedError) as excinfo:
        asyncio.run(call())
    assert set(excinfo.value.failed_providers) == {"a", "b"}


# --------------------------------------------------------------------------
# Unit: raw key parsing
# --------------------------------------------------------------------------


def test_parse_raw_key_happy_path() -> None:
    parsed = parse_raw_key("raw/42/2026-09-17/herd_photo_001.jpg", "raw")
    assert parsed is not None
    assert parsed.farm_id == 42
    assert parsed.captured_date == dt.date(2026, 9, 17)
    assert parsed.bucket is None


def test_parse_raw_key_with_bucket_segment() -> None:
    parsed = parse_raw_key("raw/42/2026-09-17/QUARANTINE/arrival.jpg", "raw")
    assert parsed is not None
    assert parsed.bucket == "QUARANTINE"


def test_parse_raw_key_rejects_unknown_bucket_code() -> None:
    # A bucket-shaped segment that is not a herd bucket code is a misplaced
    # key, not a whole-farm photo with a slashed filename.
    assert parse_raw_key("raw/42/2026-09-17/GARBAGE/x.jpg", "raw") is None


@pytest.mark.parametrize(
    "key",
    [
        "raw/42/not-a-date/photo.jpg",  # malformed date
        "raw/abc/2026-09-17/photo.jpg",  # farm id not numeric
        "raw/2026-09-17/photo.jpg",  # missing farm segment
        "other/42/2026-09-17/photo.jpg",  # wrong prefix
        "raw/42/2026-09-17/",  # empty filename
        "raw/42/2026-13-45/photo.jpg",  # impossible date
    ],
)
def test_parse_raw_key_rejects_malformed(key: str) -> None:
    assert parse_raw_key(key, "raw") is None


# --------------------------------------------------------------------------
# Unit: image normalization
# --------------------------------------------------------------------------


def _jpeg_bytes(width: int, height: int) -> bytes:
    image = Image.new("RGB", (width, height), color=(120, 80, 40))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG")
    return buffer.getvalue()


def test_normalize_downscales_and_hashes() -> None:
    # A 6000x4000 (24 MP) "HD" photo must come back at most 1568 on the
    # long edge, with a hash that is stable across runs.
    big = _jpeg_bytes(6000, 4000)
    try:
        normalized = normalize_image(big, max_edge=1568)
    except ImageNormalizationError as exc:
        pytest.fail(f"The known-valid JPEG fixture must normalize successfully: {exc}")
    assert max(normalized.width, normalized.height) == 1568
    assert normalized.byte_size < len(big)
    try:
        again = normalize_image(big, max_edge=1568)
    except ImageNormalizationError as exc:
        pytest.fail(f"The known-valid JPEG fixture must normalize successfully: {exc}")
    assert again.sha256 == normalized.sha256


def test_normalize_small_image_kept_without_upscaling() -> None:
    small = _jpeg_bytes(640, 480)
    try:
        normalized = normalize_image(small, max_edge=1568)
    except ImageNormalizationError as exc:
        pytest.fail(f"The known-valid JPEG fixture must normalize successfully: {exc}")
    assert (normalized.width, normalized.height) == (640, 480)


def test_normalize_strips_exif_metadata() -> None:
    # Assert on the encoded bytes: an EXIF-free JPEG carries no APP1 "Exif"
    # segment at all, so GPS/camera metadata cannot survive re-encoding.
    source = Image.new("RGB", (800, 600))
    exif = Image.Exif()
    exif[0x010F] = "TestCam"  # Make — any tag proves the EXIF block strips
    buffer = io.BytesIO()
    source.save(buffer, format="JPEG", exif=exif)
    assert b"Exif" in buffer.getvalue()
    try:
        normalized = normalize_image(buffer.getvalue(), max_edge=1568)
    except ImageNormalizationError as exc:
        pytest.fail(f"The known-valid JPEG fixture must normalize successfully: {exc}")
    assert b"Exif" not in normalized.data


def test_provider_label_cannot_impersonate_server_owned_healthy_control() -> None:
    image = ScreeningImage(
        farm_id=1,
        s3_bucket="test-bucket",
        s3_key="raw/1/2026-10-04/photo.jpg",
        status="PENDING",
    )
    finding = _add_finding(
        image,
        1,
        region=None,
        label="Routine quality-control review",
        confidence=0.5,
        note=None,
    )

    assert finding.label == "Model finding: Routine quality-control review"
    assert finding.evaluation_kind == "POSITIVE_FINDING"


def test_normalize_rejects_non_image() -> None:
    with pytest.raises(ImageNormalizationError):
        normalize_image(b"definitely not a jpeg", max_edge=1568)


def test_normalize_requires_magic_and_declared_format_to_agree() -> None:
    jpeg = _jpeg_bytes(640, 480)
    with pytest.raises(ImageNormalizationError, match="magic bytes"):
        normalize_image(jpeg, max_edge=1568, expected_content_type="image/png")


def test_normalize_rejects_supported_by_pillow_but_disallowed_source_format() -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64)).save(buffer, format="GIF")
    with pytest.raises(ImageNormalizationError, match="only JPEG and PNG"):
        normalize_image(buffer.getvalue(), max_edge=1568)


# --------------------------------------------------------------------------
# Unit: provider adapters against a mocked transport
# --------------------------------------------------------------------------


def _provider_settings() -> Settings:
    return Settings(
        environment="development",
        screening_enabled=True,
        s3_bucket="goat-photos",
        s3_access_key_id=SecretStr("test-access"),
        s3_secret_access_key=SecretStr("test-secret"),
        screening_provider="anthropic",
        screening_anthropic_api_key=SecretStr("test-anthropic-key"),
        screening_openai_api_key=SecretStr("test-openai-key"),
    )


def _anthropic_payload(answer: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": answer}]}


def _openai_payload(answer: str) -> dict[str, Any]:
    return {"choices": [{"message": {"content": answer}}]}


def test_anthropic_provider_sends_image_and_parses_answer() -> None:
    # asyncio.run (not an async test) so the provider contract is verified
    # even under --mutation-pure runs without PostgreSQL.
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("x-api-key")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=_anthropic_payload(FLAGGED_ANSWER))

    async def call() -> GateCallResult:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = AnthropicProvider(_provider_settings(), client=client)
        try:
            return await run_gate(provider, _jpeg_bytes(100, 100))
        finally:
            await client.aclose()

    result = asyncio.run(call())

    assert captured["url"] == "https://api.anthropic.com/v1/messages"
    assert captured["auth"] == "test-anthropic-key"
    body = captured["body"]
    assert body["model"] == "claude-sonnet-4-5"
    image_block = body["messages"][0]["content"][0]["source"]
    assert image_block["media_type"] == "image/jpeg"
    # The image really is our JPEG, base64-encoded.
    assert base64.b64decode(image_block["data"])[:2] == b"\xff\xd8"
    assert result.response.flagged is True
    assert result.provider == "anthropic"
    assert result.latency_ms >= 0


def test_openai_compatible_provider_contract() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=_openai_payload(HEALTHY_ANSWER))

    async def call() -> GateCallResult:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = OpenAICompatibleProvider(_provider_settings(), client=client)
        try:
            return await run_gate(provider, _jpeg_bytes(100, 100))
        finally:
            await client.aclose()

    result = asyncio.run(call())

    assert captured["url"] == "https://api.openai.com/v1/chat/completions"
    assert captured["auth"] == "Bearer test-openai-key"
    assert captured["body"]["response_format"] == {"type": "json_object"}
    assert result.response.flagged is False
    assert result.provider == "openai_compatible"


def test_provider_http_failure_raises_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "overloaded"})

    async def call() -> GateCallResult:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = AnthropicProvider(_provider_settings(), client=client)
        try:
            return await run_gate(provider, _jpeg_bytes(100, 100))
        finally:
            await client.aclose()

    with pytest.raises(ProviderError):
        asyncio.run(call())


def _scripted_transport(
    *outcomes: httpx.Response | Exception,
) -> tuple[httpx.MockTransport, list[int]]:
    """One scripted outcome per POST; counts every transport call made."""
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return httpx.MockTransport(handler), calls


def _run_post(transport: httpx.MockTransport) -> httpx.Response:
    async def call() -> httpx.Response:
        client = httpx.AsyncClient(transport=transport)
        try:
            return await _post_with_one_retry(
                client, "https://vision.test/gate", headers={}, json={"probe": 1}
            )
        finally:
            await client.aclose()

    return asyncio.run(call())


def test_post_with_one_retry_recovers_from_a_transport_timeout() -> None:
    transport, calls = _scripted_transport(
        httpx.ConnectTimeout("edge reset"), httpx.Response(200, json={"ok": True})
    )
    assert _run_post(transport).status_code == 200
    assert len(calls) == 2


def test_post_with_one_retry_raises_provider_error_on_persistent_timeout() -> None:
    transport, calls = _scripted_transport(
        httpx.ReadTimeout("still wedged"), httpx.ReadTimeout("still wedged")
    )
    with pytest.raises(ProviderError):
        _run_post(transport)
    assert len(calls) == 2


def test_post_with_one_retry_recovers_from_a_5xx_blip() -> None:
    transport, calls = _scripted_transport(
        httpx.Response(500, json={"error": "overloaded"}),
        httpx.Response(200, json={"ok": True}),
    )
    assert _run_post(transport).status_code == 200
    assert len(calls) == 2


def test_post_with_one_retry_does_not_retry_a_4xx_answer() -> None:
    # The endpoint answered and refused the request; retrying a 400 would
    # double-bill the same rejected call.
    transport, calls = _scripted_transport(httpx.Response(400, json={"error": "bad request"}))
    with pytest.raises(httpx.HTTPStatusError):
        _run_post(transport)
    assert len(calls) == 1


# --------------------------------------------------------------------------
# Unit: settings (rotation parsing + fail-closed checks)
# --------------------------------------------------------------------------


def _rotation_entries() -> list[ScreeningRotationProvider]:
    return [
        ScreeningRotationProvider(
            kind="anthropic", name="claude", model="claude-sonnet-4-5", api_key=SecretStr("k1")
        ),
        ScreeningRotationProvider(
            kind="openai_compatible",
            name="glm",
            base_url="https://open.bigmodel.cn/api/paas/v4",
            model="glm-4.6v",
            api_key=SecretStr("k2"),
        ),
    ]


def test_rotation_settings_parse_and_enable() -> None:
    settings = Settings(
        environment="development",
        screening_enabled=True,
        s3_bucket="goat-photos",
        s3_access_key_id=SecretStr("a"),
        s3_secret_access_key=SecretStr("b"),
        screening_provider_rotation=_rotation_entries(),
    )
    assert [entry.name for entry in settings.screening_provider_rotation] == ["claude", "glm"]


def test_rotation_settings_reject_duplicate_names() -> None:
    entries = [
        ScreeningRotationProvider(kind="anthropic", name="x", model="m", api_key=SecretStr("k")),
        ScreeningRotationProvider(
            kind="openai_compatible", name="x", model="m", api_key=SecretStr("k")
        ),
    ]
    with pytest.raises(ValueError, match="duplicate provider names"):
        Settings(
            environment="development",
            screening_enabled=True,
            s3_bucket="goat-photos",
            s3_access_key_id=SecretStr("a"),
            s3_secret_access_key=SecretStr("b"),
            screening_provider_rotation=entries,
        )


def test_rotation_settings_reject_blank_api_key() -> None:
    entries = [
        ScreeningRotationProvider(kind="anthropic", name="x", model="m", api_key=SecretStr(" "))
    ]
    with pytest.raises(ValueError, match="blank api_key"):
        Settings(
            environment="development",
            screening_enabled=True,
            s3_bucket="goat-photos",
            s3_access_key_id=SecretStr("a"),
            s3_secret_access_key=SecretStr("b"),
            screening_provider_rotation=entries,
        )


def test_rotation_provider_name_must_be_slug() -> None:
    with pytest.raises(ValueError):
        ScreeningRotationProvider(
            kind="anthropic", name="Not A Slug!", model="m", api_key=SecretStr("k")
        )


def test_presign_post_binds_direct_upload_metadata_and_size() -> None:
    storage = ScreeningStorage(_cycle_settings())
    signed = storage.presign_post(
        "raw/1/2026-09-17/BREEDING/7-abc.jpg",
        content_type="image/jpeg",
        upload_token="x" * 32,
        max_bytes=25 * 1024 * 1024,
    )
    # SigV4 signing is local.  Unlike a PUT URL, a POST policy lets S3
    # enforce MIME, opaque pre-registration token, and byte range itself.
    assert signed.url.startswith("https://")
    assert signed.fields["Content-Type"] == "image/jpeg"
    assert signed.fields["x-amz-meta-screening-token"] == "x" * 32
    policy = json.loads(base64.b64decode(signed.fields["policy"]))
    # The browser's multipart framing counts toward S3's policy range.  A
    # bounded allowance means a file exactly at our advertised 25 MiB object
    # cap remains uploadable; the worker still rejects an object above it.
    assert ["content-length-range", 1, 25 * 1024 * 1024 + 64 * 1024] in policy["conditions"]
    assert {"Content-Type": "image/jpeg"} in policy["conditions"]
    assert {"x-amz-meta-screening-token": "x" * 32} in policy["conditions"]


@pytest.mark.parametrize("region", ["us-east-1", "ap-south-1"])
def test_aws_presigned_post_uses_the_documented_regional_virtual_host(region: str) -> None:
    """CSP/CORS can name one stable AWS origin, including us-east-1."""
    settings = _cycle_settings()
    settings.s3_region = region
    storage = ScreeningStorage(settings)
    signed = storage.presign_post(
        "raw/1/2026-09-17/BREEDING/7-abc.jpg",
        content_type="image/jpeg",
        upload_token="x" * 32,
        max_bytes=25 * 1024 * 1024,
    )
    assert signed.url == f"https://goat-photos.s3.{region}.amazonaws.com/"


def test_s3_client_bounds_sync_network_waits_for_worker_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``to_thread`` work must not inherit botocore's minute-long defaults."""
    captured: list[dict[str, object]] = []
    sentinel = object()

    class DeleteClient:
        def __init__(self) -> None:
            self.versioning_calls = 0
            self.head_calls = 0

        def get_bucket_versioning(self, **_params: object) -> dict[str, str]:
            self.versioning_calls += 1
            return {}

        def head_object(self, **_params: object) -> dict[str, object]:
            self.head_calls += 1
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "missing"}},
                "HeadObject",
            )

    delete_client = DeleteClient()

    def fake_client(*args: object, **kwargs: object) -> object:
        call = {"args": args, **kwargs}
        captured.append(call)
        config: Any = kwargs["config"]
        return (
            delete_client
            if config.connect_timeout == _S3_DELETE_CONNECT_TIMEOUT_SECONDS
            else sentinel
        )

    monkeypatch.setattr("app.services.screening.s3.boto3.client", fake_client)
    storage = ScreeningStorage(_cycle_settings())
    assert storage._ensure_client() is sentinel
    normal_config: Any = captured[0]["config"]
    assert normal_config.connect_timeout == _S3_CONNECT_TIMEOUT_SECONDS
    assert normal_config.read_timeout == _S3_READ_TIMEOUT_SECONDS
    assert normal_config.retries["total_max_attempts"] == _S3_TOTAL_MAX_ATTEMPTS
    assert normal_config.s3["addressing_style"] == "virtual"
    assert normal_config.s3["us_east_1_regional_endpoint"] == "regional"

    # Exercise the public primitive, not only its helper: this proves
    # permanent deletion selects the stricter client in production.
    storage.delete_permanently(["raw/1/already-absent.jpg"])
    delete_config: Any = captured[1]["config"]
    assert delete_config.connect_timeout == _S3_DELETE_CONNECT_TIMEOUT_SECONDS
    assert delete_config.read_timeout == _S3_DELETE_READ_TIMEOUT_SECONDS
    assert delete_config.retries["total_max_attempts"] == _S3_TOTAL_MAX_ATTEMPTS
    assert delete_client.versioning_calls == 1
    assert delete_client.head_calls == 2
    assert _S3_PERMANENT_DELETE_MAX_NETWORK_CALLS == 7
    assert _S3_PERMANENT_DELETE_TIMEOUT_BUDGET_SECONDS < 40


def test_download_uses_conditional_snapshot_and_hard_stream_cap() -> None:
    class Body:
        def __init__(self, chunks: list[bytes]) -> None:
            self.chunks = chunks
            self.read_sizes: list[int] = []
            self.closed = False

        def read(self, amount: int) -> bytes:
            self.read_sizes.append(amount)
            return self.chunks.pop(0) if self.chunks else b""

        def close(self) -> None:
            self.closed = True

    class Client:
        def __init__(self, body: Body) -> None:
            self.body = body
            self.params: dict[str, object] | None = None

        def get_object(self, **params: object) -> dict[str, object]:
            self.params = params
            # A lying ContentLength is intentional: streaming must still
            # refuse the fourth byte under a three-byte cap.
            return {"ContentLength": 3, "Body": self.body}

    storage = ScreeningStorage(_cycle_settings())
    body = Body([b"abcd"])
    client = Client(body)
    storage._client = client  # type: ignore[assignment]  # isolated sync transport fake
    with pytest.raises(ScreeningObjectTooLargeError, match="while streaming"):
        storage.download("raw/1/p.jpg", max_bytes=3, etag='"stable-etag"')
    assert client.params is not None
    assert client.params["IfMatch"] == '"stable-etag"'
    assert body.read_sizes == [4]
    assert body.closed is True


def test_permanent_delete_removes_versions_and_delete_markers() -> None:
    class Client:
        def __init__(self) -> None:
            self.deleted: list[dict[str, str]] = []
            self.current_key_deletes: list[str] = []
            self.purged = False

        def get_bucket_versioning(self, **_params: object) -> dict[str, str]:
            return {"Status": "Enabled"}

        def list_object_versions(self, **params: object) -> dict[str, object]:
            key = cast(str, params["Prefix"])
            if self.purged:
                return {"IsTruncated": False, "Versions": [], "DeleteMarkers": []}
            return {
                "IsTruncated": False,
                "Versions": [
                    {"Key": key, "VersionId": "v2"},
                    {"Key": key, "VersionId": "v1"},
                    {"Key": f"{key}.other", "VersionId": "not-this-key"},
                ],
                "DeleteMarkers": [{"Key": key, "VersionId": "marker"}],
            }

        def delete_object(self, **params: object) -> None:
            self.current_key_deletes.append(cast(str, params["Key"]))

        def delete_objects(self, **params: object) -> dict[str, object]:
            payload = cast(dict[str, object], params["Delete"])
            self.deleted.extend(cast(list[dict[str, str]], payload["Objects"]))
            self.purged = True
            return {}

        def head_object(self, **params: object) -> dict[str, object]:
            if not self.current_key_deletes:
                return {"ContentLength": 1}
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "missing"}},
                "HeadObject",
            )

    storage = ScreeningStorage(_cycle_settings())
    client = Client()
    storage._delete_client = client  # type: ignore[assignment]
    storage.delete_permanently(["raw/1/photo.jpg"])
    assert client.current_key_deletes == ["raw/1/photo.jpg"]
    assert client.deleted == [
        {"Key": "raw/1/photo.jpg", "VersionId": "v2"},
        {"Key": "raw/1/photo.jpg", "VersionId": "v1"},
        {"Key": "raw/1/photo.jpg", "VersionId": "marker"},
    ]


def test_permanent_delete_fails_closed_when_object_still_exists() -> None:
    class Client:
        def get_bucket_versioning(self, **_params: object) -> dict[str, str]:
            return {}

        def delete_object(self, **_params: object) -> None:
            return None

        def head_object(self, **_params: object) -> dict[str, object]:
            return {"ContentLength": 1}

    storage = ScreeningStorage(_cycle_settings())
    storage._delete_client = Client()  # type: ignore[assignment]
    with pytest.raises(ScreeningStorageError, match="could not verify absence"):
        storage.delete_permanently(["raw/1/photo.jpg"])


def test_permanent_delete_makes_bounded_page_progress_and_resumes() -> None:
    key = "raw/1/many-versions.jpg"

    class Client:
        def __init__(self) -> None:
            self.versions = [f"v{index}" for index in range(4_500)]
            self.batch_sizes: list[int] = []

        def get_bucket_versioning(self, **_params: object) -> dict[str, str]:
            return {"Status": "Enabled"}

        def delete_object(self, **_params: object) -> None:
            return None

        def list_object_versions(self, **params: object) -> dict[str, object]:
            assert params["MaxKeys"] == 1_000
            page = self.versions[:1_000]
            return {
                "IsTruncated": len(self.versions) > len(page),
                "Versions": [{"Key": key, "VersionId": version} for version in page],
                "DeleteMarkers": [],
            }

        def delete_objects(self, **params: object) -> dict[str, object]:
            payload = cast(dict[str, object], params["Delete"])
            objects = cast(list[dict[str, str]], payload["Objects"])
            self.batch_sizes.append(len(objects))
            deleted = {item["VersionId"] for item in objects}
            self.versions = [version for version in self.versions if version not in deleted]
            return {}

        def head_object(self, **_params: object) -> dict[str, object]:
            if self.versions:
                return {"ContentLength": 1}
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "missing"}},
                "HeadObject",
            )

    storage = ScreeningStorage(_cycle_settings())
    client = Client()
    storage._delete_client = client  # type: ignore[assignment]

    for expected_remaining in (3_500, 2_500, 1_500, 500):
        with pytest.raises(ScreeningStorageError, match="bounded progress"):
            storage.delete_permanently([key])
        assert len(client.versions) == expected_remaining
    storage.delete_permanently([key])
    assert client.versions == []
    assert max(client.batch_sizes) <= 1_000


def test_permanent_delete_is_idempotent_across_single_key_retries() -> None:
    first_key = "raw/1/first.jpg"
    second_key = "raw/1/second.jpg"

    class Client:
        def __init__(self) -> None:
            self.present = {first_key, second_key}
            self.fail_second_once = True
            self.deletes: list[str] = []

        def get_bucket_versioning(self, **_params: object) -> dict[str, str]:
            return {}

        def delete_object(self, **params: object) -> None:
            key = cast(str, params["Key"])
            self.deletes.append(key)
            if key == second_key and self.fail_second_once:
                self.fail_second_once = False
                raise ClientError(
                    {"Error": {"Code": "ServiceUnavailable", "Message": "retry"}},
                    "DeleteObject",
                )
            self.present.discard(key)

        def head_object(self, **params: object) -> dict[str, object]:
            key = cast(str, params["Key"])
            if key in self.present:
                return {"ContentLength": 1}
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "missing"}},
                "HeadObject",
            )

    storage = ScreeningStorage(_cycle_settings())
    client = Client()
    storage._delete_client = client  # type: ignore[assignment]

    storage.delete_permanently([first_key])
    with pytest.raises(ScreeningStorageError, match="permanent delete failed"):
        storage.delete_permanently([second_key])
    assert client.present == {second_key}

    # Re-probing a durable earlier checkpoint is harmless and does not create
    # a redundant current-key deletion/delete marker.
    storage.delete_permanently([first_key])
    storage.delete_permanently([second_key])
    assert client.present == set()
    # The retry probes the already-cleared first key and does not recreate a
    # versioned delete marker / repeat an unnecessary current-key delete.
    assert client.deletes == [first_key, second_key, second_key]


def test_permanent_delete_rejects_unbounded_multi_key_call_before_s3() -> None:
    class Client:
        def get_bucket_versioning(self, **_params: object) -> dict[str, str]:
            raise AssertionError("key-count validation must precede S3")

    storage = ScreeningStorage(_cycle_settings())
    storage._client = Client()  # type: ignore[assignment]
    with pytest.raises(ScreeningStorageError, match="at most 1 exact keys"):
        storage.delete_permanently(["raw/1/first.jpg", "raw/1/second.jpg"])


def test_screening_settings_require_full_config_when_enabled() -> None:
    # The fail-closed gate: enabling screening without credentials must
    # refuse to construct Settings at all.
    with pytest.raises(ValueError, match="incomplete screening config"):
        Settings(environment="development", screening_enabled=True)


@pytest.mark.parametrize("settings_type", [Settings, ScreeningWorkerSettings])
@pytest.mark.parametrize(
    "invalid_field",
    ["s3_bucket", "s3_access_key_id", "s3_secret_access_key", "screening_anthropic_api_key"],
)
def test_screening_settings_reject_whitespace_only_standard_credentials(
    settings_type: type[Settings] | type[ScreeningWorkerSettings], invalid_field: str
) -> None:
    """A truthy SecretStr containing only spaces is not a usable credential.

    Exercise both the API and least-privilege worker projections: they share
    one screening configuration contract and must fail closed identically.
    """
    values: dict[str, object] = {
        "environment": "development",
        "screening_enabled": True,
        "s3_bucket": "goat-photos",
        "s3_access_key_id": "access-key",
        "s3_secret_access_key": "secret-key",
        "screening_anthropic_api_key": "provider-key",
    }
    values[invalid_field] = " \t "
    with pytest.raises(ValueError, match="incomplete screening config"):
        settings_type.model_validate(values)


def test_screening_settings_reject_plain_http_provider_url() -> None:
    with pytest.raises(ValueError, match="https"):
        Settings(
            environment="development",
            screening_anthropic_base_url="http://api.example.com",
        )


@pytest.mark.parametrize("settings_type", [Settings, ScreeningWorkerSettings])
def test_screening_settings_reject_stale_horizon_below_worst_cascade(
    settings_type: type[Settings] | type[ScreeningWorkerSettings],
) -> None:
    """2026-09-20 audit P2-10: a stale-PROCESSING horizon shorter than one
    worst-case cascade lets a second worker stale-reclaim a live row
    mid-cascade — duplicate runs, duplicate findings, double provider
    billing.  The pathological timeout/horizon pair must be rejected while
    Settings is being constructed (boot), not surface later as a runtime
    race.  Both the API and the least-privilege worker projection share the
    cross-validator and must fail closed identically."""
    values: dict[str, object] = {
        "environment": "development",
        "screening_enabled": True,
        "s3_bucket": "goat-photos",
        "s3_access_key_id": "access-key",
        "s3_secret_access_key": "secret-key",
        "screening_anthropic_api_key": "provider-key",
        "screening_provider_timeout_seconds": 600,
        "screening_stale_processing_after_seconds": 600,
    }
    # One provider at a 600s timeout needs (2·1+6)·600 = 4800s of horizon;
    # 600s is far inside the pathological band.
    with pytest.raises(ValueError, match="worst-case cascade"):
        settings_type.model_validate(values)


@pytest.mark.parametrize("settings_type", [Settings, ScreeningWorkerSettings])
def test_screening_settings_accept_stale_horizon_at_worst_cascade_boundary(
    settings_type: type[Settings] | type[ScreeningWorkerSettings],
) -> None:
    """The cross-validator's boundary is legal: with one provider at a 75s
    timeout one worst-case cascade is exactly (2·1+6)·75 = 600s, so a
    correctly sized horizon must still construct."""
    values: dict[str, object] = {
        "environment": "development",
        "screening_enabled": True,
        "s3_bucket": "goat-photos",
        "s3_access_key_id": "access-key",
        "s3_secret_access_key": "secret-key",
        "screening_anthropic_api_key": "provider-key",
        "screening_provider_timeout_seconds": 75,
        "screening_stale_processing_after_seconds": 600,
    }
    settings = settings_type.model_validate(values)
    assert settings.screening_stale_processing_after_seconds == 600


def test_derivative_keys_use_full_digest_and_database_identity() -> None:
    """New chains cannot race retention by sharing a derivative key."""
    captured = dt.date(2026, 9, 17)
    first = "a" * 16 + "1" * 48
    second = "a" * 16 + "2" * 48
    first_image_key = normalized_derivative_key(7, captured, 101, first)
    second_image_key = normalized_derivative_key(7, captured, 101, second)
    other_image_key = normalized_derivative_key(7, captured, 102, first)
    first_crop_key = cropped_derivative_key(7, captured, 101, 501, first, 0)
    second_crop_key = cropped_derivative_key(7, captured, 101, 501, second, 0)
    other_crop_key = cropped_derivative_key(7, captured, 101, 502, first, 0)

    assert first_image_key != second_image_key
    assert first_image_key != other_image_key
    assert first_crop_key != second_crop_key
    assert first_crop_key != other_crop_key
    assert first_image_key.endswith(f"/{first}.jpg")
    assert "/images/101/" in first_image_key
    assert first_crop_key.endswith(f"/501/{first}-c0.jpg")


# --------------------------------------------------------------------------
# Unit: detection contract + cropper
# --------------------------------------------------------------------------

TWO_GOAT_ANSWER = json.dumps(
    {"goats": [{"box": [100, 100, 600, 300]}, {"box": [700, 100, 250, 600]}]}
)


def test_detection_parse_two_goats() -> None:
    boxes = parse_detection_response(TWO_GOAT_ANSWER, max_goats=8)
    assert [(b.x, b.y, b.w, b.h) for b in boxes] == [(100, 100, 600, 300), (700, 100, 250, 600)]


def test_detection_parse_strips_fences_and_prose() -> None:
    chatty = f"Sure!\n```json\n{TWO_GOAT_ANSWER}\n```"
    assert len(parse_detection_response(chatty, max_goats=8)) == 2


def test_detection_parse_drops_degenerate_and_caps_count() -> None:
    noisy = json.dumps(
        {
            "goats": [
                {"box": [10, 10, 5, 5]},  # whisker sliver → noise
                {"box": [0, 0, 500, 500]},
                {"box": [500, 0, 500, 500]},
                {"box": [0, 500, 500, 500]},
            ]
        }
    )
    assert len(parse_detection_response(noisy, max_goats=2)) == 2  # capped


def test_detection_parse_clamps_out_of_frame_boxes() -> None:
    sloppy = json.dumps({"goats": [{"box": [-50, -10, 900, 1200]}]})
    (box,) = parse_detection_response(sloppy, max_goats=4)
    assert (box.x, box.y, box.w, box.h) == (0, 0, 900, 1000)


def test_detection_parse_garbage_raises() -> None:
    with pytest.raises(DetectionParseError):
        parse_detection_response("no json", max_goats=4)


# 2026-09-20 audit P1-2: the detection contract must answer the same
# malformed-but-valid-JSON shapes as the specialist contract (see the
# specialist section) with a controlled outcome — an empty box list or a
# DetectionParseError the rotation's fallback chain can catch, never a raw
# TypeError that would crash the per-image handler.


@pytest.mark.parametrize(
    "answer",
    [
        json.dumps({"unrelated": True}),  # key missing entirely
        json.dumps({"goats": None}),  # null = "no goats" phrasing
        json.dumps({"goats": {}}),  # empty wrapper object
        json.dumps({"goats": [1, "two", None]}),  # garbage items drop, not crash
    ],
)
def test_detection_parse_tolerates_degenerate_but_valid_json(answer: str) -> None:
    assert parse_detection_response(answer, max_goats=4) == []


@pytest.mark.parametrize(
    "answer",
    [
        json.dumps({"goats": 3}),  # scalar number value
        json.dumps({"goats": "two goats"}),  # scalar string value
        json.dumps({"goats": {"box": [1, 2, 3, 4]}}),  # non-empty wrapper object
        "42",  # top-level number
        '"goats everywhere"',  # top-level string
    ],
)
def test_detection_parse_rejects_non_list_shapes_with_controlled_error(answer: str) -> None:
    with pytest.raises(DetectionParseError):
        parse_detection_response(answer, max_goats=4)


def test_crop_image_cuts_the_box_with_margin() -> None:
    source = _jpeg_bytes(1000, 500)
    try:
        cropped = crop_image(source, (500, 250, 300, 250))
    except CropError as exc:
        pytest.fail(f"A usable known-valid detection crop must succeed: {exc}")
    # x: 0.5*1000 - 50 = 450 .. 0.8*1000 + 50 = 850 → 400 wide
    # y: 0.25*500 - 25 = 100 .. 0.5*500 + 25 = 275 → 175 tall
    assert (cropped.width, cropped.height) == (400, 175)
    assert cropped.sha256


def test_crop_image_clamps_at_frame_edges() -> None:
    source = _jpeg_bytes(1000, 500)
    try:
        cropped = crop_image(source, (0, 0, 100, 100))
    except CropError as exc:
        pytest.fail(f"A usable known-valid detection crop must succeed: {exc}")
    assert cropped.width <= 100 + 100  # 10% + margin, but never past 0..1000
    assert cropped.height <= 50 + 50
    assert cropped.width > 0 and cropped.height > 0


def test_crop_image_degenerate_box_raises() -> None:
    # Margin is 5% of a tiny frame, so a near-corner sliver collapses
    # below the 8px minimum and must raise rather than send an empty image.
    source = _jpeg_bytes(100, 60)
    with pytest.raises(CropError):
        crop_image(source, (990, 990, 10, 10))


def test_detection_box_clamped_helper() -> None:
    assert DetectionBox(x=-5, y=1200, w=0, h=2000).clamped() == DetectionBox(0, 1000, 1, 1000)


# --------------------------------------------------------------------------
# Integration: full cascade + review API (real PostgreSQL, like the suite)
# --------------------------------------------------------------------------


@dataclass
class FakeStorage(ScreeningStorage):
    """In-memory stand-in for ScreeningStorage: no network, per-test."""

    objects: dict[str, bytes] = field(default_factory=dict)
    uploaded: dict[str, bytes] = field(default_factory=dict)
    # HEAD-probe overrides: lets a test report an oversized object without
    # materializing 25+ MB of fake bytes in memory.
    sizes: dict[str, int] = field(default_factory=dict)
    content_types: dict[str, str] = field(default_factory=dict)
    metadata: dict[str, dict[str, str]] = field(default_factory=dict)
    etags: dict[str, str] = field(default_factory=dict)
    # Simulates an overwrite between the worker's HEAD and conditional GET.
    changed_before_download: set[str] = field(default_factory=set)
    download_attempts: list[str] = field(default_factory=list)
    deleted_permanently: list[str] = field(default_factory=list)
    delete_failures_remaining: int = 0

    def __post_init__(self) -> None:
        super().__init__(_cycle_settings())

    @property
    def bucket(self) -> str:
        return "goat-photos"

    def object_info(self, key: str) -> ScreeningObjectInfo | None:
        if key in self.sizes:
            size = self.sizes[key]
        else:
            blob = self.objects.get(key)
            if blob is None:
                return None
            size = len(blob)
        return ScreeningObjectInfo(
            size=size,
            etag=self.etags.get(key, f'"fake-{key}"'),
            version_id=None,
            content_type=self.content_types.get(key),
            metadata=self.metadata.get(key, {}),
        )

    def download(
        self,
        key: str,
        *,
        max_bytes: int,
        etag: str | None = None,
        version_id: str | None = None,
    ) -> bytes:
        self.download_attempts.append(key)
        if key in self.changed_before_download:
            raise ScreeningObjectChangedError(f"object changed while being claimed: {key!r}")
        if key not in self.objects:
            # Mirrors the real client's NoSuchKey → ScreeningObjectMissingError.
            raise ScreeningObjectMissingError(f"object not in bucket yet: {key!r}")
        blob = self.objects[key]
        if len(blob) > max_bytes:
            raise ScreeningObjectTooLargeError(f"object exceeds {max_bytes} byte download cap")
        return blob

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        self.uploaded[key] = data
        self.objects[key] = data

    def delete_permanently(self, keys: Sequence[str]) -> None:
        if self.delete_failures_remaining > 0:
            self.delete_failures_remaining -= 1
            raise ScreeningStorageError("simulated permanent-delete failure")
        for key in keys:
            self.deleted_permanently.append(key)
            self.objects.pop(key, None)
            self.sizes.pop(key, None)

    def presign_get(self, key: str) -> str:
        return f"https://fake-local/{self.bucket}/{key}"


def _cycle_settings(
    *,
    crop_detection: bool = False,
    max_images_per_cycle: int = 10,
) -> Settings:
    return Settings(
        environment="development",
        screening_enabled=True,
        s3_bucket="goat-photos",
        s3_access_key_id=SecretStr("test-access"),
        s3_secret_access_key=SecretStr("test-secret"),
        screening_provider="anthropic",
        screening_anthropic_api_key=SecretStr("test-key"),
        screening_max_images_per_cycle=max_images_per_cycle,
        screening_crop_detection_enabled=crop_detection,
    )


async def _register_fake_objects(
    db: AsyncSession,
    farm_id: int,
    storage: FakeStorage,
    *,
    keys: list[str] | None = None,
) -> None:
    """Create the DB-side pre-registrations an API upload would create.

    The worker intentionally no longer converts arbitrary raw-prefix objects
    into tenant rows.  Pipeline tests that use an in-memory object store must
    therefore declare which objects were accepted through the trusted intake
    path before asking the worker to process them.
    """
    for key in keys if keys is not None else sorted(storage.objects):
        parsed = parse_raw_key(key, "raw")
        if parsed is None or parsed.farm_id != farm_id:
            continue
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                bucket=parsed.bucket,
                s3_bucket=storage.bucket,
                s3_key=key,
                captured_date=parsed.captured_date,
                status="PENDING",
            )
        )
    await db.commit()


def _next_local_midnight(instant: dt.datetime, timezone_name: str = "Asia/Kolkata") -> dt.datetime:
    """The farm-local midnight after ``instant`` (naive UTC in and out)."""
    zone = ZoneInfo(timezone_name)
    local_day = instant.replace(tzinfo=dt.UTC).astimezone(zone).date()
    midnight = dt.datetime.combine(local_day + dt.timedelta(days=1), dt.time.min, tzinfo=zone)
    return midnight.astimezone(dt.UTC).replace(tzinfo=None)


def _tokened_upload_row(
    farm_id: int,
    storage: FakeStorage,
    name: str,
    *,
    created_at: dt.datetime,
    raw: bytes | None,
    token: str,
    cleanup_due: dt.datetime | None = None,
) -> ScreeningImage:
    """A direct-POST registration exactly as request_upload writes it.

    ``raw`` is what the phone delivered under the form's policy (token
    metadata and declared type); ``None`` means the bytes never arrived. The
    cleanup obligation falls due at issue + expiry + one hour, as the API
    sets it, unless the test names another instant.
    """
    captured = created_at.date()
    key = f"raw/{farm_id}/{captured.isoformat()}/BREEDING/{name}.jpg"
    if raw is not None:
        storage.objects[key] = raw
    storage.content_types[key] = "image/jpeg"
    storage.metadata[key] = {"screening-token": token}
    due = cleanup_due or raw_cleanup_deadline(
        created_at, _cycle_settings().screening_presign_expiry_seconds
    )
    return ScreeningImage(
        farm_id=farm_id,
        bucket="BREEDING",
        s3_bucket=storage.bucket,
        s3_key=key,
        upload_content_type="image/jpeg",
        upload_token=token,
        captured_date=captured,
        status="PENDING",
        created_at=created_at,
        updated_at=created_at,
        raw_cleanup_after=due,
        raw_cleanup_next_attempt_at=due,
    )


@dataclass
class ProbeRecordingStorage(FakeStorage):
    """FakeStorage that records every HEAD probe the worker makes."""

    head_probes: list[str] = field(default_factory=list)

    def object_info(self, key: str) -> ScreeningObjectInfo | None:
        self.head_probes.append(key)
        return super().object_info(key)


async def _seed_ingested_pending_photo(
    db: AsyncSession, farm_id: int, storage: FakeStorage, key: str, raw: bytes
) -> ScreeningImage:
    """A photo already stored and sanitised that waits for its farm's budget.

    screening-01 ingests every upload whatever the farm's daily AI budget,
    so the claim's budget window only ever holds back photos like this one:
    the derivative is durable, the raw upload is gone and the row is Pending.
    """
    parsed = parse_raw_key(key, "raw")
    assert parsed is not None
    image = ScreeningImage(
        farm_id=farm_id,
        bucket=parsed.bucket,
        s3_bucket=storage.bucket,
        s3_key=key,
        captured_date=parsed.captured_date,
        status="PENDING",
    )
    db.add(image)
    await db.flush()
    normalized = normalize_image(raw, _cycle_settings().screening_image_max_edge_px)
    derivative = normalized_derivative_key(
        farm_id, parsed.captured_date, image.id, normalized.sha256
    )
    storage.upload(derivative, normalized.data, "image/jpeg")
    image.normalized_key = derivative
    image.sha256 = normalized.sha256
    image.width = normalized.width
    image.height = normalized.height
    image.byte_size = normalized.byte_size
    await db.commit()
    return image


async def test_full_cycle_screens_flags_and_dedupes(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client, email="screening-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{today}/herd_wide.jpg"] = _jpeg_bytes(2000, 1000)
    storage.objects[f"raw/{farm_id}/{today}/pen_tall.jpg"] = _jpeg_bytes(1000, 2000)
    storage.objects[f"raw/{farm_id}/misplaced.txt"] = b"no date segment at all"
    storage.objects["raw/999999/2026-09-17/unknown_farm.jpg"] = _jpeg_bytes(300, 300)

    provider = CountingProvider(name="fake")
    rotation = ProviderRotation([provider])
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(db, _cycle_settings(), storage, rotation)
        images = list(
            (await db.execute(select(ScreeningImage).order_by(ScreeningImage.s3_key))).scalars()
        )

    assert (summary.healthy, summary.flagged) == (1, 1)
    # Only trusted pre-registrations become rows.  Raw malformed/unknown
    # objects are intentionally invisible to the worker's intake path.
    assert len(images) == 2
    by_key = {image.s3_key: image for image in images}
    wide = by_key[f"raw/{farm_id}/{today}/herd_wide.jpg"]
    tall = by_key[f"raw/{farm_id}/{today}/pen_tall.jpg"]
    assert wide.status == "FLAGGED"
    assert tall.status == "HEALTHY"
    assert wide.normalized_key and wide.normalized_key in storage.uploaded
    assert wide.sha256 != tall.sha256

    async with get_sessionmaker()() as db:
        findings = list((await db.execute(select(ScreeningFinding))).scalars())
        runs = list((await db.execute(select(ScreeningRun))).scalars())
    assert {run.run_status for run in runs} == {"OK"}
    assert all(run.provider == "fake" for run in runs)
    # The cascade: tall photo = gate only; wide photo = gate + skin
    # specialist (its mouth observation maps to SKIN) — findings carry the
    # specialist's vocabulary disease, not the gate's free-text label.
    assert provider.calls == 3
    wide_runs = [run for run in runs if run.image_id == wide.id]
    assert {run.stage for run in wide_runs} == {"GATE", "SPECIALIST_SKIN"}
    assert len(findings) == 1
    assert findings[0].label == "ORF"
    assert findings[0].severity == "moderate"
    assert findings[0].status == "PENDING_REVIEW"
    assert findings[0].region == "mouth"


async def test_raw_photo_is_deleted_after_derivative_and_retry_resumes_from_derivative(
    client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    headers = await owner_with_farm(client, email="screening-privacy@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = dt.date.today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/BREEDING/privacy.jpg"
    token = "p" * 32
    raw_image = Image.new("RGB", (1000, 2000), color=(120, 80, 40))
    raw_exif = Image.Exif()
    raw_exif[0x010F] = "Location-capable camera"
    raw_buffer = io.BytesIO()
    raw_image.save(raw_buffer, format="JPEG", exif=raw_exif)
    raw_bytes = raw_buffer.getvalue()
    assert b"Exif" in raw_bytes
    storage = FakeStorage(
        objects={key: raw_bytes},
        content_types={key: "image/jpeg"},
        metadata={key: {"screening-token": token}},
        delete_failures_remaining=1,
    )
    provider = CountingProvider(name="privacy-provider")
    caplog.set_level(logging.WARNING, logger="app.services.screening.pipeline")
    async with get_sessionmaker()() as db:
        image = ScreeningImage(
            farm_id=farm_id,
            bucket="BREEDING",
            s3_bucket=storage.bucket,
            s3_key=key,
            captured_date=dt.date.today(),
            upload_content_type="image/jpeg",
            upload_token=token,
            status="PENDING",
        )
        db.add(image)
        await db.commit()
        image_id = image.id
        first = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )

    assert first.errors == 1
    assert provider.calls == 0  # deletion precedes any provider disclosure
    async with get_sessionmaker()() as db:
        failed_image = await db.get(ScreeningImage, image_id)
        assert failed_image is not None
        assert failed_image.status == "ERROR"
        derivative_key = failed_image.normalized_key
        assert derivative_key is not None
        assert derivative_key in storage.objects
        assert failed_image.sha256 is not None
        await db.execute(
            update(ScreeningImage)
            .where(ScreeningImage.id == image_id)
            .values(updated_at=utcnow() - ERROR_RETRY_AFTER - dt.timedelta(seconds=1))
        )
        await db.commit()
        second = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )

    assert second.healthy == 1
    assert provider.calls == 1
    assert key not in storage.objects
    assert key in storage.deleted_permanently
    assert derivative_key in storage.objects
    assert b"Exif" not in storage.objects[derivative_key]
    async with get_sessionmaker()() as db:
        healthy_image = await db.get(ScreeningImage, image_id)
        assert healthy_image is not None
        assert healthy_image.status == "HEALTHY"
        assert healthy_image.upload_token is None
        assert healthy_image.upload_content_type is None
    assert key not in caplog.text
    assert "simulated permanent-delete failure" not in caplog.text
    assert "code=RAW_DELETE_FAILED" in caplog.text


async def test_rotation_cascade_runs_cross_check_and_specialists(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="rotation-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    business_day = today()
    capture_day = business_day.isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{capture_day}/wide.jpg"] = _jpeg_bytes(2000, 1000)
    storage.objects[f"raw/{farm_id}/{capture_day}/tall.jpg"] = _jpeg_bytes(1000, 2000)

    providers = [CountingProvider(name="alpha"), CountingProvider(name="beta")]
    rotation = ProviderRotation(providers)
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(db, _cycle_settings(), storage, rotation)

    assert (summary.healthy, summary.flagged) == (1, 1)
    primary = rotation.primary_for(business_day)
    secondary = rotation.secondary_for(business_day)
    assert secondary is not None

    async with get_sessionmaker()() as db:
        runs = list((await db.execute(select(ScreeningRun))).scalars())
    gate_runs = [run for run in runs if run.stage == "GATE"]
    cross_checks = [run for run in runs if run.stage == "CROSS_CHECK"]
    specialists = [run for run in runs if run.stage.startswith("SPECIALIST_")]

    # Every photo got its gate from the day's primary; only the flagged
    # photo earned the specialist + cross-check extra calls.
    assert all(run.provider == primary.name for run in gate_runs)
    assert len(specialists) == 1
    assert specialists[0].provider == primary.name
    assert specialists[0].detail is not None
    assert specialists[0].detail["conditions"] == [
        {
            "disease": "ORF",
            "confidence": 0.72,
            "severity": "moderate",
            "note": "raised crusty lesions on the lips",
        }
    ]
    assert (
        specialists[0].detail["response_sha256"] == hashlib.sha256(SKIN_ANSWER.encode()).hexdigest()
    )
    assert len(cross_checks) == 1
    assert cross_checks[0].provider == secondary.name
    assert cross_checks[0].verdict == "flagged"  # landscape → agrees
    assert cross_checks[0].detail is not None
    assert cross_checks[0].detail.get("agrees") is True
    assert cross_checks[0].detail["response"]["observations"][0]["region"] == "mouth"
    assert (
        cross_checks[0].detail["response_sha256"]
        == hashlib.sha256(FLAGGED_ANSWER.encode()).hexdigest()
    )
    flagged_gate = next(run for run in gate_runs if run.verdict == "flagged")
    assert flagged_gate.detail is not None
    assert flagged_gate.detail["response"]["observations"][0]["label"] == ("crusty scabs near lips")
    assert (
        flagged_gate.detail["response_sha256"]
        == hashlib.sha256(FLAGGED_ANSWER.encode()).hexdigest()
    )


async def test_rotation_primary_failure_falls_back_mid_cycle(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="fallback-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    business_day = today()
    capture_day = business_day.isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{capture_day}/wide.jpg"] = _jpeg_bytes(2000, 1000)

    failing = CountingProvider(name="primary-down", fail=True)
    backup = CountingProvider(name="backup")
    # The failing provider must actually be the day's primary for the
    # fallback path to be exercised deterministically.
    providers = [failing, backup]
    rotation = ProviderRotation(providers)
    if rotation.primary_for(business_day) is not failing:
        rotation = ProviderRotation([backup, failing])

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(db, _cycle_settings(), storage, rotation)

    assert summary.flagged == 1
    async with get_sessionmaker()() as db:
        runs = list((await db.execute(select(ScreeningRun))).scalars())
    # The failed primary attempt and the serving fallback each leave their
    # own run row (2026-10-01 audit, 02-3), so select by outcome — never the
    # first GATE row an unordered scan happens to return.
    gate_runs = [run for run in runs if run.stage == "GATE"]
    serving = [run for run in gate_runs if run.run_status == "OK"]
    failed = [run for run in gate_runs if run.run_status == "ERROR"]
    assert [run.provider for run in serving] == ["backup"]
    assert [run.provider for run in failed] == ["primary-down"]
    gate = serving[0]
    assert gate.detail is not None
    assert gate.detail.get("fallbacks_failed") == ["primary-down"]


async def test_second_cycle_is_idempotent_and_duplicates_skip(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="dedupe-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()
    photo = _jpeg_bytes(2000, 1000)

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{today}/a.jpg"] = photo
    rotation = ProviderRotation([CountingProvider(name="fake")])

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        first = await run_screening_cycle(db, _cycle_settings(), storage, rotation)

    # Same bytes under a NEW key: claimed, recognized as duplicate, skipped
    # instead of being billed to the model again.
    storage.objects[f"raw/{farm_id}/{today}/b_copy.jpg"] = photo
    async with get_sessionmaker()() as db:
        await _register_fake_objects(
            db,
            farm_id,
            storage,
            keys=[f"raw/{farm_id}/{today}/b_copy.jpg"],
        )
        second = await run_screening_cycle(db, _cycle_settings(), storage, rotation)

    assert (first.claimed, first.flagged) == (1, 1)
    assert (second.claimed, second.skipped) == (1, 1)
    assert second.flagged == 0


async def test_concurrent_identical_uploads_bill_only_the_canonical_image(
    client: httpx.AsyncClient,
) -> None:
    """A database content claim closes the two-worker de-duplication race.

    Hold the first worker inside its one healthy gate call.  The second worker
    has independently claimed and normalized a different intake row, but must
    observe the durable content reservation and SKIP without reaching the
    provider.  Prior status-only de-duplication let both calls through here.
    """
    headers = await owner_with_farm(client, email="concurrent-dedupe-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    photo = _jpeg_bytes(1000, 2000)  # healthy path = exactly one model call
    key_a = f"raw/{farm_id}/{capture_day}/a.jpg"
    key_b = f"raw/{farm_id}/{capture_day}/b_identical.jpg"
    storage = FakeStorage(objects={key_a: photo, key_b: photo})

    entered_provider = asyncio.Event()
    release_provider = asyncio.Event()

    @dataclass
    class BlockingHealthyProvider:
        name: str = "blocked-fake"
        model: str = "fake-gate-1"
        calls: int = 0

        async def complete(self, image_jpeg: bytes, system_prompt: str) -> ProviderAnswer:
            self.calls += 1
            if self.calls == 1:
                entered_provider.set()
                await release_provider.wait()
            return ProviderAnswer(
                text=HEALTHY_ANSWER,
                provider=self.name,
                model=self.model,
                latency_ms=1,
            )

    provider = BlockingHealthyProvider()
    rotation = ProviderRotation([provider])
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)

    async def worker() -> Any:
        async with get_sessionmaker()() as db:
            return await run_screening_cycle(
                db, _cycle_settings(max_images_per_cycle=1), storage, rotation
            )

    async def second_worker_decision_before_release() -> str:
        """Wait until B has decided while A remains in its blocked call.

        This is stronger than an arbitrary sleep: the old status-only check
        would make B HEALTHY here, whereas a delayed B that ran only after A
        was released would also (incorrectly) look like a passing duplicate.
        """
        terminal = {"HEALTHY", "FLAGGED", "SKIPPED", "ERROR"}
        while True:
            async with get_sessionmaker()() as db:
                rows = list(
                    (
                        await db.execute(
                            select(ScreeningImage).where(ScreeningImage.s3_key.in_([key_a, key_b]))
                        )
                    ).scalars()
                )
            finished = [row for row in rows if row.status in terminal]
            processing = [row for row in rows if row.status == "PROCESSING"]
            if len(finished) == 1 and len(processing) == 1:
                return finished[0].status
            await asyncio.sleep(0.01)

    first_task = asyncio.create_task(worker())
    second_task: asyncio.Task[Any] | None = None
    try:
        await asyncio.wait_for(entered_provider.wait(), timeout=5)
        second_task = asyncio.create_task(worker())
        second_status = await asyncio.wait_for(second_worker_decision_before_release(), timeout=5)
        assert second_status == "SKIPPED"
        release_provider.set()
        first, second = await asyncio.wait_for(asyncio.gather(first_task, second_task), timeout=10)
    finally:
        release_provider.set()
        tasks = [first_task]
        if second_task is not None:
            tasks.append(second_task)
        await asyncio.gather(*tasks, return_exceptions=True)

    assert provider.calls == 1
    assert first.claimed == second.claimed == 1
    assert first.healthy + second.healthy == 1
    assert first.skipped + second.skipped == 1

    async with get_sessionmaker()() as db:
        images = list(
            (
                await db.execute(
                    select(ScreeningImage).where(ScreeningImage.s3_key.in_([key_a, key_b]))
                )
            ).scalars()
        )
        claims = list((await db.execute(select(ScreeningContentClaim))).scalars())

    assert sorted(image.status for image in images) == ["HEALTHY", "SKIPPED"]
    assert len(claims) == 1
    assert claims[0].image_id == next(image.id for image in images if image.status == "HEALTHY")


async def test_provider_failure_records_error_run_and_recovers(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="retry-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{today}/flaky.jpg"] = _jpeg_bytes(2000, 1000)

    failing = CountingProvider(name="fake", fail=True)
    rotation = ProviderRotation([failing])
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        first = await run_screening_cycle(db, _cycle_settings(), storage, rotation)

    assert first.errors == 1
    async with get_sessionmaker()() as db:
        run = (await db.execute(select(ScreeningRun))).scalar_one()
        image = (await db.execute(select(ScreeningImage))).scalar_one()
    assert run.run_status == "ERROR"
    assert run.provider == "fake"
    assert image.status == "ERROR"
    assert image.error

    # The ERROR row ages past ERROR_RETRY_AFTER and is re-claimed: the same
    # object screens successfully once the provider is healthy again. The
    # backoff keys on the image's updated_at (its last transition), so that
    # is the timestamp the test must age.
    async with get_sessionmaker()() as db:
        aged_image = (
            await db.execute(select(ScreeningImage).where(ScreeningImage.id == image.id))
        ).scalar_one()
        aged_run = (
            await db.execute(select(ScreeningRun).where(ScreeningRun.id == run.id))
        ).scalar_one()
        aged_image.created_at = aged_image.created_at - dt.timedelta(hours=2)
        aged_image.updated_at = aged_image.updated_at - dt.timedelta(hours=2)
        aged_run.created_at = aged_run.created_at - dt.timedelta(hours=2)
        await db.commit()

    healthy_provider = CountingProvider(name="fake")
    async with get_sessionmaker()() as db:
        second = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([healthy_provider])
        )

    assert second.retried_errors == 1
    assert second.flagged == 1
    async with get_sessionmaker()() as db:
        refreshed = (await db.execute(select(ScreeningImage))).scalar_one()
    assert refreshed.status == "FLAGGED"


async def test_partial_specialist_failure_keeps_its_regions_gate_observation(
    client: httpx.AsyncClient,
) -> None:
    """(2026-10-01 audit, 02-2) The gate-observation fallback used to fire
    only when ZERO specialist conditions survived. One specialist answering
    while another region's call failed produced a FLAGGED photo with no
    reviewable finding for the missed region — and FLAGGED is terminal for
    retries, so the observation was lost for good. Each failed kind must
    keep its own gate observations in the queue, attributed to the gate run."""
    headers = await owner_with_farm(client, email="partial-specialist@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{capture_day}/two_regions.jpg"] = _jpeg_bytes(2000, 1000)

    two_region_flag = json.dumps(
        {
            "flagged": True,
            "confidence": 0.74,
            "quality_problem": False,
            "observations": [
                {
                    "region": "mouth",
                    "label": "crusty scabs near lips",
                    "confidence": 0.66,
                    "note": "raised crusty lesions consistent with orf",
                },
                {
                    "region": "eye",
                    "label": "watery red left eye",
                    "confidence": 0.61,
                    "note": "corneal clouding with discharge",
                },
            ],
        }
    )

    @dataclass
    class EyeSpecialistDownProvider:
        name: str = "eye-down"
        model: str = "fake-gate-1"

        async def complete(self, image_jpeg: bytes, system_prompt: str) -> ProviderAnswer:
            if "veterinary specialist" in system_prompt:
                if "the eyes and eyelids" in system_prompt:
                    raise ProviderError("eye specialist outage")
                return ProviderAnswer(
                    text=SKIN_ANSWER, provider=self.name, model=self.model, latency_ms=1
                )
            return ProviderAnswer(
                text=two_region_flag, provider=self.name, model=self.model, latency_ms=1
            )

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(
            db,
            _cycle_settings(),
            # FakeStorage ducks the ScreeningStorage contract; the strict
            # ratchet grandfathered the pre-existing call sites, not new ones.
            cast(ScreeningStorage, storage),
            ProviderRotation([EyeSpecialistDownProvider()]),
        )

    assert summary.flagged == 1
    async with get_sessionmaker()() as db:
        image = (await db.execute(select(ScreeningImage))).scalar_one()
        runs = list((await db.execute(select(ScreeningRun))).scalars())
        findings = list((await db.execute(select(ScreeningFinding))).scalars())

    assert image.status == "FLAGGED"
    eye_runs = [run for run in runs if run.stage == "SPECIALIST_EYE"]
    skin_runs = [run for run in runs if run.stage == "SPECIALIST_SKIN"]
    assert [run.run_status for run in eye_runs] == ["ERROR"]
    assert [run.run_status for run in skin_runs] == ["OK"]

    by_label = {finding.label: finding for finding in findings}
    # The specialist that answered still refines its own region...
    assert set(by_label) == {"ORF", "watery red left eye"}
    assert by_label["ORF"].region == "mouth"
    assert by_label["ORF"].run_id == skin_runs[0].id
    # ...while the missed region's gate observation reaches the vet queue,
    # attributed to the gate run that originally saw it.
    eye_finding = by_label["watery red left eye"]
    gate_run = next(run for run in runs if run.stage == "GATE")
    assert eye_finding.region == "eye"
    assert eye_finding.run_id == gate_run.id
    assert eye_finding.status == "PENDING_REVIEW"


async def test_fallback_chain_failures_are_billed_as_run_rows(
    client: httpx.AsyncClient,
) -> None:
    """(2026-10-01 audit, 02-3) One provider call = one run row: the failed
    attempts inside the detect and gate fallback chains were never recorded,
    so a fully-draining chain spent N paid calls while the daily per-farm
    budget counted 1."""
    headers = await owner_with_farm(client, email="fallback-ledger@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{capture_day}/pen_group.jpg"] = _jpeg_bytes(2000, 1000)

    failing = CountingProvider(name="chain-down", fail=True)
    backup = CountingProvider(name="chain-backup", detect_boxes=[[100, 100, 600, 300]])
    rotation = ProviderRotation([failing, backup])
    if rotation.primary_for(today()) is not failing:
        rotation = ProviderRotation([backup, failing])

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(
            db,
            _cycle_settings(crop_detection=True),
            cast(ScreeningStorage, storage),  # ducks the contract (see above)
            rotation,
        )

    # The photo still aggregates its (flagged) crop — the outage was ridden
    # out by the fallback, never surfaced to the tenant.
    assert summary.flagged == 1
    async with get_sessionmaker()() as db:
        runs = list((await db.execute(select(ScreeningRun))).scalars())

    detect_runs = [run for run in runs if run.stage == "DETECT"]
    assert sorted((run.provider, run.run_status) for run in detect_runs) == [
        ("chain-backup", "OK"),
        ("chain-down", "ERROR"),
    ]
    gate_runs = [run for run in runs if run.stage == "GATE"]
    # D3 screens both the whole frame and the detected crop. Each fallback
    # attempt must remain independently visible and billable at both scopes.
    assert sorted((run.provider, run.run_status) for run in gate_runs) == [
        ("chain-backup", "OK"),
        ("chain-backup", "OK"),
        ("chain-down", "ERROR"),
        ("chain-down", "ERROR"),
    ]
    assert {run.crop_id is None for run in gate_runs} == {False, True}
    failed_rows = [run for run in runs if run.run_status == "ERROR"]
    assert {run.error for run in failed_rows} == {"screening provider call failed (PROVIDER_ERROR)"}
    # Every paid attempt reached a provider exactly once per chain stage.
    assert failing.calls == 3  # detect + whole-frame gate + crop gate
    assert backup.calls == 5  # same successful fallbacks + two skin specialists


async def test_review_detail_never_presigns_the_mutable_raw_key(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L-3 (2026-09-20 audit): the review detail view used to presign the
    RAW upload key for rows without a worker-produced derivative. The raw key
    stays client-writable until the presigned POST policy expires, so the vet
    could approve bytes the uploader could still swap — the exact reason the
    dataset export refuses raw keys. Un-normalized rows must answer
    image_url=None instead."""
    import app.api.screening as screening_api

    headers = await owner_with_farm(client, email="raw-presign@farm.in")

    enabled_settings = _cycle_settings(crop_detection=False)
    monkeypatch.setattr(screening_api, "get_settings", lambda: enabled_settings)
    batch = await client.post("/api/screening/batches", headers=headers)
    assert batch.status_code == 201, batch.text
    upload = await client.post(
        "/api/screening/uploads",
        json={
            "batch_id": batch.json()["id"],
            "bucket": "BREEDING",
            "file_name": "pending.jpg",
            "content_type": "image/jpeg",
            "file_size": 1024,
        },
        headers=headers,
    )
    assert upload.status_code == 201, upload.text
    image_id = upload.json()["image_id"]
    raw_key = upload.json()["s3_key"]

    detail = await client.get(f"/api/screening/images/{image_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["s3_key"] == raw_key
    # PENDING row, no normalized derivative: no URL at all — never the raw
    # key, which remains client-writable until its upload policy expires.
    assert body["image_url"] is None


async def test_review_api_lists_scopes_and_reviews(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client, email="api-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{today}/wide.jpg"] = _jpeg_bytes(2000, 1000)
    storage.objects[f"raw/{farm_id}/{today}/tall.jpg"] = _jpeg_bytes(1000, 2000)

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([CountingProvider(name="fake")])
        )

    listed = await client.get("/api/screening/images", headers=headers)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 2
    statuses = {row["status"] for row in body["images"]}
    assert statuses == {"FLAGGED", "HEALTHY"}
    flagged_row = next(row for row in body["images"] if row["status"] == "FLAGGED")
    assert flagged_row["pending_findings"] == 1
    assert flagged_row["latest_run"]["provider"] == "fake"

    detail = await client.get(f"/api/screening/images/{flagged_row['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["findings"], "flagged image should expose its observation"
    assert detail_body["runs"][0]["verdict"] == "flagged"
    assert {run["stage"] for run in detail_body["runs"]} >= {"GATE", "SPECIALIST_SKIN"}
    # Screening is disabled in the API process's Settings → no presigned URL.
    assert detail_body["image_url"] is None

    # ---- vet review: confirm, optimistic-concurrency conflict, scoping ----
    finding = detail_body["findings"][0]
    confirm = await client.post(
        f"/api/screening/findings/{finding['id']}/review",
        json={"status": "CONFIRMED", "expected_status": "PENDING_REVIEW", "expected_revision": 0},
        headers=headers,
    )
    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["status"] == "CONFIRMED"
    assert confirm.json()["reviewed_at"] is not None

    # Replaying the original expected_status now conflicts.
    stale = await client.post(
        f"/api/screening/findings/{finding['id']}/review",
        json={"status": "REJECTED", "expected_status": "PENDING_REVIEW", "expected_revision": 0},
        headers=headers,
    )
    assert stale.status_code == 409

    # Re-review with the CURRENT status as expected succeeds.
    overturn = await client.post(
        f"/api/screening/findings/{finding['id']}/review",
        json={
            "status": "REJECTED",
            "expected_status": "CONFIRMED",
            "expected_revision": 1,
            "review_note": "not visible",
        },
        headers=headers,
    )
    assert overturn.status_code == 200
    assert overturn.json()["status"] == "REJECTED"
    assert overturn.json()["review_note"] == "not visible"

    # Cross-farm ids must not resolve for a different farm's owner.
    other = await owner_with_farm(client, email="other-farm@farm.in", farm_name="Other Farm")
    cross = await client.get(f"/api/screening/images/{flagged_row['id']}", headers=other)
    assert cross.status_code == 404
    cross_review = await client.post(
        f"/api/screening/findings/{finding['id']}/review",
        json={"status": "CONFIRMED", "expected_status": "PENDING_REVIEW", "expected_revision": 0},
        headers=other,
    )
    assert cross_review.status_code == 404

    invalid = await client.get("/api/screening/images/999999999999", headers=headers)
    assert invalid.status_code == 404


async def test_review_api_requires_authentication(client: httpx.AsyncClient) -> None:
    anonymous = await client.get("/api/screening/images")
    assert anonymous.status_code == 401


async def test_multi_goat_photo_screens_each_crop(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client, email="crops-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{today}/pen_group.jpg"] = _jpeg_bytes(2000, 1000)

    # Box 0 cuts a landscape region (gate flags), box 1 a portrait one
    # (gate clears) — the two goats get independent verdicts.
    provider = CountingProvider(
        name="fake", detect_boxes=[[100, 100, 600, 300], [700, 100, 250, 600]]
    )
    rotation = ProviderRotation([provider])
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(
            db, _cycle_settings(crop_detection=True), storage, rotation
        )

    assert summary.flagged == 1  # the photo aggregates its crops
    async with get_sessionmaker()() as db:
        image = (await db.execute(select(ScreeningImage))).scalar_one()
        crops = list(
            (await db.execute(select(ScreeningCrop).order_by(ScreeningCrop.crop_index))).scalars()
        )
        runs = list((await db.execute(select(ScreeningRun))).scalars())
        findings = list((await db.execute(select(ScreeningFinding))).scalars())

    assert image.status == "FLAGGED"
    assert [crop.status for crop in crops] == ["FLAGGED", "HEALTHY"]
    assert crops[0].normalized_key and crops[0].normalized_key.endswith("-c0.jpg")
    assert crops[0].normalized_key in storage.uploaded
    stages = [run.stage for run in runs]
    assert stages.count("DETECT") == 1
    assert stages.count("GATE") == 3  # whole-frame safety pass + one per goat
    assert stages.count("SPECIALIST_SKIN") == 2
    assert len(findings) == 2
    assert {finding.crop_id for finding in findings} == {None, crops[0].id}
    assert {finding.label for finding in findings} == {"ORF"}
    detection = next(run for run in runs if run.stage == "DETECT")
    assert detection.detail is not None
    assert detection.detail["boxes_1000"] == [
        {"x": 100, "y": 100, "w": 600, "h": 300},
        {"x": 700, "y": 100, "w": 250, "h": 600},
    ]
    assert len(cast(str, detection.detail["response_sha256"])) == 64
    safety_gate = next(
        run
        for run in runs
        if run.stage == "GATE"
        and run.crop_id is None
        and run.detail is not None
        and run.detail.get("coverage_safety_pass") is True
    )
    assert safety_gate.verdict == "flagged"
    # Detect + whole-frame gate/specialist + two crop gates + one crop
    # specialist = six model calls, one photo.
    assert provider.calls == 6


async def test_partial_detector_miss_cannot_finish_photo_healthy(
    client: httpx.AsyncClient,
) -> None:
    """A healthy detected crop cannot mask an abnormality in the full frame."""
    headers = await owner_with_farm(client, email="coverage-safety@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/BREEDING/partial-detection.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(2000, 1000)})
    # The provider's full landscape frame flags, while the detector proposes
    # only one portrait crop and that crop clears. This models a detector
    # omitting the abnormal goat elsewhere in the photo.
    provider = CountingProvider(name="coverage", detect_boxes=[[700, 100, 250, 600]])

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(
            db,
            _cycle_settings(crop_detection=True),
            storage,
            ProviderRotation([provider]),
        )
        image = (await db.execute(select(ScreeningImage))).scalar_one()
        crop = (await db.execute(select(ScreeningCrop))).scalar_one()
        runs = list((await db.execute(select(ScreeningRun))).scalars())
        findings = list((await db.execute(select(ScreeningFinding))).scalars())

    assert summary.flagged == 1
    assert image.status == "FLAGGED"
    assert crop.status == "HEALTHY"
    assert len(findings) == 1
    assert findings[0].crop_id is None
    safety = next(
        run
        for run in runs
        if run.stage == "GATE"
        and run.crop_id is None
        and run.detail is not None
        and run.detail.get("coverage_safety_pass") is True
    )
    assert safety.verdict == "flagged"
    assert provider.calls == 4


async def test_budget_deferred_processing_crop_is_retried_not_treated_as_healthy(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="crop-budget-resume@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/BREEDING/budget-resume.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(1000, 2000)})
    provider = CountingProvider(name="budget-resume")
    limited = _cycle_settings(crop_detection=True)
    limited.screening_daily_call_budget_per_farm = 2

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        first = await run_screening_cycle(
            db,
            limited,
            storage,
            ProviderRotation([provider]),
        )
        image = (await db.execute(select(ScreeningImage))).scalar_one()
        crop = (await db.execute(select(ScreeningCrop))).scalar_one()

    # Detect + whole-frame safety gate consumed the two-call cap. The crop
    # was durably in flight when admission stopped, so the parent waits.
    assert first.budget_deferred == 1
    assert image.status == "ERROR"
    assert crop.status == "PROCESSING"
    assert provider.calls == 2

    async with get_sessionmaker()() as db:
        await db.execute(
            update(ScreeningImage)
            .where(ScreeningImage.id == image.id)
            .values(updated_at=utcnow() - ERROR_RETRY_AFTER - dt.timedelta(seconds=1))
        )
        await db.commit()
        second = await run_screening_cycle(
            db,
            _cycle_settings(crop_detection=True),
            storage,
            ProviderRotation([provider]),
        )
        resumed_image = await db.get(ScreeningImage, image.id)
        resumed_crop = await db.get(ScreeningCrop, crop.id)

    assert second.healthy == 1
    assert resumed_image is not None and resumed_image.status == "HEALTHY"
    assert resumed_crop is not None and resumed_crop.status == "HEALTHY"
    assert provider.calls == 3  # the previously in-flight crop really ran


async def test_flagged_parent_retries_its_errored_crop(client: httpx.AsyncClient) -> None:
    """A valid flag must not strand another goat whose cascade failed."""
    headers = await owner_with_farm(client, email="partial-crop-retry@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/BREEDING/partial.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(2000, 1000)})
    aged = utcnow() - ERROR_RETRY_AFTER - dt.timedelta(minutes=1)

    async with get_sessionmaker()() as db:
        image = ScreeningImage(
            farm_id=farm_id,
            bucket="BREEDING",
            s3_bucket=storage.bucket,
            s3_key=key,
            captured_date=dt.date.fromisoformat(capture_day),
            status="FLAGGED",
            created_at=aged,
            updated_at=aged,
        )
        db.add(image)
        await db.flush()
        db.add_all(
            [
                ScreeningCrop(
                    farm_id=farm_id,
                    image_id=image.id,
                    crop_index=0,
                    box_x=100,
                    box_y=100,
                    box_w=600,
                    box_h=300,
                    status="FLAGGED",
                ),
                ScreeningCrop(
                    farm_id=farm_id,
                    image_id=image.id,
                    crop_index=1,
                    box_x=700,
                    box_y=100,
                    box_w=250,
                    box_h=600,
                    status="ERROR",
                    error="provider outage",
                ),
            ]
        )
        await db.commit()

    provider = CountingProvider(name="fake")
    async with get_sessionmaker()() as db:
        summary = await run_screening_cycle(
            db,
            _cycle_settings(crop_detection=True),
            storage,
            ProviderRotation([provider]),
        )
        refreshed = (await db.execute(select(ScreeningImage))).scalar_one()
        crops = list(
            (await db.execute(select(ScreeningCrop).order_by(ScreeningCrop.crop_index))).scalars()
        )

    assert summary.claimed == 1
    # The reclaimed parent is a FLAGGED row retrying an errored crop, not an
    # aged ERROR row — the split metric keeps the two retry populations
    # visible separately in the cycle log.
    assert summary.retried_errors == 0
    assert summary.retried_flagged == 1
    assert refreshed.status == "FLAGGED"
    assert [crop.status for crop in crops] == ["FLAGGED", "HEALTHY"]
    # Legacy rows without a recorded whole-frame coverage gate earn that
    # safety pass before only the previously errored crop is retried.
    assert provider.calls == 3


async def test_detection_with_no_goats_falls_back_to_whole_photo(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="no-goats-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{today}/landscape.jpg"] = _jpeg_bytes(2000, 1000)

    provider = CountingProvider(name="fake", detect_boxes=[])
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(
            db, _cycle_settings(crop_detection=True), storage, ProviderRotation([provider])
        )
        crops = list((await db.execute(select(ScreeningCrop))).scalars())
        runs = list((await db.execute(select(ScreeningRun))).scalars())

    # Detection found nothing → the whole photo screens as one unit.
    assert summary.flagged == 1
    assert crops == []
    # The earliest run is the detection attempt (created before the gate).
    assert min(runs, key=lambda run: run.created_at).stage == "DETECT"
    assert any(run.stage == "GATE" and run.crop_id is None for run in runs)


async def test_stats_endpoint_scores_providers(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client, email="stats-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    business_day = today()
    capture_day = business_day.isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{capture_day}/wide.jpg"] = _jpeg_bytes(2000, 1000)
    storage.objects[f"raw/{farm_id}/{capture_day}/tall.jpg"] = _jpeg_bytes(1000, 2000)

    providers = [CountingProvider(name="alpha"), CountingProvider(name="beta")]
    rotation = ProviderRotation(providers)
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        await run_screening_cycle(db, _cycle_settings(crop_detection=False), storage, rotation)

    response = await client.get("/api/screening/stats", headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    by_name = {row["provider"]: row for row in payload["providers"]}
    primary = rotation.primary_for(business_day).name
    secondary_provider = rotation.secondary_for(business_day)
    assert secondary_provider is not None
    secondary = secondary_provider.name
    # The primary ran both gates; the secondary cross-checked the flag.
    assert by_name[primary]["gate_runs"] == 2
    assert by_name[primary]["gate_flagged"] == 1
    assert by_name[secondary]["cross_checks"] == 1
    assert by_name[secondary]["cross_check_agreements"] == 1
    assert by_name[primary]["findings_pending"] == 1


async def test_sampled_healthy_control_is_reviewable_scored_and_exported(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.services.screening.pipeline as screening_pipeline

    monkeypatch.setattr(screening_pipeline, "_sample_healthy_control", lambda _image: True)
    monkeypatch.setattr(get_settings(), "notifications_enabled", True)

    async def no_delivery(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr("app.services.notifications.emit_alert", no_delivery)
    headers = await owner_with_farm(client, email="healthy-control@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/BREEDING/healthy-control.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(1000, 2000)})

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(
            db,
            _cycle_settings(crop_detection=False),
            storage,
            ProviderRotation([CountingProvider(name="control-provider")]),
        )

    assert summary.healthy == 1
    listing = await client.get("/api/screening/images", headers=headers)
    assert listing.status_code == 200, listing.text
    row = listing.json()["images"][0]
    assert row["status"] == "HEALTHY"
    assert row["pending_findings"] == 1
    assert row["pending_healthy_controls"] == 1

    detail_response = await client.get(f"/api/screening/images/{row['id']}", headers=headers)
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert len(detail["findings"]) == 1
    control = detail["findings"][0]
    assert control["evaluation_kind"] == "HEALTHY_CONTROL"
    assert control["label"] == "Routine quality-control review"
    assert detail["runs"][0]["detail"]["healthy_control_sample"] is True

    # For a healthy control, REJECTED means the model's healthy verdict was
    # wrong because the reviewer found a visible abnormality.
    reviewed = await client.post(
        f"/api/screening/findings/{control['id']}/review",
        json={
            "status": "REJECTED",
            "expected_status": "PENDING_REVIEW",
            "expected_revision": 0,
        },
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text

    stats = await client.get("/api/screening/stats", headers=headers)
    assert stats.status_code == 200, stats.text
    provider = stats.json()["providers"][0]
    assert provider["findings_confirmed"] == 0
    assert provider["findings_rejected"] == 0
    assert provider["positive_precision"] is None
    assert provider["healthy_controls_reviewed"] == 1
    assert provider["healthy_controls_rejected"] == 1
    assert provider["healthy_false_negative_rate"] == "1.000"
    assert provider["healthy_false_negative_ci_low"] is not None
    assert provider["healthy_false_negative_ci_high"] is not None

    exported = await client.get("/api/screening/export", headers=headers)
    assert exported.status_code == 200, exported.text
    record = exported.json()["records"][0]
    assert record["example_kind"] == "HEALTHY_CONTROL"
    assert record["model_verdict"] == "healthy"
    assert record["prompt_version"] == "gate-2026-09.1"
    assert record["vet_status"] == "REJECTED"

    async with get_sessionmaker()() as db:
        alerts = list((await db.execute(select(NotificationOutbox))).scalars())
    assert len(alerts) == 1
    assert alerts[0].event_key.endswith(":REJECTED")
    assert "found a visible abnormality" in alerts[0].message

    # CONFIRMED has the inverse meaning for a healthy control (the reviewer
    # saw no abnormality), so changing that projection must not emit a false
    # clinical alert.
    no_abnormality = await client.post(
        f"/api/screening/findings/{control['id']}/review",
        json={
            "status": "CONFIRMED",
            "expected_status": "REJECTED",
            "expected_revision": 1,
        },
        headers=headers,
    )
    assert no_abnormality.status_code == 200, no_abnormality.text
    async with get_sessionmaker()() as db:
        alerts_after = list((await db.execute(select(NotificationOutbox))).scalars())
    assert len(alerts_after) == 1


async def test_export_endpoint_returns_training_corpus(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client, email="export-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{today}/wide.jpg"] = _jpeg_bytes(2000, 1000)

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        await run_screening_cycle(
            db,
            _cycle_settings(crop_detection=False),
            storage,
            ProviderRotation([CountingProvider(name="fake")]),
        )

    # Nothing reviewed yet: the confirmed-only export is empty, ALL sees
    # the pending finding.
    confirmed_only = await client.get(
        "/api/screening/export", params={"vet_status": "CONFIRMED"}, headers=headers
    )
    assert confirmed_only.status_code == 200, confirmed_only.text
    assert confirmed_only.json()["record_count"] == 0
    everything = await client.get(
        "/api/screening/export", params={"vet_status": "ALL"}, headers=headers
    )
    assert everything.status_code == 200
    records = everything.json()["records"]
    assert len(records) == 1
    record = records[0]
    assert record["label"] == "ORF"
    assert record["example_kind"] == "POSITIVE_FINDING"
    assert record["model_verdict"] == "flagged"
    assert record["prompt_version"] == "spec-skin-26.09.1"
    assert record["vet_status"] == "PENDING_REVIEW"
    # Export the immutable normalized model input, not the browser's raw POST
    # target (which can legally be replayed while its short-lived policy is
    # valid). Its key and stored hash therefore describe the same bytes.
    assert record["image_s3_key"].startswith(f"screening/{farm_id}/")
    assert record["image_sha256"]
    assert record["detected_by"] == "fake/fake-gate-1"
    assert record["crop_box_1000"] is None

    # Confirm the finding, then the default export carries it with the vet
    # verdict attached.
    confirm = await client.post(
        f"/api/screening/findings/{record['finding_id']}/review",
        json={"status": "CONFIRMED", "expected_status": "PENDING_REVIEW", "expected_revision": 0},
        headers=headers,
    )
    assert confirm.status_code == 200
    default_export = await client.get("/api/screening/export", headers=headers)
    assert default_export.status_code == 200
    assert default_export.json()["record_count"] == 1
    assert default_export.json()["records"][0]["vet_status"] == "CONFIRMED"
    assert default_export.json()["records"][0]["reviewed_at"] is not None


async def test_disease_check_walkthrough_end_to_end(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The full flow: batch → presigned upload → phone PUT → worker screens
    the pre-created PENDING row with its bucket and batch recorded."""
    import app.api.screening as screening_api

    headers = await owner_with_farm(client, email="walkthrough-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])

    # The API process has screening disabled by default; point its settings
    # getter at a fully configured instance (S3 creds are the presign unit's
    # dummies — signing is offline).
    enabled_settings = _cycle_settings(crop_detection=False)
    monkeypatch.setattr(screening_api, "get_settings", lambda: enabled_settings)
    batch = await client.post("/api/screening/batches", headers=headers)
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["id"]

    upload = await client.post(
        "/api/screening/uploads",
        json={
            "batch_id": batch_id,
            "bucket": "BREEDING",
            "file_name": "pen photo 1.jpg",
            "content_type": "image/jpeg",
            "file_size": 1024,
        },
        headers=headers,
    )
    assert upload.status_code == 201, upload.text
    payload = upload.json()
    key = payload["s3_key"]
    # The API dates the key with the business timezone's `today()`, which on
    # a non-IST host can already be tomorrow relative to the machine clock.
    assert key.startswith(f"raw/{farm_id}/{today().isoformat()}/BREEDING/")
    assert payload["upload_url"].startswith("https://")

    assert payload["upload_method"] == "POST"
    assert payload["upload_fields"]["Content-Type"] == "image/jpeg"
    # The advertised client bound is the exact object cap; the worker's own
    # ceiling deliberately adds the POST policy's multipart-envelope
    # allowance so an object the policy accepted is never rejected later.
    assert payload["max_upload_bytes"] == MAX_SCREENING_UPLOAD_BYTES
    assert MAX_DOWNLOAD_BYTES == MAX_SCREENING_UPLOAD_BYTES + POST_MULTIPART_OVERHEAD_BYTES

    # The phone's constrained POST lands the bytes (here: straight into fake
    # storage), including the policy-bound metadata the worker verifies.
    storage = FakeStorage()
    storage.objects[key] = _jpeg_bytes(2000, 1000)

    async with get_sessionmaker()() as db:
        registered = (await db.execute(select(ScreeningImage))).scalar_one()
        assert registered.upload_token is not None
        storage.content_types[key] = "image/jpeg"
        storage.metadata[key] = {"screening-token": registered.upload_token}
        summary = await run_screening_cycle(
            db,
            enabled_settings,
            storage,
            ProviderRotation([CountingProvider(name="fake")]),
        )
    assert (summary.claimed, summary.flagged) == (1, 1)

    async with get_sessionmaker()() as db:
        image = (await db.execute(select(ScreeningImage))).scalar_one()
    assert image.status == "FLAGGED"
    assert image.bucket == "BREEDING"
    assert image.batch_id == batch_id

    # Submit the walkthrough after screening already picked it up.
    submit = await client.post(f"/api/screening/batches/{batch_id}/submit", headers=headers)
    assert submit.status_code == 200, submit.text
    assert submit.json()["submitted_at"] is not None
    assert submit.json()["images_uploaded"] == 1
    assert submit.json()["images_flagged"] == 1
    assert submit.json()["buckets"][0]["bucket"] == "BREEDING"


async def test_upload_without_bytes_stays_pending(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A minted URL the phone never uses: the row waits as PENDING, never
    an error, and the cycle moves on."""
    import app.api.screening as screening_api

    headers = await owner_with_farm(client, email="pending-upload@farm.in")

    enabled_settings = _cycle_settings(crop_detection=False)
    monkeypatch.setattr(screening_api, "get_settings", lambda: enabled_settings)
    batch = await client.post("/api/screening/batches", headers=headers)
    batch_id = batch.json()["id"]
    upload = await client.post(
        "/api/screening/uploads",
        json={
            "batch_id": batch_id,
            "bucket": "MALE_KIDS",
            "file_name": "kids.jpg",
            "content_type": "image/jpeg",
            "file_size": 1024,
        },
        headers=headers,
    )
    assert upload.status_code == 201
    key = upload.json()["s3_key"]

    storage = FakeStorage()  # object never PUT
    async with get_sessionmaker()() as db:
        summary = await run_screening_cycle(
            db,
            enabled_settings,
            storage,
            ProviderRotation([CountingProvider(name="fake")]),
        )
        image = (await db.execute(select(ScreeningImage))).scalar_one()
    assert summary.claimed == 1
    assert summary.errors == 0
    assert image.status == "PENDING"
    assert image.next_attempt_at is not None
    assert image.next_attempt_at > utcnow()
    assert any("not uploaded yet" in note for note in summary.notes)
    assert key not in storage.uploaded

    # A phone that has not started its POST must not consume the next worker
    # cycle too; the row waits until its persisted backoff becomes eligible.
    async with get_sessionmaker()() as db:
        immediate = await run_screening_cycle(
            db,
            enabled_settings,
            storage,
            ProviderRotation([CountingProvider(name="fake")]),
        )
    assert immediate.claimed == 0


async def test_batch_rules_and_scoping(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api.screening as screening_api

    headers = await owner_with_farm(client, email="batch-rules@farm.in")

    # The batch write paths share request_upload's screening_enabled gate,
    # so the rule checks run against a configured deployment...
    real_get_settings = get_settings
    enabled_settings = _cycle_settings(crop_detection=False)
    monkeypatch.setattr(screening_api, "get_settings", lambda: enabled_settings)

    # Submitting an empty batch is refused.
    batch = await client.post("/api/screening/batches", headers=headers)
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["id"]
    empty_submit = await client.post(f"/api/screening/batches/{batch_id}/submit", headers=headers)
    assert empty_submit.status_code == 409

    # A second submit after a good one conflicts; cross-farm ids 404.
    other = await owner_with_farm(client, email="batch-other@farm.in", farm_name="Other")
    cross = await client.post(f"/api/screening/batches/{batch_id}/submit", headers=other)
    assert cross.status_code == 404
    unknown = await client.post("/api/screening/batches/999999999/submit", headers=headers)
    assert unknown.status_code == 404

    # ...and with storage unconfigured every write path, not just uploads,
    # refuses with 503 instead of half-working.
    monkeypatch.setattr(screening_api, "get_settings", real_get_settings)
    for path, payload in (
        ("/api/screening/batches", None),
        (f"/api/screening/batches/{batch_id}/submit", None),
        (
            "/api/screening/uploads",
            {
                "batch_id": batch_id,
                "bucket": "BREEDING",
                "file_name": "x.jpg",
                "content_type": "image/jpeg",
                "file_size": 1024,
            },
        ),
    ):
        refused = await client.post(path, json=payload, headers=headers)
        assert refused.status_code == 503, refused.text


async def test_direct_upload_intake_limits_reclaim_stale_batches_and_preflight_size(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The direct path cannot mint unbounded rows or permanently lose capacity.

    This covers both enforcement layers: a chosen file that cannot fit the
    object cap is rejected before it reserves a row, while S3's signed policy
    remains the authoritative check on the bytes a malicious browser sends.
    """
    import app.api.screening as screening_api

    headers = await owner_with_farm(client, email="intake-limits@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    monkeypatch.setattr(screening_api, "get_settings", lambda: _cycle_settings())

    batch_ids: list[int] = []
    for _ in range(screening_api.MAX_OPEN_SCREENING_BATCHES_PER_FARM):
        response = await client.post("/api/screening/batches", headers=headers)
        assert response.status_code == 201, response.text
        batch_ids.append(response.json()["id"])
    full = await client.post("/api/screening/batches", headers=headers)
    assert full.status_code == 409  # standing quota, not a rate limit (2026-09-28 audit, A4)

    # Empty abandoned batches must not block this farm forever.  Their old
    # ids cannot be reused to bypass the same cap after they age out.
    async with get_sessionmaker()() as db:
        stale = await db.get(ScreeningBatch, batch_ids[0])
        assert stale is not None
        stale.created_at = (
            utcnow() - screening_api.MAX_OPEN_SCREENING_BATCH_AGE - dt.timedelta(seconds=1)
        )
        await db.commit()

    reclaimed = await client.post("/api/screening/batches", headers=headers)
    assert reclaimed.status_code == 201, reclaimed.text
    reclaimed_id = reclaimed.json()["id"]
    upload_payload = {
        "batch_id": reclaimed_id,
        "bucket": "BREEDING",
        "file_name": "pen.jpg",
        "content_type": "image/jpeg",
        "file_size": 1024,
    }
    stale_upload = await client.post(
        "/api/screening/uploads",
        json={**upload_payload, "batch_id": batch_ids[0]},
        headers=headers,
    )
    assert stale_upload.status_code == 409
    too_large = await client.post(
        "/api/screening/uploads",
        json={
            **upload_payload,
            "file_size": MAX_SCREENING_UPLOAD_BYTES + 1,
        },
        headers=headers,
    )
    assert too_large.status_code == 422

    async with get_sessionmaker()() as db:
        assert list((await db.execute(select(ScreeningImage))).scalars()) == []

    # Fill the per-walkthrough cap directly so the assertion does not spend
    # 100 S3 signatures.  The endpoint still serializes/counts the same
    # durable rows it creates normally.
    async with get_sessionmaker()() as db:
        for index in range(screening_api.MAX_SCREENING_IMAGES_PER_BATCH):
            db.add(
                ScreeningImage(
                    farm_id=farm_id,
                    batch_id=reclaimed_id,
                    bucket="BREEDING",
                    s3_bucket="goat-photos",
                    s3_key=f"raw/{farm_id}/2026-09-17/BREEDING/batch-limit-{index}.jpg",
                    captured_date=dt.date(2026, 9, 17),
                    status="PENDING",
                )
            )
        await db.commit()
    batch_limited = await client.post(
        "/api/screening/uploads", json=upload_payload, headers=headers
    )
    assert batch_limited.status_code == 409

    # The farm-wide in-flight quota counts rows across all walkthroughs,
    # including legacy/unbatched intake, so a client cannot avoid it by
    # continually starting fresh batches.
    async with get_sessionmaker()() as db:
        additional = (
            screening_api.MAX_IN_FLIGHT_SCREENING_IMAGES_PER_FARM
            - screening_api.MAX_SCREENING_IMAGES_PER_BATCH
        )
        for index in range(additional):
            db.add(
                ScreeningImage(
                    farm_id=farm_id,
                    bucket="BREEDING",
                    s3_bucket="goat-photos",
                    s3_key=f"raw/{farm_id}/2026-09-17/BREEDING/farm-limit-{index}.jpg",
                    captured_date=dt.date(2026, 9, 17),
                    status="PENDING",
                )
            )
        await db.commit()
    farm_limited = await client.post(
        "/api/screening/uploads",
        json={**upload_payload, "batch_id": batch_ids[1]},
        headers=headers,
    )
    assert farm_limited.status_code == 409


async def test_daily_call_budget_per_farm_parks_over_budget_photos(
    client: httpx.AsyncClient,
) -> None:
    """ITEM 6 (2026-09-21 playbook), as screening-01 left it: the budget is a
    durable reservation made before every outbound provider attempt
    (transport retries included), counted per farm-local day. Once a farm has
    reserved its cap, a new photo is still claimed, stored and sanitised —
    ingest calls no provider — but nothing is billed: it waits as PENDING,
    with no attempt spent and no error, until the farm's next local midnight."""
    headers = await owner_with_farm(client, email="budget-cap@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{dt.date.today().isoformat()}/one.jpg"] = _jpeg_bytes(
        2000, 1000
    )
    storage.objects[f"raw/{farm_id}/{dt.date.today().isoformat()}/two.jpg"] = _jpeg_bytes(
        1000, 2000
    )

    provider = CountingProvider(name="budget")
    settings = _cycle_settings(max_images_per_cycle=10)
    # Crop detection off: the flagged landscape photo costs a gate and a skin
    # specialist call, the healthy portrait one gate call, which is exactly
    # the cap of three.
    settings.screening_daily_call_budget_per_farm = 3
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        first = await run_screening_cycle(db, settings, storage, ProviderRotation([provider]))
    assert first.claimed == 2  # both claimed while the farm was under budget
    async with get_sessionmaker()() as db:
        runs = list((await db.execute(select(ScreeningRun))).scalars())
    assert len(runs) == provider.calls == 3

    # Next cycle: the farm has reserved its whole budget. A freshly registered
    # photo is ingested (no provider call) and then parked — no new runs, no
    # new provider spend — as PENDING for the next local day.
    third_key = f"raw/{farm_id}/{dt.date.today().isoformat()}/three.jpg"
    storage.objects[third_key] = _jpeg_bytes(1500, 1000)
    async with get_sessionmaker()() as db:
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=third_key,
                captured_date=dt.date.today(),
                status="PENDING",
            )
        )
        await db.commit()
        before = utcnow()
        second = await run_screening_cycle(db, settings, storage, ProviderRotation([provider]))
        after = utcnow()
        runs_after = list((await db.execute(select(ScreeningRun))).scalars())
        parked = (
            await db.execute(select(ScreeningImage).where(ScreeningImage.s3_key == third_key))
        ).scalar_one()
    assert (second.claimed, second.budget_deferred, second.errors) == (1, 1, 0)
    assert len(runs_after) == len(runs)
    assert provider.calls == 3
    # Stored and sanitised already, so the next day screens the derivative.
    assert parked.normalized_key is not None and parked.normalized_key in storage.objects
    assert third_key not in storage.objects
    # Waiting, not broken: PENDING, no attempt spent, no error, and due at
    # the farm's (Asia/Kolkata) next midnight.
    assert parked.status == "PENDING"
    assert parked.screening_attempts == 0
    assert parked.error is None
    assert parked.next_attempt_at in {_next_local_midnight(before), _next_local_midnight(after)}


async def _budget_ledger_runs(
    db: AsyncSession, farm_id: int, storage: FakeStorage, created_ats: list[dt.datetime]
) -> None:
    """File settled provider calls (one ScreeningRun each) at given times."""
    ledger = ScreeningImage(
        farm_id=farm_id,
        bucket="BREEDING",
        s3_bucket=storage.bucket,
        s3_key=f"raw/{farm_id}/2026-09-17/ledger.jpg",
        captured_date=dt.date(2026, 9, 17),
        status="HEALTHY",
    )
    db.add(ledger)
    await db.flush()
    for created_at in created_ats:
        db.add(
            ScreeningRun(
                farm_id=farm_id,
                image_id=ledger.id,
                stage="GATE",
                run_status="OK",
                verdict="healthy",
                provider="budget-ledger",
                model="ledger-model",
                prompt_version="v1",
                latency_ms=5,
                created_at=created_at,
            )
        )
    await db.commit()


async def test_daily_call_budget_window_is_the_farm_local_day(
    client: httpx.AsyncClient,
) -> None:
    """The budget window opens at the FARM's local midnight, not UTC's.

    For an Asia/Kolkata farm (+05:30), calls made at 00:30 local land on the
    previous UTC date — they must still count against today's budget. Calls
    from 23:30 local yesterday count against neither day.

    screening-01: the claim's budget window holds back only photos already
    stored and sanitised (a raw upload is always ingested first, whatever the
    spend), so the photo here is one waiting with its derivative."""
    headers = await owner_with_farm(client, email="budget-tz@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = FakeStorage()
    window_key = f"raw/{farm_id}/{dt.date.today().isoformat()}/window.jpg"

    kolkata = ZoneInfo("Asia/Kolkata")
    local_midnight = dt.datetime.combine(
        utcnow().replace(tzinfo=dt.UTC).astimezone(kolkata).date(),
        dt.time.min,
        tzinfo=kolkata,
    )

    def at(local_when: dt.datetime) -> dt.datetime:
        return local_when.astimezone(dt.UTC).replace(tzinfo=None)

    settings = _cycle_settings(max_images_per_cycle=10)
    # Runs filed before the durable daily counter count as two transport
    # attempts each: four farm-local runs are eight, which meets a cap of 8.
    settings.screening_daily_call_budget_per_farm = 8
    async with get_sessionmaker()() as db:
        await _seed_ingested_pending_photo(
            db, farm_id, storage, window_key, _jpeg_bytes(2000, 1000)
        )
        await _budget_ledger_runs(
            db,
            farm_id,
            storage,
            # Four runs at 00:30 local today (19:00 UTC yesterday — invisible
            # to a UTC-day window) ...
            [at(local_midnight + dt.timedelta(minutes=30))] * 4
            # ... and ten at 23:30 local yesterday (outside every window).
            + [at(local_midnight - dt.timedelta(minutes=30))] * 10,
        )
        summary = await run_screening_cycle(
            db, settings, storage, ProviderRotation([CountingProvider(name="tz-budget")])
        )
    # Only the four farm-local-today runs count: 2 × 4 = 8 legacy transport attempts parks the farm.
    assert summary.claimed == 0

    # Raise the budget so the farm fits iff yesterday's ten runs really are
    # excluded: 2 × 4 = 8 < 18, but 2 × 14 = 28 would not be.
    settings.screening_daily_call_budget_per_farm = 18
    async with get_sessionmaker()() as db:
        reopened = await run_screening_cycle(
            db, settings, storage, ProviderRotation([CountingProvider(name="tz-budget-2")])
        )
    assert reopened.claimed == 1


async def test_daily_call_budget_reservation_parks_a_farm_near_the_cap(
    client: httpx.AsyncClient,
) -> None:
    """The budget is charged per provider attempt, not per claimed image: a
    farm whose four settled runs are still UNDER the cap of 8 is parked,
    because each legacy run conservatively counts as two transport attempts.

    screening-01: the claim's budget window holds back only photos already
    stored and sanitised, so the photo here is one waiting with its
    derivative."""
    headers = await owner_with_farm(client, email="budget-reserve@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = FakeStorage()
    pending_key = f"raw/{farm_id}/{dt.date.today().isoformat()}/near-cap.jpg"

    settings = _cycle_settings(max_images_per_cycle=10)
    # Four settled runs count as eight attempts, which meets a cap of 8.
    settings.screening_daily_call_budget_per_farm = 8
    async with get_sessionmaker()() as db:
        await _seed_ingested_pending_photo(
            db, farm_id, storage, pending_key, _jpeg_bytes(2000, 1000)
        )
        await _budget_ledger_runs(db, farm_id, storage, [utcnow()] * 4)
        parked = await run_screening_cycle(
            db, settings, storage, ProviderRotation([CountingProvider(name="reserve")])
        )
        row = (
            await db.execute(select(ScreeningImage).where(ScreeningImage.s3_key == pending_key))
        ).scalar_one()
    # Raw spend (4) is under the cap (8), yet the conservative count parks the farm.
    assert parked.claimed == 0
    assert row.status == "PENDING"
    assert row.screening_attempts == 0

    # Conservative baseline 8 leaves three actual attempts inside 11.
    settings.screening_daily_call_budget_per_farm = 11
    async with get_sessionmaker()() as db:
        claimed = await run_screening_cycle(
            db, settings, storage, ProviderRotation([CountingProvider(name="reserve-2")])
        )
    assert claimed.claimed == 1
    assert claimed.healthy + claimed.flagged == 1


async def test_over_budget_upload_is_ingested_then_waits_pending_for_next_local_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """screening-01 (be-screening-pipeline-1): a photo uploaded after the
    farm's daily AI budget ran out (an afternoon photo of a sick goat after
    the morning walkthrough) is stored and sanitised at once — derivative
    written, EXIF-bearing raw upload deleted, upload token cleared — with no
    provider call. It then waits as Pending, with no attempt spent, until the
    farm's next local midnight, when it is screened from that derivative.

    Before the fix it sat unclaimed until the 75-minute sweep labelled it
    'presigned upload never arrived' and raw cleanup purged its bytes."""
    import app.services.screening.pipeline as screening_pipeline

    headers = await owner_with_farm(client, email="over-budget-ingest@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    start = utcnow()
    monkeypatch.setattr(screening_pipeline, "utcnow", lambda: start)
    local_day = start.replace(tzinfo=dt.UTC).astimezone(ZoneInfo("Asia/Kolkata")).date()
    reopens = _next_local_midnight(start)
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 5
    storage = FakeStorage()
    provider = CountingProvider(name="over-budget")
    async with get_sessionmaker()() as db:
        # The morning walkthrough already reserved today's whole budget.
        db.add(ScreeningDailyBudget(farm_id=farm_id, local_date=local_day, reserved_calls=5))
        image = _tokened_upload_row(
            farm_id,
            storage,
            "afternoon-sick-goat",
            created_at=start - dt.timedelta(minutes=10),
            raw=_jpeg_bytes(1000, 2000),
            token="o" * 43,
            cleanup_due=start - dt.timedelta(minutes=1),
        )
        db.add(image)
        await db.commit()
        image_id, raw_key = image.id, image.s3_key
        first = await run_screening_cycle(db, settings, storage, ProviderRotation([provider]))

    assert (first.claimed, first.budget_deferred) == (1, 1)
    assert (first.healthy, first.flagged, first.errors, first.skipped) == (0, 0, 0, 0)
    assert first.expired_uploads == 0
    assert provider.calls == 0
    async with get_sessionmaker()() as db:
        waiting = await db.get(ScreeningImage, image_id)
        runs = list((await db.execute(select(ScreeningRun))).scalars())
    assert waiting is not None and runs == []
    derivative = waiting.normalized_key
    assert derivative is not None and derivative in storage.objects
    assert raw_key not in storage.objects and raw_key in storage.deleted_permanently
    assert waiting.upload_token is None and waiting.upload_content_type is None
    assert waiting.status == "PENDING" and waiting.error is None
    assert waiting.next_attempt_at == reopens
    assert waiting.screening_attempts == 0

    # Hours later on the same local day it is still waiting, unbilled.
    later = min(start + dt.timedelta(hours=2), reopens - dt.timedelta(microseconds=1))
    monkeypatch.setattr(screening_pipeline, "utcnow", lambda: later)
    async with get_sessionmaker()() as db:
        idle = await run_screening_cycle(db, settings, storage, ProviderRotation([provider]))
    assert idle.claimed == 0 and provider.calls == 0

    # The API's raw cleanup completes its purge of the raw key only: the
    # derivative the photo will be screened from is untouched.
    cleaned = await run_raw_cleanup_batch(get_sessionmaker(), storage, batch_size=5, now=later)
    assert (cleaned.claimed, cleaned.completed, cleaned.failed) == (1, 1, 0)
    assert derivative in storage.objects

    # The farm's next local day: the photo is screened.
    monkeypatch.setattr(screening_pipeline, "utcnow", lambda: reopens)
    async with get_sessionmaker()() as db:
        resumed = await run_screening_cycle(db, settings, storage, ProviderRotation([provider]))
        screened = await db.get(ScreeningImage, image_id)
    assert (resumed.claimed, resumed.healthy, resumed.budget_deferred) == (1, 1, 0)
    assert provider.calls == 1
    assert screened is not None and screened.status == "HEALTHY" and screened.error is None
    assert screened.normalized_key == derivative
    assert screened.screening_attempts == 1


@pytest.mark.parametrize(
    ("reserved", "cap"),
    [(3, 3), (CUTOVER_HOLD_CALLS, 0)],
    ids=["cap-reached", "migration-cutover-hold"],
)
async def test_budget_refusal_says_when_the_farms_budget_reopens(
    client: httpx.AsyncClient, reserved: int, cap: int
) -> None:
    """The refusal carries the end of the farm-local day it refused, so a
    deferred photo waits exactly until the budget resets, never a day longer
    when the refusal and the deferral straddle midnight."""
    headers = await owner_with_farm(client, email="budget-reopens@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    # 23:59:59.999999 IST: the refused day ends one microsecond later.
    last_instant = dt.datetime(2026, 4, 14, 18, 29, 59, 999_999)
    async with get_sessionmaker()() as db:
        db.add(
            ScreeningDailyBudget(
                farm_id=farm_id, local_date=dt.date(2026, 4, 14), reserved_calls=reserved
            )
        )
        await db.commit()
        with pytest.raises(ScreeningBudgetExhausted) as refused:
            await reserve_provider_attempt(
                db,
                farm_id=farm_id,
                timezone_name="Asia/Kolkata",
                provider="reopen-check",
                cap=cap,
                now=last_instant,
            )
    assert refused.value.reopens_at == dt.datetime(2026, 4, 14, 18, 30)
    assert _next_local_midnight(last_instant) == refused.value.reopens_at


async def test_a_failed_budget_deferral_keeps_the_photo_and_the_rest_of_the_cycle(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the evidence check behind a budget deferral fails, that photo stays
    PROCESSING under its lease (the stale-claim reclaim retries it, as after
    a failed commit) and the cycle goes on to defer the next photo normally.
    Nothing is written on a guess."""
    import app.services.screening.pipeline as screening_pipeline

    headers = await owner_with_farm(client, email="deferral-check-fails@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today()
    storage = FakeStorage()
    keys = [f"raw/{farm_id}/{capture_day.isoformat()}/BREEDING/defer-{i}.jpg" for i in range(2)]
    storage.objects[keys[0]] = _jpeg_bytes(500, 1000)
    storage.objects[keys[1]] = _jpeg_bytes(500, 1010)
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 2
    real_check = screening_pipeline._screening_evidence_written
    checked: list[int] = []

    async def failing_first(db: AsyncSession, farm: int, image_id: int) -> bool:
        checked.append(image_id)
        if len(checked) == 1:
            raise RuntimeError("database connection reset during the deferral check")
        return await real_check(db, farm, image_id)

    monkeypatch.setattr(screening_pipeline, "_screening_evidence_written", failing_first)
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        local_day = today(farm.timezone)
        db.add(ScreeningDailyBudget(farm_id=farm_id, local_date=local_day, reserved_calls=2))
        await db.commit()
        await _register_fake_objects(db, farm_id, storage, keys=keys)
        summary = await run_screening_cycle(
            db, settings, storage, ProviderRotation([CountingProvider(name="never-called")])
        )
        rows = {
            image.s3_key: image
            for image in (await db.execute(select(ScreeningImage))).scalars().all()
        }

    assert summary.claimed == 2 and summary.budget_deferred == 1 and summary.errors == 0
    first, second = (rows[keys[0]], rows[keys[1]])
    assert [first.id, second.id] == checked
    assert first.status == "PROCESSING" and first.error is None
    assert first.screening_attempts == 1
    assert second.status == "PENDING" and second.error is None
    assert second.next_attempt_at is not None and second.screening_attempts == 0


async def test_tenant_facing_errors_carry_reason_codes_not_raw_text(
    client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """B6 (2026-09-21 audit): provider/storage exception text names endpoints
    and HTTP topology. Database fields and logs carry fixed reason codes, not
    raw exception payloads."""
    headers = await owner_with_farm(client, email="error-leak@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{dt.date.today().isoformat()}/leak.jpg"] = _jpeg_bytes(
        2000, 1000
    )
    secret_key = next(iter(storage.objects))
    caplog.set_level(logging.WARNING, logger="app.services.screening.pipeline")
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        leaking = CountingProvider(name="secret-endpoint-provider", fail=True)
        summary = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([leaking])
        )
    assert summary.errors == 1
    async with get_sessionmaker()() as db:
        row = (await db.execute(select(ScreeningImage))).scalar_one()
        run = (await db.execute(select(ScreeningRun))).scalar_one()
    assert row.status == "ERROR"
    assert row.error == "screening provider call failed (PROVIDER_ERROR)"
    assert run.run_status == "ERROR"
    assert run.error == "screening provider call failed (PROVIDER_ERROR)"
    # The provider's name and its raw outage text never reach a tenant.
    assert "secret-endpoint-provider" not in (row.error or "")
    assert "outage" not in (row.error or "")
    assert "secret-endpoint-provider" not in (run.error or "")
    assert "outage" not in (run.error or "")
    assert "secret-endpoint-provider" not in caplog.text
    assert "outage" not in caplog.text
    assert secret_key not in caplog.text
    assert "code=GATE_PROVIDER_FAILURE" in caplog.text


class UnreachableStorage(FakeStorage):
    """HEAD succeeds but every GET dies at the network edge."""

    def download(
        self,
        key: str,
        *,
        max_bytes: int,
        etag: str | None = None,
        version_id: str | None = None,
    ) -> bytes:
        raise ScreeningStorageError(
            "botocore Exceptions ConnectionError: GetObject endpoint unreachable"
        )


async def test_storage_download_failure_carries_the_download_failed_reason_code(
    client: httpx.AsyncClient,
) -> None:
    """B6 companion: an unreachable object store is a DOWNLOAD_FAILED reason
    code, never the transport's endpoint topology."""
    headers = await owner_with_farm(client, email="storage-down@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    key = f"raw/{farm_id}/{dt.date.today().isoformat()}/down.jpg"
    storage = UnreachableStorage(objects={key: _jpeg_bytes(1000, 2000)})

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([CountingProvider(name="fake")])
        )
        row = (await db.execute(select(ScreeningImage))).scalar_one()

    assert summary.errors == 1
    assert row.status == "ERROR"
    assert row.error == "photo storage could not be reached (DOWNLOAD_FAILED)"
    # The raw botocore/endpoint text belongs to the worker logs only.
    assert "botocore" not in (row.error or "")
    assert "endpoint" not in (row.error or "")


async def test_unprocessable_bytes_carry_the_invalid_image_reason_code(
    client: httpx.AsyncClient,
) -> None:
    """B6 companion: bytes the normalizer rejects are an INVALID_IMAGE skip,
    without the Pillow parser's own text."""
    headers = await owner_with_farm(client, email="bad-bytes@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    key = f"raw/{farm_id}/{dt.date.today().isoformat()}/garbage.jpg"
    storage = FakeStorage(objects={key: b"definitely not a jpeg at all"})

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([CountingProvider(name="fake")])
        )
        row = (await db.execute(select(ScreeningImage))).scalar_one()

    assert summary.skipped == 1
    assert summary.errors == 0
    assert row.status == "SKIPPED"
    assert row.error == "photo bytes could not be processed (INVALID_IMAGE)"
    assert "jpeg" not in (row.error or "")


async def test_batch_and_upload_intake_honor_idempotency_keys(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B5 (2026-09-21 audit): a retried walkthrough-open or form-mint used to
    mint duplicate rows. With an Idempotency-Key the replay returns the
    original response and the row count stays at one; a different body under
    the same key is the standard 409."""
    import app.api.screening as screening_api

    headers = await owner_with_farm(client, email="intake-idem@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    monkeypatch.setattr(screening_api, "get_settings", lambda: _cycle_settings())

    first = await client.post(
        "/api/screening/batches", headers={**headers, "Idempotency-Key": "walkthrough-1"}
    )
    assert first.status_code == 201, first.text
    replayed = await client.post(
        "/api/screening/batches", headers={**headers, "Idempotency-Key": "walkthrough-1"}
    )
    assert replayed.status_code == 201, replayed.text
    assert replayed.json()["id"] == first.json()["id"]
    assert replayed.headers.get("Idempotency-Replayed") == "true"
    async with get_sessionmaker()() as db:
        batches = list(
            (
                await db.execute(select(ScreeningBatch).where(ScreeningBatch.farm_id == farm_id))
            ).scalars()
        )
    assert len(batches) == 1

    upload_payload = {
        "batch_id": first.json()["id"],
        "bucket": "BREEDING",
        "file_name": "pen.jpg",
        "content_type": "image/jpeg",
        "file_size": 1024,
    }
    upload = await client.post(
        "/api/screening/uploads",
        json=upload_payload,
        headers={**headers, "Idempotency-Key": "photo-1"},
    )
    assert upload.status_code == 201, upload.text
    upload_replay = await client.post(
        "/api/screening/uploads",
        json=upload_payload,
        headers={**headers, "Idempotency-Key": "photo-1"},
    )
    assert upload_replay.status_code == 201, upload_replay.text
    assert upload_replay.json()["image_id"] == upload.json()["image_id"]
    assert upload_replay.json()["s3_key"] == upload.json()["s3_key"]
    assert upload_replay.headers.get("Idempotency-Replayed") == "true"

    conflict = await client.post(
        "/api/screening/uploads",
        json={**upload_payload, "file_name": "other.jpg"},
        headers={**headers, "Idempotency-Key": "photo-1"},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"] == "Idempotency-Key was already used with a different request"

    async with get_sessionmaker()() as db:
        images = list(
            (
                await db.execute(select(ScreeningImage).where(ScreeningImage.farm_id == farm_id))
            ).scalars()
        )
    assert len(images) == 1

    # Keyless intake keeps its historical behaviour: a plain request without
    # the header still mints rows (the key is optional, not required).
    keyless = await client.post("/api/screening/batches", headers=headers)
    assert keyless.status_code == 201, keyless.text
    assert keyless.json()["id"] != first.json()["id"]


async def test_upload_and_submit_race_has_no_post_submission_registration(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Farm → batch row locks give concurrent upload/submit one serial outcome."""
    import app.api.screening as screening_api

    headers = await owner_with_farm(client, email="upload-submit-race@farm.in")
    monkeypatch.setattr(screening_api, "get_settings", lambda: _cycle_settings())
    batch = await client.post("/api/screening/batches", headers=headers)
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["id"]
    first = {
        "batch_id": batch_id,
        "bucket": "BREEDING",
        "file_name": "first.jpg",
        "content_type": "image/jpeg",
        "file_size": 1024,
    }
    initial = await client.post("/api/screening/uploads", json=first, headers=headers)
    assert initial.status_code == 201, initial.text

    concurrent_upload, submit = await asyncio.gather(
        client.post(
            "/api/screening/uploads",
            json={**first, "file_name": "second.jpg"},
            headers=headers,
        ),
        client.post(f"/api/screening/batches/{batch_id}/submit", headers=headers),
    )
    assert submit.status_code == 200, submit.text
    assert concurrent_upload.status_code in {201, 409}
    async with get_sessionmaker()() as db:
        persisted_batch = await db.get(ScreeningBatch, batch_id)
        assert persisted_batch is not None and persisted_batch.submitted_at is not None
        image_query = select(ScreeningImage).where(ScreeningImage.batch_id == batch_id)
        registered = list((await db.execute(image_query)).scalars())
    assert len(registered) == (2 if concurrent_upload.status_code == 201 else 1)


async def test_direct_upload_and_worker_use_the_farm_business_timezone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The API key date and worker rotation date follow the farm, not the host."""
    import app.api.screening as screening_api
    import app.services.screening.pipeline as screening_pipeline

    headers = await owner_with_farm(client, email="farm-timezone@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    farm_timezone = "Pacific/Auckland"
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        farm.timezone = farm_timezone
        await db.commit()

    api_timezones: list[str] = []

    def api_today(timezone_name: str) -> dt.date:
        api_timezones.append(timezone_name)
        return dt.date(2031, 1, 2)

    monkeypatch.setattr(screening_api, "get_settings", lambda: _cycle_settings())
    monkeypatch.setattr(screening_api, "today", api_today)
    batch = await client.post("/api/screening/batches", headers=headers)
    assert batch.status_code == 201, batch.text
    uploaded = await client.post(
        "/api/screening/uploads",
        json={
            "batch_id": batch.json()["id"],
            "bucket": "BREEDING",
            "file_name": "timezone.jpg",
            "content_type": "image/jpeg",
            "file_size": 1024,
        },
        headers=headers,
    )
    assert uploaded.status_code == 201, uploaded.text
    assert api_timezones == [farm_timezone]
    key = uploaded.json()["s3_key"]
    assert f"raw/{farm_id}/2031-01-02/" in key

    # Use a separately registered legacy row so worker verification does not
    # need the direct upload's opaque form token in this in-memory storage.
    worker_key = f"raw/{farm_id}/2031-01-02/BREEDING/worker-timezone.jpg"
    storage = FakeStorage(objects={worker_key: _jpeg_bytes(1000, 2000)})
    worker_timezones: list[str] = []

    def worker_today(timezone_name: str) -> dt.date:
        worker_timezones.append(timezone_name)
        return dt.date(2031, 1, 2)

    monkeypatch.setattr(screening_pipeline, "today", worker_today)
    async with get_sessionmaker()() as db:
        direct_row = await db.get(ScreeningImage, uploaded.json()["image_id"])
        assert direct_row is not None
        # This test only needs the API row to establish its key date; its
        # fake browser never POSTed bytes, so take it out of the worker's
        # claim set before exercising the separate registered worker image.
        direct_row.status = "SKIPPED"
        direct_row.error = "test fixture did not upload bytes"
        await db.commit()
        await _register_fake_objects(db, farm_id, storage, keys=[worker_key])
        summary = await run_screening_cycle(
            db,
            _cycle_settings(),
            storage,
            ProviderRotation([CountingProvider(name="fake")]),
        )
    assert summary.claimed == 1
    assert worker_timezones == [farm_timezone]


async def test_registered_bucket_key_carries_bucket(client: httpx.AsyncClient) -> None:
    """A trusted pre-registration retains its herd bucket through screening."""
    headers = await owner_with_farm(client, email="direct-bucket@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{today}/QUARANTINE/arrivals.jpg"] = _jpeg_bytes(1000, 2000)
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([CountingProvider(name="fake")])
        )
        image = (await db.execute(select(ScreeningImage))).scalar_one()
    assert image.bucket == "QUARANTINE"
    assert image.status == "HEALTHY"


async def test_worker_ignores_unregistered_raw_prefix_objects(client: httpx.AsyncClient) -> None:
    """A raw key that merely names a real farm is not trusted intake."""
    headers = await owner_with_farm(client, email="unregistered-raw@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = FakeStorage()
    key = f"raw/{farm_id}/{today().isoformat()}/BREEDING/forged.jpg"
    storage.objects[key] = _jpeg_bytes(1000, 2000)
    provider = CountingProvider(name="fake")

    async with get_sessionmaker()() as db:
        summary = await run_screening_cycle(
            db,
            _cycle_settings(),
            storage,
            ProviderRotation([provider]),
        )
        images = list((await db.execute(select(ScreeningImage))).scalars())

    assert summary.claimed == 0
    assert images == []
    assert provider.calls == 0


async def test_registered_upload_rejects_mismatched_object_metadata(
    client: httpx.AsyncClient,
) -> None:
    """The key is insufficient: token and MIME must match the row's POST policy."""
    headers = await owner_with_farm(client, email="metadata-bind@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    key = f"raw/{farm_id}/{today().isoformat()}/BREEDING/bound.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(1000, 2000)})
    # Deliberately give the object a valid image but the wrong policy facts.
    storage.content_types[key] = "image/png"
    storage.metadata[key] = {"screening-token": "wrong" * 8}
    provider = CountingProvider(name="fake")

    async with get_sessionmaker()() as db:
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=key,
                upload_content_type="image/jpeg",
                upload_token="x" * 32,
                captured_date=today(),
                status="PENDING",
            )
        )
        await db.commit()
        summary = await run_screening_cycle(
            db,
            _cycle_settings(),
            storage,
            ProviderRotation([provider]),
        )
        image = (await db.execute(select(ScreeningImage))).scalar_one()

    assert summary.skipped == 1
    assert image.status == "SKIPPED"
    assert "token" in (image.error or "")
    assert storage.download_attempts == []
    assert provider.calls == 0


async def test_non_ascii_object_token_is_a_mismatch_not_a_crash(
    client: httpx.AsyncClient,
) -> None:
    """L-2 (2026-09-20 audit): hmac.compare_digest raises TypeError for
    non-ASCII str, so an out-of-band bucket writer putting non-ASCII bytes in
    the screening-token metadata used to escape as an unexpected pipeline
    failure — burning five download/attempt cycles with hourly retries
    before a terminal ERROR. The verdict must be the ordinary first-probe
    SKIPPED mismatch, with no download and no retry churn."""
    headers = await owner_with_farm(client, email="token-unicode@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    key = f"raw/{farm_id}/{today().isoformat()}/BREEDING/unicode.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(1000, 2000)})
    storage.content_types[key] = "image/jpeg"
    # Non-ASCII token bytes: the exact input that raised TypeError before.
    storage.metadata[key] = {"screening-token": "не-ascii-токен" * 3}
    provider = CountingProvider(name="fake")

    async with get_sessionmaker()() as db:
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=key,
                upload_content_type="image/jpeg",
                upload_token="x" * 32,
                captured_date=today(),
                status="PENDING",
            )
        )
        await db.commit()
        summary = await run_screening_cycle(
            db,
            _cycle_settings(),
            storage,
            ProviderRotation([provider]),
        )
        image = (await db.execute(select(ScreeningImage))).scalar_one()

    assert summary.skipped == 1
    assert summary.errors == 0
    assert image.status == "SKIPPED"
    assert "token" in (image.error or "")
    assert "unexpected pipeline failure" not in (image.error or "")
    assert storage.download_attempts == []
    assert provider.calls == 0


async def test_changed_object_is_requeued_without_decoding(client: httpx.AsyncClient) -> None:
    """A conditional GET mismatch never reaches Pillow or a model call.

    Two dispositions, one invariant.  A *tokened* registration (a live
    presigned form) is a phone still mid-upload or a transient snapshot
    race: the row stays PENDING and the waiting claim does not consume the
    retry budget.  A *tokenless* legacy row has no form that could still
    deliver stable bytes, so a changed object is a storage-level fact: the
    row records ERROR and keeps consuming the attempt budget until it is
    terminal — never an infinite requeue loop.
    """
    headers = await owner_with_farm(client, email="snapshot-race@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today_key = f"raw/{farm_id}/{today().isoformat()}/BREEDING/swap.jpg"
    legacy_key = f"raw/{farm_id}/{today().isoformat()}/BREEDING/legacy.jpg"
    storage = FakeStorage(
        objects={
            today_key: _jpeg_bytes(1000, 2000),
            legacy_key: _jpeg_bytes(1200, 800),
        }
    )
    storage.changed_before_download.update({today_key, legacy_key})
    storage.metadata[today_key] = {"screening-token": "a" * 43}
    storage.content_types[today_key] = "image/jpeg"
    provider = CountingProvider(name="fake")

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage, keys=[legacy_key])
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=today_key,
                captured_date=today(),
                status="PENDING",
                upload_content_type="image/jpeg",
                upload_token="a" * 43,
            )
        )
        await db.commit()
        summary = await run_screening_cycle(
            db,
            _cycle_settings(),
            storage,
            ProviderRotation([provider]),
        )
        images = {
            image.s3_key: image for image in (await db.execute(select(ScreeningImage))).scalars()
        }

    tokened = images[today_key]
    legacy = images[legacy_key]
    assert summary.errors == 1
    # Tokened: still waiting on a live form — PENDING, backoff set, and the
    # waiting claim was refunded so slow phones never exhaust the budget.
    assert tokened.status == "PENDING"
    assert tokened.next_attempt_at is not None
    assert tokened.screening_attempts == 0
    # Tokenless: storage-level ERROR, retried while budget remains.
    assert legacy.status == "ERROR"
    assert "unavailable from storage" in (legacy.error or "")
    assert legacy.screening_attempts == 1
    # Neither row reached a decoder or a model.
    assert provider.calls == 0


# --------------------------------------------------------------------------
# Regression: audit fixes (starvation, review race, bombs, NULL buckets)
# --------------------------------------------------------------------------


async def test_abandoned_uploads_are_probed_after_fresh_intake_then_skipped(
    client: httpx.AsyncClient,
) -> None:
    """The starvation bug this pins: PENDING rows whose presigned URL died
    long ago used to be re-claimed every cycle, oldest first — once they
    reached the per-cycle budget, no new key was ever screened again.

    screening-01: an expired form is no longer swept by age (that destroyed
    real backlogged uploads). It is claimed after the farm's fresh intake,
    its storage is probed once, and a miss ends it as 'never arrived', so the
    abandoned slots drain within bounded cycles and never come back."""
    headers = await owner_with_farm(client, email="abandoned@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()

    # 12 abandoned rows (10 photos a cycle in _cycle_settings), aged far
    # past the presign expiry + slack horizon, with no object in storage.
    aged = utcnow() - dt.timedelta(hours=3)
    async with get_sessionmaker()() as db:
        for i in range(12):
            db.add(
                ScreeningImage(
                    farm_id=farm_id,
                    s3_bucket="goat-photos",
                    s3_key=f"raw/{farm_id}/2026-01-01/abandoned{i}.jpg",
                    captured_date=dt.date(2026, 1, 1),
                    status="PENDING",
                    upload_content_type="image/jpeg",
                    upload_token=f"{i:032x}",
                    created_at=aged,
                    updated_at=aged,
                )
            )
        await db.commit()

    storage = ProbeRecordingStorage()
    fresh_key = f"raw/{farm_id}/{today}/fresh.jpg"
    storage.objects[fresh_key] = _jpeg_bytes(1000, 2000)
    provider = CountingProvider(name="fake")
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        first = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
        images = list(
            (await db.execute(select(ScreeningImage).order_by(ScreeningImage.id))).scalars()
        )

    # The fresh photo is claimed first and screened in the same cycle; the
    # rest of the cycle probes the oldest nine abandoned forms.
    assert first.claimed == 10
    assert storage.head_probes[0] == fresh_key
    assert first.healthy == 1 and provider.calls == 1
    assert first.expired_uploads == 9
    by_key = {image.s3_key: image for image in images}
    assert by_key[fresh_key].status == "HEALTHY"
    abandoned = [by_key[f"raw/{farm_id}/2026-01-01/abandoned{i}.jpg"] for i in range(12)]
    assert [row.status for row in abandoned] == ["SKIPPED"] * 9 + ["PENDING"] * 3
    assert {row.error for row in abandoned[:9]} == {"presigned upload never arrived (URL expired)"}

    async with get_sessionmaker()() as db:
        second = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
        leftovers = list(
            (await db.execute(select(ScreeningImage).where(ScreeningImage.status == "PENDING")))
            .scalars()
            .all()
        )
    assert (second.claimed, second.expired_uploads) == (3, 3)
    assert leftovers == []
    assert provider.calls == 1  # probing an abandoned form never calls a model
    # Each abandoned form was probed exactly once.
    assert len(storage.head_probes) == 1 + 12


async def test_old_tokenless_pending_upload_can_drain_after_direct_post_migration(
    client: httpx.AsyncClient,
) -> None:
    """Pre-direct-POST records have no expiring form and must still drain."""
    headers = await owner_with_farm(client, email="legacy-pending@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/BREEDING/legacy.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(1000, 2000)})
    aged = utcnow() - dt.timedelta(hours=3)

    async with get_sessionmaker()() as db:
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=key,
                captured_date=dt.date.fromisoformat(capture_day),
                status="PENDING",
                created_at=aged,
                updated_at=aged,
            )
        )
        await db.commit()
        summary = await run_screening_cycle(
            db,
            _cycle_settings(),
            storage,
            ProviderRotation([CountingProvider(name="fake")]),
        )
        image = (await db.execute(select(ScreeningImage))).scalar_one()

    assert summary.expired_uploads == 0
    assert summary.claimed == 1
    assert summary.healthy == 1
    assert image.status == "HEALTHY"


async def test_claiming_is_fair_across_farms(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every farm is admitted within bounded cycles despite deeper queues."""
    import app.services.screening.pipeline as screening_pipeline

    # Scale the production guard down to three. Two farms each have more old
    # work than that bound while the worker can serve only two farms per cycle.
    # The third farm must still enter the next cycle; ordering only by oldest
    # queue age would keep selecting the two deep farms indefinitely.
    monkeypatch.setattr(screening_pipeline, "_CLAIM_CANDIDATE_WINDOW", 3)
    first_headers = await owner_with_farm(client, email="fair-first@farm.in", farm_name="First")
    second_headers = await owner_with_farm(client, email="fair-second@farm.in", farm_name="Second")
    target_headers = await owner_with_farm(client, email="fair-target@farm.in", farm_name="Target")
    first_farm = int(first_headers["X-Farm-Id"])
    second_farm = int(second_headers["X-Farm-Id"])
    target_farm = int(target_headers["X-Farm-Id"])
    capture_day = today().isoformat()
    storage = FakeStorage()
    old = utcnow() - dt.timedelta(minutes=10)
    later = utcnow() - dt.timedelta(minutes=5)
    first_keys = [
        f"raw/{first_farm}/{capture_day}/BREEDING/noisy-{index}.jpg" for index in range(4)
    ]
    second_keys = [
        f"raw/{second_farm}/{capture_day}/BREEDING/noisy-{index}.jpg" for index in range(4)
    ]
    target_key = f"raw/{target_farm}/{capture_day}/BREEDING/fair.jpg"
    for key in [*first_keys, *second_keys]:
        storage.objects[key] = _jpeg_bytes(1000, 2000)
    storage.objects[target_key] = _jpeg_bytes(2000, 1000)

    async with get_sessionmaker()() as db:
        for farm_id, keys in ((first_farm, first_keys), (second_farm, second_keys)):
            for key in keys:
                db.add(
                    ScreeningImage(
                        farm_id=farm_id,
                        bucket="BREEDING",
                        s3_bucket=storage.bucket,
                        s3_key=key,
                        captured_date=dt.date.fromisoformat(capture_day),
                        status="PENDING",
                        created_at=old,
                        updated_at=old,
                    )
                )
        db.add(
            ScreeningImage(
                farm_id=target_farm,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=target_key,
                captured_date=dt.date.fromisoformat(capture_day),
                status="PENDING",
                created_at=later,
                updated_at=later,
            )
        )
        await db.commit()
        first_summary = await run_screening_cycle(
            db,
            _cycle_settings(max_images_per_cycle=2),
            storage,
            ProviderRotation([CountingProvider(name="fake")]),
        )
        first_cycle_rows = list((await db.execute(select(ScreeningImage))).scalars())
        first_cycle_by_farm = {
            farm_id: sum(
                row.status != "PENDING" for row in first_cycle_rows if row.farm_id == farm_id
            )
            for farm_id in (first_farm, second_farm, target_farm)
        }
        second_summary = await run_screening_cycle(
            db,
            _cycle_settings(max_images_per_cycle=2),
            storage,
            ProviderRotation([CountingProvider(name="fake")]),
        )
        rows = list((await db.execute(select(ScreeningImage))).scalars())

    assert first_summary.claimed == 2
    assert first_cycle_by_farm == {first_farm: 1, second_farm: 1, target_farm: 0}
    assert second_summary.claimed == 2
    assert any(row.farm_id == target_farm and row.status != "PENDING" for row in rows)


async def test_abandoned_upload_probes_are_bounded_per_cycle(client: httpx.AsyncClient) -> None:
    """An arbitrary abandoned backlog cannot get ahead of new photos.

    screening-01: the probes share the cycle's photo limit, rank after the
    farm's fresh intake, and each ends its row, so a deep backlog drains a
    bounded slice per cycle while fresh photos keep moving."""
    headers = await owner_with_farm(client, email="bounded-sweep@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    aged = utcnow() - dt.timedelta(hours=3)
    capture_day = today().isoformat()
    storage = FakeStorage()
    fresh_key = f"raw/{farm_id}/{capture_day}/BREEDING/fresh.jpg"
    storage.objects[fresh_key] = _jpeg_bytes(1000, 2000)

    async with get_sessionmaker()() as db:
        for index in range(501):
            db.add(
                ScreeningImage(
                    farm_id=farm_id,
                    s3_bucket=storage.bucket,
                    s3_key=f"raw/{farm_id}/2026-01-01/abandoned-{index}.jpg",
                    captured_date=dt.date(2026, 1, 1),
                    status="PENDING",
                    upload_content_type="image/jpeg",
                    upload_token=f"{index:032x}",
                    created_at=aged,
                    updated_at=aged,
                )
            )
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(
            db,
            _cycle_settings(),
            storage,
            ProviderRotation([CountingProvider(name="fake")]),
        )
        remaining = (
            (
                await db.execute(
                    select(ScreeningImage)
                    .where(ScreeningImage.status == "PENDING")
                    .order_by(ScreeningImage.id)
                )
            )
            .scalars()
            .all()
        )

    # Ten photos a cycle: the fresh one first, then the nine oldest probes.
    assert summary.claimed == 10
    assert summary.healthy == 1
    assert summary.expired_uploads == 9
    # The rest wait for the next cycles; fresh intake made progress in this one.
    assert len(remaining) == 492
    assert remaining[0].s3_key.endswith("abandoned-9.jpg")


async def test_backlogged_upload_older_than_form_horizon_is_screened_not_skipped(
    client: httpx.AsyncClient,
) -> None:
    """screening-01 (be-screening-pipeline-1, case b): a real upload that the
    worker reaches only after its form horizon (presign expiry + 1 h, 75 min
    by default) is screened. The API's raw cleanup, due at that same
    instant, postpones its purge instead of destroying bytes the worker has
    not ingested. Before the fix the sweep labelled it 'never arrived' and
    the cleanup deleted it."""
    headers = await owner_with_farm(client, email="backlogged-upload@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = FakeStorage()
    provider = CountingProvider(name="backlog")
    created = utcnow() - dt.timedelta(hours=3)
    async with get_sessionmaker()() as db:
        image = _tokened_upload_row(
            farm_id,
            storage,
            "backlogged",
            created_at=created,
            raw=_jpeg_bytes(1000, 2000),
            token="b" * 43,
        )
        db.add(image)
        await db.commit()
        image_id, raw_key = image.id, image.s3_key

    early = await run_raw_cleanup_batch(get_sessionmaker(), storage, batch_size=5, now=utcnow())
    assert early.claimed == 0
    assert raw_key in storage.objects

    async with get_sessionmaker()() as db:
        summary = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
        screened = await db.get(ScreeningImage, image_id)
    assert (summary.claimed, summary.healthy) == (1, 1)
    assert (summary.expired_uploads, summary.skipped, summary.errors) == (0, 0, 0)
    assert provider.calls == 1
    assert screened is not None and screened.status == "HEALTHY" and screened.error is None
    assert screened.normalized_key is not None and screened.normalized_key in storage.objects
    assert raw_key not in storage.objects

    # Once ingested, the post-expiry purge proceeds as before.
    late = await run_raw_cleanup_batch(get_sessionmaker(), storage, batch_size=5, now=utcnow())
    assert (late.claimed, late.completed) == (1, 1)


NEVER_ARRIVED = "presigned upload never arrived (URL expired)"
REMOVED_BEFORE_SCREENING = (
    "photo was removed from storage before it could be screened; upload it again"
)
STORAGE_UNAVAILABLE = (
    "object became unavailable from storage (deleted, changed, or lifecycle-expired)"
)


@pytest.mark.parametrize(
    ("evidence", "status", "error", "outcome"),
    [
        ("not-found", "SKIPPED", NEVER_ARRIVED, "expired_uploads"),
        ("purged-before-ingest", "SKIPPED", REMOVED_BEFORE_SCREENING, "skipped"),
        ("vanished-after-head", "SKIPPED", REMOVED_BEFORE_SCREENING, "skipped"),
        ("changed-after-head", "ERROR", STORAGE_UNAVAILABLE, "errors"),
    ],
    ids=["not-found", "purged-before-ingest", "vanished-after-head", "changed-after-head"],
)
async def test_expired_form_without_object_is_skipped_only_after_storage_miss(
    client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
    evidence: str,
    status: str,
    error: str,
    outcome: str,
) -> None:
    """screening-01: 'never arrived' is a storage fact, not an age. A
    tokened upload past its form horizon is claimed and HEADed; only a miss,
    on a row whose raw cleanup never ran, ends it as 'never arrived'. A purge
    that already ran, or an object that vanished between HEAD and GET, says
    the photo was removed before screening. An object that changed after the
    form expired is a storage error that keeps its attempt, so it retries a
    bounded number of times instead of being declared absent. Operators see
    each unscreened ending in the worker log by code and image id, never by
    object key."""
    caplog.set_level(logging.INFO, logger="app.services.screening.pipeline")
    headers = await owner_with_farm(client, email=f"expired-{evidence}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = ProbeRecordingStorage()
    provider = CountingProvider(name="probe")
    image = _tokened_upload_row(
        farm_id,
        storage,
        evidence,
        created_at=utcnow() - dt.timedelta(hours=3),
        raw=_jpeg_bytes(1000, 2000) if evidence == "changed-after-head" else None,
        token="e" * 43,
    )
    if evidence == "vanished-after-head":
        storage.sizes[image.s3_key] = 4_096  # HEAD sees it; the GET finds nothing
    if evidence == "changed-after-head":
        storage.changed_before_download.add(image.s3_key)
    async with get_sessionmaker()() as db:
        db.add(image)
        await db.commit()
        image_id, key = image.id, image.s3_key
        if evidence == "purged-before-ingest":
            # A cleanup saga that ran before this release purged the raw key.
            image.raw_cleanup_completed_at = image.raw_cleanup_after + dt.timedelta(minutes=1)
            image.raw_cleanup_attempts = 1
            image.raw_cleanup_next_attempt_at = None
            await db.commit()
        summary = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
        decided = await db.get(ScreeningImage, image_id)

    assert storage.head_probes == [key]
    assert summary.claimed == 1
    assert decided is not None
    assert (decided.status, decided.error) == (status, error)
    outcomes = {
        "expired_uploads": summary.expired_uploads,
        "skipped": summary.skipped,
        "errors": summary.errors,
    }
    assert outcomes == {name: int(name == outcome) for name in outcomes}
    assert provider.calls == 0
    assert decided.next_attempt_at is None
    # A terminal verdict spends its attempt; the storage error keeps it too,
    # so a changing object exhausts its five attempts instead of looping.
    assert decided.screening_attempts == 1
    endings = [
        record.getMessage()
        for record in caplog.records
        if "ended unscreened" in record.getMessage()
    ]
    expected_code = {
        "expired_uploads": "code=UPLOAD_NEVER_ARRIVED",
        "skipped": "code=PHOTO_REMOVED_BEFORE_SCREENING",
    }.get(outcome)
    if expected_code is None:
        assert endings == []
    else:
        assert len(endings) == 1
        assert expected_code in endings[0] and f"image_id={image_id}" in endings[0]
    assert key not in caplog.text


@pytest.mark.parametrize(
    "past_horizon",
    [dt.timedelta(0), dt.timedelta(microseconds=1)],
    ids=["at-the-form-horizon", "one-microsecond-later"],
)
async def test_never_arrived_needs_a_storage_miss_strictly_after_the_form_horizon(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, past_horizon: dt.timedelta
) -> None:
    """The exact-horizon boundary of the evidence rule: a miss at the very
    instant the form's write window (expiry + one hour of slack) closes still
    counts as a live form — re-probed in five minutes, attempt refunded. One
    microsecond later the same miss is the terminal 'never arrived'."""
    import app.services.screening.pipeline as screening_pipeline

    headers = await owner_with_farm(client, email="form-horizon@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    probed_at = utcnow()
    monkeypatch.setattr(screening_pipeline, "utcnow", lambda: probed_at)
    settings = _cycle_settings()
    storage = ProbeRecordingStorage()
    image = _tokened_upload_row(
        farm_id,
        storage,
        "horizon",
        created_at=probed_at - pending_upload_abandoned_after(settings) - past_horizon,
        raw=None,
        token="h" * 43,
    )
    async with get_sessionmaker()() as db:
        db.add(image)
        await db.commit()
        image_id, key = image.id, image.s3_key
        summary = await run_screening_cycle(
            db, settings, storage, ProviderRotation([CountingProvider(name="horizon")])
        )
        decided = await db.get(ScreeningImage, image_id)

    assert storage.head_probes == [key]
    assert summary.claimed == 1
    assert decided is not None
    if past_horizon:
        assert (decided.status, decided.error) == ("SKIPPED", NEVER_ARRIVED)
        assert decided.next_attempt_at is None and decided.screening_attempts == 1
        assert summary.expired_uploads == 1
    else:
        assert (decided.status, decided.error) == ("PENDING", None)
        assert decided.next_attempt_at == probed_at + PENDING_OBJECT_RETRY_AFTER
        assert decided.screening_attempts == 0
        assert summary.expired_uploads == 0
        assert any("not uploaded yet" in note for note in summary.notes)


async def test_expired_form_uploads_rank_after_fresh_intake_but_are_screened(
    client: httpx.AsyncClient,
) -> None:
    """screening-01: inside a farm, uploads past their form horizon rank after
    fresh ones, so probing old forms never displaces fresh intake. Real
    photos among them are screened on the following cycle, not lost."""
    headers = await owner_with_farm(client, email="expired-rank@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = FakeStorage()
    provider = CountingProvider(name="rank")
    old = utcnow() - dt.timedelta(hours=3)
    fresh = utcnow() - dt.timedelta(minutes=5)
    async with get_sessionmaker()() as db:
        rows = [
            _tokened_upload_row(
                farm_id,
                storage,
                f"{label}-{index}",
                created_at=created + dt.timedelta(seconds=index),
                # Distinct portrait photos: identical bytes would be skipped
                # as duplicates.
                raw=_jpeg_bytes(500, 1000 + 10 * index + (5 if label == "fresh" else 0)),
                token=f"{label[0]}{index}" * 20,
            )
            for label, created in (("backlogged", old), ("fresh", fresh))
            for index in range(2)
        ]
        db.add_all(rows)
        await db.commit()
        ids = {row.s3_key.rsplit("/", 1)[-1].removesuffix(".jpg"): row.id for row in rows}

    settings = _cycle_settings(max_images_per_cycle=2)
    async with get_sessionmaker()() as db:
        first = await run_screening_cycle(db, settings, storage, ProviderRotation([provider]))
        after_first = {
            name: (await db.get(ScreeningImage, image_id)) for name, image_id in ids.items()
        }
    assert (first.claimed, first.healthy, first.expired_uploads) == (2, 2, 0)
    statuses = {name: row.status for name, row in after_first.items() if row is not None}
    assert statuses == {
        "fresh-0": "HEALTHY",
        "fresh-1": "HEALTHY",
        "backlogged-0": "PENDING",
        "backlogged-1": "PENDING",
    }

    async with get_sessionmaker()() as db:
        second = await run_screening_cycle(db, settings, storage, ProviderRotation([provider]))
        backlogged = [
            await db.get(ScreeningImage, ids[name]) for name in ("backlogged-0", "backlogged-1")
        ]
    assert (second.claimed, second.healthy, second.expired_uploads) == (2, 2, 0)
    assert [row.status for row in backlogged if row is not None] == ["HEALTHY", "HEALTHY"]
    assert provider.calls == 4


async def test_concurrent_reviews_resolve_to_exactly_one_verdict(
    client: httpx.AsyncClient,
) -> None:
    """Two vets reviewing the same finding at the same moment: the guarded
    UPDATE must let exactly one through — the loser gets a 409, never a
    silent last-write-wins overwrite of the training corpus."""
    headers = await owner_with_farm(client, email="race-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{today}/wide.jpg"] = _jpeg_bytes(2000, 1000)
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([CountingProvider(name="fake")])
        )
        finding = (await db.execute(select(ScreeningFinding))).scalar_one()

    confirm, reject = await asyncio.gather(
        client.post(
            f"/api/screening/findings/{finding.id}/review",
            json={
                "status": "CONFIRMED",
                "expected_status": "PENDING_REVIEW",
                "expected_revision": 0,
            },
            headers=headers,
        ),
        client.post(
            f"/api/screening/findings/{finding.id}/review",
            json={
                "status": "REJECTED",
                "expected_status": "PENDING_REVIEW",
                "expected_revision": 0,
            },
            headers=headers,
        ),
    )
    assert sorted([confirm.status_code, reject.status_code]) == [200, 409]
    async with get_sessionmaker()() as db:
        settled = (
            await db.execute(select(ScreeningFinding).where(ScreeningFinding.id == finding.id))
        ).scalar_one()
    expected = "CONFIRMED" if confirm.status_code == 200 else "REJECTED"
    assert settled.status == expected
    assert settled.reviewed_at is not None


def test_normalize_rejects_decompression_bomb() -> None:
    # A PNG whose IHDR claims 60k×60k (3.6 Gpx) trips Pillow's
    # decompression-bomb guard at open() — the guard's error is NOT an
    # OSError, so it must be translated, not escape as a generic failure.
    # The IHDR CRC is recomputed so the file survives the CRC check and
    # actually reaches the pixel-budget check.
    import zlib

    buffer = io.BytesIO()
    Image.new("RGB", (64, 64)).save(buffer, format="PNG")
    forged = bytearray(buffer.getvalue())
    struct.pack_into(">II", forged, 16, 60_000, 60_000)
    forged[29:33] = struct.pack(">I", zlib.crc32(bytes(forged[12:29])) & 0xFFFFFFFF)
    with pytest.raises(ImageNormalizationError, match="pixel"):
        normalize_image(bytes(forged), max_edge=1568)


async def test_batch_progress_tolerates_null_bucket_rows(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Batch-linked rows always carry a bucket in practice, but a NULL
    bucket (hand-written data, a future writer bug) must not turn the
    batches listing into a 500 — it counts toward the totals with no
    per-pen entry instead."""
    import app.api.screening as screening_api

    headers = await owner_with_farm(client, email="null-bucket@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    monkeypatch.setattr(
        screening_api, "get_settings", lambda: _cycle_settings(crop_detection=False)
    )
    batch = await client.post("/api/screening/batches", headers=headers)
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["id"]

    async with get_sessionmaker()() as db:
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                batch_id=batch_id,
                s3_bucket="goat-photos",
                s3_key=f"raw/{farm_id}/2026-09-17/legacy.jpg",
                status="FLAGGED",
            )
        )
        await db.commit()

    listed = await client.get("/api/screening/batches", headers=headers)
    assert listed.status_code == 200, listed.text
    row = next(b for b in listed.json()["batches"] if b["id"] == batch_id)
    assert row["images_uploaded"] == 1
    assert row["images_screened"] == 1
    assert row["images_flagged"] == 1
    assert row["buckets"] == []


async def test_batches_list_pages_with_total_limit_and_offset(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The walkthrough list mirrors its images-list sibling: newest first,
    the page window echoed, and ``total`` carrying the farm's full batch
    count so walkthroughs older than the newest page stay reachable
    (2026-09-28 audit, A2)."""
    import app.api.screening as screening_api

    headers = await owner_with_farm(client, email="batch-page@farm.in")
    monkeypatch.setattr(
        screening_api, "get_settings", lambda: _cycle_settings(crop_detection=False)
    )
    batch_ids: list[int] = []
    for _ in range(3):
        created = await client.post("/api/screening/batches", headers=headers)
        assert created.status_code == 201, created.text
        batch_ids.append(created.json()["id"])

    listed = await client.get("/api/screening/batches", headers=headers)
    assert listed.status_code == 200, listed.text
    full = listed.json()
    assert full["total"] == 3
    assert (full["limit"], full["offset"]) == (10, 0)
    assert [row["id"] for row in full["batches"]] == list(reversed(batch_ids))

    page = await client.get(
        "/api/screening/batches", params={"limit": 2, "offset": 2}, headers=headers
    )
    assert page.status_code == 200, page.text
    tail = page.json()
    assert tail["total"] == 3
    assert (tail["limit"], tail["offset"]) == (2, 2)
    assert [row["id"] for row in tail["batches"]] == batch_ids[:1]

    # The page is bounded exactly like the images list.
    for params in ({"limit": 0}, {"limit": 51}, {"offset": -1}, {"offset": 10001}):
        rejected = await client.get("/api/screening/batches", params=params, headers=headers)
        assert rejected.status_code == 422, params


# --------------------------------------------------------------------------
# Regression: this audit's fixes (write-permission gating, ERROR backoff,
# download size cap)
# --------------------------------------------------------------------------


async def _role_worker_headers(
    client: httpx.AsyncClient, owner: Headers, code: str, email: str
) -> dict[str, Any]:
    """Owner adds a worker wearing preset role ``code``; farm-scoped headers.

    Same shape as test_health_extended.worker_with_role: the seeded preset
    is the realistic permission bundle (VIEWER = read-only Auditor, VET =
    health.manage) rather than a hand-built role row.
    """
    team = await client.get("/api/team", headers=owner)
    assert team.status_code == 200, team.text
    role_id = next(r["id"] for r in team.json()["roles"] if r["code"] == code)
    created = await client.post(
        "/api/team/workers",
        json={"name": "Worker", "email": email, "password": WORKER_PW, "role_id": role_id},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    headers, _user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}


async def test_write_endpoints_demand_health_manage_not_view(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The audit's RBAC hole: create_batch / submit_batch / request_upload
    sat behind health.view — the seeded read-only Auditor preset — so an
    investor/lender account could mint presigned uploads. All three must
    demand health.manage (the VET preset), while the queue stays viewable."""
    import app.api.screening as screening_api

    headers = await owner_with_farm(client, email="rbac-owner@farm.in")
    # Enabled storage so the manage-role calls prove they got PAST the
    # permission layer and the 503 gate into real handler outcomes.
    monkeypatch.setattr(
        screening_api, "get_settings", lambda: _cycle_settings(crop_detection=False)
    )

    auditor = await _role_worker_headers(client, headers, "VIEWER", "auditor@farm.in")
    vet = await _role_worker_headers(client, headers, "VET", "walkthrough-vet@farm.in")

    # Reading the queue stays health.view...
    listed = await client.get("/api/screening/images", headers=auditor)
    assert listed.status_code == 200, listed.text

    # ...but every write refuses the read-only preset with 403.
    assert (await client.post("/api/screening/batches", headers=auditor)).status_code == 403
    upload_payload = {
        "bucket": "BREEDING",
        "file_name": "pen.jpg",
        "content_type": "image/jpeg",
        "file_size": 1024,
    }
    # A batch id the auditor cannot create; submit must still 403 on the
    # permission layer before any 404/409 scoping could apply.
    assert (
        await client.post("/api/screening/batches/1/submit", headers=auditor)
    ).status_code == 403
    assert (
        await client.post("/api/screening/uploads", json=upload_payload, headers=auditor)
    ).status_code == 403

    # The health.manage role gets through: 201 on batch and upload, and a
    # 409 on submitting a photo-less batch — domain rules, not permissions.
    batch = await client.post("/api/screening/batches", headers=vet)
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["id"]
    submit = await client.post(f"/api/screening/batches/{batch_id}/submit", headers=vet)
    assert submit.status_code == 409
    upload = await client.post(
        "/api/screening/uploads", json={**upload_payload, "batch_id": batch_id}, headers=vet
    )
    assert upload.status_code == 201, upload.text


async def test_error_rows_without_runs_back_off_before_retry(
    client: httpx.AsyncClient,
) -> None:
    """The starvation bug this pins: the ERROR retry horizon keyed on the
    latest GATE run's timestamp, so a row that errored BEFORE any run was
    written (last_at NULL) matched the predicate on every cycle and kept
    eating the claim budget. The backoff must ride the image's own
    updated_at, refreshed on every transition."""
    headers = await owner_with_farm(client, email="error-backoff@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()
    broken_key = f"raw/{farm_id}/2026-01-01/broken.jpg"

    async with get_sessionmaker()() as db:
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                s3_bucket="goat-photos",
                s3_key=broken_key,
                captured_date=dt.date(2026, 1, 1),
                status="ERROR",
                error="download failed before any run was recorded",
            )
        )
        await db.commit()

    storage = FakeStorage()
    storage.objects[f"raw/{farm_id}/{today}/fresh.jpg"] = _jpeg_bytes(1000, 2000)
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        first = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([CountingProvider(name="fake")])
        )
        broken = (
            await db.execute(select(ScreeningImage).where(ScreeningImage.s3_key == broken_key))
        ).scalar_one()

    # Fresh ERROR (updated_at = now): NOT claimable within ERROR_RETRY_AFTER.
    assert utcnow() - broken.updated_at < ERROR_RETRY_AFTER
    assert first.retried_errors == 0
    assert first.claimed == 1  # only the fresh photo
    assert broken.status == "ERROR"

    # Age the row past the horizon on updated_at alone — no run rows exist
    # to age — and the bytes arrive; the retry now goes through.
    async with get_sessionmaker()() as db:
        aged = (
            await db.execute(select(ScreeningImage).where(ScreeningImage.s3_key == broken_key))
        ).scalar_one()
        aged.updated_at = aged.updated_at - dt.timedelta(hours=2)
        await db.commit()

    # Distinct bytes from fresh.jpg: the duplicate detector must not swallow
    # the recovered row as identical already-screened content.
    storage.objects[broken_key] = _jpeg_bytes(900, 2000)
    async with get_sessionmaker()() as db:
        second = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([CountingProvider(name="fake")])
        )
        recovered = (
            await db.execute(select(ScreeningImage).where(ScreeningImage.s3_key == broken_key))
        ).scalar_one()

    assert second.retried_errors == 1
    assert recovered.status == "HEALTHY"
    assert recovered.error is None


async def test_oversized_object_is_skipped_without_download(
    client: httpx.AsyncClient,
) -> None:
    """The size-cap fix: an object larger than MAX_DOWNLOAD_BYTES is
    terminally SKIPPED off the HEAD probe — no bytes transferred, no model
    call — and the claim predicate (PENDING/PROCESSING/ERROR only) can
    never pick the row up again."""
    headers = await owner_with_farm(client, email="size-cap@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    today = dt.date.today().isoformat()
    huge_key = f"raw/{farm_id}/{today}/huge.jpg"

    storage = FakeStorage()
    # Real bytes stay tiny; the HEAD probe is overridden past the cap so the
    # test need not allocate 25 MB.
    storage.objects[huge_key] = _jpeg_bytes(100, 100)
    storage.sizes[huge_key] = MAX_DOWNLOAD_BYTES + 1
    provider = CountingProvider(name="fake")

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        first = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
        image = (await db.execute(select(ScreeningImage))).scalar_one()

    assert first.claimed == 1
    assert first.skipped == 1
    assert first.errors == 0
    assert image.status == "SKIPPED"
    # B6: the tenant-facing field carries the fixed reason code; the raw
    # byte counts stay in the worker log.
    assert image.error == "photo exceeds the size limit (OBJECT_TOO_LARGE)"
    assert str(MAX_DOWNLOAD_BYTES + 1) not in (image.error or "")
    assert storage.download_attempts == []  # refused before any transfer
    assert huge_key not in storage.uploaded
    assert provider.calls == 0  # nothing reached a model

    # SKIPPED is terminal for the claim too: a later cycle leaves it alone.
    async with get_sessionmaker()() as db:
        second = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
    assert second.claimed == 0


async def _age_error_rows_for_retry() -> None:
    """Push every ERROR row past the hourly retry backoff."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ScreeningImage)
            .where(ScreeningImage.status == "ERROR")
            .values(updated_at=utcnow() - ERROR_RETRY_AFTER - dt.timedelta(minutes=1))
        )
        await db.commit()


async def test_deterministic_failure_exhausts_its_retry_budget(
    client: httpx.AsyncClient,
) -> None:
    """A permanently failing image terminates instead of retrying forever.

    Every claim consumes one attempt; at MAX_SCREENING_ATTEMPTS the row is
    no longer eligible, and the final error says so (2026-09-18 audit M-2:
    deterministic failures previously retried hourly forever, re-downloading
    and re-billing providers on every pass).
    """
    headers = await owner_with_farm(client, email="budget-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    key = f"raw/{farm_id}/{today().isoformat()}/BREEDING/poison.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(900, 900)})
    provider = CountingProvider(name="fake", fail=True)

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)

    attempts_seen = 0
    for _ in range(MAX_SCREENING_ATTEMPTS + 2):
        async with get_sessionmaker()() as db:
            summary = await run_screening_cycle(
                db, _cycle_settings(), storage, ProviderRotation([provider])
            )
        attempts_seen += summary.claimed
        await _age_error_rows_for_retry()

    assert attempts_seen == MAX_SCREENING_ATTEMPTS
    async with get_sessionmaker()() as db:
        image = (await db.execute(select(ScreeningImage))).scalar_one()
    assert image.status == "ERROR"
    assert "terminal after" in (image.error or "")
    assert str(MAX_SCREENING_ATTEMPTS) in (image.error or "")
    assert image.screening_attempts == MAX_SCREENING_ATTEMPTS
    # Exactly one provider call per consumed attempt — nothing beyond it.
    assert provider.calls == MAX_SCREENING_ATTEMPTS


async def test_flagged_row_with_deleted_object_is_not_demoted_to_pending(
    client: httpx.AsyncClient,
) -> None:
    """A reclaimed FLAGGED photo whose object vanished keeps telling the truth.

    Old behavior demoted it to PENDING (hiding the visible flag) and later
    swept it with a false "presigned upload never arrived" even though bytes
    had landed and a goat was flagged (2026-09-18 audit M-1). The row now
    records a storage-level ERROR with its FLAGGED crops intact.
    """
    headers = await owner_with_farm(client, email="vanished-flag@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/BREEDING/gone.jpg"
    aged = utcnow() - ERROR_RETRY_AFTER - dt.timedelta(minutes=1)
    # No storage object at all: the bucket lifecycle rule deleted it.
    storage = FakeStorage()

    async with get_sessionmaker()() as db:
        image = ScreeningImage(
            farm_id=farm_id,
            bucket="BREEDING",
            s3_bucket=storage.bucket,
            s3_key=key,
            captured_date=dt.date.fromisoformat(capture_day),
            status="FLAGGED",
            sha256="f" * 64,
            created_at=aged,
            updated_at=aged,
        )
        db.add(image)
        await db.flush()
        db.add(
            ScreeningCrop(
                farm_id=farm_id,
                image_id=image.id,
                crop_index=0,
                box_x=100,
                box_y=100,
                box_w=600,
                box_h=600,
                status="FLAGGED",
            )
        )
        db.add(
            ScreeningCrop(
                farm_id=farm_id,
                image_id=image.id,
                crop_index=1,
                box_x=700,
                box_y=100,
                box_w=250,
                box_h=600,
                status="ERROR",
                error="provider outage",
            )
        )
        await db.commit()

    provider = CountingProvider(name="fake")
    async with get_sessionmaker()() as db:
        summary = await run_screening_cycle(
            db, _cycle_settings(crop_detection=True), storage, ProviderRotation([provider])
        )
        refreshed = (await db.execute(select(ScreeningImage))).scalar_one()
        crops = list(
            (await db.execute(select(ScreeningCrop).order_by(ScreeningCrop.crop_index))).scalars()
        )

    assert summary.retried_flagged == 1
    assert refreshed.status == "ERROR"
    assert "unavailable from storage" in (refreshed.error or "")
    # The flagged goat's crop verdict survives the storage failure.
    assert [crop.status for crop in crops] == ["FLAGGED", "ERROR"]
    assert provider.calls == 0


async def test_reupload_takes_over_the_claim_from_a_stalled_error_owner(
    client: httpx.AsyncClient,
) -> None:
    """A farmer's re-upload of stuck bytes screens instead of being rejected.

    The stalled owner holds the content claim but has produced no result;
    the new upload takes over the claim and the owner is terminally SKIPPED
    as superseded (2026-09-18 audit L-4: the re-upload used to be rejected
    with a message asserting a screening that never happened).
    """
    from app.services.screening.images import normalize_image

    headers = await owner_with_farm(client, email="takeover@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    blob = _jpeg_bytes(1200, 600)  # landscape → flagged gate answer is fine
    stale_key = f"raw/{farm_id}/{capture_day}/BREEDING/stuck.jpg"
    fresh_key = f"raw/{farm_id}/{capture_day}/BREEDING/retry.jpg"
    storage = FakeStorage(objects={fresh_key: blob})
    try:
        normalized = normalize_image(blob, 1_568, "image/jpeg")
    except ImageNormalizationError as exc:
        pytest.fail(f"The known-valid JPEG fixture must normalize successfully: {exc}")
    digest = normalized.sha256

    recent = utcnow() - dt.timedelta(minutes=2)
    async with get_sessionmaker()() as db:
        stuck = ScreeningImage(
            farm_id=farm_id,
            bucket="BREEDING",
            s3_bucket=storage.bucket,
            s3_key=stale_key,
            captured_date=dt.date.fromisoformat(capture_day),
            status="ERROR",
            error="provider outage",
            sha256=digest,
            created_at=utcnow() - dt.timedelta(hours=2),
            updated_at=recent,
        )
        db.add(stuck)
        await db.flush()
        db.add(ScreeningContentClaim(farm_id=farm_id, image_id=stuck.id, sha256=digest))
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=fresh_key,
                captured_date=dt.date.fromisoformat(capture_day),
                status="PENDING",
            )
        )
        await db.commit()

    provider = CountingProvider(name="fake")
    async with get_sessionmaker()() as db:
        summary = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
        images = {
            image.s3_key: image for image in (await db.execute(select(ScreeningImage))).scalars()
        }
        claim = (await db.execute(select(ScreeningContentClaim))).scalar_one()

    stuck_row = images[stale_key]
    fresh_row = images[fresh_key]
    assert summary.claimed == 1  # only the fresh row was eligible
    assert fresh_row.status in ("HEALTHY", "FLAGGED")
    assert stuck_row.status == "SKIPPED"
    assert "superseded by a newer upload" in (stuck_row.error or "")
    assert claim.image_id == fresh_row.id
    # Exactly one image's cascade ran: the takeover row. (A landscape gate
    # answer continues into the specialist stage, so the exact count is the
    # cascade's, not the point here.)
    assert provider.calls >= 1


async def test_reupload_while_owner_is_processing_reports_truthful_duplicate(
    client: httpx.AsyncClient,
) -> None:
    """A mid-flight owner means the bytes ARE being screened — say that."""
    from app.services.screening.images import normalize_image

    headers = await owner_with_farm(client, email="inflight@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    blob = _jpeg_bytes(800, 800)
    busy_key = f"raw/{farm_id}/{capture_day}/BREEDING/busy.jpg"
    again_key = f"raw/{farm_id}/{capture_day}/BREEDING/again.jpg"
    storage = FakeStorage(objects={again_key: blob})
    try:
        digest = normalize_image(blob, 1_568, "image/jpeg").sha256
    except ImageNormalizationError as exc:
        pytest.fail(f"The known-valid JPEG fixture must normalize successfully: {exc}")

    async with get_sessionmaker()() as db:
        busy = ScreeningImage(
            farm_id=farm_id,
            bucket="BREEDING",
            s3_bucket=storage.bucket,
            s3_key=busy_key,
            captured_date=dt.date.fromisoformat(capture_day),
            status="PROCESSING",
            sha256=digest,
            created_at=utcnow() - dt.timedelta(minutes=3),
            updated_at=utcnow(),
        )
        db.add(busy)
        await db.flush()
        db.add(ScreeningContentClaim(farm_id=farm_id, image_id=busy.id, sha256=digest))
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=again_key,
                captured_date=dt.date.fromisoformat(capture_day),
                status="PENDING",
            )
        )
        await db.commit()

    provider = CountingProvider(name="fake")
    async with get_sessionmaker()() as db:
        await run_screening_cycle(db, _cycle_settings(), storage, ProviderRotation([provider]))
        again = (
            await db.execute(select(ScreeningImage).where(ScreeningImage.s3_key == again_key))
        ).scalar_one()

    assert again.status == "SKIPPED"
    assert "currently being screened" in (again.error or "")
    assert provider.calls == 0


async def test_stale_processing_horizon_is_configurable_and_progress_gated(
    client: httpx.AsyncClient,
) -> None:
    """A 20-minute-old PROCESSING claim: reclaimed at a 10-minute horizon,
    untouched at the 30-minute default (2026-09-18 audit M-3)."""
    headers = await owner_with_farm(client, email="stale-horizon@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/BREEDING/slow.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(700, 700)})
    twenty_minutes_ago = utcnow() - dt.timedelta(minutes=20)

    async with get_sessionmaker()() as db:
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=key,
                captured_date=dt.date.fromisoformat(capture_day),
                status="PROCESSING",
                created_at=twenty_minutes_ago,
                updated_at=twenty_minutes_ago,
            )
        )
        await db.commit()

    provider = CountingProvider(name="fake")
    async with get_sessionmaker()() as db:
        default = await run_screening_cycle(
            db,
            _cycle_settings(),
            storage,
            ProviderRotation([provider]),
        )
    assert default.claimed == 0
    assert provider.calls == 0

    async with get_sessionmaker()() as db:
        row = (await db.execute(select(ScreeningImage))).scalar_one()
        row.status = "PROCESSING"
        row.updated_at = twenty_minutes_ago
        await db.commit()
        tightened = Settings(
            environment="development",
            screening_enabled=True,
            s3_bucket="goat-photos",
            s3_access_key_id=SecretStr("test-access"),
            s3_secret_access_key=SecretStr("test-secret"),
            screening_provider="anthropic",
            screening_anthropic_api_key=SecretStr("test-key"),
            screening_crop_detection_enabled=False,
            screening_stale_processing_after_seconds=600,
            # The stale horizon must cover one worst-case cascade
            # ((2·providers+6) × timeout — P2-10's cross-validator); the
            # fake provider answers instantly, so a minimal timeout keeps
            # the tightened 600s horizon legal.
            screening_provider_timeout_seconds=10,
        )
        reclaimed = await run_screening_cycle(db, tightened, storage, ProviderRotation([provider]))
    assert reclaimed.claimed == 1
    assert provider.calls == 1


# --------------------------------------------------------------------------
# Regression: 2026-09-20 audit P1/P2 fixes (cycle resilience, zombie sweep,
# provider-shape tolerance, blank notes)
# --------------------------------------------------------------------------


async def _seed_two_pending_images(
    farm_id: int, storage: FakeStorage, first_key: str, second_key: str, capture_day: str
) -> None:
    """Two same-farm PENDING rows with distinct bytes; the first is older so
    the farm-fair claim order (created_at, id) processes it first."""
    older = utcnow() - dt.timedelta(minutes=10)
    newer = utcnow() - dt.timedelta(minutes=5)
    async with get_sessionmaker()() as db:
        for key, created in ((first_key, older), (second_key, newer)):
            db.add(
                ScreeningImage(
                    farm_id=farm_id,
                    bucket="BREEDING",
                    s3_bucket=storage.bucket,
                    s3_key=key,
                    captured_date=dt.date.fromisoformat(capture_day),
                    status="PENDING",
                    created_at=created,
                    updated_at=created,
                )
            )
        await db.commit()


async def test_one_images_unexpected_failure_does_not_kill_the_cycle(
    client: httpx.AsyncClient,
) -> None:
    """2026-09-20 audit P1-1a: the per-image boundary must survive a prior
    rollback.

    The FIRST claimed image crashes mid-cascade with a non-ProviderError
    while its transaction is open (the gate run is already flushed), so the
    handler's rollback genuinely discards work and expires every claimed
    identity.  The SECOND image must still be processed in the same cycle:
    the pre-fix loop re-read attributes off those expired instances
    (MissingGreenlet — including in this very handler's log line) and
    committed on a rolled-back session (PendingRollbackError), stranding
    every remaining image of the cycle behind the aborted transaction."""

    @dataclass
    class MidCascadeExploder:
        """Gate answers normally; the specialist call detonates with a
        non-ProviderError from inside an open transaction — a crash only the
        cycle loop's generic handler can absorb.  Landscape photos flag (and
        reach the specialist), portrait ones clear at the gate."""

        name: str = "exploder"
        model: str = "fake-gate-1"
        calls: int = field(default=0)

        async def complete(self, image_jpeg: bytes, system_prompt: str) -> ProviderAnswer:
            self.calls += 1
            with Image.open(io.BytesIO(image_jpeg)) as decoded:
                landscape = decoded.width > decoded.height
            if "veterinary specialist" in system_prompt:
                if landscape:
                    raise RuntimeError("injected mid-cascade failure")
                text = json.dumps({"conditions": []})
            else:
                text = FLAGGED_ANSWER if landscape else HEALTHY_ANSWER
            return ProviderAnswer(text=text, provider=self.name, model=self.model, latency_ms=1)

    headers = await owner_with_farm(client, email="cycle-resilience@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    first_key = f"raw/{farm_id}/{capture_day}/BREEDING/first.jpg"  # landscape → crashes
    second_key = f"raw/{farm_id}/{capture_day}/BREEDING/second.jpg"  # portrait → healthy
    storage = FakeStorage(
        objects={first_key: _jpeg_bytes(2000, 1000), second_key: _jpeg_bytes(1000, 2000)}
    )
    await _seed_two_pending_images(farm_id, storage, first_key, second_key, capture_day)

    provider = MidCascadeExploder()
    async with get_sessionmaker()() as db:
        summary = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )

    assert summary.claimed == 2
    assert summary.errors == 1
    assert summary.flagged == 0  # the crashing flag was rolled back, not kept
    async with get_sessionmaker()() as db:
        rows = {row.s3_key: row for row in (await db.execute(select(ScreeningImage))).scalars()}
        runs = list((await db.execute(select(ScreeningRun))).scalars())
    first, second = rows[first_key], rows[second_key]
    assert first.status == "ERROR"
    # B6 (2026-09-21 audit): tenant-facing error text is a fixed reason code.
    # The injected exception's text must NOT surface — it belongs to the logs.
    assert first.error == "unexpected screening failure (INTERNAL_ERROR)"
    assert "injected mid-cascade failure" not in (first.error or "")
    assert "terminal after" not in (first.error or "")  # budget not spent yet
    assert second.status == "HEALTHY"
    # The rollback really discarded the crashed image's flushed work: no
    # half-cascade (gate run) survived for it, while the survivor kept its
    # durable gate verdict.
    assert [run for run in runs if run.image_id == first.id] == []
    assert [run.image_id for run in runs] == [second.id]
    assert provider.calls == 3  # two gates + the detonating specialist call


async def test_one_images_commit_failure_rolls_back_and_spares_the_cycle(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """2026-09-20 audit P1-1b: a DB-level failure at the per-image COMMIT.

    The first image processes normally but its boundary commit is poisoned
    with a real constraint violation (a run row whose ``farm_id`` is NULL),
    so the flush inside the commit raises IntegrityError.  The handler must
    roll back BEFORE logging — the old code logged first and raised
    PendingRollbackError on that very logger line — and the second image
    must still complete.  The poisoned row stays PROCESSING for the
    stale-claim reclaim; its half-written work is gone."""
    import app.services.screening.pipeline as screening_pipeline

    headers = await owner_with_farm(client, email="commit-poison@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    first_key = f"raw/{farm_id}/{capture_day}/BREEDING/poisoned.jpg"
    second_key = f"raw/{farm_id}/{capture_day}/BREEDING/healthy.jpg"
    storage = FakeStorage(
        objects={first_key: _jpeg_bytes(1000, 2000), second_key: _jpeg_bytes(1200, 2000)}
    )
    await _seed_two_pending_images(farm_id, storage, first_key, second_key, capture_day)

    real_process = screening_pipeline._process_image

    async def poison_first_commit(
        db: Any,
        settings: Any,
        storage_arg: Any,
        rotation: Any,
        image: ScreeningImage,
        summary: Any,
        business_today: Any,
    ) -> None:
        await real_process(db, settings, storage_arg, rotation, image, summary, business_today)
        if image.s3_key == first_key:
            # Added only after the real cascade finished, so the violation
            # lands exactly at the loop's per-image boundary commit.
            db.add(
                ScreeningRun(
                    farm_id=None,  # NOT NULL violation at flush/commit time
                    image_id=image.id,
                    stage="GATE",
                    run_status="ERROR",
                    provider="poison",
                    model="poison",
                    prompt_version="poison",
                    error="test-injected row: its NULL farm_id aborts this image's commit",
                )
            )

    monkeypatch.setattr(screening_pipeline, "_process_image", poison_first_commit)

    provider = CountingProvider(name="fake")
    with caplog.at_level(logging.ERROR, logger="app.services.screening.pipeline"):
        async with get_sessionmaker()() as db:
            summary = await run_screening_cycle(
                db, _cycle_settings(), storage, ProviderRotation([provider])
            )

    assert summary.claimed == 2
    async with get_sessionmaker()() as db:
        rows = {row.s3_key: row for row in (await db.execute(select(ScreeningImage))).scalars()}
        runs = list((await db.execute(select(ScreeningRun))).scalars())
    first, second = rows[first_key], rows[second_key]
    # The poisoned image keeps its claim (PROCESSING, attempt charged) and
    # the rollback left no half-written audit rows behind.
    assert first.status == "PROCESSING"
    assert first.screening_attempts == 1
    assert [run for run in runs if run.image_id == first.id] == []
    assert second.status == "HEALTHY"
    assert [run for run in runs if run.image_id == second.id and run.stage == "GATE"]
    # The handler logged from the pre-loop snapshot id, after the rollback.
    commit_failures = [
        record.getMessage()
        for record in caplog.records
        if "screening image commit failed" in record.getMessage()
    ]
    assert commit_failures and str(first.id) in commit_failures[0]
    assert "test-injected row" not in caplog.text
    # Both cascades ran (the first one was rolled back); the survivor's
    # durable GATE run is the proof the cycle kept going.
    assert provider.calls == 2
    # PROCESSING-but-fresh is not stale yet: an immediate follow-up cycle
    # leaves the claim to the stale reclaim instead of re-billing providers.
    async with get_sessionmaker()() as db:
        followup = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
    assert followup.claimed == 0


async def test_processing_row_at_attempt_budget_is_swept_to_terminal_error(
    client: httpx.AsyncClient,
) -> None:
    """2026-09-20 audit P1-3: a worker killed mid-image leaves a PROCESSING
    row whose attempt budget is already spent.  The claim predicate refuses
    rows at the budget, so without the pre-claim sweep such a row would stay
    PROCESSING forever — invisible to the retry queue, the review UI and
    operators.  Once it is also stale, the sweep terminalizes it."""
    headers = await owner_with_farm(client, email="zombie-processing@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/BREEDING/zombie.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(1000, 2000)})
    stale = utcnow() - dt.timedelta(hours=2)  # past the 30-minute default horizon

    async with get_sessionmaker()() as db:
        db.add(
            ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=key,
                captured_date=dt.date.fromisoformat(capture_day),
                status="PROCESSING",
                screening_attempts=MAX_SCREENING_ATTEMPTS,
                created_at=stale,
                updated_at=stale,
            )
        )
        await db.commit()

    provider = CountingProvider(name="fake")
    async with get_sessionmaker()() as db:
        first = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
        row = (await db.execute(select(ScreeningImage))).scalar_one()

    assert first.terminated_processing == 1
    assert any("terminated to ERROR" in note for note in first.notes)
    assert first.claimed == 0  # never re-claimed: the budget is gone
    assert provider.calls == 0
    assert row.status == "ERROR"
    assert "terminal" in (row.error or "")
    assert "re-upload" in (row.error or "")
    assert row.screening_attempts == MAX_SCREENING_ATTEMPTS

    # ERROR at the budget is invisible to the claim predicate: later cycles
    # leave the terminal row alone instead of re-billing providers.
    async with get_sessionmaker()() as db:
        second = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
        refreshed = (await db.execute(select(ScreeningImage))).scalar_one()
    assert second.claimed == 0
    assert second.terminated_processing == 0
    assert refreshed.status == "ERROR"


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_finding_review_input_maps_blank_notes_to_none(blank: str | None) -> None:
    """2026-09-20 audit P2-11(a): ``ck_screening_findings_review_note_nonblank``
    rejects blank-but-non-NULL notes, so a whitespace-only review note used to
    surface as an unhandled IntegrityError (500); the request validator maps
    every blank spelling to None."""
    assert (
        ScreeningFindingReviewIn(
            status="CONFIRMED", expected_revision=0, review_note=blank
        ).review_note
        is None
    )


def test_finding_review_input_preserves_a_real_note() -> None:
    reviewed = ScreeningFindingReviewIn(
        status="REJECTED", expected_revision=0, review_note="  not visible  "
    )
    assert reviewed.review_note == "not visible"


async def test_blank_specialist_note_persists_as_null_not_integrity_error(
    client: httpx.AsyncClient,
) -> None:
    """2026-09-20 audit P2-11(b): a model that answered ``note: ""`` (or a
    whitespace note that pydantic's strip reduces to "") must land as NULL.
    ``ck_screening_findings_text_nonblank`` rejects the blank string, and
    pre-fix that IntegrityError rolled the whole cascade back into the retry
    loop instead of recording the flag."""
    headers = await owner_with_farm(client, email="blank-note@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/wide.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(2000, 1000)})

    @dataclass
    class BlankNoteProvider:
        name: str = "blank-note"
        model: str = "fake-gate-1"
        calls: int = field(default=0)

        async def complete(self, image_jpeg: bytes, system_prompt: str) -> ProviderAnswer:
            self.calls += 1
            if "veterinary specialist" in system_prompt:
                if "skin, lips" in system_prompt:
                    text = json.dumps(
                        {
                            "conditions": [
                                {
                                    "disease": "ORF",
                                    "confidence": 0.72,
                                    "severity": "moderate",
                                    "note": "",
                                }
                            ]
                        }
                    )
                else:
                    text = json.dumps({"conditions": []})
            else:
                text = FLAGGED_ANSWER
            return ProviderAnswer(text=text, provider=self.name, model=self.model, latency_ms=1)

    provider = BlankNoteProvider()
    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(
            db, _cycle_settings(), storage, ProviderRotation([provider])
        )
        image = (await db.execute(select(ScreeningImage))).scalar_one()
        findings = list((await db.execute(select(ScreeningFinding))).scalars())

    assert (summary.claimed, summary.flagged) == (1, 1)
    assert image.status == "FLAGGED"
    assert len(findings) == 1
    assert findings[0].label == "ORF"
    assert findings[0].note is None  # blank coerced to NULL: the CHECK never fires


async def test_cycle_falls_over_when_primary_answers_garbage_json(
    client: httpx.AsyncClient,
) -> None:
    """2026-09-20 audit P1-2 (cascade level): a garbage-but-HTTP-200 provider
    answer must fail over to the rotation's next provider exactly like a
    transport outage — the parse failure is a ProviderResponseError inside
    the gate chain, never a raw TypeError detonating the per-image handler."""
    headers = await owner_with_farm(client, email="garbage-json@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    capture_day = today().isoformat()
    key = f"raw/{farm_id}/{capture_day}/tall.jpg"
    storage = FakeStorage(objects={key: _jpeg_bytes(1000, 2000)})

    @dataclass
    class GarbageJsonProvider:
        name: str = "garbage"
        model: str = "fake-garbage-1"
        calls: int = field(default=0)

        async def complete(self, image_jpeg: bytes, system_prompt: str) -> ProviderAnswer:
            self.calls += 1
            return ProviderAnswer(
                text="no json here at all",
                provider=self.name,
                model=self.model,
                latency_ms=1,
            )

    garbage = GarbageJsonProvider()
    healthy = CountingProvider(name="backup")
    # The garbage provider must actually be the day's primary for the
    # mid-cycle fallback path to be exercised deterministically.
    rotation = ProviderRotation([garbage, healthy])
    if rotation.primary_for(today()) is not garbage:
        rotation = ProviderRotation([healthy, garbage])

    async with get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)
        summary = await run_screening_cycle(db, _cycle_settings(), storage, rotation)
        runs = list((await db.execute(select(ScreeningRun))).scalars())

    assert (summary.claimed, summary.healthy) == (1, 1)
    # The paid-but-failed primary attempt records its own ERROR row
    # (2026-10-01 audit, 02-3); the photo itself still lands healthy.
    gate_runs = [run for run in runs if run.stage == "GATE"]
    serving = [run for run in gate_runs if run.run_status == "OK"]
    failed = [run for run in gate_runs if run.run_status == "ERROR"]
    assert [run.provider for run in serving] == ["backup"]
    assert [run.provider for run in failed] == ["garbage"]
    gate = serving[0]
    assert gate.detail is not None
    assert gate.detail.get("fallbacks_failed") == ["garbage"]
    assert garbage.calls == 1  # it failed the contract, not the transport
    assert healthy.calls == 1  # and the backup carried the photo


# --------------------------------------------------------------------------
# One canonical copy of a farm's photo bytes (screening-01 repair)
# --------------------------------------------------------------------------
#
# The farm's content claim, together with the claim owner's own evidence, is
# the only authority on which copy of identical photo bytes is screened; every
# other copy ends Skipped with a reason saying what the canonical copy is
# doing. screening-01 stores an over-budget farm's uploads at once, so a
# re-upload (or the walkthrough dialog's retry after a lost POST response)
# now meets a stored copy that waits for the farm's budget on the same day.
# Before this repair the newcomer superseded that copy and, when it resumed,
# skipped itself as a duplicate of it: nothing was screened, the label said it
# had been, and no report listed it. The verdict texts are literal here, never
# imported, so a mutated pipeline constant fails these tests.

DUPLICATE_ALREADY_SCREENED = "duplicate: identical bytes already screened for this farm"
DUPLICATE_BEING_SCREENED = "duplicate: identical bytes are currently being screened for this farm"
DUPLICATE_WAITING = "duplicate: identical bytes are waiting to be screened for this farm"
SUPERSEDED_BY_REUPLOAD = "superseded by a newer upload of identical bytes"
BYTES_CHANGED_AFTER_CLAIM = "object bytes changed after normalized content was claimed"
BUDGET_REACHED = (
    "Daily screening call budget reached; unfinished screening waits for the next local day"
)
QUALITY_PROBLEM = "photo cannot be assessed; take and upload a clearer photo (QUALITY_PROBLEM)"
# The statuses that prove a photo's bytes were screened.
RESULT_STATUSES = ("HEALTHY", "UNASSESSABLE", "FLAGGED")
# Two wide goat boxes on a 500 x 1350 portrait pen photo: the whole frame
# screens healthy, the top goat's wide crop is flagged (ORF-like lip lesions,
# gate plus skin specialist) and the lower goat's tall crop screens healthy.
TWO_GOATS = [[0, 0, 1000, 300], [0, 600, 1000, 400]]
_NIZAMABAD = ZoneInfo("Asia/Kolkata")
# INV-7, a silent loss: a group of live same-farm rows sharing a digest that
# ended all Skipped although one of them deferred its duty to another.
_SILENT_LOSS = text(
    "SELECT sha256 FROM screening_images"
    " WHERE farm_id = :farm_id AND sha256 IS NOT NULL AND retention_tombstoned_at IS NULL"
    " GROUP BY sha256"
    " HAVING bool_and(status = 'SKIPPED')"
    " AND bool_or(error LIKE 'duplicate:%'"
    " OR error = 'superseded by a newer upload of identical bytes')"
)


def _april_ist(day: int, hour: int, minute: int = 0, second: int = 0) -> dt.datetime:
    """Naive UTC for a Nizamabad wall-clock time on <day> April 2027."""
    local = dt.datetime(2027, 4, day, hour, minute, second, tzinfo=_NIZAMABAD)
    return local.astimezone(dt.UTC).replace(tzinfo=None)


class _PinnedClock:
    """The pipeline's ``utcnow``, pinned and moved by hand."""

    def __init__(self, instant: dt.datetime) -> None:
        self.now = instant

    def __call__(self) -> dt.datetime:
        return self.now


@pytest.fixture()
def pinned_clock(monkeypatch: pytest.MonkeyPatch) -> _PinnedClock:
    """Pin the clock every pipeline decision reads.

    The ORM still stamps two columns with the wall clock, so the scenarios keep
    it out of every decision: each pinned local day a farm screens on gets an
    explicit budget counter (``_open_local_days``; the claim then never counts
    wall-clock-dated run rows), and an ERROR or FLAGGED row's hourly back-off
    clock is stamped with its pinned failure time (``_stamp_updated_at``)
    before a scenario relies on it.
    """
    import app.services.screening.pipeline as screening_pipeline

    clock = _PinnedClock(_april_ist(14, 9))
    monkeypatch.setattr(screening_pipeline, "utcnow", clock)
    return clock


@dataclass
class _OutageOnCalls(CountingProvider):
    """CountingProvider whose listed call numbers fail with a provider outage."""

    outage_on: frozenset[int] = field(default_factory=frozenset)

    async def complete(self, image_jpeg: bytes, system_prompt: str) -> ProviderAnswer:
        if self.calls + 1 in self.outage_on:
            self.calls += 1
            raise ProviderError(f"{self.name} outage on call {self.calls}")
        return await super().complete(image_jpeg, system_prompt)


@dataclass
class _DerivativeFailingStorage(FakeStorage):
    """FakeStorage whose derivative uploads fail with the declared storage
    error: the next ``upload_failures_remaining`` ones, and every one whose key
    contains ``fail_keys_containing``."""

    upload_failures_remaining: int = 0
    fail_keys_containing: str | None = None

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        if self.upload_failures_remaining > 0:
            self.upload_failures_remaining -= 1
            raise ScreeningStorageError("declared derivative upload failure")
        if self.fail_keys_containing is not None and self.fail_keys_containing in key:
            raise ScreeningStorageError("declared derivative upload failure")
        super().upload(key, data, content_type)


def _portrait_photo(index: int) -> bytes:
    """A portrait photo, healthy on one gate call with crop detection off;
    distinct sizes keep distinct photos from deduplicating."""
    return _jpeg_bytes(500, 1000 + 7 * index)


def _walkthrough_photo(
    farm_id: int,
    storage: FakeStorage,
    name: str,
    *,
    registered_at: dt.datetime,
    photo: bytes,
) -> ScreeningImage:
    """A walkthrough photo registered through its direct-upload form at
    ``registered_at`` (naive UTC), its bytes delivered under that form."""
    token = hashlib.sha256(f"{farm_id}-{name}".encode()).hexdigest()[:43]
    return _tokened_upload_row(
        farm_id, storage, name, created_at=registered_at, raw=photo, token=token
    )


def _raw_key(farm_id: int, name: str) -> str:
    return f"raw/{farm_id}/{today().isoformat()}/BREEDING/{name}.jpg"


async def _add_rows(*rows: ScreeningImage) -> list[int]:
    async with get_sessionmaker()() as db:
        db.add_all(rows)
        await db.commit()
        return [row.id for row in rows]


async def _register_photo(farm_id: int, storage: FakeStorage, name: str, photo: bytes) -> int:
    """A registered upload whose bytes are in storage (real clock)."""
    key = _raw_key(farm_id, name)
    storage.objects[key] = photo
    (image_id,) = await _add_rows(
        ScreeningImage(
            farm_id=farm_id,
            bucket="BREEDING",
            s3_bucket=storage.bucket,
            s3_key=key,
            captured_date=today(),
            status="PENDING",
        )
    )
    return image_id


async def _open_local_days(farm_id: int, *local_dates: dt.date) -> None:
    """Pinned local days the farm screens on, opened with nothing spent yet."""
    async with get_sessionmaker()() as db:
        db.add_all(
            ScreeningDailyBudget(farm_id=farm_id, local_date=local_date, reserved_calls=0)
            for local_date in local_dates
        )
        await db.commit()


async def _stamp_updated_at(image_id: int, instant: dt.datetime) -> None:
    """Stamp a row's hourly back-off clock with its (pinned) failure time."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ScreeningImage).where(ScreeningImage.id == image_id).values(updated_at=instant)
        )
        await db.commit()


async def _screen(
    settings: Settings, storage: FakeStorage, provider: CountingProvider
) -> CycleSummary:
    async with get_sessionmaker()() as db:
        return await run_screening_cycle(db, settings, storage, ProviderRotation([provider]))


async def _photos(farm_id: int) -> dict[int, ScreeningImage]:
    async with get_sessionmaker()() as db:
        rows = await db.execute(select(ScreeningImage).where(ScreeningImage.farm_id == farm_id))
        return {row.id: row for row in rows.scalars()}


async def _claim_owner_of(farm_id: int, sha256: str | None) -> int | None:
    async with get_sessionmaker()() as db:
        owner = await db.scalar(
            select(ScreeningContentClaim.image_id).where(
                ScreeningContentClaim.farm_id == farm_id,
                ScreeningContentClaim.sha256 == sha256,
            )
        )
    return None if owner is None else int(owner)


async def _findings_of(image_id: int) -> list[tuple[int, int | None, str]]:
    """(finding id, crop index or None for the whole photo, status) of every
    finding on the photo, oldest first."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(ScreeningFinding.id, ScreeningCrop.crop_index, ScreeningFinding.status)
                .join(ScreeningRun, ScreeningRun.id == ScreeningFinding.run_id)
                .outerjoin(ScreeningCrop, ScreeningCrop.id == ScreeningFinding.crop_id)
                .where(ScreeningRun.image_id == image_id)
                .order_by(ScreeningFinding.id)
            )
        ).all()
    return [(int(finding_id), crop_index, str(status)) for finding_id, crop_index, status in rows]


async def _crop_statuses(image_id: int) -> list[str]:
    async with get_sessionmaker()() as db:
        statuses = await db.execute(
            select(ScreeningCrop.status)
            .where(ScreeningCrop.image_id == image_id)
            .order_by(ScreeningCrop.crop_index)
        )
        return list(statuses.scalars())


async def _run_count(image_id: int, stage: str | None = None) -> int:
    query = select(func.count()).select_from(ScreeningRun).where(ScreeningRun.image_id == image_id)
    if stage is not None:
        query = query.where(ScreeningRun.stage == stage)
    async with get_sessionmaker()() as db:
        return int(await db.scalar(query) or 0)


async def _flagged_listing_total(client: httpx.AsyncClient, headers: Headers) -> int:
    """How many photos the farm's Flagged view lists."""
    listed = await client.get(
        "/api/screening/images", params={"status": "FLAGGED"}, headers=headers
    )
    assert listed.status_code == 200, listed.text
    return int(listed.json()["total"])


async def _assert_duplicate_endings_truthful(farm_id: int) -> None:
    """Duplicate handling lost or mislabelled none of the farm's photos.

    (1) INV-7: no group of live rows sharing a digest ended all Skipped with
        a duplicate or superseded verdict among them (a silent loss);
    (2) every 'already screened' skip has a live same-farm twin holding a
        result;
    (3) no finding awaiting the vet sits on a Skipped photo.
    """
    async with get_sessionmaker()() as db:
        silent_losses = list((await db.execute(_SILENT_LOSS, {"farm_id": farm_id})).scalars())
        rows = list(
            (
                await db.execute(select(ScreeningImage).where(ScreeningImage.farm_id == farm_id))
            ).scalars()
        )
        stranded = await db.scalar(
            select(func.count())
            .select_from(ScreeningFinding)
            .join(
                ScreeningRun,
                (ScreeningRun.farm_id == ScreeningFinding.farm_id)
                & (ScreeningRun.id == ScreeningFinding.run_id),
            )
            .join(
                ScreeningImage,
                (ScreeningImage.farm_id == ScreeningRun.farm_id)
                & (ScreeningImage.id == ScreeningRun.image_id),
            )
            .where(
                ScreeningImage.farm_id == farm_id,
                ScreeningImage.status == "SKIPPED",
                ScreeningFinding.status == "PENDING_REVIEW",
            )
        )
    endings = {row.id: (row.status, row.error) for row in rows}
    assert silent_losses == [], endings
    live = [row for row in rows if row.retention_tombstoned_at is None]
    for row in live:
        if row.status == "SKIPPED" and row.error == DUPLICATE_ALREADY_SCREENED:
            assert any(
                twin.id != row.id and twin.sha256 == row.sha256 and twin.status in RESULT_STATUSES
                for twin in live
            ), (row.id, endings)
    assert stranded == 0, endings


async def test_reupload_of_a_photo_waiting_for_budget_is_skipped_and_the_original_is_screened(
    client: httpx.AsyncClient, pinned_clock: _PinnedClock
) -> None:
    """A farm on a one-call budget: at 09:00 a pen photo spends the day's
    budget and a sick goat's photo is stored and waits for the next local
    day. At 10:00 a farm hand, seeing it still waiting, uploads the very same
    file again.

    The stored photo keeps its place: the re-upload is skipped as 'waiting to
    be screened' with no provider call and no derivative of its own, its raw
    upload is purged at its form deadline, and the original is screened at
    the farm's next local midnight. Before the repair the re-upload
    superseded the waiting original and, on resuming, skipped itself as a
    duplicate of that never-screened copy: the goat was never screened and
    nothing reported it."""
    headers = await owner_with_farm(client, email="dup-waiting@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_local_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 1
    storage = FakeStorage()
    provider = CountingProvider(name="dup-waiting")
    sick_goat = _portrait_photo(30)
    pen_id, original_id = await _add_rows(
        _walkthrough_photo(
            farm_id, storage, "pen", registered_at=_april_ist(14, 9), photo=_portrait_photo(31)
        ),
        _walkthrough_photo(
            farm_id, storage, "sick-goat", registered_at=_april_ist(14, 9, 0, 1), photo=sick_goat
        ),
    )

    pinned_clock.now = _april_ist(14, 9, 5)
    morning = await _screen(settings, storage, provider)
    assert (morning.claimed, morning.healthy, morning.budget_deferred) == (2, 1, 1)
    waiting = (await _photos(farm_id))[original_id]
    assert (waiting.status, waiting.error) == ("PENDING", None)
    assert waiting.next_attempt_at == _april_ist(15, 0)
    assert waiting.normalized_key in storage.objects

    again = _walkthrough_photo(
        farm_id, storage, "sick-goat-again", registered_at=_april_ist(14, 10), photo=sick_goat
    )
    (again_id,) = await _add_rows(again)
    stored_before = set(storage.uploaded)
    pinned_clock.now = _april_ist(14, 10, 5)
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[again_id].status, rows[again_id].error) == ("SKIPPED", DUPLICATE_WAITING)
    assert rows[again_id].sha256 == waiting.sha256
    assert rows[again_id].normalized_key is None
    assert set(storage.uploaded) == stored_before
    assert provider.calls == 1
    kept = rows[original_id]
    assert (kept.status, kept.error, kept.next_attempt_at, kept.screening_attempts) == (
        "PENDING",
        None,
        _april_ist(15, 0),
        waiting.screening_attempts,
    )
    assert await _claim_owner_of(farm_id, waiting.sha256) == original_id

    # The skipped copy no longer waits for ingest: its raw upload is purged
    # at its form deadline, and the original's derivative is untouched.
    assert again.s3_key in storage.objects
    purge = await run_raw_cleanup_batch(
        get_sessionmaker(), storage, batch_size=10, now=_april_ist(14, 11, 30)
    )
    assert purge.failed == 0
    assert again.s3_key not in storage.objects
    assert waiting.normalized_key in storage.objects

    pinned_clock.now = _april_ist(15, 0)
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[original_id].status, rows[original_id].error) == ("HEALTHY", None)
    assert (rows[again_id].status, rows[again_id].error) == ("SKIPPED", DUPLICATE_WAITING)
    assert rows[pen_id].status == "HEALTHY"
    assert provider.calls == 2
    assert [row for row in await _report() if row["farm_id"] == farm_id] == []
    await _assert_duplicate_endings_truthful(farm_id)


async def test_reupload_of_a_part_screened_photo_keeps_its_findings_crops_and_claim(
    client: httpx.AsyncClient, pinned_clock: _PinnedClock
) -> None:
    """Crop detection on, four calls a day: at 09:00 a pen photo's first goat
    is flagged (ORF-like lip lesions) and the budget stops the second goat's
    gate, so the photo waits as Error holding that finding. At 10:00 the same
    file is uploaded again.

    The re-upload is skipped as waiting, with no run of its own. The original
    keeps its claim, crops and finding, and the next local day it runs the one
    gate it still needs and ends Flagged. Before the repair the re-upload
    superseded it, finding and all, and nothing reached the Flagged view."""
    headers = await owner_with_farm(client, email="dup-part-screened@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_local_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings(crop_detection=True)
    settings.screening_daily_call_budget_per_farm = 4
    storage = FakeStorage()
    provider = CountingProvider(name="dup-part-screened", detect_boxes=TWO_GOATS)
    pen_photo = _jpeg_bytes(500, 1350)
    (original_id,) = await _add_rows(
        _walkthrough_photo(
            farm_id, storage, "pen", registered_at=_april_ist(14, 9), photo=pen_photo
        )
    )

    pinned_clock.now = _april_ist(14, 9, 5)
    morning = await _screen(settings, storage, provider)
    # Detection, the whole-frame safety gate, goat 1's gate and skin
    # specialist; goat 2's gate is refused.
    assert (morning.claimed, morning.budget_deferred, provider.calls) == (1, 1, 4)
    held = (await _photos(farm_id))[original_id]
    assert (held.status, held.error) == ("ERROR", BUDGET_REACHED)
    morning_findings = await _findings_of(original_id)
    assert [(crop, status) for _id, crop, status in morning_findings] == [(0, "PENDING_REVIEW")]
    await _stamp_updated_at(original_id, pinned_clock.now)

    (again_id,) = await _add_rows(
        _walkthrough_photo(
            farm_id, storage, "pen-again", registered_at=_april_ist(14, 10), photo=pen_photo
        )
    )
    pinned_clock.now = _april_ist(14, 10, 5)
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[again_id].status, rows[again_id].error) == ("SKIPPED", DUPLICATE_WAITING)
    assert await _run_count(again_id) == 0
    assert provider.calls == 4
    still = rows[original_id]
    assert (still.status, still.error, still.screening_attempts) == (
        "ERROR",
        BUDGET_REACHED,
        held.screening_attempts,
    )
    assert await _findings_of(original_id) == morning_findings

    pinned_clock.now = _april_ist(15, 0)
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[original_id].status, rows[original_id].error) == ("FLAGGED", None)
    assert (rows[again_id].status, rows[again_id].error) == ("SKIPPED", DUPLICATE_WAITING)
    # The morning finding stays the photo's only one: goat 2 screened healthy
    # and goat 1 was not screened twice. No re-detection, the same two crops,
    # and one resumed gate call.
    assert await _findings_of(original_id) == morning_findings
    assert await _crop_statuses(original_id) == ["FLAGGED", "HEALTHY"]
    assert await _run_count(original_id, "DETECT") == 1
    assert provider.calls == 5
    assert await _claim_owner_of(farm_id, held.sha256) == original_id
    assert await _flagged_listing_total(client, headers) == 1
    await _assert_duplicate_endings_truthful(farm_id)


async def test_takeover_winner_interrupted_by_a_provider_error_is_screened_when_it_resumes(
    client: httpx.AsyncClient,
) -> None:
    """A stuck copy that failed before any provider call still hands its claim
    to a farmer's re-upload (2026-09-18 audit L-4). When the provider then
    fails on the re-upload, its hourly retry screens it from its derivative;
    it is not skipped as a duplicate of the stuck copy it superseded, which
    never screened anything."""
    headers = await owner_with_farm(client, email="dup-takeover-resume@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    photo = _jpeg_bytes(600, 1200)
    digest = normalize_image(photo, 1_568, "image/jpeg").sha256
    storage = FakeStorage()
    stuck = ScreeningImage(
        farm_id=farm_id,
        bucket="BREEDING",
        s3_bucket=storage.bucket,
        s3_key=_raw_key(farm_id, "stuck"),
        captured_date=today(),
        status="ERROR",
        error="photo storage could not be reached (DOWNLOAD_FAILED)",
        sha256=digest,
        screening_attempts=1,
        created_at=utcnow() - dt.timedelta(hours=2),
        updated_at=utcnow() - dt.timedelta(minutes=2),
    )
    async with get_sessionmaker()() as db:
        db.add(stuck)
        await db.flush()
        db.add(ScreeningContentClaim(farm_id=farm_id, image_id=stuck.id, sha256=digest))
        await db.commit()
        stuck_id = stuck.id
    again_id = await _register_photo(farm_id, storage, "again", photo)
    provider = CountingProvider(name="dup-takeover-resume", fail=True)
    await _screen(_cycle_settings(), storage, provider)
    rows = await _photos(farm_id)
    assert (rows[stuck_id].status, rows[stuck_id].error) == ("SKIPPED", SUPERSEDED_BY_REUPLOAD)
    interrupted = rows[again_id]
    assert interrupted.status == "ERROR" and interrupted.normalized_key is not None
    assert await _claim_owner_of(farm_id, digest) == again_id

    provider.fail = False
    calls_before = provider.calls
    await _stamp_updated_at(again_id, utcnow() - ERROR_RETRY_AFTER - dt.timedelta(minutes=1))
    await _screen(_cycle_settings(), storage, provider)
    resumed = (await _photos(farm_id))[again_id]
    assert (resumed.status, resumed.error) == ("HEALTHY", None)
    assert provider.calls == calls_before + 1
    assert await _claim_owner_of(farm_id, digest) == again_id
    await _assert_duplicate_endings_truthful(farm_id)


@pytest.mark.parametrize(
    "history", ["bytes-changed-takeover-winner", "false-duplicate-pair", "never-arrived-winner"]
)
async def test_a_skipped_claim_owner_is_taken_over_and_keeps_its_own_reason(
    client: httpx.AsyncClient, history: str
) -> None:
    """A copy that ended Skipped never screened its bytes, so it cannot stand
    for them: the next upload of the photo takes its claim over and is
    screened, and the skipped copy keeps its own reason. Before the repair a
    Skipped claim owner answered 'already screened' to that upload and every
    later one, for ever.

    Three ways a farm holds such an owner: the pinned v2 flow, where an L-4
    takeover winner's raw upload was overwritten out of band and it ended
    'object bytes changed after normalized content was claimed' still holding
    the claim; a false-duplicate pair left by the pre-repair code; and a
    takeover winner whose raw upload later vanished ('never arrived')."""
    headers = await owner_with_farm(client, email=f"dup-skipped-owner-{history}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    photo = _jpeg_bytes(600, 1200)
    normalized = normalize_image(photo, settings.screening_image_max_edge_px, "image/jpeg")
    storage = _DerivativeFailingStorage()
    provider = CountingProvider(name="dup-skipped-owner")
    if history == "bytes-changed-takeover-winner":
        storage.upload_failures_remaining = 2
        first_id = await _register_photo(farm_id, storage, "first", photo)
        await _screen(settings, storage, provider)  # its derivative upload fails
        owner_id = await _register_photo(farm_id, storage, "winner", photo)
        await _screen(settings, storage, provider)  # takes over; its derivative fails too
        assert (await _photos(farm_id))[first_id].error == SUPERSEDED_BY_REUPLOAD
        storage.objects[_raw_key(farm_id, "winner")] = _jpeg_bytes(1200, 600)
        await _stamp_updated_at(owner_id, utcnow() - ERROR_RETRY_AFTER - dt.timedelta(minutes=1))
        await _screen(settings, storage, provider)
        expected_owner = ("SKIPPED", BYTES_CHANGED_AFTER_CLAIM)
    else:
        async with get_sessionmaker()() as db:
            if history == "false-duplicate-pair":
                db.add(
                    ScreeningImage(
                        farm_id=farm_id,
                        bucket="BREEDING",
                        s3_bucket=storage.bucket,
                        s3_key=_raw_key(farm_id, "superseded"),
                        captured_date=today(),
                        status="SKIPPED",
                        error=SUPERSEDED_BY_REUPLOAD,
                        sha256=normalized.sha256,
                    )
                )
                owner = ScreeningImage(
                    farm_id=farm_id,
                    bucket="BREEDING",
                    s3_bucket=storage.bucket,
                    s3_key=_raw_key(farm_id, "false-duplicate"),
                    captured_date=today(),
                    status="SKIPPED",
                    error=DUPLICATE_ALREADY_SCREENED,
                    sha256=normalized.sha256,
                    normalized_key=f"screening/{farm_id}/false-duplicate.jpg",
                    width=normalized.width,
                    height=normalized.height,
                )
                expected_owner = ("SKIPPED", DUPLICATE_ALREADY_SCREENED)
            else:
                owner = ScreeningImage(
                    farm_id=farm_id,
                    bucket="BREEDING",
                    s3_bucket=storage.bucket,
                    s3_key=_raw_key(farm_id, "vanished-winner"),
                    upload_content_type="image/jpeg",
                    upload_token="v" * 43,
                    captured_date=today(),
                    status="SKIPPED",
                    error=NEVER_ARRIVED,
                )
                expected_owner = ("SKIPPED", NEVER_ARRIVED)
            db.add(owner)
            await db.flush()
            db.add(
                ScreeningContentClaim(farm_id=farm_id, image_id=owner.id, sha256=normalized.sha256)
            )
            await db.commit()
            owner_id = owner.id
    rows = await _photos(farm_id)
    assert (rows[owner_id].status, rows[owner_id].error) == expected_owner
    assert await _claim_owner_of(farm_id, normalized.sha256) == owner_id
    assert provider.calls == 0

    fresh_id = await _register_photo(farm_id, storage, "fresh", photo)
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[fresh_id].status, rows[fresh_id].error) == ("HEALTHY", None)
    assert provider.calls == 1
    assert await _claim_owner_of(farm_id, normalized.sha256) == fresh_id
    assert (rows[owner_id].status, rows[owner_id].error) == expected_owner
    await _assert_duplicate_endings_truthful(farm_id)


@pytest.mark.parametrize("attempts_left", [True, False], ids=["attempts-left", "out-of-attempts"])
async def test_an_error_owner_holding_screening_runs_keeps_its_claim_while_attempts_remain(
    client: httpx.AsyncClient, attempts_left: bool
) -> None:
    """A copy whose provider failed holds paid evidence (its failed runs) and
    is retried hourly while attempts remain, so an identical re-upload waits
    for it instead of taking over and billing the photo again. A copy out of
    attempts will never be claimed again: a re-upload then takes over and is
    screened."""
    headers = await owner_with_farm(client, email="dup-error-evidence@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    photo = _jpeg_bytes(600, 1200)
    storage = FakeStorage()
    first_id = await _register_photo(farm_id, storage, "first", photo)
    provider = CountingProvider(name="dup-error-evidence", fail=True)
    await _screen(settings, storage, provider)
    first = (await _photos(farm_id))[first_id]
    assert first.status == "ERROR" and first.normalized_key is not None
    assert first.screening_attempts == 1 and await _run_count(first_id) > 0
    if not attempts_left:
        async with get_sessionmaker()() as db:
            await db.execute(
                update(ScreeningImage)
                .where(ScreeningImage.id == first_id)
                .values(screening_attempts=MAX_SCREENING_ATTEMPTS)
            )
            await db.commit()

    again_id = await _register_photo(farm_id, storage, "again", photo)
    provider.fail = False
    calls_before = provider.calls
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    if attempts_left:
        assert (rows[again_id].status, rows[again_id].error) == ("SKIPPED", DUPLICATE_WAITING)
        assert provider.calls == calls_before and await _run_count(again_id) == 0
        assert await _claim_owner_of(farm_id, first.sha256) == first_id
        await _stamp_updated_at(first_id, utcnow() - ERROR_RETRY_AFTER - dt.timedelta(minutes=1))
        await _screen(settings, storage, provider)
        rows = await _photos(farm_id)
        assert (rows[first_id].status, rows[first_id].error) == ("HEALTHY", None)
        assert (rows[again_id].status, rows[again_id].error) == ("SKIPPED", DUPLICATE_WAITING)
    else:
        assert (rows[again_id].status, rows[again_id].error) == ("HEALTHY", None)
        assert (rows[first_id].status, rows[first_id].error) == ("SKIPPED", SUPERSEDED_BY_REUPLOAD)
        assert await _claim_owner_of(farm_id, first.sha256) == again_id
    assert provider.calls == calls_before + 1
    await _assert_duplicate_endings_truthful(farm_id)


async def test_an_error_owner_with_a_stored_derivative_but_no_runs_is_taken_over(
    client: httpx.AsyncClient,
) -> None:
    """A copy that failed before any provider call (here its raw upload could
    not be deleted after its derivative was stored) produced nothing, so a
    farmer's re-upload takes its claim over and is screened, and the stuck
    copy ends superseded (2026-09-18 audit L-4, unchanged)."""
    headers = await owner_with_farm(client, email="dup-no-runs@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    photo = _jpeg_bytes(600, 1200)
    storage = FakeStorage(delete_failures_remaining=1)
    first_id = await _register_photo(farm_id, storage, "first", photo)
    provider = CountingProvider(name="dup-no-runs")
    await _screen(settings, storage, provider)
    first = (await _photos(farm_id))[first_id]
    assert first.status == "ERROR" and first.normalized_key is not None
    assert await _run_count(first_id) == 0 and provider.calls == 0

    again_id = await _register_photo(farm_id, storage, "again", photo)
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[again_id].status, rows[again_id].error) == ("HEALTHY", None)
    assert (rows[first_id].status, rows[first_id].error) == ("SKIPPED", SUPERSEDED_BY_REUPLOAD)
    assert await _claim_owner_of(farm_id, first.sha256) == again_id
    assert provider.calls == 1
    await _assert_duplicate_endings_truthful(farm_id)


@pytest.mark.parametrize(
    "history", ["superseded-twin-without-claim", "fenced-owner-and-skipped-twin"]
)
async def test_a_skipped_twin_without_a_result_does_not_make_a_new_upload_a_duplicate(
    client: httpx.AsyncClient, history: str
) -> None:
    """A Skipped copy never screened its bytes, so its digest alone cannot make
    a new upload a duplicate: either an old superseded copy with no claim left,
    or a live copy once skipped as the duplicate of a claim owner that
    retention has since fenced. The new upload reserves (or takes over) the
    claim and is screened."""
    headers = await owner_with_farm(client, email=f"dup-skipped-twin-{history}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    photo = _jpeg_bytes(600, 1200)
    digest = normalize_image(photo, settings.screening_image_max_edge_px, "image/jpeg").sha256
    storage = FakeStorage()
    twin = ScreeningImage(
        farm_id=farm_id,
        bucket="BREEDING",
        s3_bucket=storage.bucket,
        s3_key=_raw_key(farm_id, "old-copy"),
        captured_date=today(),
        status="SKIPPED",
        sha256=digest,
    )
    fenced_id: int | None = None
    async with get_sessionmaker()() as db:
        if history == "superseded-twin-without-claim":
            twin.error = SUPERSEDED_BY_REUPLOAD
            db.add(twin)
        else:
            twin.error = DUPLICATE_ALREADY_SCREENED
            fenced = ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=_raw_key(farm_id, "fenced"),
                captured_date=today(),
                status="HEALTHY",
                sha256=digest,
                retention_tombstoned_at=utcnow(),
            )
            db.add_all([twin, fenced])
            await db.flush()
            db.add_all(
                [
                    ScreeningContentClaim(farm_id=farm_id, image_id=fenced.id, sha256=digest),
                    ScreeningRetentionDeletion(
                        farm_id=farm_id,
                        image_id=fenced.id,
                        s3_bucket=fenced.s3_bucket,
                        object_keys=[fenced.s3_key],
                        preserved_keys=[],
                    ),
                ]
            )
            fenced_id = fenced.id
        await db.commit()

    fresh_id = await _register_photo(farm_id, storage, "fresh", photo)
    provider = CountingProvider(name="dup-skipped-twin")
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[fresh_id].status, rows[fresh_id].error) == ("HEALTHY", None)
    assert provider.calls == 1
    assert await _claim_owner_of(farm_id, digest) == fresh_id
    if fenced_id is not None:
        fenced_row = rows[fenced_id]
        assert (fenced_row.status, fenced_row.error) == ("HEALTHY", None)
        assert fenced_row.retention_tombstoned_at is not None
    await _assert_duplicate_endings_truthful(farm_id)


async def test_a_conflict_skip_for_changed_bytes_leaves_the_digest_marker_alone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the claim conflict answers that a copy's bytes changed after it
    claimed others (it already owns another digest's claim, which never
    rebinds), the copy is skipped without taking these bytes' digest, exactly
    as the direct bytes-changed skip pinned by the v2 takeover contract."""
    import app.services.screening.pipeline as screening_pipeline

    headers = await owner_with_farm(client, email="dup-conflict-bytes-changed@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    photo = _jpeg_bytes(600, 1200)
    storage = FakeStorage()
    async with get_sessionmaker()() as db:
        holder = await _seed_ingested_pending_photo(
            db, farm_id, storage, _raw_key(farm_id, "holder"), photo
        )
        assert holder.sha256 is not None
        # Stored and waiting for its farm's next local midnight.
        holder.next_attempt_at = utcnow() + dt.timedelta(hours=9)
        db.add(ScreeningContentClaim(farm_id=farm_id, image_id=holder.id, sha256=holder.sha256))
        await db.commit()
        holder_id, digest = holder.id, holder.sha256
    racer_id = await _register_photo(farm_id, storage, "racer", photo)
    stored_before = set(storage.uploaded)

    async def bytes_changed(*_args: object, **_kwargs: object) -> str:
        return BYTES_CHANGED_AFTER_CLAIM

    monkeypatch.setattr(screening_pipeline, "_resolve_content_claim_conflict", bytes_changed)
    provider = CountingProvider(name="dup-conflict-bytes-changed")
    summary = await _screen(_cycle_settings(), storage, provider)
    racer = (await _photos(farm_id))[racer_id]
    assert (summary.claimed, summary.skipped) == (1, 1)
    assert (racer.status, racer.error, racer.sha256) == ("SKIPPED", BYTES_CHANGED_AFTER_CLAIM, None)
    assert racer.normalized_key is None and set(storage.uploaded) == stored_before
    assert provider.calls == 0
    assert await _claim_owner_of(farm_id, digest) == holder_id


def test_duplicate_verdict_texts_are_defined_once() -> None:
    """Every verdict a photo can end with when it is not screened itself is
    written from one pipeline constant, so the duplicate rules, the docs and
    the read-only report cannot drift apart; and SKIPPED never counts as a
    screening result. Exact string equality, not a substring search: comments
    and docstrings may describe the verdicts in prose."""
    import app.services.screening.pipeline as screening_pipeline

    names = (
        "DUPLICATE_ALREADY_SCREENED",
        "DUPLICATE_BEING_SCREENED",
        "DUPLICATE_WAITING",
        "SUPERSEDED_BY_REUPLOAD",
        "BYTES_CHANGED_AFTER_CLAIM",
        "UPLOAD_NEVER_ARRIVED",
        "PHOTO_REMOVED_BEFORE_SCREENING",
    )
    pipeline_path = Path(screening_pipeline.__file__).resolve()
    app_root = pipeline_path.parents[2]
    texts = {getattr(screening_pipeline, name) for name in names}
    assert len(texts) == len(names)
    # Each verdict's one definition: a module-level string constant.
    definitions: dict[str, list[tuple[str, int]]] = {}
    for node in ast.parse(pipeline_path.read_text(encoding="utf-8")).body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        target = node.targets[0]
        if (
            isinstance(target, ast.Name)
            and target.id in names
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            definitions[node.value.value] = [
                ("app/services/screening/pipeline.py", node.value.lineno)
            ]
    assert set(definitions) == texts
    occurrences: dict[str, list[tuple[str, int]]] = {verdict: [] for verdict in texts}
    for path in sorted(app_root.rglob("*.py")):
        for found in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(found, ast.Constant) and found.value in occurrences:
                occurrences[found.value].append(
                    (path.relative_to(app_root.parent).as_posix(), found.lineno)
                )
    assert occurrences == definitions
    assert set(screening_pipeline.SCREENING_RESULT_STATUSES) == set(RESULT_STATUSES)
    assert "SKIPPED" not in screening_pipeline.SCREENING_RESULT_STATUSES


async def test_identical_bytes_in_another_farm_never_wait_on_this_farms_copy(
    client: httpx.AsyncClient, pinned_clock: _PinnedClock
) -> None:
    """Farm A's goat photo waits for A's budget, and A's own re-upload of it is
    skipped as waiting. Farm B photographs a goat the same morning in a
    byte-identical file: B's copy reserves B's own claim and is screened at
    once; it is never told 'waiting' about another farm's photo. Nothing is
    lost in either farm."""
    farm_a = int((await owner_with_farm(client, email="dup-tenancy-a@farm.in"))["X-Farm-Id"])
    farm_b = int(
        (await owner_with_farm(client, email="dup-tenancy-b@farm.in", farm_name="Beta"))[
            "X-Farm-Id"
        ]
    )
    for farm_id in (farm_a, farm_b):
        await _open_local_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 1
    storage = FakeStorage()
    provider = CountingProvider(name="dup-tenancy")
    goat = _portrait_photo(80)
    _pen_id, first_id = await _add_rows(
        _walkthrough_photo(
            farm_a, storage, "pen", registered_at=_april_ist(14, 9), photo=_portrait_photo(81)
        ),
        _walkthrough_photo(
            farm_a, storage, "goat", registered_at=_april_ist(14, 9, 0, 1), photo=goat
        ),
    )
    pinned_clock.now = _april_ist(14, 9, 5)
    await _screen(settings, storage, provider)

    again_id, other_id = await _add_rows(
        _walkthrough_photo(
            farm_a, storage, "goat-again", registered_at=_april_ist(14, 10), photo=goat
        ),
        _walkthrough_photo(farm_b, storage, "goat", registered_at=_april_ist(14, 10), photo=goat),
    )
    pinned_clock.now = _april_ist(14, 10, 5)
    await _screen(settings, storage, provider)
    other = (await _photos(farm_b))[other_id]
    assert (other.status, other.error) == ("HEALTHY", None)
    assert await _claim_owner_of(farm_b, other.sha256) == other_id
    rows_a = await _photos(farm_a)
    assert rows_a[first_id].sha256 == other.sha256
    assert (rows_a[again_id].status, rows_a[again_id].error) == ("SKIPPED", DUPLICATE_WAITING)
    assert await _claim_owner_of(farm_a, other.sha256) == first_id

    pinned_clock.now = _april_ist(15, 0)
    await _screen(settings, storage, provider)
    rows_a = await _photos(farm_a)
    assert (rows_a[first_id].status, rows_a[first_id].error) == ("HEALTHY", None)
    assert provider.calls == 3
    await _assert_duplicate_endings_truthful(farm_a)
    await _assert_duplicate_endings_truthful(farm_b)


async def test_a_flagged_photo_retrying_an_errored_crop_stays_flagged_despite_a_skipped_twin(
    client: httpx.AsyncClient, pinned_clock: _PinnedClock
) -> None:
    """A pen photo is Flagged (goat 1's lip lesions) while goat 2's gate hit a
    provider outage. An identical copy is then truthfully skipped as 'already
    screened'. When the photo retries goat 2, it must stay Flagged with its
    finding: the copy that deferred to it is no reason to skip it."""
    headers = await owner_with_farm(client, email="dup-flagged-retry@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_local_days(farm_id, dt.date(2027, 4, 14))
    settings = _cycle_settings(crop_detection=True)
    storage = FakeStorage()
    # Detection (1), the whole-frame safety gate (2), goat 1's gate (3) and
    # skin specialist (4), then goat 2's gate (5) hits the outage.
    provider = _OutageOnCalls(
        name="dup-flagged-retry", detect_boxes=TWO_GOATS, outage_on=frozenset({5})
    )
    pen_photo = _jpeg_bytes(500, 1350)
    (original_id,) = await _add_rows(
        _walkthrough_photo(
            farm_id, storage, "pen", registered_at=_april_ist(14, 9), photo=pen_photo
        )
    )
    pinned_clock.now = _april_ist(14, 9, 5)
    await _screen(settings, storage, provider)
    flagged = (await _photos(farm_id))[original_id]
    assert (flagged.status, flagged.error) == ("FLAGGED", None)
    assert await _crop_statuses(original_id) == ["FLAGGED", "ERROR"]
    findings = await _findings_of(original_id)
    assert [(crop, status) for _id, crop, status in findings] == [(0, "PENDING_REVIEW")]
    await _stamp_updated_at(original_id, pinned_clock.now)

    (copy_id,) = await _add_rows(
        _walkthrough_photo(
            farm_id, storage, "pen-again", registered_at=_april_ist(14, 10), photo=pen_photo
        )
    )
    pinned_clock.now = _april_ist(14, 10, 5)
    await _screen(settings, storage, provider)
    copy = (await _photos(farm_id))[copy_id]
    assert (copy.status, copy.error) == ("SKIPPED", DUPLICATE_ALREADY_SCREENED)

    await _stamp_updated_at(original_id, _april_ist(14, 9, 5))
    pinned_clock.now = _april_ist(14, 12)
    retry = await _screen(settings, storage, provider)
    assert retry.retried_flagged == 1
    rows = await _photos(farm_id)
    assert (rows[original_id].status, rows[original_id].error) == ("FLAGGED", None)
    assert (rows[copy_id].status, rows[copy_id].error) == ("SKIPPED", DUPLICATE_ALREADY_SCREENED)
    assert await _crop_statuses(original_id) == ["FLAGGED", "HEALTHY"]
    assert await _findings_of(original_id) == findings
    assert await _flagged_listing_total(client, headers) == 1
    await _assert_duplicate_endings_truthful(farm_id)


async def test_an_owner_a_duplicate_deferred_to_is_screened_when_it_retries(
    client: httpx.AsyncClient,
) -> None:
    """A copy uploaded while the farm's claim owner was mid-screening is
    truthfully skipped as 'currently being screened'. The owner's attempt then
    fails; its hourly retry screens the photo from its stored derivative
    instead of skipping itself as a duplicate of the copy that deferred to
    it."""
    headers = await owner_with_farm(client, email="dup-deferred-owner@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    photo = _portrait_photo(61)
    normalized = normalize_image(photo, settings.screening_image_max_edge_px, "image/jpeg")
    derivative = f"screening/{farm_id}/{today().isoformat()}/busy.jpg"
    storage = FakeStorage(objects={derivative: normalized.data})
    busy = ScreeningImage(
        farm_id=farm_id,
        bucket="BREEDING",
        s3_bucket=storage.bucket,
        s3_key=_raw_key(farm_id, "busy"),
        captured_date=today(),
        status="PROCESSING",
        sha256=normalized.sha256,
        normalized_key=derivative,
        width=normalized.width,
        height=normalized.height,
        byte_size=normalized.byte_size,
        screening_attempts=1,
        created_at=utcnow() - dt.timedelta(minutes=3),
        updated_at=utcnow(),
    )
    async with get_sessionmaker()() as db:
        db.add(busy)
        await db.flush()
        db.add(ScreeningContentClaim(farm_id=farm_id, image_id=busy.id, sha256=normalized.sha256))
        await db.commit()
        busy_id = busy.id
    again_id = await _register_photo(farm_id, storage, "again", photo)
    provider = CountingProvider(name="dup-deferred-owner")
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[again_id].status, rows[again_id].error) == ("SKIPPED", DUPLICATE_BEING_SCREENED)
    assert provider.calls == 0

    # The busy owner's own attempt then failed with a provider error.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ScreeningImage)
            .where(ScreeningImage.id == busy_id)
            .values(
                status="ERROR",
                error="screening provider call failed (PROVIDER_ERROR)",
                updated_at=utcnow() - ERROR_RETRY_AFTER - dt.timedelta(minutes=1),
            )
        )
        await db.commit()
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[busy_id].status, rows[busy_id].error) == ("HEALTHY", None)
    assert (rows[again_id].status, rows[again_id].error) == ("SKIPPED", DUPLICATE_BEING_SCREENED)
    assert provider.calls == 1
    assert await _claim_owner_of(farm_id, normalized.sha256) == busy_id
    await _assert_duplicate_endings_truthful(farm_id)


async def test_a_same_cycle_copy_does_not_supersede_an_owner_holding_findings(
    client: httpx.AsyncClient, pinned_clock: _PinnedClock
) -> None:
    """Two registrations of the same pen photo (the dialog's retry after a lost
    POST response) are stored in one cycle on a four-call day. The first flags
    goat 1, then the budget stops goat 2. The second copy waits for it instead
    of superseding it finding and all; the next local day the first resumes
    and reaches the Flagged view."""
    headers = await owner_with_farm(client, email="dup-same-cycle@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_local_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings(crop_detection=True)
    settings.screening_daily_call_budget_per_farm = 4
    storage = FakeStorage()
    provider = CountingProvider(name="dup-same-cycle", detect_boxes=TWO_GOATS)
    pen_photo = _jpeg_bytes(500, 1350)
    first_id, second_id = await _add_rows(
        _walkthrough_photo(
            farm_id, storage, "pen", registered_at=_april_ist(14, 9), photo=pen_photo
        ),
        _walkthrough_photo(
            farm_id, storage, "pen-retry", registered_at=_april_ist(14, 9, 0, 1), photo=pen_photo
        ),
    )
    pinned_clock.now = _april_ist(14, 9, 5)
    both = await _screen(settings, storage, provider)
    assert (both.claimed, both.budget_deferred, provider.calls) == (2, 1, 4)
    rows = await _photos(farm_id)
    assert (rows[first_id].status, rows[first_id].error) == ("ERROR", BUDGET_REACHED)
    assert (rows[second_id].status, rows[second_id].error) == ("SKIPPED", DUPLICATE_WAITING)
    await _stamp_updated_at(first_id, pinned_clock.now)

    pinned_clock.now = _april_ist(15, 0)
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[first_id].status, rows[first_id].error) == ("FLAGGED", None)
    assert (rows[second_id].status, rows[second_id].error) == ("SKIPPED", DUPLICATE_WAITING)
    assert provider.calls == 5
    assert await _flagged_listing_total(client, headers) == 1
    await _assert_duplicate_endings_truthful(farm_id)


async def test_a_reupload_after_local_midnight_does_not_supersede_an_owner_holding_evidence(
    client: httpx.AsyncClient, pinned_clock: _PinnedClock
) -> None:
    """At 23:45 a pen photo's goat 1 is flagged and the day's budget stops
    goat 2: the photo waits as Error and its hourly retry falls due at 00:45.
    A copy registered at 00:01, in the new local day's fresh budget, still
    waits for it: the 00:05 cycle skips the copy, and the 01:00 cycle resumes
    the original, which ends Flagged."""
    headers = await owner_with_farm(client, email="dup-after-midnight@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_local_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings(crop_detection=True)
    settings.screening_daily_call_budget_per_farm = 4
    storage = FakeStorage()
    provider = CountingProvider(name="dup-after-midnight", detect_boxes=TWO_GOATS)
    pen_photo = _jpeg_bytes(500, 1350)
    (first_id,) = await _add_rows(
        _walkthrough_photo(
            farm_id, storage, "pen", registered_at=_april_ist(14, 23, 40), photo=pen_photo
        )
    )
    pinned_clock.now = _april_ist(14, 23, 45)
    await _screen(settings, storage, provider)
    held = (await _photos(farm_id))[first_id]
    assert (held.status, held.error) == ("ERROR", BUDGET_REACHED)
    await _stamp_updated_at(first_id, pinned_clock.now)

    (again_id,) = await _add_rows(
        _walkthrough_photo(
            farm_id, storage, "pen-again", registered_at=_april_ist(15, 0, 1), photo=pen_photo
        )
    )
    pinned_clock.now = _april_ist(15, 0, 5)
    early = await _screen(settings, storage, provider)
    assert early.claimed == 1
    rows = await _photos(farm_id)
    assert (rows[again_id].status, rows[again_id].error) == ("SKIPPED", DUPLICATE_WAITING)
    assert (rows[first_id].status, rows[first_id].error) == ("ERROR", BUDGET_REACHED)
    assert provider.calls == 4

    pinned_clock.now = _april_ist(15, 1)
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert (rows[first_id].status, rows[first_id].error) == ("FLAGGED", None)
    assert (rows[again_id].status, rows[again_id].error) == ("SKIPPED", DUPLICATE_WAITING)
    assert provider.calls == 5
    assert await _flagged_listing_total(client, headers) == 1
    await _assert_duplicate_endings_truthful(farm_id)


async def test_three_copies_on_an_over_budget_day_one_is_screened(
    client: httpx.AsyncClient, pinned_clock: _PinnedClock
) -> None:
    """A one-call day: the goat's photo waits from 09:05, and a farm hand
    uploads the same file again at 10:00 and at 11:00. No copy is ever told
    'already screened' while nothing holds a result, both later copies are
    skipped as waiting, and at midnight exactly the first copy is screened."""
    headers = await owner_with_farm(client, email="dup-three-copies@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_local_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 1
    storage = FakeStorage()
    provider = CountingProvider(name="dup-three-copies")
    goat = _portrait_photo(65)
    _pen_id, first_id = await _add_rows(
        _walkthrough_photo(
            farm_id, storage, "pen", registered_at=_april_ist(14, 9), photo=_portrait_photo(66)
        ),
        _walkthrough_photo(
            farm_id, storage, "goat", registered_at=_april_ist(14, 9, 0, 1), photo=goat
        ),
    )
    pinned_clock.now = _april_ist(14, 9, 5)
    await _screen(settings, storage, provider)
    copies = [first_id]
    for hour in (10, 11):
        (copy_id,) = await _add_rows(
            _walkthrough_photo(
                farm_id, storage, f"goat-{hour}", registered_at=_april_ist(14, hour), photo=goat
            )
        )
        copies.append(copy_id)
        pinned_clock.now = _april_ist(14, hour, 5)
        await _screen(settings, storage, provider)
        await _assert_duplicate_endings_truthful(farm_id)
        latest = (await _photos(farm_id))[copy_id]
        assert (latest.status, latest.error) == ("SKIPPED", DUPLICATE_WAITING)

    pinned_clock.now = _april_ist(15, 0)
    await _screen(settings, storage, provider)
    rows = await _photos(farm_id)
    assert {image_id: (rows[image_id].status, rows[image_id].error) for image_id in copies} == {
        copies[0]: ("HEALTHY", None),
        copies[1]: ("SKIPPED", DUPLICATE_WAITING),
        copies[2]: ("SKIPPED", DUPLICATE_WAITING),
    }
    assert provider.calls == 2
    await _assert_duplicate_endings_truthful(farm_id)


async def test_a_stored_waiting_copy_is_not_swapped_for_an_unstored_one(
    client: httpx.AsyncClient, pinned_clock: _PinnedClock
) -> None:
    """The goat's photo is stored and waits for the farm's budget. A re-upload
    of the same file arrives whose own derivative could not be stored, and
    whose raw upload then disappears (a lifecycle rule or a manual delete).
    The stored copy keeps the duty and is screened at midnight: the goat is
    never lost to an unstored copy that ends 'never arrived'."""
    headers = await owner_with_farm(client, email="dup-unstored-swap@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_local_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 1
    storage = _DerivativeFailingStorage()
    provider = CountingProvider(name="dup-unstored-swap")
    goat = _portrait_photo(72)
    _pen_id, first_id = await _add_rows(
        _walkthrough_photo(
            farm_id, storage, "pen", registered_at=_april_ist(14, 9), photo=_portrait_photo(73)
        ),
        _walkthrough_photo(
            farm_id, storage, "goat", registered_at=_april_ist(14, 9, 0, 1), photo=goat
        ),
    )
    pinned_clock.now = _april_ist(14, 9, 5)
    await _screen(settings, storage, provider)

    again = _walkthrough_photo(
        farm_id, storage, "goat-again", registered_at=_april_ist(14, 10), photo=goat
    )
    (again_id,) = await _add_rows(again)
    storage.fail_keys_containing = f"/images/{again_id}/"
    pinned_clock.now = _april_ist(14, 10, 5)
    await _screen(settings, storage, provider)
    storage.objects.pop(again.s3_key, None)  # removed out of band
    for instant in (_april_ist(14, 12), _april_ist(15, 0), _april_ist(15, 2)):
        await _stamp_updated_at(again_id, instant - ERROR_RETRY_AFTER - dt.timedelta(hours=1))
        pinned_clock.now = instant
        await _screen(settings, storage, provider)

    rows = await _photos(farm_id)
    assert {
        image_id: (rows[image_id].status, rows[image_id].error) for image_id in (first_id, again_id)
    } == {
        first_id: ("HEALTHY", None),
        again_id: ("SKIPPED", DUPLICATE_WAITING),
    }
    assert provider.calls == 2
    await _assert_duplicate_endings_truthful(farm_id)


@pytest.mark.parametrize(
    ("twin_status", "twin_error", "screened"),
    [
        pytest.param("SKIPPED", SUPERSEDED_BY_REUPLOAD, True, id="skipped-superseded"),
        pytest.param("SKIPPED", DUPLICATE_BEING_SCREENED, True, id="skipped-being-screened"),
        pytest.param("SKIPPED", DUPLICATE_WAITING, True, id="skipped-waiting"),
        pytest.param("SKIPPED", DUPLICATE_ALREADY_SCREENED, True, id="skipped-already-screened"),
        pytest.param("HEALTHY", None, False, id="healthy"),
        pytest.param("UNASSESSABLE", QUALITY_PROBLEM, False, id="unassessable"),
        pytest.param("FLAGGED", None, False, id="flagged"),
    ],
)
async def test_a_resuming_claim_owner_counts_only_twins_holding_a_result(
    client: httpx.AsyncClient, twin_status: str, twin_error: str | None, screened: bool
) -> None:
    """The farm's claim owner, stored and waiting, resumes beside one more copy
    of its bytes. A Skipped copy never screened them (it handed its duty to
    this owner), so the owner is screened. A copy holding a result really did
    screen them, so skipping the owner is truthful and saves a bill."""
    headers = await owner_with_farm(client, email="dup-resume-twin@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = FakeStorage()
    async with get_sessionmaker()() as db:
        owner = await _seed_ingested_pending_photo(
            db, farm_id, storage, _raw_key(farm_id, "owner"), _jpeg_bytes(500, 1000)
        )
        assert owner.sha256 is not None
        db.add_all(
            [
                ScreeningImage(
                    farm_id=farm_id,
                    bucket="BREEDING",
                    s3_bucket=storage.bucket,
                    s3_key=_raw_key(farm_id, "twin"),
                    captured_date=today(),
                    status=twin_status,
                    error=twin_error,
                    sha256=owner.sha256,
                ),
                ScreeningContentClaim(farm_id=farm_id, image_id=owner.id, sha256=owner.sha256),
            ]
        )
        await db.commit()
        owner_id, digest = owner.id, owner.sha256
    provider = CountingProvider(name="dup-resume-twin")
    await _screen(_cycle_settings(), storage, provider)
    resumed = (await _photos(farm_id))[owner_id]
    if screened:
        assert (resumed.status, resumed.error, provider.calls) == ("HEALTHY", None, 1)
    else:
        assert (resumed.status, resumed.error, provider.calls) == (
            "SKIPPED",
            DUPLICATE_ALREADY_SCREENED,
            0,
        )
    assert resumed.sha256 == digest
    assert await _claim_owner_of(farm_id, digest) == owner_id
    await _assert_duplicate_endings_truthful(farm_id)
