"""screening-01: a worker that claimed a full cycle runs the next one at once.

be-screening-pipeline-1 (case b): the worker slept the whole poll interval
(300 s by default) even after a cycle that claimed its full per-cycle limit
(50 photos), so a busy morning walkthrough could age past every upload form's
horizon before the worker reached it. A full cycle now continues after a
pause of at most five seconds; any other cycle (partial, empty or crashed)
waits the configured interval as before. The loop stays bounded because
every claimed photo leaves the queue (a verdict) or backs off (a re-probe in
five minutes, a budget deferral to the next local day, an hourly error retry).
"""

from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest
from pydantic import SecretStr

from app import worker
from app.core.config import ScreeningWorkerSettings
from app.services.screening import CycleSummary


def _settings() -> ScreeningWorkerSettings:
    return ScreeningWorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        screening_enabled=True,
        s3_bucket="screening",
        s3_access_key_id=SecretStr("worker-access-key"),
        s3_secret_access_key=SecretStr("worker-secret-key"),
        screening_anthropic_api_key=SecretStr("provider-key"),
        screening_poll_interval_seconds=300,
        screening_max_images_per_cycle=50,
        screening_worker_health_max_age_seconds=900,
    )


class _FakeSession:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_args: object) -> None:
        return None


async def _waits_after(
    monkeypatch: pytest.MonkeyPatch, outcomes: list[CycleSummary | Exception]
) -> list[int]:
    """Run the real loop over scripted cycle outcomes; return each wait."""
    settings = _settings()
    stop = asyncio.Event()
    waits: list[int] = []

    async def cycle(*_args: object) -> CycleSummary:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def record_wait(_stop: asyncio.Event, wait_seconds: int) -> None:
        waits.append(wait_seconds)
        if not outcomes:
            stop.set()

    monkeypatch.setattr(worker, "run_screening_cycle", cycle)
    monkeypatch.setattr(worker, "_wait_for_stop", record_wait)
    monkeypatch.setattr(worker, "_publish_heartbeat", lambda *_args, **_kwargs: None)
    exit_code = await worker._run_cycles(
        stop,
        settings,
        cast(Any, _FakeSession),
        cast(Any, object()),
        cast(Any, object()),
        settings.screening_poll_interval_seconds,
    )
    assert exit_code == 0
    return waits


async def test_a_full_cycle_runs_the_next_cycle_without_the_poll_sleep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits = await _waits_after(
        monkeypatch,
        [CycleSummary(claimed=50), CycleSummary(claimed=50), CycleSummary(claimed=7)],
    )
    assert 0 <= worker.BACKLOG_CONTINUE_SECONDS <= 5
    assert waits == [worker.BACKLOG_CONTINUE_SECONDS, worker.BACKLOG_CONTINUE_SECONDS, 300]


@pytest.mark.parametrize(
    "outcome",
    [CycleSummary(claimed=49), CycleSummary(), RuntimeError("database briefly unavailable")],
    ids=["one-short-of-full", "empty", "crashed"],
)
async def test_a_partial_empty_or_failed_cycle_sleeps_the_poll_interval(
    monkeypatch: pytest.MonkeyPatch, outcome: CycleSummary | Exception
) -> None:
    waits = await _waits_after(monkeypatch, [outcome])
    assert waits == [300]
