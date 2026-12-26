"""hfu-14: the repair of herd rounds opened before the fixes, follow-ups.

backend/scripts/repair_round_quarantine_targets.py settles the PENDING herd
rounds declared before health-02/health-03 (test_repair_prefix_herd_rounds.py,
test_hfu_05_independent.py). Three defects remained:

* D1: for a round the batch quarantine protocol does not settle it told the
  owner to "Exclude them by hand with a reason" (stderr, docs/domain.md and
  docs/deployment.md). An exclusion is permanent: the release never re-adds
  an excluded animal and no catch-up round follows for a round that listed
  it, so an arrival excluded from a pre-fix CCPP or ET + HS round never got
  that CCPP or HS from the app until next year's round.
* D2: pass 2 credited only by today's window (today minus half the repeat
  interval). A dose given after the round fell due, but outside today's
  window, is the round's dose by credit_open_rounds' own rule (credited as of
  the later of the dose's date and the due date), yet the repaired round asked
  for it again: a primed doe's repeat FMD three months after her last dose.
* D3: the repair narrowed pre-fix FMD, PPR and ET + HS rounds but kept their
  "— all animals" title, which the SMS digest (Task.title[:60]) and every
  surface of a round without a title key still show.

Plus the P2 riders R1-R8 of the spec (reason texts, the age-gate wording, the
manual count after the age gate, --verbose, the stop message, connection
errors, --farm-id bounds, the departed hand-added guidance).
"""

import os
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import Animal, FarmMembership, Task, TaskCategory
from app.services.cadence import _herd_round_occurrence_exists
from app.services.health import template_names_for_task
from app.services.notifications.service import _digest_text_for_recipient
from app.utils import today

from .conftest import database_direct_url, owner_with_farm
from .test_cadence import make_animal
from .test_hfu_05_independent import (
    _MONTHS,
    ET,
    HS,
    _coverage,
    _dose,
    _evidence,
    _exclusions,
    _freeze,
    _head_round,
    _line,
    _load,
    _purchase,
    _run,
    _task,
)
from .test_hfu_05_independent import _owner_id as _farm_owner_id
from .test_notifications import _farm, _membership_id, _recipient
from .test_repair_prefix_herd_rounds import _head_round as _legacy_round
from .test_young_stock_course import make_kid, seed_dose
from .type_helpers import json_int

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
SCRIPT = BACKEND / "scripts" / "repair_round_quarantine_targets.py"

# D1: the one sentence the owner reads before deciding a manual round, the
# same on stderr and in both docs.
KEEP_LISTED = (
    "Do not exclude the arrivals from a round whose not_settled_by_protocol lists CCPP or "
    "HS (the CCPP and ET + HS rounds): an exclusion is permanent, because the release never "
    "re-adds an excluded animal and no catch-up round follows for a round that listed it. "
    "Leave them listed and dose them through the round after release."
)
BOOSTER_ONLY_SAFE = (
    "From a round that asks them only for FMD or ET, excluding the arrivals is "
    "safe: their protocol gives the priming dose and the young-stock booster rounds ask for "
    "the booster after release."
)
TITLE = " title_updated=True"
FMD_LISTED_ONLY = (
    "FMD vaccination round ({month} {year}) — listed animals only (young kids get it in the "
    "kids' rounds); close via a bucket/batch vaccine health event"
)


def _squash(text: str) -> str:
    """Markdown text as one line: no code backticks, whitespace collapsed."""
    return " ".join(text.replace("`", "").split())


def _fake_main_run(monkeypatch: pytest.MonkeyPatch, script: dict[str, Any], totals: Any) -> None:
    def fake_run(coroutine: Any) -> object:
        coroutine.close()
        return totals

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))


async def _batch_kids(
    client: httpx.AsyncClient, headers: dict[str, str], *, days_ago: int, avg_age_months: float
) -> list[int]:
    _batch, animals = await _purchase(
        client, headers, today() - timedelta(days=days_ago), count=1, avg_age_months=avg_age_months
    )
    return animals


# ---------------------------------------------------------------------------
# D1: the owner is never told to exclude CCPP/HS arrivals.
# ---------------------------------------------------------------------------
async def test_a_manual_ccpp_round_tells_the_owner_to_keep_the_arrivals_listed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A HEAD CCPP round lists a doe and a batch two days into quarantine.
    The protocol never gives CCPP, so the round is manual; the advice must
    keep the arrivals listed (an exclusion would cost them this year's CCPP)."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "CCPP-DOE")
    _batch, arrivals = await _purchase(client, headers, today() - timedelta(days=2), count=2)
    task_id = await _head_round(farm_id, "CCPP", [doe, *arrivals], due=today() - timedelta(days=1))

    totals, lines = await _run(script, [farm_id], apply=False)

    assert lines == [
        _line(
            farm_id,
            task_id,
            quarantine="manual",
            quarantine_targets=2,
            suffix=' not_settled_by_protocol="CCPP"',
        )
    ]
    assert (totals.rounds_manual, totals.rounds_manual_keep_listed) == (1, 1)
    _fake_main_run(monkeypatch, script, totals)
    assert script["main"](["--farm-id", str(farm_id)]) == 0
    err = " ".join(capsys.readouterr().err.split())
    assert "1 round(s) need a manual decision" in err
    assert KEEP_LISTED in err
    assert "Exclude them by hand" not in err
    assert "excluding the arrivals is safe" not in err

    # --verbose names the arrivals the owner leaves listed.
    async with get_sessionmaker()() as db:
        arrival_tags = sorted(
            (await db.execute(select(Animal.tag_number).where(Animal.id.in_(arrivals)))).scalars()
        )
    verbose: list[str] = []
    await script["repair"](
        get_sessionmaker(), apply=False, farm_ids=[farm_id], emit=verbose.append, verbose=True
    )
    assert f"  quarantine_left_listed: {', '.join(arrival_tags)}" in verbose
    assert "  quarantine_excluded: none" in verbose
    assert await _exclusions(task_id) == {}


async def test_a_manual_fmd_round_says_excluding_the_arrivals_is_safe(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """FMD only: the protocol primes it and the booster rounds give the
    booster after release, so an exclusion costs the arrival nothing."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "FMDM-DOE")
    _batch, arrivals = await _purchase(client, headers, today() - timedelta(days=2), count=2)
    await _head_round(farm_id, "FMD", [doe, *arrivals], due=today() - timedelta(days=1))

    totals, _lines = await _run(script, [farm_id], apply=False)

    assert (totals.rounds_manual, totals.rounds_manual_keep_listed) == (1, 0)
    _fake_main_run(monkeypatch, script, totals)
    assert script["main"](["--farm-id", str(farm_id)]) == 0
    err = " ".join(capsys.readouterr().err.split())
    assert BOOSTER_ONLY_SAFE in err
    assert KEEP_LISTED not in err
    assert "Exclude them by hand" not in err


def test_the_docs_give_the_owner_the_same_keep_listed_advice() -> None:
    for name in ("domain.md", "deployment.md"):
        text = _squash((REPO_ROOT / "docs" / name).read_text(encoding="utf-8"))
        assert KEEP_LISTED in text, name
        assert BOOSTER_ONLY_SAFE in text, name
        assert "excludes those arrivals by hand" not in text, name
        assert "Exclude them by hand" not in text, name
    deployment = _squash((REPO_ROOT / "docs" / "deployment.md").read_text(encoding="utf-8"))
    # R8: a departed hand-added animal is the owner's to exclude.
    assert (
        "On a line with departed_added_by_hand=, exclude each of those animals on the round "
        "panel before you run --apply (or re-run it)"
    ) in deployment
    # health-fu-05 R12: the go-live checklist's dry-run names the animals too,
    # so the owner consents from the tags, as in the deployment notes.
    workflows = _squash((REPO_ROOT / "docs" / "field-workflows.md").read_text(encoding="utf-8"))
    for text in (workflows, deployment):
        assert "python scripts/repair_round_quarantine_targets.py --farm-id 7 --verbose" in text


# ---------------------------------------------------------------------------
# D2: a dose given since the round fell due is the round's dose.
# ---------------------------------------------------------------------------
async def make_animal_id(client: httpx.AsyncClient, headers: dict[str, str], tag: str) -> int:
    response = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "FOUNDATION",
            "historical_import_reason": "hfu-14 fixture",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return json_int(response.json()["id"])


async def test_a_ppr_dose_given_after_the_round_fell_due_is_credited(
    client: httpx.AsyncClient,
) -> None:
    """A HEAD PPR round fell due 240 days ago; the doe's PPR was recorded off
    the round 30 days later. Today's 6-month window misses it, but that dose
    is the round's by credit_open_rounds' rule: the round must not ask the doe
    for a second live PPR dose 7 months after her last."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _farm_owner_id(farm_id)
    doe = await make_animal_id(client, headers, "PPR240-DOE")
    event = await _dose(farm_id, doe, "PPR", today() - timedelta(days=210))
    task_id = await _head_round(farm_id, "PPR", [doe], due=today() - timedelta(days=240))
    before = await _evidence()

    dry, lines = await _run(script, [farm_id], apply=False)

    assert lines == [_line(farm_id, task_id, credited=1, completes=True)]
    assert (dry.coverage_credited, dry.rounds_completed) == (1, 1)
    assert await _evidence() == before

    applied, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, completes=True)]
    assert applied.coverage_credited == 1
    assert await _coverage(task_id) == [(doe, "PPR", event)]
    task = await _task(task_id)
    assert (task.status, task.completed_by_id) == ("DONE", owner_id)

    again, lines = await _run(script, [farm_id], apply=True)
    assert (lines, again.rounds_changed) == ([], 0)


async def test_a_primed_animals_repeat_after_the_due_date_is_credited(
    client: httpx.AsyncClient,
) -> None:
    """The spec's FMD scenario: the round fell due 120 days ago and a primed
    doe's repeat FMD was recorded off the round 10 days later. Asking her
    again would be an FMD dose about 3 months after her last."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "FMD120-DOE")
    await _dose(farm_id, doe, "FMD", today() - timedelta(days=300))
    repeat = await _dose(farm_id, doe, "FMD", today() - timedelta(days=110))
    task_id = await _head_round(farm_id, "FMD", [doe], due=today() - timedelta(days=120))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, completes=True)]
    assert await _coverage(task_id) == [(doe, "FMD", repeat)]
    assert (await _task(task_id)).status == "DONE"


async def test_a_lone_dose_whose_booster_has_come_is_not_credited(
    client: httpx.AsyncClient,
) -> None:
    """A lone FMD dose 110 days ago (no earlier FMD) had its booster on day
    85 ago: the round's FMD dose is now that overdue booster, so the repair
    must not credit the priming dose and the round keeps asking."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "FMDLONE-DOE")
    await _dose(farm_id, doe, "FMD", today() - timedelta(days=110))
    task_id = await _head_round(farm_id, "FMD", [doe], due=today() - timedelta(days=120))

    _totals, lines = await _run(script, [farm_id], apply=True)

    # Only the title pass records anything: the dose is not credited.
    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert await _coverage(task_id) == []
    assert (await _task(task_id)).status == "PENDING"
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    assert progress.json()["remaining_units"] == 1


async def test_a_dose_shortly_before_the_due_date_is_left_to_the_round(
    client: httpx.AsyncClient,
) -> None:
    """The spec credits only doses dated on or after the due date
    (task.due_date <= d <= today). A primed doe's repeat FMD five days before
    the round fell due, outside today's window, is not credited: the round
    keeps asking her, as it did before the repair (an early dose, the spec's
    P1 class), rather than closing her out of the round. (hfu-08 re-baseline,
    register Q1: today's window is the reach rule, a dose whose 6-month
    repeat reaches the next FMD round less 28 days, which reaches back up to
    about 7 months whatever the day; before, the 3-month half-interval, and
    the dose was 125 days old, the round due 120 days ago.)"""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "FMDPRE-DOE")
    await _dose(farm_id, doe, "FMD", today() - timedelta(days=600))
    await _dose(farm_id, doe, "FMD", today() - timedelta(days=250))
    task_id = await _head_round(farm_id, "FMD", [doe], due=today() - timedelta(days=245))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert await _coverage(task_id) == []
    assert (await _task(task_id)).status == "PENDING"


async def test_a_before_due_fmd_dose_whose_repeat_is_days_away_keeps_the_round_asking(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reviewer r2: the HEAD September 2026 FMD round is still open on
    2026-11-28 (go-live). A primed doe's off-cycle FMD of 2026-06-10, before
    the round fell due, repeats on 2026-12-10. Crediting it would close the
    round for her and nothing would ask until the March 2027 round, about 3
    months after her repeat date; the round must keep asking her now."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "IMM-DOE")
    await _dose(farm_id, doe, "FMD", date(2025, 12, 1))
    await _dose(farm_id, doe, "FMD", date(2026, 6, 10))
    task_id = await _head_round(farm_id, "FMD", [doe], due=date(2026, 9, 1))
    _freeze(monkeypatch, script, date(2026, 11, 28))
    before = await _evidence()

    _dry, lines = await _run(script, [farm_id], apply=False)

    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert await _evidence() == before

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert await _coverage(task_id) == []
    assert (await _task(task_id)).status == "PENDING"
    assert await _remaining_units(client, headers, task_id) == 1


async def test_before_due_et_and_hs_doses_with_an_imminent_repeat_keep_the_round_asking(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reviewer r2: the HEAD May 2026 ET + HS round is still open on
    2026-11-28. A primed doe had ET and HS on 2025-12-15, 4.5 months before
    the round fell due; both repeat on 2026-12-15. Crediting them would close
    the round and leave her unasked until May 2027, 5 months overdue."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "IMM-ETHS")
    for name in (ET, HS):
        await _dose(farm_id, doe, name, date(2024, 12, 15))
        await _dose(farm_id, doe, name, date(2025, 12, 15))
    task_id = await _head_round(farm_id, "ET+HS", [doe], due=date(2026, 5, 1))
    _freeze(monkeypatch, script, date(2026, 11, 28))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert await _coverage(task_id) == []
    assert (await _task(task_id)).status == "PENDING"
    assert await _remaining_units(client, headers, task_id) == 2


async def test_a_vet_date_that_has_come_keeps_the_round_asking(
    client: httpx.AsyncClient,
) -> None:
    """The vet's next-due date decides, as on the schedule page: a repeat
    whose vet date passed 60 days ago is owed now, so the round keeps asking;
    one whose vet date is still ahead is credited (the round would otherwise
    ask for it before the vet's date)."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    passed, ahead = [await make_animal_id(client, headers, f"FMDVET-{i}") for i in range(2)]
    for animal in (passed, ahead):
        await _dose(farm_id, animal, "FMD", today() - timedelta(days=300))
    await seed_dose(
        farm_id,
        passed,
        "FMD",
        today() - timedelta(days=110),
        next_due=today() - timedelta(days=60),
    )
    ahead_dose = await seed_dose(
        farm_id,
        ahead,
        "FMD",
        today() - timedelta(days=110),
        next_due=today() + timedelta(days=30),
    )
    task_id = await _head_round(farm_id, "FMD", [passed, ahead], due=today() - timedelta(days=120))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(ahead, "FMD", ahead_dose)]
    assert (await _task(task_id)).status == "PENDING"


async def test_each_component_is_credited_by_its_own_dose(client: httpx.AsyncClient) -> None:
    """ET + HS given on one visit after the round fell due: ET followed an
    earlier ET (primed, credited), HS was a first dose whose booster has come
    (still asked). The ET credit must not carry the HS half with it."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "ETHS14-DOE")
    await _dose(farm_id, doe, ET, today() - timedelta(days=560))
    et_dose = await _dose(farm_id, doe, ET, today() - timedelta(days=200))
    await _dose(farm_id, doe, HS, today() - timedelta(days=200))
    task_id = await _head_round(farm_id, "ET+HS", [doe], due=today() - timedelta(days=210))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(doe, ET, et_dose)]
    assert (await _task(task_id)).status == "PENDING"


async def _remaining_units(client: httpx.AsyncClient, headers: dict[str, str], task_id: int) -> int:
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    return json_int(progress.json()["remaining_units"])


async def test_a_later_dose_whose_vet_date_has_come_keeps_the_round_asking(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The schedule reads a programme's status from the latest dose alone. A
    primed doe's repeat FMD came after the round fell due, but the vet then
    gave another FMD dose and set a next-due date that has passed: the round
    is the only duty that asks for that vet-ordered dose, so the older repeat
    must not close it. A doe whose vet date is still ahead is credited by her
    latest dose."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    passed, ahead = [await make_animal_id(client, headers, f"VETLATER-{i}") for i in range(2)]
    for animal in (passed, ahead):
        await _dose(farm_id, animal, "FMD", date(2026, 3, 5))
        await _dose(farm_id, animal, "FMD", date(2026, 9, 3))
    # Today's window (from 2026-09-10) reaches none of these doses.
    await seed_dose(farm_id, passed, "FMD", date(2026, 9, 8), next_due=date(2026, 11, 1))
    ahead_dose = await seed_dose(
        farm_id, ahead, "FMD", date(2026, 9, 8), next_due=date(2027, 1, 15)
    )
    task_id = await _head_round(farm_id, "FMD", [passed, ahead], due=date(2026, 9, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(ahead, "FMD", ahead_dose)]
    assert (await _task(task_id)).status == "PENDING"
    assert await _remaining_units(client, headers, task_id) == 1


async def test_a_dose_since_the_due_date_whose_repeat_has_come_is_still_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A January 2025 CCPP round still open on 2026-12-10. A doe's CCPP of
    February 2025 was given after the round fell due, but its yearly repeat
    came in February 2026: she is overdue, and crediting that dose would
    close the round for her. A doe dosed in February 2026 is credited."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    overdue, current = [await make_animal_id(client, headers, f"CCPPOLD-{i}") for i in range(2)]
    await _dose(farm_id, overdue, "CCPP", date(2025, 2, 10))
    await _dose(farm_id, current, "CCPP", date(2025, 2, 10))
    current_dose = await _dose(farm_id, current, "CCPP", date(2026, 2, 10))
    task_id = await _head_round(farm_id, "CCPP", [overdue, current], due=date(2025, 1, 15))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1)]
    assert await _coverage(task_id) == [(current, "CCPP", current_dose)]
    assert (await _task(task_id)).status == "PENDING"
    assert await _remaining_units(client, headers, task_id) == 1


async def test_an_under_age_dose_by_an_estimated_birth_date_is_not_credited(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kids' course counts a PPR dose from 14 days before the 3-month
    first-dose age, read from the date of birth or, without one, the
    estimated birth date. A bought kid estimated born 2026-03-01 had PPR on
    2026-04-15 (valid from 2026-05-18): no valid dose, so the round keeps
    asking it now that it is old enough. An adult with no birth date to check
    is credited by the same day's dose."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    kid = json_int(
        (await make_animal(client, headers, "ESTKID-PPR", estimated_dob="2026-03-01"))["id"]
    )
    adult = await make_animal_id(client, headers, "ESTKID-ADULT")
    await _dose(farm_id, kid, "PPR", date(2026, 4, 15))
    adult_dose = await _dose(farm_id, adult, "PPR", date(2026, 4, 15))
    task_id = await _head_round(farm_id, "PPR", [kid, adult], due=date(2026, 4, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(adult, "PPR", adult_dose)]
    assert (await _task(task_id)).status == "PENDING"


async def test_an_under_age_dose_does_not_prime_a_kids_later_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A farm-born kid had FMD at six weeks (no valid dose for the course)
    and its first valid FMD after the round fell due. For the course that
    second dose is a lone priming dose whose booster came on 2026-09-30, so
    the round's FMD dose is that overdue booster: the round keeps asking.
    A kid whose two valid doses primed it is credited by its repeat."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    early = json_int(
        (await make_kid(client, headers, "PRIME-EARLY", sex="F", born=date(2026, 3, 1)))["id"]
    )
    primed = json_int(
        (await make_kid(client, headers, "PRIME-VALID", sex="F", born=date(2025, 11, 1)))["id"]
    )
    # Today's window (from 2026-09-10) reaches none of these doses.
    await _dose(farm_id, early, "FMD", date(2026, 4, 15))
    await _dose(farm_id, early, "FMD", date(2026, 9, 5))
    await _dose(farm_id, primed, "FMD", date(2026, 2, 1))
    await _dose(farm_id, primed, "FMD", date(2026, 2, 26))
    primed_repeat = await _dose(farm_id, primed, "FMD", date(2026, 9, 5))
    task_id = await _head_round(farm_id, "FMD", [early, primed], due=date(2026, 9, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(primed, "FMD", primed_repeat)]
    assert await _remaining_units(client, headers, task_id) == 1


# ---------------------------------------------------------------------------
# D3: the stale "— all animals" titles.
# ---------------------------------------------------------------------------
async def test_a_keyed_round_gets_its_current_title_and_the_sms_digest_follows(
    client: httpx.AsyncClient,
) -> None:
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "TITLE-DOE")
    due = today() - timedelta(days=3)
    task_id = await _head_round(farm_id, "FMD", [doe], due=due)
    old_title = (await _task(task_id)).title
    assert "— all animals" in old_title
    membership_id = await _membership_id(client, headers)
    async with get_sessionmaker()() as db:
        worker_id, role_id = (
            await db.execute(
                select(FarmMembership.user_id, FarmMembership.role_id).where(
                    FarmMembership.id == membership_id
                )
            )
        ).one()
        await db.execute(
            update(Task)
            .where(Task.id == task_id)
            .values(assigned_user_id=worker_id, assigned_role_id=role_id)
        )
        await db.commit()
    before = await _evidence()

    dry, lines = await _run(script, [farm_id], apply=False)

    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert (dry.titles_updated, dry.rounds_changed) == (1, 1)
    assert await _evidence() == before
    assert (await _task(task_id)).title == old_title

    applied, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert applied.titles_updated == 1
    task = await _task(task_id)
    month = _MONTHS[due.month - 1]
    assert task.title == FMD_LISTED_ONLY.format(month=month, year=due.year)
    assert "listed animals only" in task.title
    assert task.status == "PENDING"
    async with get_sessionmaker()() as db:
        farm = await _farm(db, farm_id)
        recipient = await _recipient(db, farm_id, membership_id)
        body = await _digest_text_for_recipient(db, farm, recipient, today())
    assert body is not None
    assert "all animals" not in body
    assert f"- FMD vaccination round ({month} {due.year}) — listed animals only" in body

    again, lines = await _run(script, [farm_id], apply=True)
    assert (lines, again.titles_updated, again.rounds_changed) == ([], 0, 0)


async def test_an_unkeyed_legacy_round_is_retitled_and_cadence_still_finds_it(
    client: httpx.AsyncClient,
) -> None:
    """A round from before title keys (title_key NULL) shows its stored title
    on every surface. The qualifier is rewritten, the year stays, so the
    cadence's legacy occurrence probe (title contains the year) still finds
    the round and the components the title maps to are unchanged."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "LEGACY-DOE")
    occurrence = date(today().year - 1, 9, 1)
    old = (
        f"FMD vaccination round (September {occurrence.year}) — all animals; "
        "close via a bucket/batch vaccine health event"
    )
    fmd = await _legacy_round(farm_id, old, [doe], due=occurrence)
    # A CCPP unkeyed round keeps its words: the kids' rounds never give CCPP,
    # so "young kids get it in the kids' rounds" would be false (since
    # health-07 its round is gated at CCPP's own 3 months, which names no
    # kids' round either).
    ccpp_title = f"CCPP round ({occurrence.year}) — all animals"
    ccpp = await _legacy_round(farm_id, ccpp_title, [doe], due=occurrence)

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, fmd, suffix=TITLE)]
    task = await _task(fmd)
    assert task.title_key is None
    assert task.title == (
        f"FMD vaccination round (September {occurrence.year}) — listed animals only "
        "(young kids get it in the kids' rounds); close via a bucket/batch vaccine health event"
    )
    assert template_names_for_task(task.title, "VACCINE") == ("FMD",)
    assert (await _task(ccpp)).title == ccpp_title
    async with get_sessionmaker()() as db:
        assert await _herd_round_occurrence_exists(
            db,
            farm_id,
            category=TaskCategory.VACCINE,
            title_key="fmd_vaccination_round",
            occurrence=occurrence,
        )

    _again, lines = await _run(script, [farm_id], apply=True)
    assert lines == []


# ---------------------------------------------------------------------------
# Riders.
# ---------------------------------------------------------------------------
async def test_the_manual_count_leaves_out_quarantine_kids_the_age_gate_excluded(
    client: httpx.AsyncClient,
) -> None:
    """R4: a HEAD FMD round lists a doe and two quarantine arrivals, one a
    one-month kid. The age gate excludes the kid, so only one arrival is left
    for the owner's manual decision."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "R4-DOE")
    (kid,) = await _batch_kids(client, headers, days_ago=2, avg_age_months=1)
    (grower,) = await _batch_kids(client, headers, days_ago=2, avg_age_months=10)
    task_id = await _head_round(farm_id, "FMD", [doe, kid, grower], due=today() - timedelta(days=1))

    totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [
        _line(
            farm_id,
            task_id,
            quarantine="manual",
            quarantine_targets=1,
            age_gate=1,
            suffix=f'{TITLE} not_settled_by_protocol="FMD"',
        )
    ]
    assert totals.rounds_manual == 1
    assert set(await _exclusions(task_id)) == {kid}

    # Only the kid in quarantine: once the gate excludes it, nothing is left
    # for the owner to decide.
    other = await _head_round(farm_id, "FMD", [doe, kid], due=today() - timedelta(days=1))
    totals, lines = await _run(script, [farm_id], apply=False)
    assert [line for line in lines if f" task={other} " in line] == [
        _line(farm_id, other, age_gate=1, suffix=TITLE)
    ]
    assert totals.rounds_manual == 1  # the first round still lists the grower


async def test_verbose_lists_the_tags_of_every_pass_and_writes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5: the owner consents from the dry-run, so --verbose names the animals."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "VERB-DOE")
    dosed = await make_animal_id(client, headers, "VERB-DOSED")
    kid = json_int(
        (await make_kid(client, headers, "VERB-KID", sex="F", born=today() - timedelta(days=30)))[
            "id"
        ]
    )
    await _dose(farm_id, dosed, "PPR", today() - timedelta(days=20))
    task_id = await _head_round(farm_id, "PPR", [doe, dosed, kid], due=today() - timedelta(days=25))
    before = await _evidence()
    lines: list[str] = []

    totals = await script["repair"](
        get_sessionmaker(), apply=False, farm_ids=[farm_id], emit=lines.append, verbose=True
    )

    assert lines[0] == _line(farm_id, task_id, credited=1, age_gate=1, suffix=TITLE)
    details = lines[1:]
    # health-fu-05 R9: each credit names its dose's date.
    assert f"  credited: VERB-DOSED (PPR, {(today() - timedelta(days=20)).isoformat()})" in details
    assert "  age_gate_excluded: VERB-KID" in details
    assert "  departed_excluded: none" in details
    assert "  quarantine_excluded: none" in details
    assert totals.age_gate_excluded == 1
    assert await _evidence() == before
    assert doe not in (await _exclusions(task_id))

    # The flag reaches the run from the command line.
    seen: dict[str, object] = {}

    def fake_run(coroutine: Any) -> object:
        seen.update(coroutine.cr_frame.f_locals)
        coroutine.close()
        return totals

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", str(farm_id), "--verbose"]) == 0
    assert seen["verbose"] is True


def test_a_missing_database_says_the_repair_did_not_start(tmp_path: Path) -> None:
    """R7: a connection error ends in one line and exit code 2, not a raw
    traceback the owner has to read."""
    # The suite's own server (MUTATION_TEST_ADMIN_URL), so the refusal is the
    # missing database, not a refused connection to a host the run does not use.
    missing = database_direct_url("goatfarm_hfu14_absent_database_test").replace(
        "postgresql://", "postgresql+asyncpg://", 1
    )
    env = {
        **os.environ,
        "GOATFARM_DATABASE_URL": missing,
        "GOATFARM_MIGRATION_DATABASE_URL": missing,
    }
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--farm-id", "1"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 2, result.stderr
    assert "Herd round repair did not start:" in result.stderr
    assert "Traceback" not in result.stderr
    assert "goatfarm_hfu14_absent_database_test" in result.stderr


@pytest.mark.parametrize("farm_id", ["0", "-3", "2147483648", "seven"])
def test_farm_id_is_a_positive_int4(
    farm_id: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _load()
    ran: list[object] = []

    def fake_run(coroutine: Any) -> object:
        ran.append(coroutine)
        coroutine.close()
        return script["RepairTotals"]()

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    with pytest.raises(SystemExit) as refused:
        script["main"](["--farm-id", farm_id])
    assert refused.value.code == 2
    assert ran == []
    assert "--farm-id" in capsys.readouterr().err
    assert script["main"](["--farm-id", "2147483647"]) == 0


def test_a_failure_after_an_applied_round_says_what_was_kept(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R6: rounds committed before a failure stay committed; the message must
    not say the repair did not start."""
    from sqlalchemy.exc import OperationalError

    script = _load()

    async def failing_run(**kwargs: Any) -> Any:
        progress = kwargs["totals"]
        progress.rounds_scanned = 3
        progress.rounds_applied = 2
        raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))

    monkeypatch.setitem(script["main"].__globals__, "_run", failing_run)
    assert script["main"](["--farm-id", "7", "--apply"]) == 2
    err = capsys.readouterr().err
    assert "Herd round repair stopped:" in err
    assert "rounds already applied are kept; re-run to continue" in err
    assert "did not start" not in err


def test_the_departed_note_says_who_added_the_animal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R6: a release adds released animals with a reason too."""
    script = _load()
    _fake_main_run(
        monkeypatch,
        script,
        script["RepairTotals"](rounds_scanned=1, rounds_departed_added_by_hand=1),
    )
    assert script["main"](["--farm-id", "7"]) == 0
    err = " ".join(capsys.readouterr().err.split())
    assert "added with a reason (by hand or at a batch release)" in err


def test_the_reasons_and_docs_say_what_the_repair_does() -> None:
    """R1-R3: the skip reason, the age-gate reason and the birth-date rule."""
    script = _load()
    assert script["SKIP_REASON"].startswith(
        "Every remaining round member was in purchase-batch quarantine; "
    )
    assert script["AGE_GATE_REASON"] == (
        "Below the first-dose age: the kids' vaccination rounds give the course doses "
        "(health-03 repair, approved by the farm owner)"
    )
    source = SCRIPT.read_text(encoding="utf-8")
    assert "known birth date" not in source.replace("known or estimated birth date", "")
    assert source.count("a known or estimated birth date") >= 2
    domain = _squash((REPO_ROOT / "docs" / "domain.md").read_text(encoding="utf-8"))
    assert not re.search(r"with a known birth date", domain)
    assert domain.count("a known or estimated birth date") >= 2


async def test_a_second_apply_changes_nothing(client: httpx.AsyncClient) -> None:
    """Every new pass is idempotent: credit since due, titles, the recount."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal_id(client, headers, "TWICE-DOE")
    owing = await make_animal_id(client, headers, "TWICE-OWING")
    await _dose(farm_id, doe, "PPR", today() - timedelta(days=210))
    (kid,) = await _batch_kids(client, headers, days_ago=2, avg_age_months=1)
    ppr = await _head_round(farm_id, "PPR", [doe, owing], due=today() - timedelta(days=240))
    fmd = await _head_round(farm_id, "FMD", [owing, kid], due=today() - timedelta(days=1))

    first, lines = await _run(script, [farm_id], apply=True)
    assert lines == [
        _line(farm_id, ppr, credited=1, suffix=TITLE),
        _line(farm_id, fmd, age_gate=1, suffix=TITLE),
    ]
    assert first.rounds_applied == 2
    settled = await _evidence()
    titles = [(await _task(task_id)).title for task_id in (ppr, fmd)]

    again, lines = await _run(script, [farm_id], apply=True)

    assert (lines, again.rounds_changed, again.rounds_applied) == ([], 0, 0)
    assert await _evidence() == settled
    assert [(await _task(task_id)).title for task_id in (ppr, fmd)] == titles
    async with get_sessionmaker()() as db:
        kid_bucket = (
            await db.execute(select(Animal.current_bucket).where(Animal.id == kid))
        ).scalar_one()
    assert kid_bucket == "QUARANTINE"
