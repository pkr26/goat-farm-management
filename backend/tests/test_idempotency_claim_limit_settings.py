"""platform-01: the idempotency claim-limit settings and their boot checks.

The hourly claim cap (GOATFARM_IDEMPOTENCY_MAX_CLAIMS_PER_ACTOR_PER_WINDOW,
1 to 1,000,000) over GOATFARM_IDEMPOTENCY_CLAIM_RATE_WINDOW_SECONDS (60 s to
a day) is the working limit; the live-record backstop
(GOATFARM_IDEMPOTENCY_MAX_OPEN_RECORDS_PER_ACTOR) only bounds the table. Boot
refuses a backstop below the cap: an old =1000 line copied from .env.example
would otherwise bring back the weekly quota this replaced. It also refuses a
window longer than the retention, whose purged claims could not be counted.
"""

import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings

from .settings_helpers import settings_from_input

DATABASE_URL = "postgresql+asyncpg://limits@127.0.0.1:1/herdly_claim_limits_unused_test"


@pytest.fixture(scope="session", autouse=True)
def _database() -> None:
    """These Settings constructors perform no SQL or schema setup."""


@pytest.fixture(autouse=True)
def _clean_tables() -> None:
    """This module does not open connections or truncate application tables."""


@pytest.fixture(autouse=True)
def _isolated_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in tuple(os.environ):
        if name.upper().startswith("GOATFARM_") or name in {"UVICORN_WORKERS", "WEB_CONCURRENCY"}:
            monkeypatch.delenv(name)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))


def _settings(**values: object) -> Settings:
    return settings_from_input(
        Settings, values, env_file=None, environment="development", database_url=DATABASE_URL
    )


def _single_field_error(error: ValidationError, field: str, kind: str, bound: int) -> None:
    errors = error.errors(include_url=False)
    assert len(errors) == 1, errors
    assert errors[0]["loc"] == (field,)
    assert errors[0]["type"] == kind
    context = errors[0].get("ctx")
    assert isinstance(context, dict)
    assert context[{"greater_than_equal": "ge", "less_than_equal": "le"}[kind]] == bound


def test_defaults_allow_a_weighing_crew_and_keep_the_backstop_above_the_cap() -> None:
    settings = _settings()
    assert settings.idempotency_claim_rate_window_seconds == 3600
    assert settings.idempotency_max_claims_per_actor_per_window == 2000
    assert settings.idempotency_max_open_records_per_actor == 50_000
    # About 300 keyed saves an hour for the whole seven-day retention.
    assert (
        settings.idempotency_max_open_records_per_actor / settings.idempotency_retention_hours > 290
    )
    # The purge clears 60,000 expired rows an hour, twelve times the old 5,000.
    hourly_purge = (
        settings.idempotency_cleanup_batch_size
        * settings.idempotency_cleanup_max_batches
        * 3600
        // settings.idempotency_cleanup_interval_seconds
    )
    assert hourly_purge == 60_000


@pytest.mark.parametrize(
    ("seconds", "accepted", "kind", "bound"),
    [
        (59, False, "greater_than_equal", 60),
        (60, True, "", 0),
        (86_400, True, "", 0),
        (86_401, False, "less_than_equal", 86_400),
    ],
)
def test_claim_window_bounds(seconds: int, accepted: bool, kind: str, bound: int) -> None:
    if accepted:
        settings = _settings(idempotency_claim_rate_window_seconds=seconds)
        assert settings.idempotency_claim_rate_window_seconds == seconds
        return
    with pytest.raises(ValidationError) as refused:
        _settings(idempotency_claim_rate_window_seconds=seconds)
    _single_field_error(refused.value, "idempotency_claim_rate_window_seconds", kind, bound)


@pytest.mark.parametrize(
    ("cap", "accepted", "kind", "bound"),
    [
        (0, False, "greater_than_equal", 1),
        (1, True, "", 0),
        (1_000_000, True, "", 0),
        (1_000_001, False, "less_than_equal", 1_000_000),
    ],
)
def test_claim_cap_bounds(cap: int, accepted: bool, kind: str, bound: int) -> None:
    backstop = {"idempotency_max_open_records_per_actor": 1_000_000}
    if accepted:
        settings = _settings(idempotency_max_claims_per_actor_per_window=cap, **backstop)
        assert settings.idempotency_max_claims_per_actor_per_window == cap
        return
    with pytest.raises(ValidationError) as refused:
        _settings(idempotency_max_claims_per_actor_per_window=cap, **backstop)
    _single_field_error(refused.value, "idempotency_max_claims_per_actor_per_window", kind, bound)


def test_an_old_1000_record_line_refuses_to_boot_with_the_fix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOATFARM_IDEMPOTENCY_MAX_OPEN_RECORDS_PER_ACTOR", "1000")
    with pytest.raises(ValidationError) as refused:
        settings_from_input(Settings, env_file=None, database_url=DATABASE_URL)
    message = str(refused.value)
    assert "GOATFARM_IDEMPOTENCY_MAX_CLAIMS_PER_ACTOR_PER_WINDOW (2000)" in message
    assert "GOATFARM_IDEMPOTENCY_MAX_OPEN_RECORDS_PER_ACTOR (1000)" in message
    assert "GOATFARM_IDEMPOTENCY_MAX_OPEN_RECORDS_PER_ACTOR=1000 line" in message

    # Lowering the cap with it is a deliberate, consistent choice.
    monkeypatch.setenv("GOATFARM_IDEMPOTENCY_MAX_CLAIMS_PER_ACTOR_PER_WINDOW", "1000")
    settings = settings_from_input(Settings, env_file=None, database_url=DATABASE_URL)
    assert settings.idempotency_max_claims_per_actor_per_window == 1000
    assert settings.idempotency_max_open_records_per_actor == 1000


def test_the_cap_may_equal_but_never_exceed_the_backstop() -> None:
    equal = _settings(
        idempotency_max_claims_per_actor_per_window=5,
        idempotency_max_open_records_per_actor=5,
    )
    assert equal.idempotency_max_claims_per_actor_per_window == 5
    with pytest.raises(ValidationError, match="must not exceed"):
        _settings(
            idempotency_max_claims_per_actor_per_window=6,
            idempotency_max_open_records_per_actor=5,
        )


def test_the_window_may_not_outlast_the_retention() -> None:
    hour = _settings(idempotency_retention_hours=1, idempotency_claim_rate_window_seconds=3600)
    assert hour.idempotency_claim_rate_window_seconds == 3600
    with pytest.raises(ValidationError, match="GOATFARM_IDEMPOTENCY_RETENTION_HOURS x 3600"):
        _settings(idempotency_retention_hours=1, idempotency_claim_rate_window_seconds=3601)
    day = _settings(idempotency_retention_hours=24, idempotency_claim_rate_window_seconds=86_400)
    assert day.idempotency_claim_rate_window_seconds == 86_400
