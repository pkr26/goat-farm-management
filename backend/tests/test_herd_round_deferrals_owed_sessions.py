"""herd-round-deferrals-and-spacing: owed doses and the owed-dose sessions.

A dose the one deferral rule held back (a vaccine_deferrals row of a herd
round or a batch duty), or a hand exclusion of kind OTHER on a vaccine
round, is owed (health_rounds.owed_doses) until a live dose of it, its own
list's evidence or a waiver settles it. The cadence issues an "Owed doses"
round only on a vaccination session day (the 1st or the 15th; in the
worm-check months PPR, Goat Pox, FMD, HS and CCPP only on the 15th) or on a
Bakrid catch-up day, judged on that day with every fact and every ask: so
no owed round ever appears mid-half-month (register Q17, CAL-FMD, H08-GAP;
principles audit pa-23 part 4).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import update

from app.db import get_sessionmaker
from app.models import (
    MAX_TASK_TITLE_LENGTH,
    HealthRoundExclusion,
    Task,
)
from app.services.cadence import WORM_CHECK_MONTHS
from app.services.health_rounds import (
    OWED_SESSION_TITLE,
    OwedDose,
    owed_doses,
    owed_session_title,
)

from .herd_round_deferrals_helpers import (
    ET,
    TT,
    animal,
    declared_round,
    defer,
    deferral_rows,
    exclude,
    farm,
    farm_today,
    fmd_round,
    introduce,
    listed_for,
    mark,
    owed_on,
    owed_rounds,
    pin_day,
    service,
    set_bucket,
    sweep,
    task_of,
)
from .test_young_stock_course import seed_dose
from .type_helpers import Headers

FMD = "FMD"


@pytest.fixture(autouse=True)
def _no_other_herd_rounds(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests owe doses from rounds they declare by hand: the sweep's
    calendar, young-stock and first PPR and Goat Pox rounds (which would ask
    the same goats, so the owed round leaves them to those, I4) are switched
    off (herd-vaccines-01-cadence: the first rounds replace the anniversary
    PPR round in the sweep)."""

    async def none(*_args: object, **_kwargs: object) -> bool:
        return False

    for name in ("_ensure_calendar_rounds", "_ensure_first_rounds", "_ensure_young_stock_rounds"):
        monkeypatch.setattr(f"app.services.cadence.{name}", none)


# ---------------------------------------------------------------------------
# Session days (I9, R27)
# ---------------------------------------------------------------------------
async def test_o_session_daily_an_owed_round_appears_only_on_a_session_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-SESSION-DAILY, HRDS-O-SESSION-DAILY-BASE
    """
    headers, farm_id = await farm(client)
    doe = await animal(client, headers, "OWED-DOE")
    other = await animal(client, headers, "OTHER")
    task_id = await declared_round(farm_id, [FMD], date(2027, 3, 1), [doe, other])
    await defer(farm_id, task_id, doe, FMD, date(2027, 3, 1), date(2027, 3, 13))
    for day in range(2, 15):
        await sweep(monkeypatch, farm_id, date(2027, 3, day))
        assert await owed_rounds(farm_id) == [], day
    await sweep(monkeypatch, farm_id, date(2027, 3, 15))
    assert await owed_on(farm_id, date(2027, 3, 15)) == {(FMD,): [doe]}
    (issued,) = await owed_rounds(farm_id)
    assert issued.due_date == date(2027, 3, 15)
    assert issued.purchase_batch_id is None and issued.animal_id is None
    assert issued.category == "VACCINE"
    # Nothing more on the 16th, nor on a second sweep of the 15th.
    await sweep(monkeypatch, farm_id, date(2027, 3, 15))
    await sweep(monkeypatch, farm_id, date(2027, 3, 16))
    assert len(await owed_rounds(farm_id)) == 1


async def test_o_session_timing_a_goat_is_listed_at_the_first_session_after_her_reason(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-SESSION-TIMING, HRDS-O-SESSION-TIMING-BASE
    """
    headers, farm_id = await farm(client)
    buck = await animal(client, headers, "BUCK", sex="M")
    late = await animal(client, headers, "LATE")
    task_id = await declared_round(farm_id, [FMD], date(2027, 3, 1), [late])
    # Served 20 February: early pregnancy to 2 April, owed from 3 April. The
    # session re-judges her with every fact, so the 15 March and 1 April
    # sessions do not list her.
    await service(farm_id, late, date(2027, 2, 20), outcome="PENDING", buck_id=buck)
    await defer(
        farm_id, task_id, late, FMD, date(2027, 3, 1), date(2027, 4, 3), reason="EARLY_PREGNANCY"
    )
    await sweep(monkeypatch, farm_id, date(2027, 3, 15))
    await sweep(monkeypatch, farm_id, date(2027, 4, 1))
    assert await owed_rounds(farm_id) == []
    await sweep(monkeypatch, farm_id, date(2027, 4, 15))
    assert await owed_on(farm_id, date(2027, 4, 15)) == {(FMD,): [late]}


async def test_o_worm_month_gap_vaccines_wait_for_the_15th(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-WORM-MONTH
    """
    assert frozenset({2, 6, 8, 10}) == WORM_CHECK_MONTHS
    headers, farm_id = await farm(client)
    goat = await animal(client, headers, "WORM-MONTH")
    task_id = await declared_round(farm_id, [FMD, "PPR", ET], date(2027, 7, 11), [goat])
    await mark(farm_id, goat, date(2027, 7, 11), ["ILL"])
    for programme in (FMD, "PPR", ET):
        await defer(farm_id, task_id, goat, programme, date(2027, 7, 11), date(2027, 7, 25))
    await sweep(monkeypatch, farm_id, date(2027, 8, 1))
    assert await owed_on(farm_id, date(2027, 8, 1)) == {(ET,): [goat]}
    # Her ET is given on its owed round that day; FMD waits 7 days for it.
    (et_round,) = await owed_rounds(farm_id)
    await seed_dose(farm_id, goat, ET, date(2027, 8, 1))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == et_round.id)
            .values(status="DONE", completed_at=datetime(2027, 8, 1))
        )
        await db.commit()
    await sweep(monkeypatch, farm_id, date(2027, 8, 15))
    assert await owed_on(farm_id, date(2027, 8, 15)) == {(FMD,): [goat], ("PPR",): [goat]}


async def test_o_worm_month_september_is_no_worm_check_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-WORM-MONTH
    """
    headers, farm_id = await farm(client)
    goat = await animal(client, headers, "SEPTEMBER")
    hs = "Haemorrhagic Septicaemia (HS)"
    task_id = await declared_round(farm_id, [hs], date(2027, 8, 10), [goat])
    await defer(farm_id, task_id, goat, hs, date(2027, 8, 10), date(2027, 8, 24))
    await sweep(monkeypatch, farm_id, date(2027, 9, 1))
    assert await owed_on(farm_id, date(2027, 9, 1)) == {(hs,): [goat]}


async def test_o_session_dedupe_asked_elsewhere_and_skipped_owed_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-SESSION-DEDUPE
    """
    headers, farm_id = await farm(client)
    owed = await animal(client, headers, "OWED")
    asked = await animal(client, headers, "ASKED-ELSEWHERE")
    source = await declared_round(farm_id, [FMD], date(2027, 1, 1), [owed, asked])
    for goat in (owed, asked):
        await defer(farm_id, source, goat, FMD, date(2027, 1, 1), date(2027, 1, 10))
    # Another open round still asks the second goat for FMD.
    await declared_round(farm_id, [FMD], date(2027, 1, 12), [asked], title="Vet's FMD round")
    await sweep(monkeypatch, farm_id, date(2027, 1, 15))
    assert await owed_on(farm_id, date(2027, 1, 15)) == {(FMD,): [owed]}
    (issued,) = await owed_rounds(farm_id)
    # Nothing on the 20th; the owed round skipped by the owner leaves her owed.
    await sweep(monkeypatch, farm_id, date(2027, 1, 20))
    assert len(await owed_rounds(farm_id)) == 1
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == issued.id)
            .values(status="SKIPPED", skipped_at=datetime(2027, 1, 16))
        )
        await db.commit()
    await sweep(monkeypatch, farm_id, date(2027, 2, 15))
    assert owed in (await owed_on(farm_id, date(2027, 2, 15))).get((FMD,), [])


async def test_o_groups_one_round_per_dose_group_and_the_combined_vial(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-GROUPS
    """
    headers, farm_id = await farm(client)
    a = await animal(client, headers, "A")
    b = await animal(client, headers, "B")
    c = await animal(client, headers, "C")
    d = await animal(client, headers, "D")
    round_a = await declared_round(farm_id, ["PPR", "Goat Pox", FMD], date(2027, 2, 20), [a])
    round_b = await declared_round(farm_id, [ET, TT], date(2027, 2, 20), [b, d])
    round_c = await declared_round(farm_id, [FMD], date(2027, 2, 20), [c])
    for programme in ("PPR", "Goat Pox", FMD):
        await defer(farm_id, round_a, a, programme, date(2027, 2, 20), date(2027, 3, 6))
    await defer(farm_id, round_b, b, ET, date(2027, 2, 20), date(2027, 3, 6))
    await defer(farm_id, round_b, b, TT, date(2027, 2, 20), date(2027, 3, 6))
    await defer(farm_id, round_b, d, TT, date(2027, 2, 20), date(2027, 3, 6))
    await defer(farm_id, round_c, c, FMD, date(2027, 2, 20), date(2027, 3, 6))
    await sweep(monkeypatch, farm_id, date(2027, 3, 15))
    listed = await owed_on(farm_id, date(2027, 3, 15))
    assert listed == {
        ("PPR",): [a],
        ("Goat Pox",): [a],
        (ET, TT): [b],
        (TT,): [d],
        (FMD,): sorted([a, c]),
    }
    # No goat and vaccine is on two owed rounds.
    pairs = [
        (goat, programme)
        for components, goats in listed.items()
        for goat in goats
        for programme in components
    ]
    assert len(pairs) == len(set(pairs))


async def test_o_quarantine_gate_a_goat_in_batch_quarantine_is_never_listed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-QUARANTINE-GATE
    """
    headers, farm_id = await farm(client)
    goat = await animal(client, headers, "IN-QUARANTINE")
    task_id = await declared_round(farm_id, [FMD], date(2027, 1, 5), [goat])
    await defer(farm_id, task_id, goat, FMD, date(2027, 1, 5), date(2027, 1, 12))
    # She stands in a purchase batch's quarantine pen.
    batch = await client.post(
        "/api/purchases/new",
        json={"date": "2026-12-20", "supplier": "Gate supplier", "count": 1},
        headers=headers,
    )
    assert batch.status_code == 201, batch.text
    async with get_sessionmaker()() as db:
        from app.models import Animal

        await db.execute(
            update(Animal)
            .where(Animal.id == goat)
            .values(purchase_batch_id=batch.json()["id"], current_bucket="QUARANTINE")
        )
        await db.commit()
    await sweep(monkeypatch, farm_id, date(2027, 1, 15))
    assert goat not in (await owed_on(farm_id, date(2027, 1, 15))).get((FMD,), [])
    await set_bucket(goat, "FOUNDATION", moved_on=date(2027, 1, 20))
    await sweep(monkeypatch, farm_id, date(2027, 2, 15))
    assert goat in (await owed_on(farm_id, date(2027, 2, 15))).get((FMD,), [])


# ---------------------------------------------------------------------------
# What settles an owed dose (R12, I3)
# ---------------------------------------------------------------------------
async def test_o_settled_a_dose_on_or_after_the_rows_day_settles_it(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-SETTLED
    """
    headers, farm_id = await farm(client)
    camp = await animal(client, headers, "CAMP")
    still = await animal(client, headers, "STILL-OWED")
    task_id = await declared_round(farm_id, [FMD], date(2027, 3, 1), [camp, still])
    await defer(farm_id, task_id, camp, FMD, date(2027, 3, 1), date(2027, 3, 13))
    await defer(farm_id, task_id, still, FMD, date(2027, 3, 1), date(2027, 3, 13))
    await seed_dose(farm_id, camp, FMD, date(2027, 3, 5))
    await seed_dose(farm_id, still, FMD, date(2026, 10, 1))
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id)
    assert (camp, FMD) not in owed
    assert (still, FMD) in owed
    assert owed[(still, FMD)].anchor_task_id == task_id
    assert owed[(still, FMD)].reason == "FITNESS"


async def test_o_skipped_source_a_round_a_person_skipped_owes_nothing(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-SKIPPED-SOURCE
    """
    headers, farm_id = await farm(client)
    owner_skip = await animal(client, headers, "PERSON-SKIP")
    system_skip = await animal(client, headers, "SYSTEM-SKIP")
    by_person = await declared_round(farm_id, [FMD], date(2027, 3, 1), [owner_skip])
    by_system = await declared_round(farm_id, [FMD], date(2027, 3, 1), [system_skip])
    await defer(farm_id, by_person, owner_skip, FMD, date(2027, 3, 1), date(2027, 3, 13))
    await defer(farm_id, by_system, system_skip, FMD, date(2027, 3, 1), date(2027, 3, 13))
    async with get_sessionmaker()() as db:
        from app.models import Farm

        farm_row = await db.get(Farm, farm_id)
        assert farm_row is not None
        await db.execute(
            update(Task)
            .where(Task.id == by_person)
            .values(
                status="SKIPPED", skipped_by_id=farm_row.owner_id, skipped_at=datetime(2027, 3, 2)
            )
        )
        await db.execute(
            update(Task)
            .where(Task.id == by_system)
            .values(status="SKIPPED", skipped_at=datetime(2027, 3, 2))
        )
        await db.commit()
        owed = await owed_doses(db, farm_id)
    assert (owner_skip, FMD) not in owed
    assert (system_skip, FMD) in owed


async def test_o_hand_exclusion_other_is_owed_and_the_ending_kinds_are_not(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-HAND-EXCLUSION
    """
    headers, farm_id = await farm(client)
    goats = {tag: await animal(client, headers, tag) for tag in ("T1", "T2", "T3", "T5")}
    task_id = await declared_round(farm_id, [FMD], date(2027, 3, 1), list(goats.values()))
    async with get_sessionmaker()() as db:
        from app.models import Farm

        farm_row = await db.get(Farm, farm_id)
        assert farm_row is not None
        for tag, kind, reason in (
            ("T1", "OTHER", "tag unreadable"),
            ("T2", "NOT_ELIGIBLE", "vet: wait"),
            ("T3", "NO_DOSE_OWED", "owner: no dose"),
            ("T5", "OTHER", "sick"),
        ):
            db.add(
                HealthRoundExclusion(
                    farm_id=farm_id,
                    task_id=task_id,
                    animal_id=goats[tag],
                    reason=reason,
                    recorded_by_id=farm_row.owner_id,
                    exclusion_kind=kind,
                )
            )
        await db.commit()
        owed = await owed_doses(db, farm_id)
    assert (goats["T1"], FMD) in owed
    assert owed[(goats["T1"], FMD)].reason == "EXCLUDED"
    assert (goats["T5"], FMD) in owed
    assert (goats["T2"], FMD) not in owed
    assert (goats["T3"], FMD) not in owed


async def test_o_asked_elsewhere_a_pending_duty_due_before_the_next_session(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-ASKED-ELSEWHERE
    """
    headers, farm_id = await farm(client)
    soon = await animal(client, headers, "DUTY-SOON")
    later = await animal(client, headers, "DUTY-LATER")
    source = await declared_round(farm_id, [ET], date(2027, 4, 1), [soon, later])
    for goat in (soon, later):
        await defer(farm_id, source, goat, ET, date(2027, 4, 1), date(2027, 4, 20))
    async with get_sessionmaker()() as db:
        for goat, due in ((soon, date(2027, 5, 10)), (later, date(2027, 6, 20))):
            db.add(
                Task(
                    farm_id=farm_id,
                    animal_id=goat,
                    title="Pre-kidding ET + TT (deferral test)",
                    title_key="pre_kidding_vaccine",
                    due_date=due,
                    category="VACCINE",
                    status="PENDING",
                    auto_generated=True,
                )
            )
        await db.commit()
    await sweep(monkeypatch, farm_id, date(2027, 5, 1))
    listed = await owed_on(farm_id, date(2027, 5, 1))
    assert soon not in listed.get((ET,), [])
    assert later in listed.get((ET,), [])


# ---------------------------------------------------------------------------
# The owed round's identity and title
# ---------------------------------------------------------------------------
def test_the_longest_owed_title_fits_a_task_title() -> None:
    """Approved test matrix scenario.

    matrix: HRDS-O-GROUPS
    """
    longest = owed_session_title(
        ["Haemorrhagic Septicaemia (HS)", "Enterotoxaemia (ET)"], date(2027, 12, 15), 9, 9
    )
    assert len(longest) <= MAX_TASK_TITLE_LENGTH
    assert longest.startswith("Owed ")
    assert "listed animals only" in OWED_SESSION_TITLE


async def test_x_owed_round_additions_are_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-X-OWED-ADDITION-REFUSED
    """
    headers, farm_id = await farm(client)
    goat = await animal(client, headers, "OWED-ADD")
    newcomer = await animal(client, headers, "NEWCOMER")
    await introduce(farm_id, date(2025, 1, 1))
    source = await declared_round(farm_id, [FMD], date(2026, 3, 1), [goat])
    await defer(farm_id, source, goat, FMD, date(2026, 3, 1), date(2026, 3, 10))
    await sweep(monkeypatch, farm_id, date(2026, 3, 15))
    (issued,) = await owed_rounds(farm_id)
    pin_day(monkeypatch, date(2026, 3, 15))
    added = await client.post(
        f"/api/health/rounds/{issued.id}/targets",
        json={"animal_ids": [newcomer], "reason": "Vet asked"},
        headers=headers,
    )
    assert added.status_code == 409, added.text
    assert added.json()["detail"] == (
        "An owed-doses round lists only the goats it was issued for; add nobody to it"
    )
    progress = await client.get(f"/api/health/rounds/{issued.id}", headers=headers)
    assert progress.status_code == 200, progress.text
    body = progress.json()
    assert [row["animal_id"] for row in body["targets"]] == [goat]
    assert body["owed_session"] == {"session": "2026-03-15", "part": 1, "festival": None}
    assert body["deferred_targets"] == 0
    # The owed round's due date is its session day.
    assert issued.due_date == date(2026, 3, 15)
    assert date(2026, 3, 15) - timedelta(days=0) == issued.due_date


# ---------------------------------------------------------------------------
# Verification round 2: a person's decision about the goat ends her owed dose
# wherever it is recorded; a skip ends only that list's doses (R12, R26, I3)
# ---------------------------------------------------------------------------
# These run on a 2026 timeline: an exclusion is dated the farm-local day it
# is recorded (the wall clock, as on the farm), so every list below is dated
# before the decision.
MARKS = "/api/health/fitness-marks"


async def _fever_mark(
    client: httpx.AsyncClient, headers: Headers, task_id: int, goat: int, temperature: float
) -> None:
    """The crew's 'Not fit today' (a fever) on the list's day (pinned)."""
    marked = await client.post(
        MARKS,
        json={
            "task_id": task_id,
            "animal_ids": [goat],
            "signs": ["FEVER"],
            "temperature_c": temperature,
        },
        headers=headers,
    )
    assert marked.status_code == 200, marked.text


async def _fmd_owed(farm_id: int, goats: list[int]) -> dict[int, OwedDose]:
    """{goat: her owed FMD dose} by the one definition (owed_doses, I3)."""
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=goats, programmes=[FMD])
    return {animal_id: dose for (animal_id, _programme), dose in owed.items()}


@pytest.mark.parametrize("kind", ["NOT_ELIGIBLE", "NO_DOSE_OWED"])
async def test_x_ending_elsewhere_a_decision_on_a_later_list_ends_her_older_owed_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """The reviewer's probes 1 and 1b (verification round 2). Doe Q is marked
    'Not fit today' (a fever) on a real 1 Sep 2026 FMD round R1: owed from 15
    Sep. The 15 Sep owed FMD round lists her; the crew leaves her out there
    as 'not found' (OTHER), so that list closes and her dose stays owed. A
    later FMD list R2 (1 Oct, kept open by goat O) lists her, and on 2 Oct
    the vet ('Not eligible') or the owner ('No dose owed') leaves her out of
    R2. No open owed list asks her, so the decision is taken on R2 (RI12
    does not fire), and it ends her owed FMD dose from R1 too (R12, R26): a
    decision about the goat, on whichever list it is recorded. owed_doses
    owes her nothing and no later session lists her. A list that leaves her
    out after the decision owes its own dose again.

    matrix: HRDS-X-ENDING-ELSEWHERE
    """
    headers, farm_id = await farm(client)
    doe = await animal(client, headers, "Q-ELSEWHERE")
    other = await animal(client, headers, "O-ASKED")
    first = await fmd_round(monkeypatch, farm_id, date(2026, 9, 1))
    await _fever_mark(client, headers, first, doe, 40.5)
    row = (await deferral_rows(first))[(doe, FMD)]
    assert (row.reason, row.give_from) == ("FITNESS", date(2026, 9, 15))
    await sweep(monkeypatch, farm_id, date(2026, 9, 15))
    assert await owed_on(farm_id, date(2026, 9, 15)) == {(FMD,): [doe]}
    (owed_list,) = await owed_rounds(farm_id)
    pin_day(monkeypatch, date(2026, 9, 16))
    not_found = await exclude(client, headers, owed_list.id, [doe], "Not found today")
    assert not_found.status_code == 200, not_found.text
    assert (await task_of(owed_list.id)).status == "DONE"
    assert set(await _fmd_owed(farm_id, [doe])) == {doe}, "OTHER on an owed list keeps it owed"
    later = await declared_round(
        farm_id, [FMD], date(2026, 10, 1), [doe, other], title="Vet's FMD round"
    )
    pin_day(monkeypatch, date(2026, 10, 2))
    decided = await exclude(
        client, headers, later, [doe], "No FMD for her now", exclusion_kind=kind
    )
    assert decided.status_code == 200, decided.text
    assert await _fmd_owed(farm_id, [doe, other]) == {}
    for session in (date(2026, 10, 15), date(2026, 11, 1), date(2026, 11, 15)):
        await sweep(monkeypatch, farm_id, session)
        assert doe not in await listed_for(farm_id, session, FMD), session
    # A list that leaves her out after the decision owes its own dose.
    after = farm_today() + timedelta(days=5)
    fresh = await declared_round(farm_id, [FMD], after, [doe], title="Next FMD round")
    await defer(farm_id, fresh, doe, FMD, after, after + timedelta(days=14))
    owed = await _fmd_owed(farm_id, [doe])
    assert owed[doe].anchor_task_id == fresh


async def test_x_ending_fallback_not_eligible_on_her_latest_list_never_falls_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewer's probe 2 (verification round 2). Doe Q is marked 'Not fit
    today' (a fever) on a real 1 Sep 2026 FMD round R0 (owed from 15 Sep) and
    again on a second FMD list R1 on 10 Sep (owed from 24 Sep): R1, the later
    source, is her anchor. On 12 Sep, before any owed list asks her, the vet
    leaves her out of R1 as 'Not eligible'. Her dose ends there, and the
    anchor never falls back to R0 past the vet's decision (R12, I3, R26):
    owed_doses owes nothing and no session lists her.

    matrix: HRDS-X-ENDING-FALLBACK
    """
    headers, farm_id = await farm(client)
    doe = await animal(client, headers, "Q-FALLBACK")
    other = await animal(client, headers, "O-ASKED")
    first = await fmd_round(monkeypatch, farm_id, date(2026, 9, 1))
    await _fever_mark(client, headers, first, doe, 40.5)
    second = await declared_round(
        farm_id, [FMD], date(2026, 9, 10), [doe, other], title="Vet's FMD round"
    )
    pin_day(monkeypatch, date(2026, 9, 10))
    await _fever_mark(client, headers, second, doe, 40.3)
    assert (await deferral_rows(second))[(doe, FMD)].give_from == date(2026, 9, 24)
    assert (await _fmd_owed(farm_id, [doe]))[doe].anchor_task_id == second
    pin_day(monkeypatch, date(2026, 9, 12))
    decided = await exclude(
        client, headers, second, [doe], "Vet: no FMD for her", exclusion_kind="NOT_ELIGIBLE"
    )
    assert decided.status_code == 200, decided.text
    assert await _fmd_owed(farm_id, [doe]) == {}
    for session in (date(2026, 9, 15), date(2026, 10, 15), date(2026, 11, 1)):
        await sweep(monkeypatch, farm_id, session)
        assert doe not in await listed_for(farm_id, session, FMD), session


@pytest.mark.parametrize(
    "second_day", [date(2026, 9, 10), date(2026, 9, 1)], ids=["later-list", "same-day-list"]
)
async def test_x_skip_fallback_a_persons_skip_ends_only_the_doses_that_list_left_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, second_day: date
) -> None:
    """Decision of verification round 2: a person's skip is about the list (the
    herd skips that round's dose), so it ends only the doses that list left
    out; a dose an earlier or a same-day list left out still stands (R12's
    'a list a person skipped owes nothing', read per list), unlike a 'Not
    eligible' or 'No dose owed' decision about the goat (X-ENDING-FALLBACK).
    Doe Q is marked 'Not fit today' on a real 1 Sep 2026 FMD round R0 (owed
    from 15 Sep), and a second FMD list R1 (10 Sep, or the same day, a higher
    id) also left her out: R1 is her anchor. The owner skips R1 through the
    skip route: owed_doses still owes her FMD, anchored on R0 (FITNESS, owed
    from 15 Sep), and the 15 Sep session lists her. Which of two same-day
    lists holds the higher id never decides whether she is owed.

    matrix: HRDS-X-SKIP-FALLBACK
    """
    headers, farm_id = await farm(client)
    doe = await animal(client, headers, "Q-SKIP")
    other = await animal(client, headers, "O-ASKED")
    first = await fmd_round(monkeypatch, farm_id, date(2026, 9, 1))
    await _fever_mark(client, headers, first, doe, 40.5)
    second = await declared_round(farm_id, [FMD], second_day, [doe, other], title="Vet's FMD round")
    # R1's own row, written directly: this pins how the owed rule reads two
    # lists' rows (no second mark, which would hold her on 15 Sep by itself).
    await defer(farm_id, second, doe, FMD, second_day, second_day + timedelta(days=14))
    assert (await _fmd_owed(farm_id, [doe]))[doe].anchor_task_id == second
    pin_day(monkeypatch, date(2026, 9, 12))
    skipped = await client.post(
        f"/api/tasks/{second}/skip", json={"reason": "No FMD vaccine this week"}, headers=headers
    )
    assert skipped.status_code == 200, skipped.text
    skipped_task = await task_of(second)
    assert (skipped_task.status, skipped_task.skipped_by_id is not None) == ("SKIPPED", True)
    owed = await _fmd_owed(farm_id, [doe])
    assert (owed[doe].anchor_task_id, owed[doe].reason, owed[doe].give_from) == (
        first,
        "FITNESS",
        date(2026, 9, 15),
    )
    await sweep(monkeypatch, farm_id, date(2026, 9, 15))
    assert doe in await listed_for(farm_id, date(2026, 9, 15), FMD)
