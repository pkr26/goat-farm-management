"""kidding-litter-and-colostrum, the repair after verification round 1.

The owner's research register of 18 December 2026 decides each value
(LITTER-CHECKS, Q6, Q4 and H06-PARTIAL); each test names its row of the
approved repair plan's test matrix (R2-*):

* The coccidiosis problem window judges the litter itself (R2-PW): its age
  on the judging day (toltrazuril only up to 6 weeks old), its own
  confirmation (a case litter keeps the sample rule, its kids were treated
  with the pen, unless they were under 3 weeks old, the pen treatment's
  floor, on the day it was confirmed) and the other litters' confirmations.
  The flagged title is per kid ("toltrazuril 20 mg/kg once, kids to 6
  weeks/20 kg not yet treated") and names amprolium for a scouring kid given
  no toltrazuril (register LITTER-CHECKS: "toltrazuril to 6 weeks/20 kg,
  else amprolium", for the window's remaining litters).
* A kid without colostral ET protection has its first ET dose below the
  valid window, or a copy of it less than 14 days later, stored with its
  booster dated 28 days on, however it is recorded (R2-ET): its own duty,
  its own page, a pen record, after a skip, a Tetanus-linked "ET + TT". So
  its early course (register Q6: ET at 7 days, a dated booster 28 days
  later, no 2-month ET step) never depends on how the record was linked,
  and the quarantine booster duty follows every such dose but never asks a
  booster already given.
* A dam's "ET + TT after kidding" answered by an ET-only dose leaves her a
  "Tetanus (TT) after kidding" (R2-DAM; H06-PARTIAL: "the missing one
  becomes a follow-up"), unless her tetanus was BOOSTED at kidding or she
  has had tetanus since.
* A void of a kid's early ET dose skips or re-points its quarantine booster
  and, with "ask again", gives the kid its 7-day ET duty back (R2-VOID);
  never AGE for a kid that is owed the dose now.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Mapping
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text

from app.api.health import QUARANTINE_PEN_VACCINE_DETAIL
from app.db import get_sessionmaker
from app.models import (
    Animal,
    HealthEvent,
    KiddingRecord,
    Task,
    Transaction,
    User,
    VaccineTemplate,
)
from app.services.health import (
    DATED_REPEAT_MIN_DAYS,
    ET_GROWER_NEXT_DUE_AUTHORITY,
    KID_EARLY_ET_BOOSTER_KEY,
    KID_EARLY_ET_KEY,
    KID_EARLY_ET_NEXT_DUE_AUTHORITY,
    POST_KIDDING_ET_TT_KEY,
    POST_KIDDING_TT_KEY,
    counted_schedule_doses,
    et_dam_protection,
    first_day_on_or_after,
    load_dose_evidence,
    record_programmes,
    vaccination_schedule_for_animal,
)
from app.services.kidding import (
    KID_EARLY_ET_BOOSTER_DAYS,
    coccidiosis_check_title,
    set_litter_coccidiosis,
)
from app.services.vaccine_course import (
    merge_near_duplicates,
    next_vaccination_session,
    valid_dose_from,
)
from app.utils import add_months

from .business_day import pin_business_day
from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import post_vaccine_answering
from .test_cadence import age_farm_creation, run_ensure
from .test_hfu_08_independent import BOOSTER_KEY, FIRST_DOSE_KEY, MONTHS, month_round_targets
from .test_kidding_litter_and_colostrum import (
    _english_catalog,
    duty_of,
    kid_on,
    kids_of,
    pending_duties,
    pregnancy_bred_on,
    quarantine_litter,
    record_dose,
)
from .test_kidding_litter_and_colostrum_independent import (
    confirm_coccidiosis,
    day_28_check,
    litter_on,
    task_by_id,
)
from .test_young_stock_course import record_round_component, seed_dose
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
PRE_KIDDING = "ET + TT pre-kidding"
# The farm's ET + TT vial, recorded with no schedule name (register H06-PARTIAL:
# an ET + TT vial for every ET dose).
VIAL: dict[str, Any] = {
    "disease_target": "Enterotoxaemia (ET) + Tetanus (TT)",
    "product_name": "Raksha ET + TT",
}
ET_ONLY: dict[str, Any] = {
    "disease_target": ET,
    "product_name": "Raksha ET",
    "schedule_template_name": ET,
}
TT_ONLY: dict[str, Any] = {
    "disease_target": TT,
    "product_name": "Tetanus toxoid",
    "schedule_template_name": TT,
}
KIDDING_DAY = date(2027, 2, 20)
DAY_7 = KIDDING_DAY + timedelta(days=7)
APRIL = date(2027, 4, 1)
MAY = date(2027, 5, 1)
JUNE = date(2027, 6, 1)
JUDGING_DAY = date(2027, 6, 30)
BOUGHT = date(2027, 2, 1)
BOOSTER_VOIDED_REASON = "Its first ET dose was voided"
# The register's per-kid wording of the problem window's toltrazuril.
PER_KID_PHRASES = (
    "toltrazuril 20 mg/kg once",
    "kids to 6 weeks/20 kg",
    "not yet treated",
    "pooled dung",
    "amprolium if no toltrazuril",
)
FLAGGED_SUFFIX = (
    "'s litter at 4 weeks — problem window: toltrazuril 20 mg/kg once, kids to 6 weeks/20 kg "
    "not yet treated; pooled dung; scours: fluids, amprolium if no toltrazuril"
)


def iso(day: date) -> str:
    return day.isoformat()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def swept_farm(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    day: date = KIDDING_DAY,
    email: str = "owner@farm.in",
) -> tuple[Headers, int]:
    """A farm created long ago (its rounds may reach back), on ``day``."""
    pin_business_day(monkeypatch, day)
    headers = await owner_with_farm(client, email, f"Farm of {email}")
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    return headers, farm_id


async def litter(
    client: httpx.AsyncClient,
    headers: Headers,
    farm_id: int,
    tag: str,
    *,
    kids: list[dict[str, Any]] | None = None,
    kidded: date = KIDDING_DAY,
    boosted_dam: bool = False,
) -> tuple[int, JsonObject, JsonObject]:
    """A doe (unvaccinated, or BOOSTED by ET at -200 days and her pre-kidding
    ET + TT at -30) kids on ``kidded``: (doe id, breeding record, kidding)."""
    doe, br = await pregnancy_bred_on(client, headers, tag, kidded - timedelta(days=150))
    if boosted_dam:
        await seed_dose(farm_id, doe, ET, kidded - timedelta(days=200))
        await seed_dose(farm_id, doe, PRE_KIDDING, kidded - timedelta(days=30))
    kidding = await kid_on(
        client, headers, json_int(br["id"]), kidded, kids if kids is not None else [{"sex": "F"}]
    )
    return doe, br, kidding


async def unprotected_kid(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, tag: str
) -> tuple[int, int, Task]:
    """An unvaccinated doe's one kid born on KIDDING_DAY: (doe, kid, its
    early-ET duty)."""
    doe, _br, kidding = await litter(client, headers, farm_id, tag)
    (kid,) = await kids_of(kidding)
    assert kid["colostral_et_protected"] is False
    kid_id = json_int(kid["animal_id"])
    return doe, kid_id, await duty_of(farm_id, KID_EARLY_ET_KEY, kid_id)


async def schedule_row(animal_id: int, programme: str = ET) -> dict[str, Any]:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        (row,) = [
            row
            for row in await vaccination_schedule_for_animal(db, animal)
            if row["template"].name == programme
        ]
        return dict(row)


async def stored(event_id: object) -> HealthEvent:
    async with get_sessionmaker()() as db:
        event = await db.get(HealthEvent, json_int(event_id))
        assert event is not None
        return event


async def template_id(name: str) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(select(VaccineTemplate.id).where(VaccineTemplate.name == name))
            ).scalar_one()
        )


async def programmes_of(event_id: object) -> set[str]:
    async with get_sessionmaker()() as db:
        event = await db.get(HealthEvent, json_int(event_id))
        assert event is not None
        templates = list((await db.execute(select(VaccineTemplate))).scalars())
        return set(record_programmes(event, templates))


async def owner_id(email: str = "owner@farm.in") -> int:
    async with get_sessionmaker()() as db:
        return int((await db.execute(select(User.id).where(User.email == email))).scalar_one())


async def et_course(farm_id: int, animal_id: int) -> tuple[int, int]:
    """(ET doses the kid's schedule counts, the doses they make once doses
    under 14 days apart merge): (2, 2) is a boosted course."""
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        et = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == ET))
        ).scalar_one()
        evidence = (
            await load_dose_evidence(db, farm_id, [animal_id], [et], upto=date(2030, 1, 1))
        ).get(animal_id, {})
        protected = (await et_dam_protection(db, farm_id, [animal]))[animal_id]
        _ordered, counted = counted_schedule_doses(
            et, evidence.get(et.id), animal.effective_dob, dam_et_protected=protected
        )
        return len(counted), len(merge_near_duplicates(counted, lambda dose: dose.event_date))


async def pen_ids(client: httpx.AsyncClient, headers: Headers, bucket: str) -> list[int]:
    preview = await client.post(
        "/api/health/events/preview", json={"scope": "bucket", "bucket": bucket}, headers=headers
    )
    assert preview.status_code == 200, preview.text
    return [json_int(animal_id) for animal_id in preview.json()["target_animal_ids"]]


async def record_pen(
    client: httpx.AsyncClient,
    headers: Headers,
    bucket: str,
    on: date,
    *,
    given_anyway: Mapping[int, Collection[str]] | None = None,
    **fields: Any,
) -> httpx.Response:
    """An unlinked whole-pen VACCINE record of the reviewed pen.

    herd-round-deferrals-and-spacing repair 1 (RI9): a deferral refusal is
    answered only at a call that documents the goats and the reasons
    (``given_anyway``: the pen's dam kidded days ago, so her dose falls in
    her quiet period, QUIET_PERIOD); any other refusal fails the test."""
    ids = await pen_ids(client, headers, bucket)
    return await post_vaccine_answering(
        client,
        headers,
        {
            "scope": "bucket",
            "bucket": bucket,
            "type": "VACCINE",
            "date": iso(on),
            "expected_animal_ids": ids,
        }
        | fields,
        given_anyway=given_anyway or {},
    )


def by_animal(resp: httpx.Response) -> dict[int, JsonObject]:
    assert resp.status_code == 201, resp.text
    return {json_int(event["animal_id"]): event for event in json_objects(resp.json())}


def one_event(resp: httpx.Response) -> JsonObject:
    assert resp.status_code == 201, resp.text
    (event,) = json_objects(resp.json())
    return event


async def void(
    client: httpx.AsyncClient,
    headers: Headers,
    event_id: object,
    *,
    key: str,
    ask_again: bool = True,
) -> JsonObject:
    resp = await client.post(
        f"/api/health/events/{json_int(event_id)}/void",
        json={"reason": "Entered by mistake", "scope": "event", "ask_again": ask_again},
        headers=headers | {"Idempotency-Key": key},
    )
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def lines(body: JsonObject, key: str = "unasked") -> list[tuple[int, str, str]]:
    return [
        (json_int(line["animal_id"]), str(line["component"]), str(line["reason"]))
        for line in json_objects(body[key])
    ]


async def month_round(farm_id: int, title_key: str, components: list[str], anchor: date) -> Task:
    async with get_sessionmaker()() as db:
        (found,) = [
            task
            for task in (
                await db.execute(
                    select(Task).where(Task.farm_id == farm_id, Task.title_key == title_key)
                )
            ).scalars()
            if isinstance(task.title_args, dict)
            and task.title_args.get("components") == components
            and task.title_args.get("month") == MONTHS[anchor.month - 1]
            and str(task.title_args.get("year")) == str(anchor.year)
        ]
        return found


async def et_rounds(
    monkeypatch: pytest.MonkeyPatch, farm_id: int, animal_id: int, *anchors: date
) -> dict[date, tuple[bool, bool]]:
    """Per month: (the ET booster round lists the animal, the 2-month ET
    first-dose round lists it), after each month's sweep."""
    found: dict[date, tuple[bool, bool]] = {}
    for anchor in anchors:
        pin_business_day(monkeypatch, anchor)
        await run_ensure(farm_id)
        found[anchor] = (
            animal_id in await month_round_targets(farm_id, BOOSTER_KEY, [ET], anchor),
            animal_id in await month_round_targets(farm_id, FIRST_DOSE_KEY, [ET], anchor),
        )
    return found


async def flag_of(farm_id: int, litter_body: JsonObject) -> bool:
    """The litter's day-28 check is flagged, and its stored title says so."""
    check = await day_28_check(farm_id, litter_body)
    flagged = check.title_args.get("toltrazuril") is True
    assert check.title == coccidiosis_check_title(
        str(check.title_args["tag"]), toltrazuril=flagged
    ), check.title
    return flagged


async def flags_of(farm_id: int, litters: dict[str, JsonObject]) -> dict[str, bool]:
    return {name: await flag_of(farm_id, body) for name, body in litters.items()}


async def judge(farm_id: int, kidding_id: object, confirmed_on: date | None, on: date) -> int:
    """Record or withdraw a confirmation through the service: the number of
    pending day-28 checks it re-judged into the other rule."""
    async with get_sessionmaker()() as db:
        kidding = (
            await db.execute(
                select(KiddingRecord)
                .where(KiddingRecord.id == json_int(kidding_id))
                .with_for_update()
            )
        ).scalar_one()
        changed = await set_litter_coccidiosis(
            db, farm_id, kidding, confirmed_on, recorded_by_id=None, on=on
        )
        await db.commit()
        return changed


# ===========================================================================
# R2-PW: the coccidiosis problem window judges the litter itself
# ===========================================================================
async def test_r2_pw_01_the_confirmed_litters_own_check_keeps_the_sample_rule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reviewer p1. Litter P1, kidded 22 days ago, has coccidiosis confirmed
    today: every kid of 3 weeks to 6 months in its pen is treated now by the
    scours rule, so its own day-28 check, due in 6 days, keeps the sample
    rule and never asks a second course. Litter Q, kidded 10 days ago in the
    same window, gets the per-kid toltrazuril at its check."""
    day = pin_business_day(monkeypatch, JUDGING_DAY)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    p1 = await litter_on(client, headers, "R2-P1", day - timedelta(days=22))
    q = await litter_on(client, headers, "R2-Q", day - timedelta(days=10))
    resp = await confirm_coccidiosis(client, headers, p1["id"], day)
    assert resp.status_code == 200, resp.text
    own = await day_28_check(farm_id, p1)
    assert (own.status, own.due_date) == ("PENDING", day + timedelta(days=6))
    assert "toltrazuril" not in own.title_args
    assert own.title == coccidiosis_check_title("R2-P1", toltrazuril=False)
    other = await day_28_check(farm_id, q)
    assert other.title_args.get("toltrazuril") is True
    assert other.title == coccidiosis_check_title("R2-Q", toltrazuril=True)
    for phrase in PER_KID_PHRASES:
        assert phrase in other.title


async def test_r2_pw_02_each_confirmation_or_withdrawal_rejudges_every_litter_by_its_facts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three litters of one window, X (day D), Y (D+2) and Z (D+10), judged
    on D+24. X confirmed at 22 days old keeps the sample rule; Y and Z are
    flagged. Y confirmed too: Y back to the sample rule. X withdrawn: X is in
    Y's window with no case of its own and 24 days old, so flagged. Y
    withdrawn: no case is left. The refresh counts exactly the checks it
    flipped."""
    start = date(2027, 6, 1)
    day = pin_business_day(monkeypatch, start + timedelta(days=24))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    litters = {
        name: await litter_on(client, headers, f"R2-{name}", start + timedelta(days=offset))
        for name, offset in (("X", 0), ("Y", 2), ("Z", 10))
    }
    assert await flags_of(farm_id, litters) == {"X": False, "Y": False, "Z": False}
    steps: list[tuple[str, date | None, dict[str, bool], int]] = [
        ("X", start + timedelta(days=22), {"X": False, "Y": True, "Z": True}, 2),
        ("Y", start + timedelta(days=24), {"X": False, "Y": False, "Z": True}, 1),
        ("X", None, {"X": True, "Y": False, "Z": True}, 1),
        ("Y", None, {"X": False, "Y": False, "Z": False}, 2),
    ]
    for name, confirmed_on, expected, flips in steps:
        changed = await judge(farm_id, litters[name]["id"], confirmed_on, day)
        assert await flags_of(farm_id, litters) == expected, (name, confirmed_on)
        assert changed == flips, (name, confirmed_on)


async def test_r2_pw_03_a_litter_past_6_weeks_on_the_judging_day_keeps_the_sample_rule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The case litter C (kidded 25 days ago) is confirmed today. Toltrazuril
    is for kids up to 6 weeks old: A (42 days old) and P (5 days) are
    flagged; B (43 days) and OLD (67 days, 42 days before C, inside its
    window) keep the sample rule. C keeps it too: its case came at 25 days,
    so its kids were treated with the pen."""
    day = pin_business_day(monkeypatch, JUDGING_DAY)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    litters = {
        name: await litter_on(client, headers, f"R2-AG-{name}", day - timedelta(days=ago))
        for name, ago in (("C", 25), ("A", 42), ("B", 43), ("OLD", 67), ("P", 5))
    }
    resp = await confirm_coccidiosis(client, headers, litters["C"]["id"], day)
    assert resp.status_code == 200, resp.text
    assert await flags_of(farm_id, litters) == {
        "C": False,
        "A": True,
        "B": False,
        "OLD": False,
        "P": True,
    }


async def test_r2_pw_04_a_late_recorded_kidding_is_judged_by_its_age_on_the_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a case confirmed, a kidding recorded late (dated 43 days ago,
    inside the case's window) gets the sample rule: its kids are past 6
    weeks. One dated 10 days ago gets the per-kid toltrazuril, in a title
    that fits its column."""
    day = pin_business_day(monkeypatch, JUDGING_DAY)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    case = await litter_on(client, headers, "R2-LT-C", day - timedelta(days=25))
    resp = await confirm_coccidiosis(client, headers, case["id"], day)
    assert resp.status_code == 200, resp.text
    late = await litter_on(client, headers, "R2-LT-LATE", day - timedelta(days=43))
    fresh = await litter_on(client, headers, "R2-LT-NEW", day - timedelta(days=10))
    assert await flag_of(farm_id, late) is False
    assert await flag_of(farm_id, fresh) is True
    check = await day_28_check(farm_id, fresh)
    assert len(check.title) <= 200
    for phrase in PER_KID_PHRASES:
        assert phrase in check.title


def test_r2_pw_05_the_flagged_title_is_per_kid_and_fits_its_column() -> None:
    """The flagged day-28 title names the register's per-kid rule
    (toltrazuril 20 mg/kg once to each kid up to 6 weeks and 20 kg not yet
    treated; amprolium for a scouring kid given no toltrazuril). Its fixed
    suffix leaves 16 characters for the tag; both day-28 titles fit 200
    characters with a 50-character tag; the English catalog says what the
    server stores."""
    from app.services.kidding import (
        TOLTRAZURIL_MAX_AGE_DAYS,
        TOLTRAZURIL_MAX_WEIGHT_KG,
        post_kidding_tt_title,
    )

    assert (TOLTRAZURIL_MAX_AGE_DAYS, TOLTRAZURIL_MAX_WEIGHT_KG) == (42, 20)
    prefix = "Kid coccidiosis check: "
    tag16 = "G" * 16
    flagged = coccidiosis_check_title(tag16, toltrazuril=True)
    assert flagged == f"{prefix}{tag16}{FLAGGED_SUFFIX}"
    assert len(FLAGGED_SUFFIX) == 161
    for phrase in PER_KID_PHRASES:
        assert phrase in flagged
    for tag in (tag16, "L" * 50):
        for toltrazuril in (True, False):
            assert len(coccidiosis_check_title(tag, toltrazuril=toltrazuril)) <= 200
    tag = "G-7"
    assert _english_catalog("kid_coccidiosis_check").format(tag=tag) == (
        coccidiosis_check_title(tag, toltrazuril=False)
    )
    assert _english_catalog("kid_coccidiosis_check_problem_window").format(tag=tag) == (
        coccidiosis_check_title(tag, toltrazuril=True)
    )
    assert post_kidding_tt_title(tag) == (
        "Tetanus (TT) after kidding: G-7 — she had ET without tetanus: tetanus toxoid if in "
        "stock, else her next ET + TT"
    )
    assert _english_catalog("post_kidding_tt").format(tag=tag) == post_kidding_tt_title(tag)


async def test_r2_pw_08_a_case_litter_confirmed_before_3_weeks_gets_the_toltrazuril_too(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pen treatment on confirmation covers kids from 3 weeks old. A
    case confirmed at 18 days old leaves its own litter-mates untreated:
    its own check gets the per-kid toltrazuril. Confirmed at 21 days, its
    kids were treated: the sample rule. A litter 30 days old whose finding
    came at 18 days (recorded today) is flagged. Withdrawing the 18-day case
    puts it back on the sample rule. One farm each; no farm's check moves
    another's."""
    day = pin_business_day(monkeypatch, JUDGING_DAY)
    owners: dict[str, Headers] = {}
    litters: dict[str, JsonObject] = {}
    for variant, ago in (("a", 18), ("b", 21), ("c", 30)):
        owners[variant] = await owner_with_farm(
            client, f"r2-pw08-{variant}@farm.in", f"PW08 {variant}"
        )
        litters[variant] = await litter_on(
            client, owners[variant], f"R2-CL-{variant.upper()}", day - timedelta(days=ago)
        )

    async def every_flag() -> dict[str, bool]:
        return {
            variant: await flag_of(int(owners[variant]["X-Farm-Id"]), body)
            for variant, body in litters.items()
        }

    assert await every_flag() == {"a": False, "b": False, "c": False}
    resp = await confirm_coccidiosis(client, owners["a"], litters["a"]["id"], day)
    assert resp.status_code == 200, resp.text
    assert await every_flag() == {"a": True, "b": False, "c": False}
    resp = await confirm_coccidiosis(client, owners["b"], litters["b"]["id"], day)
    assert resp.status_code == 200, resp.text
    assert await every_flag() == {"a": True, "b": False, "c": False}
    resp = await confirm_coccidiosis(
        client, owners["c"], litters["c"]["id"], day - timedelta(days=12)
    )
    assert resp.status_code == 200, resp.text
    assert await every_flag() == {"a": True, "b": False, "c": True}
    resp = await confirm_coccidiosis(client, owners["a"], litters["a"]["id"], None)
    assert resp.status_code == 200, resp.text
    assert await every_flag() == {"a": False, "b": False, "c": True}


# ===========================================================================
# R2-ET: a kid's early ET course on every path
# ===========================================================================
async def test_r2_et_01_an_unlinked_day_7_dose_is_the_kids_early_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reviewer p6. The vet records an unvaccinated dam's kid's day-7 ET + TT
    from the health page with no duty linked and no next-due date: the
    record is stored with its booster dated 28 days later on the farm
    protocol, linked to ET by id and name, so the kid's schedule counts it
    as its early course, its early-ET duty closes, the April booster round
    asks the booster and the May 2-month ET round leaves the kid out."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    _doe, kid, duty = await unprotected_kid(client, headers, farm_id, "R2-E1")
    pin_business_day(monkeypatch, DAY_7)
    event = one_event(await record_dose(client, headers, kid, DAY_7, **VIAL))
    booster = DAY_7 + timedelta(days=KID_EARLY_ET_BOOSTER_DAYS)
    assert (
        event["next_due_date"],
        event["next_due_authority"],
        event["schedule_template_name"],
    ) == (iso(booster), KID_EARLY_ET_NEXT_DUE_AUTHORITY, ET)
    assert (await stored(event["id"])).schedule_template_id == await template_id(ET)
    assert await programmes_of(event["id"]) == {ET, TT}
    row = await schedule_row(kid)
    assert (row["latest_dose_id"], row["below_min_age_dose"], row["next_due"]) == (
        event["id"],
        False,
        booster,
    )
    assert (await schedule_row(kid, TT))["last_done"] == DAY_7
    closed = await task_by_id(duty.id)
    assert (closed.status, closed.completed_by_id) == ("DONE", None)
    found = await et_rounds(monkeypatch, farm_id, kid, APRIL, MAY)
    assert found[APRIL][0] is True
    assert found[MAY][1] is False


async def test_r2_et_02_an_inferred_et_template_is_stored_with_its_name(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ET-only vial recorded with no schedule name: the server infers ET
    from the text. The dated booster needs the schedule's name beside its id
    (ck_health_events_next_due_provenance), and the dose counts."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    _doe, kid, _duty = await unprotected_kid(client, headers, farm_id, "R2-E2")
    pin_business_day(monkeypatch, DAY_7)
    event = one_event(
        await record_dose(
            client, headers, kid, DAY_7, disease_target="ET", product_name="Raksha ET"
        )
    )
    assert (
        event["next_due_date"],
        event["next_due_authority"],
        event["schedule_template_name"],
    ) == (iso(DAY_7 + timedelta(days=28)), KID_EARLY_ET_NEXT_DUE_AUTHORITY, ET)
    assert (await stored(event["id"])).schedule_template_id == await template_id(ET)
    row = await schedule_row(kid)
    assert (row["below_min_age_dose"], row["latest_dose_id"]) == (False, event["id"])


async def test_r2_et_03_a_pen_record_dates_only_the_unprotected_kids_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A BOOSTED dam's twins: one had colostrum within 2 h (protected), one
    did not. A whole-pen ET + TT record on RECOVERY on day 7, cost ₹300: the
    unprotected kid's record is dated with its booster and linked to ET; the
    dam's and the protected kid's are stored as entered. One entry, one
    ledger row of ₹300; the kid's early-ET duty closes and its course
    counts."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    doe, _br, kidding = await litter(
        client,
        headers,
        farm_id,
        "R2-E3",
        kids=[
            {"sex": "F", "colostrum_within_2h": True},
            {"sex": "M", "colostrum_within_2h": False},
        ],
        boosted_dam=True,
    )
    assert kidding["dam_et_status"] == "BOOSTED"
    protected, unprotected = await kids_of(kidding)
    assert (protected["colostral_et_protected"], unprotected["colostral_et_protected"]) == (
        True,
        False,
    )
    protected_id = json_int(protected["animal_id"])
    unprotected_id = json_int(unprotected["animal_id"])
    duty = await duty_of(farm_id, KID_EARLY_ET_KEY, unprotected_id)
    pin_business_day(monkeypatch, DAY_7)
    # Day 7 after the kidding: the dam's quiet period (QUIET_PERIOD).
    events = by_animal(
        await record_pen(
            client,
            headers,
            "RECOVERY",
            DAY_7,
            given_anyway={doe: {"QUIET_PERIOD"}},
            cost=300,
            **VIAL,
        )
    )
    assert set(events) == {doe, protected_id, unprotected_id}
    kid_event = events[unprotected_id]
    assert (
        kid_event["next_due_date"],
        kid_event["next_due_authority"],
        kid_event["schedule_template_name"],
    ) == (iso(DAY_7 + timedelta(days=28)), KID_EARLY_ET_NEXT_DUE_AUTHORITY, ET)
    assert (await stored(kid_event["id"])).schedule_template_id == await template_id(ET)
    for animal_id in (doe, protected_id):
        other = await stored(events[animal_id]["id"])
        assert (
            other.next_due_date,
            other.next_due_authority,
            other.schedule_template_id,
            other.schedule_template_name,
        ) == (None, None, None, None)
    entries = {(await stored(event["id"])).entry_id for event in events.values()}
    assert len(entries) == 1
    async with get_sessionmaker()() as db:
        ledger = list(
            (
                await db.execute(
                    select(Transaction).where(
                        Transaction.farm_id == farm_id, Transaction.source_type == "HEALTH_EVENT"
                    )
                )
            ).scalars()
        )
    assert [(row.source_id, Decimal(row.amount)) for row in ledger] == [
        (next(iter(entries)), Decimal("300.00"))
    ]
    assert (await task_by_id(duty.id)).status == "DONE"
    row = await schedule_row(unprotected_id)
    assert (row["below_min_age_dose"], row["latest_dose_id"]) == (False, kid_event["id"])


@pytest.mark.parametrize("scope", ["animal", "bucket"])
async def test_r2_et_04_an_unlinked_quarantine_dose_gets_its_booster_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    """A kid born on day 3 of its dam's purchase quarantine has its ET on its
    duty's due date, recorded without the duty on its own page: its booster
    is dated 28 days later, before the batch's release, so it gets its
    booster duty, which an ET dose on that date closes. quarantine-v2 round
    A, repair 1 re-baseline (S4): a pen record of a vaccine on the
    quarantine pen is refused while the batch's goats are there (422, their
    vaccines come from their steps), so the bucket variant asserts that."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    _batch, dam, kid = await quarantine_litter(
        client, headers, monkeypatch, bought=BOUGHT, kidded=BOUGHT + timedelta(days=3)
    )
    duty = await duty_of(farm_id, KID_EARLY_ET_KEY, kid)
    dose_day = pin_business_day(monkeypatch, duty.due_date)
    if scope == "bucket":
        # The pen's dam kidded days ago: her quiet period (QUIET_PERIOD).
        refused = await record_pen(
            client,
            headers,
            "QUARANTINE",
            dose_day,
            given_anyway={dam: {"QUIET_PERIOD"}},
            **ET_ONLY,
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == QUARANTINE_PEN_VACCINE_DETAIL
        assert await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY) == []
        return
    resp = await record_dose(client, headers, kid, dose_day, **ET_ONLY)
    event = by_animal(resp)[kid]
    booster_on = dose_day + timedelta(days=KID_EARLY_ET_BOOSTER_DAYS)
    assert event["next_due_date"] == iso(booster_on)
    (booster,) = await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)
    assert (
        booster.animal_id,
        booster.due_date,
        booster.breeding_record_id,
        booster.title_args["dose_date"],
    ) == (kid, booster_on, duty.breeding_record_id, iso(dose_day))
    pin_business_day(monkeypatch, booster_on)
    one_event(await record_dose(client, headers, kid, booster_on, **ET_ONLY))
    assert (await task_by_id(booster.id)).status == "DONE"


@pytest.mark.parametrize("dose_age", [10, 12])
async def test_r2_et_05_a_dose_after_a_skipped_duty_is_still_the_early_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, dose_age: int
) -> None:
    """The crew skips the kid's day-7 duty (no vial that day) and gives the
    ET a few days later without the duty: still its early course."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    _doe, kid, duty = await unprotected_kid(client, headers, farm_id, "R2-E5")
    pin_business_day(monkeypatch, DAY_7)
    skipped = await client.post(
        f"/api/tasks/{duty.id}/skip", json={"reason": "No ET vial today"}, headers=headers
    )
    assert skipped.status_code == 200, skipped.text
    dose_day = pin_business_day(monkeypatch, KIDDING_DAY + timedelta(days=dose_age))
    event = one_event(await record_dose(client, headers, kid, dose_day, **ET_ONLY))
    assert (event["next_due_date"], event["next_due_authority"]) == (
        iso(dose_day + timedelta(days=28)),
        KID_EARLY_ET_NEXT_DUE_AUTHORITY,
    )
    found = await et_rounds(monkeypatch, farm_id, kid, APRIL, MAY)
    assert found[APRIL][0] is True
    assert found[MAY][1] is False


async def test_r2_et_06_the_valid_window_bounds_the_dated_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Twins of an unvaccinated dam. The one dosed the day before ET's valid
    window (2 months less 14 days) gets the dated booster and an early
    course; the one dosed on the window's first day is a plain first dose,
    stored as entered and counted. Both duties close."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    _doe, _br, kidding = await litter(
        client, headers, farm_id, "R2-E6", kids=[{"sex": "F"}, {"sex": "M"}]
    )
    first, second = (json_int(kid["animal_id"]) for kid in await kids_of(kidding))
    duties = {kid: await duty_of(farm_id, KID_EARLY_ET_KEY, kid) for kid in (first, second)}
    async with get_sessionmaker()() as db:
        et = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == ET))
        ).scalar_one()
    valid_from = valid_dose_from(ET, et.first_dose_age_months, KIDDING_DAY)
    assert valid_from is not None
    early_day = pin_business_day(monkeypatch, valid_from - timedelta(days=1))
    early = one_event(await record_dose(client, headers, first, early_day, **ET_ONLY))
    assert (early["next_due_date"], early["next_due_authority"]) == (
        iso(early_day + timedelta(days=28)),
        KID_EARLY_ET_NEXT_DUE_AUTHORITY,
    )
    row = await schedule_row(first)
    assert (row["below_min_age_dose"], row["latest_dose_id"], row["next_due"]) == (
        False,
        early["id"],
        early_day + timedelta(days=28),
    )
    pin_business_day(monkeypatch, valid_from)
    plain = one_event(await record_dose(client, headers, second, valid_from, **ET_ONLY))
    assert (plain["next_due_date"], plain["next_due_authority"]) == (None, None)
    row = await schedule_row(second)
    assert (row["below_min_age_dose"], row["latest_dose_id"]) == (False, plain["id"])
    for kid in (first, second):
        assert (await task_by_id(duties[kid].id)).status == "DONE"


async def test_r2_et_07_a_date_the_record_gives_is_kept_where_the_rule_says(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(a) A vet's +35 on a quarantine kid's own record is kept and dates
    its booster duty. (b) A vet's +60 on a kid's own record is kept (the
    user's explicit date) and the duty closes. (c) A pen record dated +365
    for the dam: she keeps it; the kid's record gets its 28-day booster on
    the farm protocol and keeps the record's ET link. (d) A pen record dated
    +21 (within 14-42 days): both keep it, and it is the kid's early
    course."""
    # (a)
    headers = await owner_with_farm(client, "r2-et07a@farm.in", "ET07 a")
    farm_id = int(headers["X-Farm-Id"])
    _batch, _dam, kid = await quarantine_litter(
        client, headers, monkeypatch, bought=BOUGHT, kidded=BOUGHT + timedelta(days=1)
    )
    duty = await duty_of(farm_id, KID_EARLY_ET_KEY, kid)
    dose_day = pin_business_day(monkeypatch, duty.due_date)
    vet_on = dose_day + timedelta(days=35)
    event = one_event(
        await record_dose(
            client,
            headers,
            kid,
            dose_day,
            next_due_date=iso(vet_on),
            next_due_authority="Vet: Dr X",
            **ET_ONLY,
        )
    )
    assert (event["next_due_date"], event["next_due_authority"]) == (iso(vet_on), "Vet: Dr X")
    (booster,) = await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)
    assert (booster.animal_id, booster.due_date) == (kid, vet_on)

    # (b)
    headers, farm_id = await swept_farm(client, monkeypatch, email="r2-et07b@farm.in")
    _doe, kid, duty = await unprotected_kid(client, headers, farm_id, "R2-E7B")
    pin_business_day(monkeypatch, DAY_7)
    event = one_event(
        await record_dose(
            client,
            headers,
            kid,
            DAY_7,
            next_due_date=iso(DAY_7 + timedelta(days=60)),
            next_due_authority="Dr Rao",
            **ET_ONLY,
        )
    )
    assert (event["next_due_date"], event["next_due_authority"]) == (
        iso(DAY_7 + timedelta(days=60)),
        "Dr Rao",
    )
    assert (await task_by_id(duty.id)).status == "DONE"

    # (c) and (d)
    for email, gap, kid_keeps in (("r2-et07c@farm.in", 365, False), ("r2-et07d@farm.in", 21, True)):
        headers, farm_id = await swept_farm(client, monkeypatch, email=email)
        doe, kid, _duty = await unprotected_kid(client, headers, farm_id, f"R2-E7-{gap}")
        pin_business_day(monkeypatch, DAY_7)
        events = by_animal(
            await record_pen(
                client,
                headers,
                "RECOVERY",
                DAY_7,
                given_anyway={doe: {"QUIET_PERIOD"}},  # day 7: her quiet period
                next_due_date=iso(DAY_7 + timedelta(days=gap)),
                next_due_authority="Vet: pen",
                **ET_ONLY,
            )
        )
        assert (events[doe]["next_due_date"], events[doe]["next_due_authority"]) == (
            iso(DAY_7 + timedelta(days=gap)),
            "Vet: pen",
        )
        expected = (
            (iso(DAY_7 + timedelta(days=gap)), "Vet: pen")
            if kid_keeps
            else (iso(DAY_7 + timedelta(days=28)), KID_EARLY_ET_NEXT_DUE_AUTHORITY)
        )
        assert (events[kid]["next_due_date"], events[kid]["next_due_authority"]) == expected
        assert events[kid]["schedule_template_name"] == ET
        assert (await stored(events[kid]["id"])).schedule_template_id == await template_id(ET)
        row = await schedule_row(kid)
        assert (row["below_min_age_dose"], row["latest_dose_id"]) == (False, events[kid]["id"])


async def test_r2_et_08_a_copy_of_the_first_dose_is_dated_and_its_booster_is_not(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Doses under 14 days apart are one dose (vaccine_course
    merge_near_duplicates). (i) A day-7 dose, then one on day 35: the
    booster, stored as entered; the course is boosted. (ii) A dose 13 days
    after the first is a copy of it, dated like it; one 14 days after is
    the booster, never dated.

    dated-repeats-and-young-stock-guards re-baseline (owner sign-off R30,
    register Q6, KNOWN-GAP): the booster that completes such an early course
    is now dated by the farm protocol, never the kid's early-ET date: the
    course does not start the protocol's clock, so its date is the 1st of
    the month the kid turns 2 months, raised to the first 1st at least 15
    days after the booster, for a young female ('Farm protocol: grower
    ET')."""

    def protocol_date(booster_on: date) -> str:
        return iso(
            max(
                add_months(KIDDING_DAY, 2).replace(day=1),
                first_day_on_or_after(booster_on + timedelta(days=DATED_REPEAT_MIN_DAYS)),
            )
        )

    # (i)
    headers, farm_id = await swept_farm(client, monkeypatch, email="r2-et08-i@farm.in")
    _doe, kid, _duty = await unprotected_kid(client, headers, farm_id, "R2-E8")
    pin_business_day(monkeypatch, DAY_7)
    one_event(await record_dose(client, headers, kid, DAY_7, **ET_ONLY))
    day_35 = pin_business_day(monkeypatch, KIDDING_DAY + timedelta(days=35))
    booster = one_event(await record_dose(client, headers, kid, day_35, **ET_ONLY))
    assert (booster["next_due_date"], booster["next_due_authority"]) == (
        protocol_date(day_35),
        ET_GROWER_NEXT_DUE_AUTHORITY,
    )
    assert await et_course(farm_id, kid) == (2, 2)
    row = await schedule_row(kid)
    assert (row["status"], row["below_min_age_dose"], row["latest_dose_id"]) == (
        "DONE",
        False,
        booster["id"],
    )

    # (ii)
    for email, gap, dated in (("r2-et08-13@farm.in", 13, True), ("r2-et08-14@farm.in", 14, False)):
        headers, farm_id = await swept_farm(client, monkeypatch, email=email)
        _doe, kid, _duty = await unprotected_kid(client, headers, farm_id, f"R2-E8-{gap}")
        pin_business_day(monkeypatch, DAY_7)
        one_event(await record_dose(client, headers, kid, DAY_7, **ET_ONLY))
        later = pin_business_day(monkeypatch, DAY_7 + timedelta(days=gap))
        second = one_event(
            await record_dose(client, headers, kid, later, et_repeat_acknowledged=True, **ET_ONLY)
        )
        if dated:
            assert (second["next_due_date"], second["next_due_authority"]) == (
                iso(later + timedelta(days=28)),
                KID_EARLY_ET_NEXT_DUE_AUTHORITY,
            )
            assert await et_course(farm_id, kid) == (2, 1)
            assert (await schedule_row(kid))["next_due"] == later + timedelta(days=28)
        else:
            assert (second["next_due_date"], second["next_due_authority"]) == (
                protocol_date(later),
                ET_GROWER_NEXT_DUE_AUTHORITY,
            )
            assert await et_course(farm_id, kid) == (2, 2)


async def test_r2_et_09_every_other_record_is_stored_as_entered(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a kid whose kidding stored no colostral protection is dated: a
    protected kid's below-window ET (not counted, so the 2-month round lists
    it), a kid with no stored flag, a kid entered as born on the farm, an
    adult, and a TT-only or deworming record of an unprotected kid (whose
    early-ET duty stays) are all stored as entered."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    _boosted, _br, protected_litter = await litter(
        client,
        headers,
        farm_id,
        "R2-E9-P",
        kids=[{"sex": "F", "colostrum_within_2h": True}],
        boosted_dam=True,
    )
    (protected,) = await kids_of(protected_litter)
    assert protected["colostral_et_protected"] is True
    protected_id = json_int(protected["animal_id"])
    adult, _br, plain_litter = await litter(
        client, headers, farm_id, "R2-E9-U", kids=[{"sex": "F"}, {"sex": "M"}]
    )
    no_flag, unprotected = (json_int(kid["animal_id"]) for kid in await kids_of(plain_litter))
    async with get_sessionmaker()() as db:
        await db.execute(
            text("UPDATE kid_entries SET colostral_et_protected = NULL WHERE animal_id = :id"),
            {"id": no_flag},
        )
        await db.commit()
    entered = await client.post(
        "/api/animals",
        json={
            "tag_number": "R2-E9-BORN",
            "sex": "F",
            "source": "BORN",
            "current_bucket": "FEMALE_KIDS",
            "date_of_birth": iso(KIDDING_DAY),
            "birth_weight": 2.5,
            "historical_import_reason": "kidding-litter-and-colostrum round 2 fixture",
        },
        headers=headers,
    )
    assert entered.status_code == 201, entered.text
    born_id = json_int(entered.json()["id"])
    duty = await duty_of(farm_id, KID_EARLY_ET_KEY, unprotected)
    pin_business_day(monkeypatch, DAY_7)
    for animal_id in (protected_id, no_flag, born_id, adult):
        # The adult is the dam, on day 7 of her quiet period (QUIET_PERIOD).
        given = {adult: {"QUIET_PERIOD"}} if animal_id == adult else {}
        event = one_event(
            await record_dose(client, headers, animal_id, DAY_7, given_anyway=given, **ET_ONLY)
        )
        assert (event["next_due_date"], event["next_due_authority"]) == (None, None), animal_id
        assert event["schedule_template_name"] == ET
    tetanus = one_event(await record_dose(client, headers, unprotected, DAY_7, **TT_ONLY))
    assert (tetanus["next_due_date"], tetanus["schedule_template_name"]) == (None, TT)
    deworming = one_event(
        await record_dose(
            client, headers, unprotected, DAY_7, type="DEWORMING", product_name="Fenbendazole"
        )
    )
    assert deworming["next_due_date"] is None
    assert (await task_by_id(duty.id)).status == "PENDING"
    assert (await schedule_row(protected_id))["below_min_age_dose"] is True
    found = await et_rounds(monkeypatch, farm_id, protected_id, MAY)
    assert found[MAY][1] is True


async def test_r2_et_10_an_overdue_duty_recorded_in_the_valid_window_is_a_plain_first_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kid's early-ET duty is recorded through its link on day 50, inside
    ET's valid window: a plain first dose, stored as entered, whose computed
    booster the booster round asks. The recorder completes the duty."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    _doe, kid, duty = await unprotected_kid(client, headers, farm_id, "R2-E10")
    day_50 = pin_business_day(monkeypatch, KIDDING_DAY + timedelta(days=50))
    event = one_event(
        await record_dose(client, headers, kid, day_50, task_id=duty.id, disease_target="ET")
    )
    assert (event["next_due_date"], event["next_due_authority"]) == (None, None)
    closed = await task_by_id(duty.id)
    assert (closed.status, closed.completed_by_id) == ("DONE", await owner_id())
    row = await schedule_row(kid)
    assert (row["below_min_age_dose"], row["latest_dose_id"], row["next_due"]) == (
        False,
        event["id"],
        day_50 + timedelta(days=28),
    )
    found = await et_rounds(monkeypatch, farm_id, kid, MAY, JUNE)
    assert found[MAY][1] is False
    assert found[JUNE][0] is True


async def test_r2_et_11_a_pen_dose_before_the_duty_is_due_starts_the_early_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await swept_farm(client, monkeypatch)
    doe, kid, duty = await unprotected_kid(client, headers, farm_id, "R2-E11")
    day_3 = pin_business_day(monkeypatch, KIDDING_DAY + timedelta(days=3))
    # Day 3 after the kidding: the dam's quiet period (QUIET_PERIOD).
    event = by_animal(
        await record_pen(
            client, headers, "RECOVERY", day_3, given_anyway={doe: {"QUIET_PERIOD"}}, **ET_ONLY
        )
    )[kid]
    assert (
        event["next_due_date"],
        event["next_due_authority"],
        event["schedule_template_name"],
    ) == (iso(day_3 + timedelta(days=28)), KID_EARLY_ET_NEXT_DUE_AUTHORITY, ET)
    assert (await task_by_id(duty.id)).status == "DONE"


async def test_r2_et_13_a_replay_and_a_second_record_leave_one_booster_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(a) The unlinked quarantine dose replayed under its Idempotency-Key
    returns the first response, dated booster included: one booster duty.
    (b) Two records of the same day's dose, the second acknowledged: both
    dated, one dose; one booster duty, from the first. (c) The two sent at
    once: the second waits for the kid's lock and is refused as an ET
    repeat; one booster duty."""
    # (a)
    headers = await owner_with_farm(client, "r2-et13a@farm.in", "ET13 a")
    farm_id = int(headers["X-Farm-Id"])
    _batch, _dam, kid = await quarantine_litter(
        client, headers, monkeypatch, bought=BOUGHT, kidded=BOUGHT + timedelta(days=3)
    )
    dose_day = pin_business_day(
        monkeypatch, (await duty_of(farm_id, KID_EARLY_ET_KEY, kid)).due_date
    )
    keyed = headers | {"Idempotency-Key": "r2-et13-replay"}
    first = await record_dose(client, keyed, kid, dose_day, **ET_ONLY)
    again = await record_dose(client, keyed, kid, dose_day, **ET_ONLY)
    assert first.status_code == again.status_code == 201, again.text
    assert again.json() == first.json()
    assert one_event(first)["next_due_date"] == iso(dose_day + timedelta(days=28))
    assert len(await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)) == 1

    # (b)
    headers = await owner_with_farm(client, "r2-et13b@farm.in", "ET13 b")
    farm_id = int(headers["X-Farm-Id"])
    _batch, _dam, kid = await quarantine_litter(
        client, headers, monkeypatch, bought=BOUGHT, kidded=BOUGHT + timedelta(days=3)
    )
    dose_day = pin_business_day(
        monkeypatch, (await duty_of(farm_id, KID_EARLY_ET_KEY, kid)).due_date
    )
    one = one_event(await record_dose(client, headers, kid, dose_day, **ET_ONLY))
    two = one_event(
        await record_dose(client, headers, kid, dose_day, et_repeat_acknowledged=True, **ET_ONLY)
    )
    assert one["next_due_date"] == two["next_due_date"] == iso(dose_day + timedelta(days=28))
    (booster,) = await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)
    assert booster.title_args["dose_date"] == iso(dose_day)

    # (c)
    headers = await owner_with_farm(client, "r2-et13c@farm.in", "ET13 c")
    farm_id = int(headers["X-Farm-Id"])
    _batch, _dam, kid = await quarantine_litter(
        client, headers, monkeypatch, bought=BOUGHT, kidded=BOUGHT + timedelta(days=3)
    )
    dose_day = pin_business_day(
        monkeypatch, (await duty_of(farm_id, KID_EARLY_ET_KEY, kid)).due_date
    )
    async with asyncio.timeout(30):
        raced = await asyncio.gather(
            record_dose(client, headers, kid, dose_day, **ET_ONLY),
            record_dose(client, headers, kid, dose_day, **ET_ONLY),
        )
    assert sorted(resp.status_code for resp in raced) == [201, 409]
    (refused,) = [resp for resp in raced if resp.status_code == 409]
    assert refused.json()["reason"] == "ET_REPEAT"
    (saved,) = [resp for resp in raced if resp.status_code == 201]
    assert one_event(saved)["next_due_date"] == iso(dose_day + timedelta(days=28))
    (booster,) = await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)
    assert booster.title_args["dose_date"] == iso(dose_day)


async def test_r2_et_14_the_2_month_round_dose_is_stored_as_entered(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unprotected kid whose early-ET duty was never done is on May's
    2-month ET round. Its round dose, inside ET's valid window, has no
    next-due date; the duty closes and June's booster round asks the
    computed booster."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    _doe, kid, duty = await unprotected_kid(client, headers, farm_id, "R2-E14")
    pin_business_day(monkeypatch, MAY)
    await run_ensure(farm_id)
    assert kid in await month_round_targets(farm_id, FIRST_DOSE_KEY, [ET], MAY)
    round_task = await month_round(farm_id, FIRST_DOSE_KEY, [ET], MAY)
    resp = await record_round_component(
        client, headers, round_task.id, bucket="RECOVERY", component=ET, on=MAY
    )
    event = by_animal(resp)[kid]
    assert (event["next_due_date"], event["next_due_authority"]) == (None, None)
    assert (await task_by_id(duty.id)).status == "DONE"
    found = await et_rounds(monkeypatch, farm_id, kid, JUNE)
    assert found[JUNE][0] is True


async def test_r2_et_15_the_short_gap_guard_reads_only_the_forms_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-16: the server's 28-day booster is never refused as a short gap;
    a vet's +10 on a kid's own record still needs the confirmation, and is
    kept once confirmed."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    _doe, _br, kidding = await litter(
        client, headers, farm_id, "R2-E15", kids=[{"sex": "F"}, {"sex": "M"}]
    )
    first, second = (json_int(kid["animal_id"]) for kid in await kids_of(kidding))
    duty = await duty_of(farm_id, KID_EARLY_ET_KEY, first)
    pin_business_day(monkeypatch, DAY_7)
    linked = one_event(
        await record_dose(client, headers, first, DAY_7, task_id=duty.id, disease_target="ET")
    )
    assert linked["next_due_date"] == iso(DAY_7 + timedelta(days=28))
    short: dict[str, Any] = {
        "next_due_date": iso(DAY_7 + timedelta(days=10)),
        "next_due_authority": "Vet: Dr X",
    }
    refused = await record_dose(client, headers, second, DAY_7, **short, **ET_ONLY)
    assert refused.status_code == 409, refused.text
    assert "next-due date is very close" in refused.json()["detail"]
    kept = one_event(
        await record_dose(
            client, headers, second, DAY_7, next_due_short_acknowledged=True, **short, **ET_ONLY
        )
    )
    assert (kept["next_due_date"], kept["next_due_authority"]) == (
        short["next_due_date"],
        "Vet: Dr X",
    )


@pytest.mark.parametrize(
    ("dose", "valid_from", "earlier", "starts"),
    [
        (date(2027, 3, 1), None, (), False),
        (date(2027, 3, 1), date(2027, 4, 6), (), True),
        (date(2027, 3, 1), date(2027, 4, 6), (date(2027, 2, 15),), False),
        (date(2027, 3, 1), date(2027, 4, 6), (date(2027, 2, 1),), False),
        (date(2027, 3, 1), date(2027, 4, 6), (date(2027, 2, 16),), True),
        (date(2027, 3, 1), date(2027, 4, 6), (date(2027, 3, 1),), True),
        (date(2027, 4, 6), date(2027, 4, 6), (), False),
        (date(2027, 4, 7), date(2027, 4, 6), (), False),
        (date(2027, 3, 1), date(2027, 4, 6), (date(2027, 3, 29),), True),
    ],
)
def test_r2_et_16_a_dose_starts_the_early_course_when_it_is_in_the_first_dose_group(
    dose: date, valid_from: date | None, earlier: tuple[date, ...], starts: bool
) -> None:
    """Below the valid window, with no live ET dose 14 or more days before
    it (a copy of the first dose 0-13 days later is the first dose; a later
    dose never blocks); never on or after the window, nor without one."""
    from app.services.vaccine_course import (
        starts_early_course,
    )

    assert starts_early_course(dose, valid_from=valid_from, earlier_dose_dates=earlier) is starts


async def test_r2_et_17_a_tetanus_linked_et_tt_vial_is_dated_and_counted_for_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ET + TT vial filed under Tetanus (TT) is an ET dose too
    (record_programme_names): dated with its booster, its TT link kept, and
    counted as the kid's early first ET dose; the duty closes."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    _doe, kid, duty = await unprotected_kid(client, headers, farm_id, "R2-E17")
    pin_business_day(monkeypatch, DAY_7)
    event = one_event(
        await record_dose(client, headers, kid, DAY_7, schedule_template_name=TT, **VIAL)
    )
    assert (
        event["next_due_date"],
        event["next_due_authority"],
        event["schedule_template_name"],
    ) == (iso(DAY_7 + timedelta(days=28)), KID_EARLY_ET_NEXT_DUE_AUTHORITY, TT)
    assert (await stored(event["id"])).schedule_template_id == await template_id(TT)
    row = await schedule_row(kid)
    assert (row["below_min_age_dose"], row["latest_dose_id"]) == (False, event["id"])
    assert (await task_by_id(duty.id)).status == "DONE"


async def test_r2_et_18_voiding_either_copy_of_the_first_dose_keeps_the_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The critic's C1 and C2. (C1) The day-7 vial entered twice the same
    day; the older copy voided. (C2) A record on the wrong day (26 Feb),
    then the right one (27 Feb); the wrong one voided. Both copies are dated
    (one dose); after the void the survivor is the counted course, booster 27
    March, the void reports nothing, April's booster round asks it and May's
    2-month round does not."""
    for variant, first_day in (("C1", DAY_7), ("C2", DAY_7 - timedelta(days=1))):
        headers, farm_id = await swept_farm(
            client, monkeypatch, email=f"r2-et18-{variant.lower()}@farm.in"
        )
        _doe, kid, _duty = await unprotected_kid(client, headers, farm_id, f"R2-E18-{variant}")
        pin_business_day(monkeypatch, DAY_7)
        older = one_event(await record_dose(client, headers, kid, first_day, **VIAL))
        survivor = one_event(
            await record_dose(client, headers, kid, DAY_7, et_repeat_acknowledged=True, **VIAL)
        )
        assert older["next_due_date"] == iso(first_day + timedelta(days=28))
        assert survivor["next_due_date"] == iso(DAY_7 + timedelta(days=28))
        before = await schedule_row(kid)
        assert (before["below_min_age_dose"], before["next_due"]) == (
            False,
            DAY_7 + timedelta(days=28),
        )
        body = await void(client, headers, older["id"], key=f"r2-et18-{variant}")
        assert (lines(body), body["catch_ups"]) == ([], [])
        after = await schedule_row(kid)
        assert (after["below_min_age_dose"], after["latest_dose_id"], after["next_due"]) == (
            False,
            survivor["id"],
            DAY_7 + timedelta(days=28),
        )
        found = await et_rounds(monkeypatch, farm_id, kid, APRIL, MAY)
        assert found[APRIL][0] is True
        assert found[MAY][1] is False


async def quarantine_kid_with_booster(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    email: str = "owner@farm.in",
) -> tuple[Headers, int, int, JsonObject, Task]:
    """A kid born on day 3 of its dam's purchase quarantine had its day-7 ET
    through its duty: (headers, farm id, kid, the dose, its booster duty)."""
    headers = await owner_with_farm(client, email, f"Farm of {email}")
    farm_id = int(headers["X-Farm-Id"])
    _batch, _dam, kid = await quarantine_litter(
        client, headers, monkeypatch, bought=BOUGHT, kidded=BOUGHT + timedelta(days=3)
    )
    duty = await duty_of(farm_id, KID_EARLY_ET_KEY, kid)
    pin_business_day(monkeypatch, duty.due_date)
    dose = one_event(
        await record_dose(client, headers, kid, duty.due_date, task_id=duty.id, disease_target="ET")
    )
    (booster,) = await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)
    assert (booster.title_args["dose_date"], booster.due_date) == (
        iso(duty.due_date),
        duty.due_date + timedelta(days=28),
    )
    return headers, farm_id, kid, dose, booster


@pytest.mark.parametrize("ask_again", [True, False])
async def test_r2_et_19a_the_booster_duty_follows_the_surviving_copy(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, ask_again: bool
) -> None:
    """A copy of the day-7 dose recorded the next day (dated, but no second
    booster duty), then the original voided: the old booster duty is
    skipped by the voiding user and one booster duty follows the copy,
    whether or not 'ask again' is ticked."""
    headers, farm_id, kid, dose, booster = await quarantine_kid_with_booster(client, monkeypatch)
    next_day = pin_business_day(monkeypatch, date.fromisoformat(dose["date"]) + timedelta(days=1))
    copy = one_event(
        await record_dose(client, headers, kid, next_day, et_repeat_acknowledged=True, **ET_ONLY)
    )
    assert copy["next_due_date"] == iso(next_day + timedelta(days=28))
    assert [task.id for task in await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)] == [
        booster.id
    ]
    await void(client, headers, dose["id"], key=f"r2-et19a-{ask_again}", ask_again=ask_again)
    old = await task_by_id(booster.id)
    assert (old.status, old.skip_reason, old.skipped_by_id) == (
        "SKIPPED",
        BOOSTER_VOIDED_REASON,
        await owner_id(),
    )
    (moved,) = await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)
    assert (moved.animal_id, moved.title_args["dose_date"], moved.due_date) == (
        kid,
        iso(next_day),
        next_day + timedelta(days=28),
    )
    assert await pending_duties(farm_id, KID_EARLY_ET_KEY) == []


async def test_r2_et_19bc_a_booster_without_a_live_first_dose_is_skipped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(b) The kid's only first dose voided: its booster duty is skipped and
    none follows. (c) The kid's only other ET dose came 14 days after the
    voided one (its booster, not a copy): skipped, none follows."""
    headers, farm_id, _kid, dose, booster = await quarantine_kid_with_booster(
        client, monkeypatch, "r2-et19b@farm.in"
    )
    await void(client, headers, dose["id"], key="r2-et19b", ask_again=False)
    assert (await task_by_id(booster.id)).status == "SKIPPED"
    assert await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY) == []

    headers, farm_id, kid, dose, booster = await quarantine_kid_with_booster(
        client, monkeypatch, "r2-et19c@farm.in"
    )
    first_day = date.fromisoformat(dose["date"])
    await seed_dose(farm_id, kid, ET, first_day + timedelta(days=14))
    await void(client, headers, dose["id"], key="r2-et19c", ask_again=True)
    assert (await task_by_id(booster.id)).status == "SKIPPED"
    assert await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY) == []


async def test_r2_et_20_a_booster_already_given_is_never_asked_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(a) The day-7 dose and its booster recorded through their duties, then
    a late copy of the day-7 dose: dated (it is the first dose), but no new
    booster duty, and the course stays boosted. (b) The day-35 dose recorded
    first, then the day-7 dose backdated: dated as the first dose, and no
    booster duty, the booster is on record."""
    # (a)
    headers, farm_id, kid, dose, booster = await quarantine_kid_with_booster(
        client, monkeypatch, "r2-et20a@farm.in"
    )
    pin_business_day(monkeypatch, booster.due_date)
    one_event(
        await record_dose(
            client, headers, kid, booster.due_date, task_id=booster.id, disease_target="ET"
        )
    )
    assert await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY) == []
    before = await schedule_row(kid)
    late_copy_day = date.fromisoformat(dose["date"]) + timedelta(days=1)
    late_copy = one_event(
        await record_dose(
            client, headers, kid, late_copy_day, et_repeat_acknowledged=True, **ET_ONLY
        )
    )
    assert late_copy["next_due_date"] == iso(late_copy_day + timedelta(days=28))
    assert await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY) == []
    after = await schedule_row(kid)
    assert (after["status"], after["next_due"], after["below_min_age_dose"]) == (
        before["status"],
        before["next_due"],
        False,
    )
    assert await et_course(farm_id, kid) == (3, 2)

    # (b)
    headers = await owner_with_farm(client, "r2-et20b@farm.in", "ET20 b")
    farm_id = int(headers["X-Farm-Id"])
    _batch, _dam, kid = await quarantine_litter(
        client, headers, monkeypatch, bought=BOUGHT, kidded=BOUGHT + timedelta(days=3)
    )
    born = BOUGHT + timedelta(days=3)
    day_35 = pin_business_day(monkeypatch, born + timedelta(days=35))
    one_event(await record_dose(client, headers, kid, day_35, **ET_ONLY))
    backdated = one_event(
        await record_dose(client, headers, kid, born + timedelta(days=7), **ET_ONLY)
    )
    assert backdated["next_due_date"] == iso(born + timedelta(days=35))
    async with get_sessionmaker()() as db:
        boosters = (
            await db.execute(
                select(Task.id).where(
                    Task.farm_id == farm_id, Task.title_key == KID_EARLY_ET_BOOSTER_KEY
                )
            )
        ).all()
    assert boosters == []


@pytest.mark.parametrize("gap", [13, 14, 42, 43])
async def test_r2_et_21_a_pen_date_14_to_42_days_on_stands_for_the_kid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, gap: int
) -> None:
    """A pen record with its own next-due date, for an unvaccinated dam and
    her kid: a date 14 to 42 days after the dose is the kid's dated booster
    as it stands; outside that range the kid's record takes its 28-day
    booster on the farm protocol. The dam keeps the pen's date either way."""
    headers, farm_id = await swept_farm(client, monkeypatch)
    doe, kid, _duty = await unprotected_kid(client, headers, farm_id, "R2-E21")
    pin_business_day(monkeypatch, DAY_7)
    fields: dict[str, Any] = {
        "next_due_date": iso(DAY_7 + timedelta(days=gap)),
        "next_due_authority": "Vet: pen",
    }
    if gap < 21:
        fields["next_due_short_acknowledged"] = True
    # Day 7 after the kidding: the dam's quiet period (QUIET_PERIOD).
    events = by_animal(
        await record_pen(
            client,
            headers,
            "RECOVERY",
            DAY_7,
            given_anyway={doe: {"QUIET_PERIOD"}},
            **fields,
            **ET_ONLY,
        )
    )
    assert (events[doe]["next_due_date"], events[doe]["next_due_authority"]) == (
        iso(DAY_7 + timedelta(days=gap)),
        "Vet: pen",
    )
    if 14 <= gap <= 42:
        assert (events[kid]["next_due_date"], events[kid]["next_due_authority"]) == (
            iso(DAY_7 + timedelta(days=gap)),
            "Vet: pen",
        )
    else:
        assert (events[kid]["next_due_date"], events[kid]["next_due_authority"]) == (
            iso(DAY_7 + timedelta(days=28)),
            KID_EARLY_ET_NEXT_DUE_AUTHORITY,
        )
    row = await schedule_row(kid)
    assert (row["below_min_age_dose"], row["latest_dose_id"]) == (False, events[kid]["id"])


# ===========================================================================
# R2-DAM: the dam's tetanus after an ET-only answer (H06-PARTIAL)
# ===========================================================================
async def owing_dam(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    email: str,
    tag: str,
    *,
    tetanus: tuple[int, ...] = (),
    pre_kidding: tuple[int, ...] = (),
) -> tuple[Headers, int, int, JsonObject, Task]:
    """A dam with these tetanus-only and pre-kidding doses (days before her
    kidding on KIDDING_DAY) and no ET of her own owes ET + TT after kidding:
    (headers, farm id, dam, breeding record, the owed duty)."""
    headers, farm_id = await swept_farm(client, monkeypatch, email=email)
    doe, br = await pregnancy_bred_on(client, headers, tag, KIDDING_DAY - timedelta(days=150))
    for days in tetanus:
        await seed_dose(farm_id, doe, TT, KIDDING_DAY - timedelta(days=days))
    for days in pre_kidding:
        await seed_dose(farm_id, doe, PRE_KIDDING, KIDDING_DAY - timedelta(days=days))
    await kid_on(client, headers, json_int(br["id"]), KIDDING_DAY, [{"sex": "F"}])
    (owed,) = await pending_duties(farm_id, POST_KIDDING_ET_TT_KEY)
    assert owed.animal_id == doe
    return headers, farm_id, doe, br, owed


async def test_r2_dam_01_an_et_only_answer_leaves_the_dams_tetanus_owed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unvaccinated doe owes ET + TT at her session S (the first 1st/15th
    from kidding + 14). An ET-only dose answers its ET half: the duty closes
    and a 'Tetanus (TT) after kidding' is due at the session of that dose (S,
    or the next 1st/15th after S + 3), which her tetanus dose closes. A pen
    record answers the same way."""
    from app.services.kidding import post_kidding_tt_title

    session = next_vaccination_session(KIDDING_DAY + timedelta(days=14))
    for email, given_on, pen in (
        ("r2-dam01-s@farm.in", session, False),
        ("r2-dam01-s3@farm.in", session + timedelta(days=3), False),
        ("r2-dam01-pen@farm.in", session, True),
    ):
        headers, farm_id, doe, br, owed = await owing_dam(client, monkeypatch, email, "R2-D1")
        assert owed.due_date == session
        pin_business_day(monkeypatch, given_on)
        if pen:
            resp = await record_pen(client, headers, "RECOVERY", given_on, **ET_ONLY)
            assert doe in by_animal(resp)
        else:
            one_event(await record_dose(client, headers, doe, given_on, **ET_ONLY))
        assert (await task_by_id(owed.id)).status == "DONE"
        (follow_up,) = await pending_duties(farm_id, POST_KIDDING_TT_KEY)
        due = next_vaccination_session(given_on)
        assert (
            follow_up.animal_id,
            follow_up.breeding_record_id,
            follow_up.due_date,
            follow_up.title_args,
            follow_up.title,
        ) == (
            doe,
            br["id"],
            due,
            {"tag": "R2-D1-F", "kidding_date": iso(KIDDING_DAY), "due_date": iso(due)},
            post_kidding_tt_title("R2-D1-F"),
        )
        one_event(await record_dose(client, headers, doe, given_on, **TT_ONLY))
        assert (await task_by_id(follow_up.id)).status == "DONE"


async def test_r2_dam_02_other_answers_close_the_dams_duties_as_before(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ET + TT dose closes her duty with no follow-up; a tetanus-only dose
    never closes it; tetanus and then ET leaves no follow-up; a dose dated
    before the kidding never answers; a tetanus dose dated after the ET-only
    one but recorded first leaves no follow-up."""
    session = next_vaccination_session(KIDDING_DAY + timedelta(days=14))
    # ET + TT.
    headers, farm_id, doe, _br, owed = await owing_dam(
        client, monkeypatch, "r2-dam02-a@farm.in", "R2-D2A"
    )
    pin_business_day(monkeypatch, session)
    one_event(await record_dose(client, headers, doe, session, schedule_template_name=ET, **VIAL))
    assert (await task_by_id(owed.id)).status == "DONE"
    assert await pending_duties(farm_id, POST_KIDDING_TT_KEY) == []
    # Tetanus only, then ET only.
    headers, farm_id, doe, _br, owed = await owing_dam(
        client, monkeypatch, "r2-dam02-b@farm.in", "R2-D2B"
    )
    pin_business_day(monkeypatch, session)
    one_event(await record_dose(client, headers, doe, session, **TT_ONLY))
    assert (await task_by_id(owed.id)).status == "PENDING"
    one_event(await record_dose(client, headers, doe, session, **ET_ONLY))
    assert (await task_by_id(owed.id)).status == "DONE"
    assert await pending_duties(farm_id, POST_KIDDING_TT_KEY) == []
    # A dose dated before the kidding.
    headers, farm_id, doe, _br, owed = await owing_dam(
        client, monkeypatch, "r2-dam02-c@farm.in", "R2-D2C"
    )
    pin_business_day(monkeypatch, session)
    # The day before her kidding: inside her quiet period (QUIET_PERIOD).
    one_event(
        await record_dose(
            client,
            headers,
            doe,
            KIDDING_DAY - timedelta(days=1),
            given_anyway={doe: {"QUIET_PERIOD"}},
            **ET_ONLY,
        )
    )
    assert (await task_by_id(owed.id)).status == "PENDING"
    assert await pending_duties(farm_id, POST_KIDDING_TT_KEY) == []
    # Tetanus dated after the ET-only dose, recorded first.
    headers, farm_id, doe, _br, owed = await owing_dam(
        client, monkeypatch, "r2-dam02-d@farm.in", "R2-D2D"
    )
    later = pin_business_day(monkeypatch, session + timedelta(days=5))
    one_event(await record_dose(client, headers, doe, later, **TT_ONLY))
    one_event(await record_dose(client, headers, doe, session, **ET_ONLY))
    assert (await task_by_id(owed.id)).status == "DONE"
    assert await pending_duties(farm_id, POST_KIDDING_TT_KEY) == []


async def test_r2_dam_03_a_dam_boosted_for_tetanus_at_kidding_owes_no_follow_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tetanus-only doses 200 and 30 days before her kidding: her tetanus is
    BOOSTED at kidding, her ET course is not complete. An ET-only answer to
    her ET + TT leaves nothing owed."""
    headers, farm_id, doe, _br, owed = await owing_dam(
        client, monkeypatch, "r2-dam03@farm.in", "R2-D3", tetanus=(200, 30)
    )
    async with get_sessionmaker()() as db:
        kidding = (
            await db.execute(select(KiddingRecord).where(KiddingRecord.doe_id == doe))
        ).scalar_one()
    assert (kidding.dam_et_status, kidding.dam_tt_status) == ("NOT_BOOSTED", "BOOSTED")
    pin_business_day(monkeypatch, owed.due_date)
    one_event(await record_dose(client, headers, doe, owed.due_date, **ET_ONLY))
    assert (await task_by_id(owed.id)).status == "DONE"
    assert await pending_duties(farm_id, POST_KIDDING_TT_KEY) == []


async def test_r2_dam_04_a_lone_pre_kidding_dose_still_owes_the_tetanus(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Her only dose, a pre-kidding ET + TT 30 days before kidding, is a lone
    in-window tetanus dose: NOT_BOOSTED, a course still owing its second
    dose. An ET-only answer leaves her a tetanus follow-up."""
    headers, farm_id, doe, _br, owed = await owing_dam(
        client, monkeypatch, "r2-dam04@farm.in", "R2-D4", pre_kidding=(30,)
    )
    async with get_sessionmaker()() as db:
        kidding = (
            await db.execute(select(KiddingRecord).where(KiddingRecord.doe_id == doe))
        ).scalar_one()
    assert kidding.dam_tt_status == "NOT_BOOSTED"
    pin_business_day(monkeypatch, owed.due_date)
    one_event(await record_dose(client, headers, doe, owed.due_date, **ET_ONLY))
    assert (await task_by_id(owed.id)).status == "DONE"
    (follow_up,) = await pending_duties(farm_id, POST_KIDDING_TT_KEY)
    assert follow_up.animal_id == doe


# ===========================================================================
# R2-VOID: a void of a kid's early ET dose
# ===========================================================================
async def test_r2_void_01_with_ask_again_the_kid_gets_its_7_day_duty_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The quarantine kid's only ET dose is voided, 'ask again' ticked: its
    booster duty is skipped by the voiding user, its 7-day ET duty is back
    (due today), and the void lists no ET line for it (unticked, it would
    list ASK_AGAIN_OFF, never AGE). The dose recorded again is dated, counted
    and gets a fresh booster duty; the returned duty closes."""
    headers, farm_id, kid, dose, booster = await quarantine_kid_with_booster(client, monkeypatch)
    void_day = pin_business_day(monkeypatch, date.fromisoformat(dose["date"]) + timedelta(days=1))
    preview = await client.post(
        f"/api/health/events/{dose['id']}/void-preview", json={"scope": "event"}, headers=headers
    )
    assert preview.status_code == 200, preview.text
    previewed = json_object(preview.json())
    assert [line for line in lines(previewed) if line[0] == kid] == []
    assert (kid, ET, "ASK_AGAIN_OFF") in lines(previewed, "unasked_without_ask_again")
    body = await void(client, headers, dose["id"], key="r2-void-01")
    assert [line for line in lines(body) if line[0] == kid] == []
    assert body["catch_ups"] == []
    old = await task_by_id(booster.id)
    assert (old.status, old.skip_reason, old.skipped_by_id) == (
        "SKIPPED",
        BOOSTER_VOIDED_REASON,
        await owner_id(),
    )
    (returned,) = await pending_duties(farm_id, KID_EARLY_ET_KEY)
    born = BOUGHT + timedelta(days=3)
    assert (returned.animal_id, returned.due_date) == (
        kid,
        max(born + timedelta(days=7), void_day),
    )
    assert await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY) == []
    again = one_event(await record_dose(client, headers, kid, void_day, **ET_ONLY))
    assert again["next_due_date"] == iso(void_day + timedelta(days=28))
    assert (await schedule_row(kid))["latest_dose_id"] == again["id"]
    (fresh,) = await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)
    assert (fresh.title_args["dose_date"], fresh.due_date) == (
        iso(void_day),
        void_day + timedelta(days=28),
    )
    assert (await task_by_id(returned.id)).status == "DONE"


async def test_r2_void_02_unticked_the_void_lists_the_kids_et_as_not_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id, kid, dose, booster = await quarantine_kid_with_booster(client, monkeypatch)
    pin_business_day(monkeypatch, date.fromisoformat(dose["date"]) + timedelta(days=1))
    body = await void(client, headers, dose["id"], key="r2-void-02", ask_again=False)
    kid_lines = [line for line in lines(body) if line[0] == kid]
    assert kid_lines == [(kid, ET, "ASK_AGAIN_OFF")]
    assert (await task_by_id(booster.id)).status == "SKIPPED"
    assert await pending_duties(farm_id, KID_EARLY_ET_KEY) == []


async def test_r2_void_03_the_preview_matches_the_void_and_keeps_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id, kid, dose, booster = await quarantine_kid_with_booster(client, monkeypatch)
    pin_business_day(monkeypatch, date.fromisoformat(dose["date"]) + timedelta(days=1))
    preview = await client.post(
        f"/api/health/events/{dose['id']}/void-preview", json={"scope": "event"}, headers=headers
    )
    assert preview.status_code == 200, preview.text
    previewed = json_object(preview.json())
    assert [line for line in lines(previewed) if line[0] == kid] == []
    assert [line for line in lines(previewed, "unasked_without_ask_again") if line[0] == kid] == [
        (kid, ET, "ASK_AGAIN_OFF")
    ]
    assert (await task_by_id(booster.id)).status == "PENDING"
    assert await pending_duties(farm_id, KID_EARLY_ET_KEY) == []
    assert (await stored(dose["id"])).voided_at is None


async def test_r2_void_04_other_voids_keep_the_ladders_outcome(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A same-day twin still standing keeps the booster duty and asks
    nothing; a kid past ET's valid window, a protected kid and an adult keep
    the ladder's own lines, and none gets a 7-day ET duty."""
    # A twin stands.
    headers, farm_id, kid, dose, booster = await quarantine_kid_with_booster(client, monkeypatch)
    one_event(
        await record_dose(
            client,
            headers,
            kid,
            date.fromisoformat(dose["date"]),
            et_repeat_acknowledged=True,
            **ET_ONLY,
        )
    )
    body = await void(client, headers, dose["id"], key="r2-void-04-twin")
    assert (lines(body), body["catch_ups"]) == ([], [])
    assert (await task_by_id(booster.id)).status == "PENDING"
    assert await pending_duties(farm_id, KID_EARLY_ET_KEY) == []

    # Past the valid window (2 months less 14 days), first dose not yet due.
    headers, farm_id = await swept_farm(client, monkeypatch, email="r2-void04-old@farm.in")
    _doe, kid, _duty = await unprotected_kid(client, headers, farm_id, "R2-V4-OLD")
    day_50 = pin_business_day(monkeypatch, KIDDING_DAY + timedelta(days=50))
    late = one_event(await record_dose(client, headers, kid, day_50, **ET_ONLY))
    pin_business_day(monkeypatch, day_50 + timedelta(days=1))
    body = await void(client, headers, late["id"], key="r2-void-04-old")
    assert [line for line in lines(body) if line[0] == kid] == [(kid, ET, "AGE")]
    assert await pending_duties(farm_id, KID_EARLY_ET_KEY) == []

    # A protected kid's below-window dose.
    headers, farm_id = await swept_farm(client, monkeypatch, email="r2-void04-prot@farm.in")
    _doe, _br, kidding = await litter(
        client,
        headers,
        farm_id,
        "R2-V4-P",
        kids=[{"sex": "F", "colostrum_within_2h": True}],
        boosted_dam=True,
    )
    (protected,) = await kids_of(kidding)
    protected_id = json_int(protected["animal_id"])
    pin_business_day(monkeypatch, DAY_7)
    early = one_event(await record_dose(client, headers, protected_id, DAY_7, **ET_ONLY))
    body = await void(client, headers, early["id"], key="r2-void-04-prot")
    assert [line for line in lines(body) if line[0] == protected_id] == [(protected_id, ET, "AGE")]
    assert await pending_duties(farm_id, KID_EARLY_ET_KEY) == []

    # An adult.
    headers, farm_id = await swept_farm(client, monkeypatch, email="r2-void04-adult@farm.in")
    doe, doe_kid, _duty = await unprotected_kid(client, headers, farm_id, "R2-V4-A")
    pin_business_day(monkeypatch, DAY_7)
    # Day 7 after the kidding: the dam's quiet period (QUIET_PERIOD).
    adult_dose = one_event(
        await record_dose(
            client, headers, doe, DAY_7, given_anyway={doe: {"QUIET_PERIOD"}}, **ET_ONLY
        )
    )
    body = await void(client, headers, adult_dose["id"], key="r2-void-04-adult")
    assert [line for line in lines(body) if line[0] == doe] == []
    (catch_up,) = json_objects(body["catch_ups"])
    assert (catch_up["components"], catch_up["animal_ids"]) == ([ET], [doe])
    early_duties = await pending_duties(farm_id, KID_EARLY_ET_KEY)
    assert [task.animal_id for task in early_duties] == [doe_kid]
