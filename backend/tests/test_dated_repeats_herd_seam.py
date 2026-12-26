"""dated-repeats-and-young-stock-guards: the herd credit's seam (hfu-08's
dated_repeat_credited; plan REQ-16, design N).

The booster and repeat round asks a completed FMD or ET course's dated repeat
on its date, so a whole-herd round snapshotted on S credits the course's
latest dose while that date is more than 28 days after S: a vet's date on FMD
or ET, or for ET a stored farm-protocol date as the one rule derives it (a 1st).
An unstamped (derived) protocol date never relaxes the credit; a protocol date
is never a booster date; a Qurbani lot male's FMD date inside his Bakrid's FMD
hold keeps hfu-08's floor (the last herd FMD round before the hold gives it).
The SQL twins (precredit_recent_coverage, credited_dose_ids) and the pure twin
(herd_window_credit) decide every row alike, and the seam reads no pen.
"""

from __future__ import annotations

from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, HealthRound, Task, VaccineTemplate
from app.services.health import (
    ET_FINISHER_NEXT_DUE_AUTHORITY,
    ET_GROWER_NEXT_DUE_AUTHORITY,
    load_dated_repeat_inputs,
    load_dose_evidence,
)
from app.services.health_rounds import (
    credited_dose_ids,
    fmd_hold_festivals,
    fmd_hold_span,
    herd_window_credit,
    round_cohort_for_task,
)

from . import herd_round_deferrals_helpers as hrd
from .dated_repeats_helpers import BOOSTER, ET, coverage, dose, farm, goat, targets, young_round
from .test_cadence import herd_rounds

D = date


async def _herd_round(farm_id: int, key: str) -> Task:
    (task,) = await herd_rounds(farm_id, key)
    return task


async def _twins(
    farm_id: int, task: Task, template_name: str, animals: dict[str, int], day: date
) -> dict[str, tuple[bool, bool, bool]]:
    """Per row: (precredit's coverage, the pure herd_window_credit, the void
    path's credited_dose_ids), each 'the latest dose is credited'."""
    covered = await coverage(task)
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == template_name))
        ).scalar_one()
        ids = sorted(animals.values())
        evidence = await load_dose_evidence(db, farm_id, ids, [template], upto=day)
        inputs = await load_dated_repeat_inputs(db, farm_id, animal_ids=ids)
        dobs = {
            row.id: row.effective_dob
            for row in (await db.execute(select(Animal).where(Animal.id.in_(ids)))).scalars()
        }
        spans: dict[int, list[tuple[date, date]]] = {}
        if template_name == "FMD":
            lot = set(
                (
                    await db.execute(
                        select(Animal.id).where(Animal.id.in_(ids), Animal.tag_number.like("LOT-%"))
                    )
                ).scalars()
            )
            for festival in fmd_hold_festivals(day, date(day.year + 1, 12, 31)):
                for animal_id in lot:
                    spans.setdefault(animal_id, []).append(fmd_hold_span(festival))
        round_ = await db.get(HealthRound, task.id)
        task_row = await db.get(Task, task.id)
        assert round_ is not None and task_row is not None
        cohort = await round_cohort_for_task(db, task_row)
        latest = {
            animal_id: max(
                (
                    row
                    for row in (
                        await db.execute(
                            select(HealthEvent).where(
                                HealthEvent.animal_id == animal_id,
                                HealthEvent.schedule_template_id == template.id,
                                HealthEvent.date <= day,
                            )
                        )
                    ).scalars()
                ),
                key=lambda row: (row.date, row.id),
            ).id
            for animal_id in ids
        }
        void_path = await credited_dose_ids(
            db, cohort, round_, "VACCINE", template_name, day, sorted(latest.values())
        )
        result: dict[str, tuple[bool, bool, bool]] = {}
        for label, animal_id in animals.items():
            found = evidence.get(animal_id, {}).get(template.id)
            pure = herd_window_credit(
                template,
                found,
                day,
                dob=dobs[animal_id],
                dated_repeat=inputs.repeat_of(template_name, animal_id, day),
                fmd_hold_spans=spans.get(animal_id, ()),
            )
            result[label] = (
                (animal_id, template_name) in covered,
                pure is not None,
                latest[animal_id] in void_path,
            )
        return result


# ---------------------------------------------------------------------------
# T17: every row, both twins, at the 1 May 2027 herd ET round
# ---------------------------------------------------------------------------
async def test_the_herd_et_round_credits_a_dated_repeat_only_when_its_round_asks_it_later(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T17 (S = 1 May 2027, ET's next herd round 1 May 2028: hfu-08's floor
    is 3 Apr 2028, so before this fix no dated repeat this year was credited).
    Young females in FOUNDATION:

    * a vet's date 30 May (S + 29) is credited, 29 May (S + 28) is not;
    * a stored protocol date of 1 June (its June booster and repeat round
      asks it) is credited, one of 1 May is not;
    * the same course with no stored date (derived 1 June) keeps the plain
      reach: not credited;
    * a protocol authority typed on a lone first dose is never its booster
      date: the booster (20 Mar + 28 days) is past, so the round asks;
    * the round's own dose, and a dose reaching the next herd round, are
      credited.

    Precredit, the pure twin and the void path's twin agree on every row."""
    hrd.no_other_herd_rounds(monkeypatch, keep={"_ensure_calendar_rounds"})
    headers, farm_id = await farm(client)
    born = D(2025, 1, 1)

    async def doe(tag: str) -> int:
        return await goat(client, headers, tag, sex="F", born=born, bucket="FOUNDATION")

    rows = {
        label: await doe(label)
        for label in (
            "VET-29",
            "VET-28",
            "STAMP-JUN",
            "STAMP-MAY",
            "PLAIN",
            "LONE-STAMP",
            "OWN",
            "REACHING",
        )
    }
    await dose(farm_id, rows["VET-29"], ET, D(2026, 11, 1))
    await dose(farm_id, rows["VET-29"], ET, D(2027, 3, 1), next_due=D(2027, 5, 30))
    await dose(farm_id, rows["VET-28"], ET, D(2026, 11, 1))
    await dose(farm_id, rows["VET-28"], ET, D(2027, 3, 1), next_due=D(2027, 5, 29))
    await dose(farm_id, rows["STAMP-JUN"], ET, D(2026, 11, 1))
    await dose(
        farm_id,
        rows["STAMP-JUN"],
        ET,
        D(2027, 2, 10),
        next_due=D(2027, 6, 1),
        authority=ET_GROWER_NEXT_DUE_AUTHORITY,
    )
    await dose(farm_id, rows["STAMP-MAY"], ET, D(2026, 10, 1))
    await dose(
        farm_id,
        rows["STAMP-MAY"],
        ET,
        D(2027, 1, 5),
        next_due=D(2027, 5, 1),
        authority=ET_GROWER_NEXT_DUE_AUTHORITY,
    )
    await dose(farm_id, rows["PLAIN"], ET, D(2026, 11, 1))
    await dose(farm_id, rows["PLAIN"], ET, D(2027, 2, 10))
    await dose(
        farm_id,
        rows["LONE-STAMP"],
        ET,
        D(2027, 3, 20),
        next_due=D(2027, 7, 1),
        authority=ET_GROWER_NEXT_DUE_AUTHORITY,
    )
    await dose(farm_id, rows["OWN"], ET, D(2026, 11, 1))
    await dose(farm_id, rows["OWN"], ET, D(2027, 5, 1))
    await dose(farm_id, rows["REACHING"], ET, D(2026, 11, 1))
    await dose(farm_id, rows["REACHING"], ET, D(2027, 4, 10))

    async with get_sessionmaker()() as db:
        inputs = await load_dated_repeat_inputs(db, farm_id)
    stamped_june = inputs.repeat_of(ET, rows["STAMP-JUN"], D(2027, 5, 1))
    plain = inputs.repeat_of(ET, rows["PLAIN"], D(2027, 5, 1))
    assert stamped_june is not None and (stamped_june.due, stamped_june.stamped) == (
        D(2027, 6, 1),
        True,
    )
    assert plain is not None and (plain.due, plain.stamped) == (D(2027, 6, 1), False)

    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    may = await _herd_round(farm_id, "et_hs_premonsoon_round")
    assert set(rows.values()) <= await targets(may)
    decided = await _twins(farm_id, may, ET, rows, D(2027, 5, 1))
    expected = {
        "VET-29": True,
        "VET-28": False,
        "STAMP-JUN": True,
        "STAMP-MAY": False,
        "PLAIN": False,
        "LONE-STAMP": False,
        "OWN": True,
        "REACHING": True,
    }
    assert decided == {label: (value, value, value) for label, value in expected.items()}


# ---------------------------------------------------------------------------
# T17 (FMD), R16: a Qurbani lot male's FMD date inside the FMD hold
# ---------------------------------------------------------------------------
async def test_a_lot_males_fmd_date_inside_the_hold_keeps_the_floor(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R16 (Bakrid 17 May 2027: no FMD from 18 March to 23 May). At the
    1 Mar 2027 herd FMD round, a vet's FMD date of 10 April (S + 40) is
    credited for a young female (her April booster and repeat round asks it),
    but not for a Qurbani lot male (12-24 months on Bakrid, male kids' pen,
    not kept): no round may give him FMD on that date, so the March round,
    his last before the hold, asks it. Every twin agrees."""
    hrd.no_other_herd_rounds(monkeypatch, keep={"_ensure_calendar_rounds"})
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot = await goat(client, headers, "LOT-M", sex="M", born=D(2026, 3, 1))
    doe = await goat(client, headers, "DOE-F", sex="F", born=D(2025, 1, 1), bucket="FOUNDATION")
    for animal_id in (lot, doe):
        await dose(farm_id, animal_id, "FMD", D(2026, 7, 1))
        await dose(farm_id, animal_id, "FMD", D(2026, 10, 1), next_due=D(2027, 4, 10))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 1))
    march = await _herd_round(farm_id, "fmd_vaccination_round")
    assert {lot, doe} <= await targets(march)
    decided = await _twins(farm_id, march, "FMD", {"LOT-M": lot, "DOE-F": doe}, D(2027, 3, 1))
    assert decided == {"LOT-M": (False, False, False), "DOE-F": (True, True, True)}


# ---------------------------------------------------------------------------
# T40: credited at S, moved before D: the stamped date is still asked
# ---------------------------------------------------------------------------
async def test_a_credited_protocol_date_is_asked_after_the_animal_leaves_its_group(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T40. A meat male (DOB 1 Aug 2026, not of Qurbani age) whose latest ET
    dose of 10 Feb 2027 is stamped 1 June: the 1 May 2027 herd ET round
    credits it (1 June > S + 28). Moved to BREEDING on 20 May, he is still
    asked on 1 June by the ET booster and repeat round (a stamp is asked once
    in any pen, owner sign-off R20); his June dose, given in BREEDING, gets
    no protocol date. Before this fix the May round dosed him and nothing
    asked on 1 June."""
    hrd.no_other_herd_rounds(
        monkeypatch, keep={"_ensure_calendar_rounds", "_ensure_young_stock_rounds"}
    )
    headers, farm_id = await farm(client)
    male = await goat(client, headers, "FIN-M", sex="M", born=D(2026, 8, 1))
    await dose(farm_id, male, ET, D(2026, 10, 1))
    await dose(farm_id, male, ET, D(2026, 11, 1))
    await dose(
        farm_id,
        male,
        ET,
        D(2027, 2, 10),
        next_due=D(2027, 6, 1),
        authority=ET_FINISHER_NEXT_DUE_AUTHORITY,
    )
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    may = await _herd_round(farm_id, "et_hs_premonsoon_round")
    assert male in await targets(may)
    assert (male, ET) in await coverage(may)
    await hrd.set_bucket(male, "BREEDING", moved_on=D(2027, 5, 20))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 6, 1))
    june = await young_round(farm_id, BOOSTER, [ET], D(2027, 6, 1))
    assert june is not None and male in await targets(june)
    hrd.pin_routes(monkeypatch, D(2027, 6, 2))
    response = await hrd.post_vaccine_answering(
        client,
        headers,
        {
            "scope": "animal",
            "animal_id": male,
            "type": "VACCINE",
            "disease_target": ET,
            "schedule_template_name": ET,
            "date": "2027-06-02",
        },
        given_anyway={},
    )
    assert response.status_code == 201, response.text
    (event,) = response.json()
    assert (event["next_due_date"], event["next_due_authority"]) == (None, None)
    assert (male, ET) in await coverage(june)
