"""dated-repeats-and-young-stock-guards: the kids' rounds through the sweep.

The booster round is the 'booster and repeat round' (register KNOWN-GAP): it
also lists a boosted FMD or ET course's dated repeat in its month (a vet's
date by the 8th that month, a later one the next; a farm-protocol ET date is
a 1st, asked in its own month), never sooner than 15 days after the latest
dose; a stamped protocol date is asked whatever the pen, an unstamped one
only while the animal is in its protocol group, a vet's date always. A
Bakrid lot male's ET repeat or booster due inside the 28-day hold is pulled
into the last clear round (R31), his first ET dose too recent for it the
named gap (R32). The kids' FMD, PPR and Goat Pox steps come from the 10th in
the worm-check months (Q6, H08-GAP), the second PPR and Goat Pox dose at 7
months never in June-September (Q6, Q17), market-ready males skip it, and a
kid listed for an ET step in a month gets its FMD the next month (Q6).
"""

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, DeferralReason, Task
from app.models.enums import Bucket
from app.services.health import (
    ET_FINISHER_NEXT_DUE_AUTHORITY,
    load_dated_repeat_inputs,
)
from app.services.young_stock import (
    course_steps,
    load_course,
    next_month_round_takes,
    with_early_courses,
)

from . import herd_round_deferrals_helpers as hrd
from .dated_repeats_helpers import (
    BOOSTER,
    ET,
    FIRST_DOSE,
    FOUR_MONTH,
    SECOND_DOSE,
    close,
    coverage,
    credit,
    deferrals,
    dose,
    farm,
    goat,
    sweep,
    targets,
    young_round,
    young_stock_only,
)

D = date
JUVENILE = ["PPR", "Goat Pox"]


# ---------------------------------------------------------------------------
# T01, T04: a finisher's protocol repeat in its month; its credit
# ---------------------------------------------------------------------------
async def test_a_finishers_protocol_repeat_is_asked_in_its_month_stamped_or_not(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T01: a meat male (DOB 20 Dec 2026) whose ET course is 20 Feb and
    20 Mar 2027: 20 Mar + 3 months is 20 June, so the 1st of June. May's
    round does not list him, June's ET booster and repeat round does, the
    stamp or not (the derived date is the same). Before this fix no round
    asked a completed course's dated repeat (the known gap)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    stamped = await goat(client, headers, "FIN-S", sex="M", born=D(2026, 12, 20))
    plain = await goat(client, headers, "FIN-U", sex="M", born=D(2026, 12, 20))
    for animal_id in (stamped, plain):
        await dose(farm_id, animal_id, ET, D(2027, 2, 20))
    await dose(
        farm_id,
        stamped,
        ET,
        D(2027, 3, 20),
        next_due=D(2027, 6, 1),
        authority=ET_FINISHER_NEXT_DUE_AUTHORITY,
    )
    await dose(farm_id, plain, ET, D(2027, 3, 20))
    async with get_sessionmaker()() as db:
        inputs = await load_dated_repeat_inputs(db, farm_id)
        repeats = inputs.repeats(ET, D(2027, 5, 1))
    assert {repeats[stamped].due, repeats[plain].due} == {D(2027, 6, 1)}
    assert (repeats[stamped].stamped, repeats[plain].stamped) == (True, False)

    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    assert {stamped, plain}.isdisjoint(
        await targets(await young_round(farm_id, BOOSTER, [ET], D(2027, 5, 1)))
    )
    await sweep(monkeypatch, farm_id, D(2027, 6, 1))
    june = await young_round(farm_id, BOOSTER, [ET], D(2027, 6, 1))
    assert june is not None
    assert june.title.startswith("Booster and repeat round (June 2027)")
    assert await targets(june) == {stamped, plain}
    # T04: the snapshot credits neither the dated dose nor an older boosting
    # one; a dose given on 2 June while the round is open covers it.
    assert await coverage(june) == {}
    given = await dose(farm_id, stamped, ET, D(2027, 6, 2))
    await credit(farm_id, [stamped], D(2027, 6, 2))
    assert (await coverage(june)).get((stamped, ET)) == given


# ---------------------------------------------------------------------------
# T02, T03: the vet's 8th rule, the protocol's 1st, the 15-day floor
# ---------------------------------------------------------------------------
async def test_a_vet_date_follows_the_8th_and_a_protocol_date_its_own_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T02: a vet's date of 8 July is July's (the window's last day), 9 July
    August's; a grower whose course-completing dose is 9 March is dated
    1 July (+4 months) and listed in July. T03: a vet's date of 5 July on a
    dose of 25 June waits for August (never asked within 15 days of a
    dose)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    eighth = await goat(client, headers, "VET-8", sex="M", born=D(2026, 9, 1))
    ninth = await goat(client, headers, "VET-9", sex="M", born=D(2026, 9, 1))
    grower = await goat(client, headers, "GROW", sex="F", born=D(2026, 9, 1))
    recent = await goat(client, headers, "RECENT", sex="M", born=D(2026, 9, 1))
    for animal_id in (eighth, ninth, grower, recent):
        await dose(farm_id, animal_id, ET, D(2027, 2, 1))
    await dose(farm_id, eighth, ET, D(2027, 3, 1), next_due=D(2027, 7, 8))
    await dose(farm_id, ninth, ET, D(2027, 3, 1), next_due=D(2027, 7, 9))
    await dose(farm_id, grower, ET, D(2027, 3, 9))
    await dose(farm_id, recent, ET, D(2027, 3, 1))
    await dose(farm_id, recent, ET, D(2027, 6, 25), next_due=D(2027, 7, 5))

    await sweep(monkeypatch, farm_id, D(2027, 7, 1))
    july = await young_round(farm_id, BOOSTER, [ET], D(2027, 7, 1))
    assert await targets(july) == {eighth, grower}
    await sweep(monkeypatch, farm_id, D(2027, 8, 1))
    august = await young_round(farm_id, BOOSTER, [ET], D(2027, 8, 1))
    assert {ninth, recent} <= await targets(august)


# ---------------------------------------------------------------------------
# T05, T06: protocol scope and groups
# ---------------------------------------------------------------------------
async def test_a_stamped_date_is_asked_in_any_pen_an_unstamped_one_only_in_its_group(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T05 (R20): three males with the T01 course, moved to BREEDING before
    June: the stamped one is still asked on his date, the unstamped one is
    not (his derived date ends with the group), and one with the vet's date
    is asked in every group."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    males = {}
    for tag in ("STAMP", "PLAIN", "VET"):
        males[tag] = await goat(
            client, headers, tag, sex="M", born=D(2026, 9, 20), bucket=Bucket.BREEDING.value
        )
        await dose(farm_id, males[tag], ET, D(2027, 2, 20))
    await dose(
        farm_id,
        males["STAMP"],
        ET,
        D(2027, 3, 20),
        next_due=D(2027, 6, 1),
        authority=ET_FINISHER_NEXT_DUE_AUTHORITY,
    )
    await dose(farm_id, males["PLAIN"], ET, D(2027, 3, 20))
    await dose(farm_id, males["VET"], ET, D(2027, 3, 20), next_due=D(2027, 6, 1))
    await sweep(monkeypatch, farm_id, D(2027, 6, 1))
    june = await young_round(farm_id, BOOSTER, [ET], D(2027, 6, 1))
    assert await targets(june) == {males["STAMP"], males["VET"]}


async def test_the_grower_and_finisher_groups_by_the_animals_facts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T06 (R11): unstamped courses with a derived date of 1 June 2027. The
    doeling, a female kid with her dam in RECOVERY, a FOUNDATION female and
    a served doeling scanned open back in FOUNDATION are growers; a doeling
    in BREEDING, a doe in RECOVERY who kidded, a FOUNDATION female with an
    open pregnancy, a farm-born doe in RECOVERY after an abortion and a buck
    that served (now in QUARANTINE) are not."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    dam = await goat(
        client, headers, "DAM", sex="F", born=D(2023, 1, 1), bucket=Bucket.RECOVERY.value
    )
    buck = await goat(
        client, headers, "BUCK", sex="M", born=D(2023, 1, 1), bucket=Bucket.BREEDING.value
    )
    growers = {
        "DOELING": await goat(client, headers, "DOELING", sex="F", born=D(2026, 8, 1)),
        "WITH-DAM": await goat(
            client,
            headers,
            "WITH-DAM",
            sex="F",
            born=D(2026, 10, 1),
            bucket=Bucket.RECOVERY.value,
            dam_id=dam,
        ),
        "FOUNDATION": await goat(
            client, headers, "FOUND", sex="F", born=D(2026, 1, 1), bucket=Bucket.FOUNDATION.value
        ),
        "OPEN-AGAIN": await goat(
            client, headers, "OPEN", sex="F", born=D(2025, 9, 1), bucket=Bucket.FOUNDATION.value
        ),
    }
    others = {
        "IN-BREEDING": await goat(
            client, headers, "BRED", sex="F", born=D(2026, 1, 1), bucket=Bucket.BREEDING.value
        ),
        "KIDDED": await goat(
            client,
            headers,
            "KIDDED",
            sex="F",
            born=D(2025, 1, 1),
            bucket=Bucket.RECOVERY.value,
            dam_id=dam,
        ),
        "PREGNANT": await goat(
            client, headers, "PREG", sex="F", born=D(2025, 1, 1), bucket=Bucket.FOUNDATION.value
        ),
        "ABORTED": await goat(
            client,
            headers,
            "ABORT",
            sex="F",
            born=D(2025, 1, 1),
            bucket=Bucket.RECOVERY.value,
            dam_id=dam,
        ),
        "SERVED-BUCK": await goat(
            client, headers, "SBUCK", sex="M", born=D(2024, 1, 1), bucket=Bucket.QUARANTINE.value
        ),
    }
    record = await hrd.service(farm_id, others["KIDDED"], D(2026, 6, 1), buck_id=buck)
    await hrd.kidded(farm_id, others["KIDDED"], D(2026, 10, 29), record)
    await hrd.service(farm_id, others["PREGNANT"], D(2027, 3, 1), buck_id=buck)
    await hrd.service(
        farm_id,
        others["ABORTED"],
        D(2026, 9, 1),
        outcome="ABORTED",
        buck_id=buck,
        loss_date=D(2026, 12, 1),
    )
    await hrd.service(
        farm_id, growers["OPEN-AGAIN"], D(2026, 12, 1), outcome="FAILED", buck_id=buck
    )
    await hrd.service(farm_id, dam, D(2026, 3, 1), buck_id=others["SERVED-BUCK"])
    for animal_id in (*growers.values(), *others.values()):
        if animal_id == others["SERVED-BUCK"]:
            # A finisher's +3 months would also give 1 June.
            await dose(farm_id, animal_id, ET, D(2027, 2, 5))
            await dose(farm_id, animal_id, ET, D(2027, 3, 5))
        else:
            await dose(farm_id, animal_id, ET, D(2027, 1, 5))
            await dose(farm_id, animal_id, ET, D(2027, 2, 5))
    await sweep(monkeypatch, farm_id, D(2027, 6, 1))
    june = await young_round(farm_id, BOOSTER, [ET], D(2027, 6, 1))
    listed = await targets(june)
    assert set(growers.values()) <= listed, {k: v in listed for k, v in growers.items()}
    assert listed.isdisjoint(others.values()), {k: v in listed for k, v in others.items()}


# ---------------------------------------------------------------------------
# T08, T09, T62: the Bakrid ET pull-forward (R31) and its named gap (R32)
# ---------------------------------------------------------------------------
async def test_a_bakrid_lot_males_et_is_pulled_into_the_last_clear_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bakrid 17 May 2027 (no vaccine from 19 April). T08: a lot male (DOB
    1 Mar 2026, 14 months on Bakrid day) with a lone ET dose on 15 March
    (booster due 12 April, May's window) is listed by April's ET round,
    17 days after the dose. T09: a lot male whose stamped protocol date is
    1 May is listed in April, as are no controls: a 30-month-old male and a
    kept sire in MALE_KIDS (May lists them on their date). T62: a lot male
    first dosed on 25 March is not (7 days); May's round lists him and the
    one deferral rule holds him to the catch-up day (24 May)."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    booster_male = await goat(client, headers, "LOT-B", sex="M", born=D(2026, 3, 1))
    repeat_male = await goat(client, headers, "LOT-R", sex="M", born=D(2026, 3, 1))
    old_male = await goat(client, headers, "OLD", sex="M", born=D(2024, 11, 1))
    sire = await goat(client, headers, "SIRE", sex="M", born=D(2026, 3, 1), retained=True)
    recent_male = await goat(client, headers, "LOT-GAP", sex="M", born=D(2026, 3, 1))
    await dose(farm_id, booster_male, ET, D(2027, 3, 15))
    await dose(farm_id, recent_male, ET, D(2027, 3, 25))
    for animal_id in (repeat_male, old_male, sire):
        await dose(farm_id, animal_id, ET, D(2026, 6, 1))
        await dose(farm_id, animal_id, ET, D(2026, 9, 1))
        await dose(
            farm_id,
            animal_id,
            ET,
            D(2027, 1, 10),
            next_due=D(2027, 5, 1),
            authority=ET_FINISHER_NEXT_DUE_AUTHORITY,
        )
    await sweep(monkeypatch, farm_id, D(2027, 4, 1))
    april = await young_round(farm_id, BOOSTER, [ET], D(2027, 4, 1))
    assert april is not None
    assert await targets(april) == {booster_male, repeat_male}
    # The pulled-forward members are asked, never pre-credited.
    assert await coverage(april) == {}
    await close(april)
    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    may = await young_round(farm_id, BOOSTER, [ET], D(2027, 5, 1))
    assert may is not None
    assert {old_male, sire, recent_male} <= await targets(may)
    rows = await deferrals(may)
    assert rows[(recent_male, ET)].reason == DeferralReason.BAKRID_VACCINE.value
    assert rows[(recent_male, ET)].give_from == D(2027, 5, 24)
    assert (old_male, ET) not in rows and (sire, ET) not in rows


# ---------------------------------------------------------------------------
# T12: the give-from day
# ---------------------------------------------------------------------------
async def _kid_with_courses(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    farm_id: int,
    tag: str,
    born: date,
    *,
    et: bool = True,
    four_month: bool = False,
    sex: str = "M",
) -> int:
    animal_id = await goat(client, headers, tag, sex=sex, born=born)
    if et:
        await dose(farm_id, animal_id, ET, born + timedelta(days=61))
        await dose(farm_id, animal_id, ET, born + timedelta(days=89))
    if four_month:
        on = born + timedelta(days=122)
        for name in FOUR_MONTH:
            await dose(farm_id, animal_id, name, on)
        await dose(farm_id, animal_id, "FMD", on + timedelta(days=28))
    return animal_id


async def test_kids_fmd_ppr_and_goat_pox_steps_come_from_the_10th_in_worm_months(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T12 (Q6, H08-GAP): in February the ET steps come on the 1st; the
    4-month, FMD booster and second-dose rounds only from the 10th, due and
    snapshotted that day. July's 4-month round comes on the 1st and
    August's on the 10th (A kids keep their July-August doses)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    et_kid = await _kid_with_courses(client, headers, farm_id, "ET2", D(2026, 12, 1), et=False)
    four = await _kid_with_courses(client, headers, farm_id, "FOUR", D(2026, 10, 1))
    fmd_booster = await _kid_with_courses(client, headers, farm_id, "FMDB", D(2026, 9, 5))
    await dose(farm_id, fmd_booster, "FMD", D(2027, 1, 10))
    for name in ("PPR", "Goat Pox"):
        await dose(farm_id, fmd_booster, name, D(2027, 1, 10))
    second = await _kid_with_courses(
        client, headers, farm_id, "SECOND", D(2026, 7, 5), four_month=True
    )
    for day in (D(2027, 2, 1), D(2027, 2, 9)):
        await sweep(monkeypatch, farm_id, day)
        assert await targets(await young_round(farm_id, FIRST_DOSE, [ET], D(2027, 2, 1))) == {
            et_kid
        }
        for key, components in (
            (FIRST_DOSE, FOUR_MONTH),
            (BOOSTER, ["FMD"]),
            (SECOND_DOSE, JUVENILE),
        ):
            assert await young_round(farm_id, key, components, D(2027, 2, 1)) is None
    await sweep(monkeypatch, farm_id, D(2027, 2, 10))
    for key, components, member in (
        (FIRST_DOSE, FOUR_MONTH, four),
        (BOOSTER, ["FMD"], fmd_booster),
        (SECOND_DOSE, JUVENILE, second),
    ):
        task = await young_round(farm_id, key, components, D(2027, 2, 1))
        assert task is not None, (key, components)
        assert task.due_date == D(2027, 2, 10)
        assert member in await targets(task)
    july = await _kid_with_courses(client, headers, farm_id, "JULY", D(2027, 3, 1))
    august = await _kid_with_courses(client, headers, farm_id, "AUG", D(2027, 4, 5))
    await sweep(monkeypatch, farm_id, D(2027, 7, 1))
    july_round = await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 7, 1))
    assert july_round is not None and july in await targets(july_round)
    await sweep(monkeypatch, farm_id, D(2027, 8, 1))
    assert await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 8, 1)) is None
    await sweep(monkeypatch, farm_id, D(2027, 8, 10))
    august_round = await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 8, 1))
    assert august_round is not None and august in await targets(august_round)
    assert august_round.due_date == D(2027, 8, 10)


# ---------------------------------------------------------------------------
# T13, T14, T15, T56: the juvenile second dose
# ---------------------------------------------------------------------------
async def test_the_second_dose_round_asks_a_young_first_dose_at_seven_months(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T13: a kid (DOB 5 Sep 2026) first given PPR and Goat Pox on 5 Jan 2027
    (4 months) is listed by April's second-dose round (7 months on 5 April);
    a dose on 2 April credits it and May does not list it. A kid first dosed
    at 6.5 months, and one with a dose at 6 months or older, are never
    listed."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    young = await _kid_with_courses(client, headers, farm_id, "YOUNG", D(2026, 9, 5))
    late = await _kid_with_courses(client, headers, farm_id, "LATE", D(2026, 9, 5))
    again = await _kid_with_courses(client, headers, farm_id, "AGAIN", D(2026, 9, 5))
    for name in JUVENILE:
        await dose(farm_id, young, name, D(2027, 1, 5))
        await dose(farm_id, late, name, D(2027, 3, 20))
        await dose(farm_id, again, name, D(2027, 1, 5))
        await dose(farm_id, again, name, D(2027, 3, 10))
    for animal_id in (young, late, again):
        await dose(farm_id, animal_id, "FMD", D(2027, 1, 5))
        await dose(farm_id, animal_id, "FMD", D(2027, 2, 2))
    await sweep(monkeypatch, farm_id, D(2027, 4, 1))
    april = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 4, 1))
    assert april is not None
    assert april.title.startswith("Kids' second PPR and goat pox at 7 months (April 2027)")
    assert april.title_args["age_months"] == 7
    assert await targets(april) == {young}
    assert await coverage(april) == {}
    given = {name: await dose(farm_id, young, name, D(2027, 4, 2)) for name in JUVENILE}
    await credit(farm_id, [young], D(2027, 4, 2))
    assert await coverage(april) == {(young, name): given[name] for name in JUVENILE}
    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    assert young not in await targets(
        await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 5, 1))
    )


async def test_no_second_dose_round_from_june_to_september(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T14 (Q6, Q17): a doeling (DOB 20 Nov 2026) first dosed on 22 Mar 2027
    turns 7 months on 20 June: no second-dose round in June to September or
    on 1 October; October's round, from the 10th, lists her. In May, next
    month's round would not take her (June has none)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    doeling = await goat(client, headers, "JUNE7", sex="F", born=D(2026, 11, 20))
    await dose(farm_id, doeling, ET, D(2027, 1, 21))
    await dose(farm_id, doeling, ET, D(2027, 2, 18))
    for name in FOUR_MONTH:
        await dose(farm_id, doeling, name, D(2027, 3, 22))
    await dose(farm_id, doeling, "FMD", D(2027, 4, 19))
    for day in (
        D(2027, 6, 10),
        D(2027, 7, 1),
        D(2027, 8, 10),
        D(2027, 9, 1),
        D(2027, 10, 1),
    ):
        await sweep(monkeypatch, farm_id, day)
        assert await young_round(farm_id, SECOND_DOSE, JUVENILE, day.replace(day=1)) is None, day
    await sweep(monkeypatch, farm_id, D(2027, 10, 10))
    october = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 10, 1))
    assert october is not None and october.due_date == D(2027, 10, 10)
    assert doeling in await targets(october)
    async with get_sessionmaker()() as db:
        course = await with_early_courses(db, farm_id, await load_course(db))
        (step,) = [step for step in course_steps(course) if step.kind == "second_dose"]
        ppr = step.programmes[0]
        takes = (
            await db.execute(
                select(Animal.id).where(
                    Animal.id == doeling, next_month_round_takes(step, ppr, D(2027, 5, 15))
                )
            )
        ).scalar_one_or_none()
    assert takes is None


async def test_a_second_live_dose_waits_28_days_after_the_last(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T56 (R35): a kid (DOB 8 Apr 2027) first dosed on 7 Oct 2027 (6 months
    less a day) turns 7 months on 8 November: November's round would come
    25 days after the live dose, so December's lists it; the mirror says so
    on 1 November."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    kid = await _kid_with_courses(client, headers, farm_id, "GAP28", D(2027, 4, 8))
    for name in FOUR_MONTH:
        await dose(farm_id, kid, name, D(2027, 10, 7))
    await dose(farm_id, kid, "FMD", D(2027, 11, 4))
    await sweep(monkeypatch, farm_id, D(2027, 11, 1))
    assert kid not in await targets(
        await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 11, 1))
    )
    async with get_sessionmaker()() as db:
        course = await with_early_courses(db, farm_id, await load_course(db))
        (step,) = [step for step in course_steps(course) if step.kind == "second_dose"]
        takes = (
            await db.execute(
                select(Animal.id).where(
                    Animal.id == kid,
                    next_month_round_takes(step, step.programmes[0], D(2027, 11, 1)),
                )
            )
        ).scalar_one_or_none()
    assert takes == kid
    await sweep(monkeypatch, farm_id, D(2027, 12, 1))
    december = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 12, 1))
    assert kid in await targets(december)


async def test_market_ready_males_skip_the_second_dose_unless_kept_for_bakrid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T15 (Q6, Q17, CAL-BAKRID E): October 2027's second-dose round leaves
    out a market-ready male (MALE_KIDS, 10 months, 26 kg, not kept) and
    lists the same kid at 20 kg. On 1 April 2027 a 2027-lot male (DOB 1 Apr
    2026, 26 kg) is in the festival hold's lot, so the round lists him."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    heavy = await _kid_with_courses(client, headers, farm_id, "HEAVY", D(2026, 11, 20))
    light = await _kid_with_courses(client, headers, farm_id, "LIGHT", D(2026, 11, 20))
    for animal_id in (heavy, light):
        for name in FOUR_MONTH:
            await dose(farm_id, animal_id, name, D(2027, 3, 20))
        await dose(farm_id, animal_id, "FMD", D(2027, 4, 18))
    await hrd.weigh(farm_id, heavy, D(2027, 9, 20), 26.0)
    await hrd.weigh(farm_id, light, D(2027, 9, 20), 20.0)
    lot = await _kid_with_courses(client, headers, farm_id, "LOT", D(2026, 4, 1))
    for name in FOUR_MONTH:
        await dose(farm_id, lot, name, D(2026, 8, 1))
    await dose(farm_id, lot, "FMD", D(2026, 8, 29))
    await hrd.weigh(farm_id, lot, D(2027, 3, 1), 26.0)
    await sweep(monkeypatch, farm_id, D(2027, 4, 1))
    april = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 4, 1))
    assert lot in await targets(april)
    await close(april)
    await sweep(monkeypatch, farm_id, D(2027, 10, 10))
    october = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 10, 1))
    listed = await targets(october)
    assert light in listed and heavy not in listed


# ---------------------------------------------------------------------------
# T16, T61: a kid listed for an ET step this month gets its FMD next month
# ---------------------------------------------------------------------------
async def test_a_kid_on_an_et_list_gets_ppr_and_pox_now_and_fmd_next_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T16 (Q6): a kid (DOB 25 Nov 2026) newly due its 4-month vaccines in
    April with its ET booster on April's ET list: April's 4-month round
    defers its FMD to 1 May (FMD_CLOSTRIDIAL_SPACING, month_listed) and
    still asks its PPR and Goat Pox; given those and the ET booster in
    April, May's 4-month round asks its FMD only. T61: a doeling in her last
    catch-up month (DOB 20 Apr 2026) is held the same way, and her FMD is
    owed from 1 May."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    kid = await goat(client, headers, "SPACE", sex="M", born=D(2026, 11, 25))
    last = await goat(client, headers, "LAST", sex="F", born=D(2026, 4, 20))
    await dose(farm_id, kid, ET, D(2027, 3, 10))
    await dose(farm_id, last, ET, D(2027, 3, 10))
    await sweep(monkeypatch, farm_id, D(2027, 4, 1))
    april = await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 4, 1))
    assert april is not None and {kid, last} <= await targets(april)
    rows = await deferrals(april)
    for animal_id in (kid, last):
        row = rows[(animal_id, "FMD")]
        assert row.reason == DeferralReason.FMD_CLOSTRIDIAL_SPACING.value
        assert row.give_from == D(2027, 5, 1)
        assert row.detail["variant"] == "month_listed"
        assert (animal_id, "PPR") not in rows and (animal_id, "Goat Pox") not in rows
    assert kid in await targets(await young_round(farm_id, BOOSTER, [ET], D(2027, 4, 1)))
    for name in ("PPR", "Goat Pox"):
        await dose(farm_id, kid, name, D(2027, 4, 2))
        await dose(farm_id, last, name, D(2027, 4, 2))
    await dose(farm_id, kid, ET, D(2027, 4, 2))
    await dose(farm_id, last, ET, D(2027, 4, 2))
    await credit(farm_id, [kid, last], D(2027, 4, 2))
    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    may = await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 5, 1))
    assert may is not None and kid in await targets(may) and last not in await targets(may)
    covered = await coverage(may)
    assert (kid, "PPR") in covered and (kid, "Goat Pox") in covered
    assert (kid, "FMD") not in covered and (kid, "FMD") not in await deferrals(may)
    owed = await hrd.owed_on(farm_id, D(2027, 5, 1))
    assert owed.get(("FMD",)) == [last], owed


# ---------------------------------------------------------------------------
# The owed second dose waits out June to September
# ---------------------------------------------------------------------------
async def test_an_owed_second_dose_is_not_listed_in_june(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid on May's second-dose round left out by a 'Not fit' deferral owed
    from 3 June is not on the 15 June owed list (JUVENILE_SECOND_DOSE_SEASON:
    owed from 10 October); October's second-dose round lists him again."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    kid = await _kid_with_courses(client, headers, farm_id, "MAYKID", D(2026, 10, 5))
    for name in FOUR_MONTH:
        await dose(farm_id, kid, name, D(2027, 2, 5))
    await dose(farm_id, kid, "FMD", D(2027, 3, 5))
    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    may = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 5, 1))
    assert may is not None and kid in await targets(may)
    for name in JUVENILE:
        await hrd.defer(farm_id, may.id, kid, name, D(2027, 5, 20), D(2027, 6, 3))
    await sweep(monkeypatch, farm_id, D(2027, 6, 15))
    owed = await hrd.owed_on(farm_id, D(2027, 6, 15))
    assert all(kid not in listed for listed in owed.values()), owed
    await sweep(monkeypatch, farm_id, D(2027, 10, 10))
    october = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 10, 1))
    assert kid in await targets(october)


async def test_the_second_dose_round_is_a_kids_list_for_the_deferral_rule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T43 (REQ-25): the one deferral rule judges the second-dose round as a
    kids' list: a doeling served 20 days before November's round is left
    out of goat pox (she may be in kid) and of PPR (early pregnancy)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    buck = await goat(
        client, headers, "B1", sex="M", born=D(2023, 1, 1), bucket=Bucket.BREEDING.value
    )
    doeling = await _kid_with_courses(client, headers, farm_id, "SERVED", D(2027, 4, 2), sex="F")
    for name in FOUR_MONTH:
        await dose(farm_id, doeling, name, D(2027, 8, 2))
    await dose(farm_id, doeling, "FMD", D(2027, 8, 30))
    await hrd.service(farm_id, doeling, D(2027, 10, 12), outcome="PENDING", buck_id=buck)
    await sweep(monkeypatch, farm_id, D(2027, 11, 1))
    november = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 11, 1))
    assert november is not None and doeling in await targets(november)
    rows = await deferrals(november)
    assert rows[(doeling, "Goat Pox")].reason in (
        DeferralReason.EARLY_PREGNANCY.value,
        DeferralReason.LIVE_VACCINE_POSSIBLE_PREGNANCY.value,
    )
    assert rows[(doeling, "PPR")].reason == DeferralReason.EARLY_PREGNANCY.value


async def _task(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task
