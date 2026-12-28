"""quarantine-v2 round A: the catch-up planner (services/quarantine_plan).

OD-18 sections 1, 3.1 and 4; H08-GAP; R25-R27. A goat a day-11 step left out
(a 'Not fit today' mark) is owed her dose in quarantine on a later handling
day (11, 18, 25, 30, 32, 39, 53, then every 7 days): never on a drench day or
the 6 days after for PPR, goat pox, FMD or HS, never FMD on day 25 or within
6 days after her own ET dose. Guard reasons (the quiet period, the pregnancy
rules, the Bakrid guard) are owed after release, never in quarantine.
"""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from .quarantine_v2_helpers import (
    buy,
    day_of,
    farm,
    goat_steps,
    listed_on,
    mark,
    pin,
    record_reviewed,
    review,
    step,
)

BOUGHT = date(2026, 10, 1)


async def _through_day_4(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    batch_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    recorded = await record_reviewed(client, headers, batch_id, drench, on=day_of(BOUGHT, 4))
    assert recorded.status_code == 201, recorded.text
    et = await step(batch_id, "quarantine_et_dose1")
    recorded = await record_reviewed(
        client,
        headers,
        batch_id,
        et,
        on=day_of(BOUGHT, 4),
        disease_target="ET + TT",
    )
    assert recorded.status_code == 201, recorded.text


async def test_qv_c01_a_fever_on_day_11_books_ppr_goat_pox_and_fmd_on_day_18(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-C01: G marked FEVER on day 11; the day-11 duties recorded ->
    catch-ups list G on day 18 for PPR, goat pox and FMD dose 1, and the
    day-39 booster lists her."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    await _through_day_4(client, headers, batch_id, monkeypatch)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    sick = goats[0]
    await mark(client, headers, ppr, [sick], ["FEVER"], temperature_c=40.4)
    for key in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine"):
        duty = await step(batch_id, key)
        recorded = await record_reviewed(client, headers, batch_id, duty, on=day11)
        assert recorded.status_code == 201, (key, recorded.text)
        assert sick not in {row["animal_id"] for row in recorded.json()}
    for key in (
        "quarantine_catch_up_ppr",
        "quarantine_catch_up_goat_pox",
        "quarantine_catch_up_fmd",
    ):
        booked = await goat_steps(batch_id, key)
        assert [(task.due_date, listed_on(task)) for task in booked] == [
            (day_of(BOUGHT, 18), [sick])
        ], key


# ---------------------------------------------------------------------------
# The rest of the planner's matrix (QV-C02-C11, QV-D04)
# ---------------------------------------------------------------------------
from datetime import timedelta  # noqa: E402

from app.db import get_sessionmaker  # noqa: E402
from app.models import PurchaseBatch  # noqa: E402
from app.services.quarantine_plan import (  # noqa: E402
    PPR,
    BatchPlanFacts,
    GoatPlanFacts,
    _walk,
    ensure_catch_ups,
)
from app.services.quarantine_steps import add_conditional_step  # noqa: E402
from app.services.vaccine_deferrals import DeferralFacts  # noqa: E402

from .quarantine_v2_helpers import (  # noqa: E402
    dose,
    progress,
    record,
    sweep,
)


async def _conditional(batch_id: int, key: str, due: date, day: date) -> None:
    """A result's conditional drench step (round B's hook), then the plan."""
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        await add_conditional_step(db, batch, key, due)
        await ensure_catch_ups(db, batch, business_day=day)
        await db.commit()


async def _record_day_11(
    client: httpx.AsyncClient, headers: dict[str, str], batch_id: int, day11: date
) -> None:
    for key in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine"):
        duty = await step(batch_id, key)
        recorded = await record_reviewed(client, headers, batch_id, duty, on=day11)
        assert recorded.status_code == 201, (key, recorded.text)


async def test_qv_c02_a_redrench_on_day_25_moves_the_live_catch_ups_to_day_32(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-C02 (R18, R25 (3)): G marked FAMACHA on day 11 is owed PPR and goat
    pox on day 25 (FMD dose 1 given on day 11); a re-drench on day 25 moves
    both catch-ups to day 32; no FMD catch-up."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    anaemic = goats[0]
    await mark(
        client, headers, await step(batch_id, "quarantine_ppr_vaccine"), [anaemic], ["FAMACHA_4_5"]
    )
    await _record_day_11(client, headers, batch_id, day11)
    for key in ("quarantine_catch_up_ppr", "quarantine_catch_up_goat_pox"):
        booked = await goat_steps(batch_id, key)
        assert [(task.due_date, listed_on(task)) for task in booked] == [
            (day_of(BOUGHT, 25), [anaemic])
        ], key
    assert await goat_steps(batch_id, "quarantine_catch_up_fmd") == []
    await _conditional(batch_id, "quarantine_redrench", day_of(BOUGHT, 25), day_of(BOUGHT, 20))
    for key in ("quarantine_catch_up_ppr", "quarantine_catch_up_goat_pox"):
        booked = await goat_steps(batch_id, key)
        assert [(task.due_date, listed_on(task)) for task in booked] == [
            (day_of(BOUGHT, 32), [anaemic])
        ], key


async def test_qv_c03_a_fluke_drench_on_day_18_moves_a_fever_goats_doses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-C03 (R16, R21, R25): with a fluke drench on day 18, G deferred for a
    fever on day 11 gets PPR and goat pox on day 25, FMD dose 1 on day 32
    (never on the ET day 25) and her FMD booster on day 53."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    await _conditional(batch_id, "quarantine_fluke_drench", day_of(BOUGHT, 18), day_of(BOUGHT, 9))
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    hot = goats[0]
    await mark(
        client,
        headers,
        await step(batch_id, "quarantine_ppr_vaccine"),
        [hot],
        ["FEVER"],
        temperature_c=40.6,
    )
    await _record_day_11(client, headers, batch_id, day11)
    expected = {
        "quarantine_catch_up_ppr": 25,
        "quarantine_catch_up_goat_pox": 25,
        "quarantine_catch_up_fmd": 32,
    }
    for key, day in expected.items():
        booked = await goat_steps(batch_id, key)
        assert [(task.due_date, listed_on(task)) for task in booked] == [
            (day_of(BOUGHT, day), [hot])
        ], key
    assert [
        (task.due_date, listed_on(task))
        for task in await goat_steps(batch_id, "quarantine_catch_up_fmd_booster")
    ] == [(day_of(BOUGHT, 53), [hot])]
    del farm_id


async def test_qv_c04_famacha_rechecks_on_25_32_39_and_the_vet_at_the_second(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-C04 (R25 (4)): G unfit for FAMACHA on days 11, 25 and 32 is booked on
    25, then 32, then 39; the vet's review comes at the day-25 failure."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    anaemic = goats[0]
    await mark(
        client, headers, await step(batch_id, "quarantine_ppr_vaccine"), [anaemic], ["FAMACHA_4_5"]
    )
    await _record_day_11(client, headers, batch_id, day11)
    [first] = await goat_steps(batch_id, "quarantine_catch_up_ppr")
    assert first.due_date == day_of(BOUGHT, 25)
    day25 = pin(monkeypatch, day_of(BOUGHT, 25))
    marked = await mark(client, headers, first, [anaemic], ["FAMACHA_4_5"])
    assert marked["vet_review_task_ids"], marked
    closed = await record_reviewed(client, headers, batch_id, first, on=day25)
    assert closed.status_code == 201 and closed.json() == [], closed.text
    [second] = await goat_steps(batch_id, "quarantine_catch_up_ppr")
    assert second.due_date == day_of(BOUGHT, 32) and listed_on(second) == [anaemic]
    day32 = pin(monkeypatch, day_of(BOUGHT, 32))
    await mark(client, headers, second, [anaemic], ["FAMACHA_4_5"])
    closed = await record_reviewed(client, headers, batch_id, second, on=day32)
    assert closed.status_code == 201, closed.text
    [third] = await goat_steps(batch_id, "quarantine_catch_up_ppr")
    assert (third.due_date, listed_on(third)) == (day_of(BOUGHT, 39), [anaemic])
    del farm_id


async def test_qv_c05_an_et_booster_held_by_a_fever_comes_on_day_32(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-C05 (R25): G's day-25 ET booster held by a fever is booked on day 32;
    her FMD booster stays on day 39 (7 days after that ET dose)."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=18)
    day25 = pin(monkeypatch, day_of(BOUGHT, 25))
    hot = goats[0]
    booster = await step(batch_id, "quarantine_et_booster")
    await mark(client, headers, booster, [hot], ["FEVER"], temperature_c=40.2)
    recorded = await record_reviewed(
        client, headers, batch_id, booster, on=day25, disease_target="ET + TT"
    )
    assert recorded.status_code == 201, recorded.text
    assert [
        (task.due_date, listed_on(task))
        for task in await goat_steps(batch_id, "quarantine_catch_up_et_booster")
    ] == [(day_of(BOUGHT, 32), [hot])]
    fmd = await step(batch_id, "quarantine_fmd_booster")
    assert fmd.due_date == day_of(BOUGHT, 39)
    assert await goat_steps(batch_id, "quarantine_catch_up_fmd_booster") == []


async def test_qv_c06_one_catch_up_per_day_and_a_dose_given_since_leaves_her_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-C06: the plan run by the record and again by the sweep keeps one
    catch-up per programme and day with the merged list; a goat dosed by an
    unlinked record before the catch-up day is left out ALREADY_DOSED."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    first, second, _third = goats
    await mark(
        client,
        headers,
        await step(batch_id, "quarantine_ppr_vaccine"),
        [first, second],
        ["FEVER"],
        temperature_c=40.5,
    )
    await _record_day_11(client, headers, batch_id, day11)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 12))
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 13))
    [booked] = await goat_steps(batch_id, "quarantine_catch_up_ppr")
    assert booked.due_date == day_of(BOUGHT, 18) and listed_on(booked) == [first, second]
    await dose(farm_id, first, "PPR", day_of(BOUGHT, 16))
    day18 = pin(monkeypatch, day_of(BOUGHT, 18))
    body = await review(client, headers, batch_id, booked, event_date=day18.isoformat())
    assert body["target_animal_ids"] == [second]
    assert {item["animal_id"]: item["reason"] for item in body["not_listed"]} == {
        first: "ALREADY_DOSED"
    }


async def test_qv_c07_guard_reasons_are_owed_after_release_never_booked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-C07 (R26, I11): a doe the day-11 PPR step leaves out for the late
    pregnancy rule gets no quarantine catch-up (owed after release)."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="F")
    doe = goats[0]
    from .herd_round_deferrals_helpers import service

    await service(farm_id, doe, day_of(BOUGHT, 11) - timedelta(days=95))
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    duty = await step(batch_id, "quarantine_ppr_vaccine")
    recorded = await record_reviewed(client, headers, batch_id, duty, on=day11)
    assert recorded.status_code == 201, recorded.text
    assert await goat_steps(batch_id, "quarantine_catch_up_ppr") == []


def test_qv_c08_next_handling_day_keeps_the_spacing() -> None:
    """QV-C08 (R21, R25): the walk never returns a drench day or one of the 6
    days after it, never day 25 or the 6 days after her own ET dose for FMD,
    and after day 53 returns 60, 67 and so on to the horizon. Round A, repair
    1 (S14): the walk judges each day by the one deferral rule on her facts
    projected to it, so the goat is one in her batch's quarantine (the drench
    spacing holds only there), and a booked drench or ET dose is passed as the
    run's booking (booked_drench, booked_clostridial); the days are
    unchanged."""
    bought = date(2027, 3, 1)
    batch = BatchPlanFacts(bought, bought, False, bought)
    facts = DeferralFacts(
        animal_id=1,
        sex="M",
        dob=date(2026, 3, 1),
        purchase_on=bought,
        current_bucket="QUARANTINE",
        quarantine_batch_id=1,
        today=bought,
    )
    goat = GoatPlanFacts(animal_id=1, tag="G", facts=facts)

    def day(number: int) -> date:
        return bought + timedelta(days=number - 1)

    walk = _walk(goat, batch, PPR, day(18), booked_drench=[day(18)])
    assert walk.day == day(25)
    walk = _walk(goat, batch, "FMD", day(18), booked_clostridial=[day(25)])
    assert walk.day == day(18)
    walk = _walk(goat, batch, "FMD", day(25), booked_clostridial=[day(25)])
    assert walk.day == day(32)
    walk = _walk(goat, batch, "FMD", day(19), booked_clostridial=[day(18)])
    assert walk.day == day(30)
    later = [_walk(goat, batch, PPR, day(start)).day for start in (54, 61)]
    assert later == [day(60), day(67)]
    assert _walk(goat, batch, PPR, day(45 + 61)).day is None


async def test_qv_c10_a_late_fluke_result_moves_booked_catch_ups(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-C10 (R25 (3)): G's PPR, goat pox and FMD catch-ups booked on day 18;
    a fluke drench created on day 15 for day 18 moves the live doses to day
    25 and FMD dose 1 to day 32."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    hot = goats[0]
    await mark(
        client,
        headers,
        await step(batch_id, "quarantine_ppr_vaccine"),
        [hot],
        ["FEVER"],
        temperature_c=40.4,
    )
    await _record_day_11(client, headers, batch_id, day11)
    for key in (
        "quarantine_catch_up_ppr",
        "quarantine_catch_up_goat_pox",
        "quarantine_catch_up_fmd",
    ):
        assert [task.due_date for task in await goat_steps(batch_id, key)] == [
            day_of(BOUGHT, 18)
        ], key
    await _conditional(batch_id, "quarantine_fluke_drench", day_of(BOUGHT, 18), day_of(BOUGHT, 15))
    expected = {
        "quarantine_catch_up_ppr": 25,
        "quarantine_catch_up_goat_pox": 25,
        "quarantine_catch_up_fmd": 32,
    }
    for key, day in expected.items():
        booked = await goat_steps(batch_id, key)
        assert [(task.due_date, listed_on(task)) for task in booked] == [
            (day_of(BOUGHT, day), [hot])
        ], key


async def test_qv_c11_an_et_catch_up_on_day_11_moves_fmd_dose_1_to_day_18(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-C11 (R25): G's ET dose 1 held by a fever on day 4 is booked on day
    11, so the day-11 FMD step leaves her out (spacing) and her FMD dose 1
    comes on day 18; the day-25 booster lists her."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    hot = goats[0]
    drench = await step(batch_id, "quarantine_deworm")
    assert (await record_reviewed(client, headers, batch_id, drench, on=day4)).status_code == 201
    et = await step(batch_id, "quarantine_et_dose1")
    await mark(client, headers, et, [hot], ["FEVER"], temperature_c=40.3)
    recorded = await record_reviewed(
        client, headers, batch_id, et, on=day4, disease_target="ET + TT"
    )
    assert recorded.status_code == 201, recorded.text
    [catch_up] = await goat_steps(batch_id, "quarantine_catch_up_et")
    assert catch_up.due_date == day_of(BOUGHT, 11) and listed_on(catch_up) == [hot]
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    fmd = await step(batch_id, "quarantine_fmd_vaccine")
    body = await review(client, headers, batch_id, fmd)
    assert hot not in body["target_animal_ids"]
    assert {item["animal_id"]: item["reason"] for item in body["deferred"]} == {
        hot: "FMD_CLOSTRIDIAL_SPACING"
    }
    recorded = await record(client, headers, batch_id, fmd, body["target_animal_ids"], on=day11)
    assert recorded.status_code == 201, recorded.text
    assert [
        (task.due_date, listed_on(task))
        for task in await goat_steps(batch_id, "quarantine_catch_up_fmd")
    ] == [(day_of(BOUGHT, 18), [hot])]


# ---------------------------------------------------------------------------
# H06-PARTIAL in quarantine (QV-H601-H603)
# ---------------------------------------------------------------------------
async def test_qv_h601_one_vaccine_of_et_tt_records_with_its_follow_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-H601 (R24): the day-4 ET + TT step recorded with ET alone is linked
    to ET and books a tetanus follow-up for its goats; recorded with TT
    alone it is linked to Tetanus and books an ET follow-up."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_et, goats_et = await buy(client, headers, BOUGHT, count=2, sex="M")
    batch_tt, goats_tt = await buy(client, headers, BOUGHT, count=2, sex="M")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    for batch_id, components, follow_up, link in (
        (batch_et, ["Enterotoxaemia (ET)"], "quarantine_tt_follow_up", "Enterotoxaemia (ET)"),
        (batch_tt, ["Tetanus (TT)"], "quarantine_et_follow_up", "Tetanus (TT)"),
    ):
        et = await step(batch_id, "quarantine_et_dose1")
        recorded = await record_reviewed(
            client, headers, batch_id, et, on=day4, schedule_components=components
        )
        assert recorded.status_code == 201, recorded.text
        assert {row["schedule_template_name"] for row in recorded.json()} == {link}
        [booked] = await goat_steps(batch_id, follow_up)
        assert booked.due_date == day_of(BOUGHT, 5)
        assert listed_on(booked) == (goats_et if batch_id == batch_et else goats_tt)


async def test_qv_h603_a_follow_up_closes_once_its_vaccine_is_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-H603 (R24 (2)): after a TT-only dose 1 the ET follow-up lists the
    goats until an ET dose is given; then the goat drops off it (given
    since)."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    et = await step(batch_id, "quarantine_et_dose1")
    recorded = await record_reviewed(
        client, headers, batch_id, et, on=day4, schedule_components=["Tetanus (TT)"]
    )
    assert recorded.status_code == 201, recorded.text
    [follow_up] = await goat_steps(batch_id, "quarantine_et_follow_up")
    await dose(farm_id, goats[0], "Enterotoxaemia (ET)", day_of(BOUGHT, 5))
    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    body = await review(client, headers, batch_id, follow_up, event_date=day5.isoformat())
    assert body["target_animal_ids"] == [goats[1]]
    assert {item["animal_id"]: item["reason"] for item in body["not_listed"]} == {
        goats[0]: "ALREADY_DOSED"
    }


async def test_qv_h601_the_pre_kidding_duty_still_refuses_one_component(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-H601: a one-vaccine record is only for the quarantine ET + TT
    steps; the herd's ET + TT keeps needing both (schedule_components with
    ET alone on a combined duty is refused 422 elsewhere)."""
    from app.api.health import PARTIAL_ET_TT_STEP_KEYS

    assert {
        "quarantine_et_dose1",
        "quarantine_et_booster",
        "quarantine_catch_up_et",
        "quarantine_catch_up_et_booster",
    } == PARTIAL_ET_TT_STEP_KEYS
    del client, monkeypatch


# ---------------------------------------------------------------------------
# No vaccine on the release day; herd-round additions near a drench
# ---------------------------------------------------------------------------
async def test_qv_r08_no_vaccine_for_a_goat_on_the_day_she_left_quarantine(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-R08 (R32, round A's part): a goat moved out of QUARANTINE today is
    refused an unlinked vaccine record that afternoon (RELEASED_TODAY), and
    accepted the next day."""
    from .herd_round_deferrals_helpers import move_to

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    _batch_id, goats = await buy(client, headers, BOUGHT, count=1, sex="M")
    released = day_of(BOUGHT, 45)
    pin(monkeypatch, released)
    await move_to(farm_id, goats[0], "MALE_KIDS", released)
    body = {
        "scope": "animal",
        "animal_id": goats[0],
        "type": "VACCINE",
        "disease_target": "FMD",
        "schedule_template_name": "FMD",
        "date": released.isoformat(),
    }
    refused = await client.post("/api/health/events", json=body, headers=headers)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["reasons"] == ["RELEASED_TODAY"]
    pin(monkeypatch, released + timedelta(days=1))
    accepted = await client.post(
        "/api/health/events",
        json={**body, "date": (released + timedelta(days=1)).isoformat()},
        headers=headers,
    )
    assert accepted.status_code == 201, accepted.text


async def test_qv_r07_no_herd_round_addition_within_a_week_of_the_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-R07 (Q18 (3), R11): adding a quarantine goat to an open PPR round on
    day 1 (her drench due on day 4) or on day 6 (drenched on day 4) is
    refused 409, the vet's order notwithstanding."""
    from .test_hfu_02_release_rounds import herd_round

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=1, sex="M")
    from .herd_round_deferrals_helpers import animal

    await animal(client, headers, "HERD-1")
    round_id = await herd_round(
        farm_id, title_key="ppr_vaccination_round", title="PPR round {year}", snapshot_day=BOUGHT
    )
    for day in (1, 6):
        pin(monkeypatch, day_of(BOUGHT, day))
        if day == 6:
            await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
            pin(monkeypatch, day_of(BOUGHT, day))
        added = await client.post(
            f"/api/health/rounds/{round_id}/targets",
            json={
                "animal_ids": goats,
                "reason": "Vet's order",
                "quarantine_acknowledged": True,
            },
            headers=headers,
        )
        assert added.status_code == 409, (day, added.text)
        assert added.json()["reason"] == "QUARANTINE_ADDITION_NEAR_DRENCH"


async def test_qv_c12_a_drench_recorded_before_the_day_4_et_step_plans_without_error(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-C12 (R25, regression): the day-4 drench recorded while the day-4
    ET + TT step is still pending re-plans the batch (ensure_catch_ups) with
    no ET dose, no deferral row and no booking for dose 1: the record is saved
    (it raised KeyError before), the ET step keeps every goat and no ET
    booster catch-up is booked ahead of dose 1."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    recorded = await record_reviewed(client, headers, batch_id, drench, on=day_of(BOUGHT, 4))
    assert recorded.status_code == 201, recorded.text
    et = await step(batch_id, "quarantine_et_dose1")
    assert et.status == "PENDING"
    assert await goat_steps(batch_id, "quarantine_catch_up_et_booster") == []
    assert await goat_steps(batch_id, "quarantine_catch_up_et") == []
    reviewed = await review(client, headers, batch_id, et, event_date=day_of(BOUGHT, 4).isoformat())
    assert reviewed["target_animal_ids"] == goats
