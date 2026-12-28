"""kidding-litter-and-colostrum: the dam's ET and tetanus status at kidding,
each kid's colostral ET protection and its day-7 ET, the litter checks'
rules and the coccidiosis problem window, the drying-off udder checks and the
doses a dam owes after kidding.

The owner's research register of 18 December 2026 (docs/clinical-decisions-
2026-12.md) decides each value: Q4 (the dam BOOSTED when a dose that boosted
or completed her course fell in EKD-44..EKD-14 or 14-56 days before the
actual kidding; unprimed does owe dose 2 at kidding + 14; the 1st/15th
sessions), Q6 (ET at 7 days old for a kid without colostral protection, with
a dated booster 28 days later, a second duty while still in quarantine; such
kids skip the 2-month ET round), H06-PARTIAL (a missing tetanus half becomes a
follow-up at kidding + 14), Q14 (a dam with no live kid: 14 daily udder
checks) and LITTER-CHECKS (the day-28 and weaning checks' fixed rules; a
confirmed case puts toltrazuril at day 28 for its window's remaining litters
and the same window next year).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, select, text

from app.db import get_engine, get_sessionmaker
from app.models import Animal, KiddingRecord, KidEntry, Task
from app.services.health import (
    KID_EARLY_ET_BOOSTER_KEY,
    KID_EARLY_ET_BOOSTER_TITLE,
    KID_EARLY_ET_KEY,
    KID_EARLY_ET_NEXT_DUE_AUTHORITY,
    KID_EARLY_ET_TITLE,
    POST_KIDDING_ET_TT_KEY,
    POST_KIDDING_ET_TT_TITLE,
    POST_KIDDING_TT_KEY,
    combined_product_components,
    template_names_for_task,
    vaccination_schedule_for_animal,
)
from app.services.kidding import (
    COCCIDIOSIS_PROBLEM_WINDOW_DAYS,
    DRY_OFF_UDDER_CHECK_DAYS,
    DRY_OFF_UDDER_CHECK_KEY,
    KID_COCCIDIOSIS_CHECK_DAY,
    KID_COCCIDIOSIS_CHECK_KEY,
    KID_EARLY_ET_BOOSTER_DAYS,
    KID_ET_UNPROTECTED_DAM_DAY,
    KID_OPG_RECHECK,
    KID_OPG_RECOUNT_DAYS,
    KID_WEANING_EPG_TREAT_ALL,
    KID_WEANING_PARASITE_CHECK_KEY,
    coccidiosis_check_title,
    post_kidding_tt_title,
)
from app.services.vaccine_course import (
    course_complete_at_kidding,
    dam_boosted,
    next_vaccination_session,
)
from app.utils import add_months, today

from .business_day import pin_business_day
from .conftest import BACKEND_DIR, owner_with_farm, provisioned_worker_login
from .herd_round_deferrals_helpers import post_vaccine_answering
from .test_breeding_01_independent import buy_batch, pregnancy
from .test_cadence import age_farm_creation, run_ensure
from .test_hfu_08_independent import BOOSTER_KEY, FIRST_DOSE_KEY, month_round_targets
from .test_young_stock_course import seed_dose
from .type_helpers import Headers, JsonObject, json_int, json_object

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
PRE_KIDDING = "ET + TT pre-kidding"
MIGRATION_FILE = "e5a7c9b1d3f6_kidding_colostral_status.py"
WORKER_PW = "workerpass123"


def iso(day: date) -> str:
    return day.isoformat()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def make_parent(
    client: httpx.AsyncClient, headers: Headers, tag: str, *, sex: str, born: date
) -> JsonObject:
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "PURCHASED",
            "current_bucket": "BREEDING" if sex == "M" else "FOUNDATION",
            "date_of_birth": iso(born),
            "historical_import_reason": "kidding-litter-and-colostrum fixture",
            "weight_kg": 32.0 if sex == "M" else 28.0,
            "weight_date": iso(born + timedelta(days=400)),
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def pregnancy_bred_on(
    client: httpx.AsyncClient, headers: Headers, tag: str, bred: date
) -> tuple[int, JsonObject]:
    """A doe served on ``bred`` and confirmed at her scan: (doe id, record)."""
    born = bred - timedelta(days=900)
    doe = await make_parent(client, headers, f"{tag}-F", sex="F", born=born)
    buck = await make_parent(client, headers, f"{tag}-M", sex="M", born=born)
    resp = await client.post(
        "/api/breeding",
        json={"doe_id": doe["id"], "buck_id": buck["id"], "breeding_date": iso(bred)},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    breeding_id = json_int(json_object(resp.json())["id"])
    detail = json_object((await client.get(f"/api/breeding/{breeding_id}", headers=headers)).json())
    scan = await client.post(
        f"/api/breeding/{breeding_id}/ultrasound",
        json={"pregnant": True, "kid_count": 2, "date": detail["ultrasound_date"]},
        headers=headers,
    )
    assert scan.status_code == 200, scan.text
    record = json_object((await client.get(f"/api/breeding/{breeding_id}", headers=headers)).json())
    return json_int(doe["id"]), record


async def kid_on(
    client: httpx.AsyncClient,
    headers: Headers,
    breeding_id: int,
    on: date,
    kids: list[dict[str, Any]],
) -> JsonObject:
    resp = await client.post(
        "/api/kidding",
        json={"breeding_record_id": breeding_id, "date": iso(on), "ease": "NORMAL", "kids": kids},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def pending_duties(farm_id: int, title_key: str) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(
                        Task.farm_id == farm_id,
                        Task.title_key == title_key,
                        Task.status == "PENDING",
                    )
                    .order_by(Task.due_date, Task.id)
                )
            ).scalars()
        )


async def duty_of(farm_id: int, title_key: str, animal_id: int) -> Task:
    (duty,) = [
        task for task in await pending_duties(farm_id, title_key) if task.animal_id == animal_id
    ]
    return duty


async def record_dose(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    on: date,
    *,
    given_anyway: Mapping[int, Collection[str]] | None = None,
    **fields: Any,
) -> httpx.Response:
    """A one-goat record. herd-round-deferrals-and-spacing repair 1 (RI9): a
    deferral refusal is answered only at a call that documents the goat and
    the reason (``given_anyway``, e.g. QUIET_PERIOD for a dam dosed between
    EKD-13 and kidding + 13); any other refusal fails the test."""
    payload: dict[str, Any] = {
        "scope": "animal",
        "animal_id": animal_id,
        "type": "VACCINE",
        "product_name": "Raksha ET",
        "date": iso(on),
    } | fields
    if payload.get("type") == "VACCINE" and not payload.get("given_before_purchase"):
        return await post_vaccine_answering(
            client, headers, payload, given_anyway=given_anyway or {}
        )
    return await client.post("/api/health/events", json=payload, headers=headers)


async def kidding_manager_headers(client: httpx.AsyncClient, owner: Headers, email: str) -> Headers:
    """A worker who may record kiddings but not health records."""
    role = await client.post(
        "/api/team/roles",
        json={"name": "Kidding recorder", "permissions": ["kidding.view", "kidding.manage"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    worker = await client.post(
        "/api/team/workers",
        json={
            "name": "Kidding recorder",
            "email": email,
            "password": WORKER_PW,
            "role_id": role.json()["id"],
        },
        headers=owner,
    )
    assert worker.status_code == 201, worker.text
    headers, _ = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}


async def kids_of(kidding: JsonObject) -> list[JsonObject]:
    kids = kidding["kids"]
    assert isinstance(kids, list)
    return [json_object(kid) for kid in kids]


# ---------------------------------------------------------------------------
# The register's rules as pure functions
# ---------------------------------------------------------------------------
EKD = date(2027, 3, 1)


@pytest.mark.parametrize(
    ("doses", "kidding", "boosted"),
    [
        # A primed doe's in-window dose (her last dose within 365 days of EKD-44).
        ([EKD - timedelta(days=300), EKD - timedelta(days=30)], EKD, True),
        # EKD-44 and EKD-14 are in the window; EKD-45 and EKD-13 are not (the
        # kidding on EKD puts EKD-13 inside no window either).
        ([EKD - timedelta(days=200), EKD - timedelta(days=44)], EKD, True),
        ([EKD - timedelta(days=200), EKD - timedelta(days=14)], EKD, True),
        (
            [EKD - timedelta(days=200), EKD - timedelta(days=45)],
            EKD + timedelta(days=12),
            False,
        ),
        # An early kidder: a dose in EKD-44..EKD-14 counts though it came
        # only 6 days before her actual kidding (the register's window).
        (
            [EKD - timedelta(days=200), EKD - timedelta(days=16)],
            EKD - timedelta(days=10),
            True,
        ),
        ([EKD - timedelta(days=200), EKD - timedelta(days=13)], EKD, False),
        # A late kidder: 14-56 days before the actual kidding counts too.
        (
            [EKD - timedelta(days=200), EKD - timedelta(days=5)],
            EKD + timedelta(days=10),
            True,
        ),
        # An unprimed doe's course completed in the window (dose 1 on finding).
        ([EKD - timedelta(days=105), EKD - timedelta(days=30)], EKD, True),
        # A lone dose, or one after a lapsed history, primes her again.
        ([EKD - timedelta(days=30)], EKD, False),
        (
            [EKD - timedelta(days=800), EKD - timedelta(days=780), EKD - timedelta(days=30)],
            EKD,
            False,
        ),
        # Two doses in the window less than 14 days apart are one dose.
        ([EKD - timedelta(days=40), EKD - timedelta(days=30)], EKD, False),
        # No dose in the window: not boosted, however good her history.
        ([EKD - timedelta(days=300), EKD - timedelta(days=60)], EKD, False),
    ],
)
def test_dam_boosted_follows_the_registers_window_and_course(
    doses: list[date], kidding: date, boosted: bool
) -> None:
    assert dam_boosted(doses, kidding_date=kidding, expected_kidding_date=EKD) is boosted


@pytest.mark.parametrize(
    ("doses", "complete"),
    [
        ([], False),
        ([EKD - timedelta(days=30)], False),
        # Primed on EKD-44: two doses 14+ days apart, the latest within a year.
        ([EKD - timedelta(days=700), EKD - timedelta(days=300)], True),
        # Dose 1 on finding and the in-window dose complete a course.
        ([EKD - timedelta(days=105), EKD - timedelta(days=30)], True),
        # A lapsed record plus one in-window dose: dose 2 is still owed.
        ([EKD - timedelta(days=800), EKD - timedelta(days=780), EKD - timedelta(days=30)], False),
        # Doses less than 14 days apart are one dose.
        ([EKD - timedelta(days=40), EKD - timedelta(days=30)], False),
    ],
)
def test_a_course_is_complete_at_kidding_when_primed_or_completed(
    doses: list[date], complete: bool
) -> None:
    assert (
        course_complete_at_kidding(doses, kidding_date=EKD, expected_kidding_date=EKD) is complete
    )


@pytest.mark.parametrize(
    ("day", "session"),
    [
        (date(2027, 3, 1), date(2027, 3, 1)),
        (date(2027, 3, 2), date(2027, 3, 15)),
        (date(2027, 3, 15), date(2027, 3, 15)),
        (date(2027, 3, 16), date(2027, 4, 1)),
        (date(2027, 12, 31), date(2028, 1, 1)),
    ],
)
def test_the_vaccination_sessions_are_the_1st_and_the_15th(day: date, session: date) -> None:
    assert next_vaccination_session(day) == session


@pytest.mark.parametrize(
    ("title", "templates", "combined"),
    [
        ("Early ET for a kid without colostral protection: PPR-01 (FMD-3's litter)", (ET,), ()),
        ("Early ET booster for a kid in quarantine: TT-2 (G-1's litter)", (ET,), ()),
        ("ET + TT after kidding: PPR-7 — her ET course is not complete", (ET,), (ET, TT)),
        ("Tetanus (TT) after kidding: ET-4 — her dose gave no tetanus", (TT,), ()),
        # The day-20 dose and the pre-kidding duty keep their programmes.
        ("[Batch #3] Day 20: vaccinate ET + Tetanus (toxoid, SC)", (ET,), (ET, TT)),
        ("Pre-kidding ET+TT vaccine: G-9", (PRE_KIDDING,), (ET, TT)),
    ],
)
def test_the_kidding_duties_name_their_programme_whatever_the_tags(
    title: str, templates: tuple[str, ...], combined: tuple[str, ...]
) -> None:
    """A tag in a title never decides the programme: each kidding duty's
    fixed phrase does (health.protocol_phrase_of). A kid's early ET and its
    quarantine booster are ET doses an ET-only vial closes; the dam's ET + TT
    after kidding is one combined vial; her tetanus after kidding is a
    tetanus dose."""
    assert template_names_for_task(title, "VACCINE") == templates
    assert combined_product_components(title, "VACCINE") == combined


# ---------------------------------------------------------------------------
# Q4 / Q6: the dam's status and each kid's colostral protection at kidding
# ---------------------------------------------------------------------------
async def test_a_primed_doe_boosted_in_her_window_protects_the_kids_that_suckled(
    client: httpx.AsyncClient,
) -> None:
    """The doe had ET 200 days before her expected kidding and her
    pre-kidding ET + TT 30 days before it: BOOSTED for ET; her only tetanus
    is that dose, so NOT_BOOSTED for tetanus. A kid that had colostrum within
    2 h is protected; one whose colostrum was not recorded, or that she
    rejected, is not and gets ET at 7 days old; a stillborn kid has no flag.
    Her ET course is complete and her window dose gave tetanus: she owes no
    dose after kidding."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await pregnancy_bred_on(client, headers, "KLC-1", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await seed_dose(farm_id, doe, ET, ekd - timedelta(days=200))
    await seed_dose(farm_id, doe, PRE_KIDDING, ekd - timedelta(days=30))
    kidding = await kid_on(
        client,
        headers,
        json_int(br["id"]),
        ekd,
        [
            {"sex": "M", "colostrum_within_2h": True},
            {"sex": "F"},
            {"sex": "F", "colostrum_within_2h": True, "dam_rejected": True},
            {"sex": "M", "status": "STILLBORN"},
        ],
    )
    assert (kidding["dam_et_status"], kidding["dam_tt_status"]) == ("BOOSTED", "NOT_BOOSTED")
    kids = await kids_of(kidding)
    assert [kid["colostral_et_protected"] for kid in kids] == [True, False, False, None]
    early = await pending_duties(farm_id, KID_EARLY_ET_KEY)
    assert sorted(json_int(task.animal_id) for task in early) == sorted(
        json_int(kid["animal_id"]) for kid in kids[1:3]
    )
    for task in early:
        assert task.category == "VACCINE"
        assert task.due_date == ekd + timedelta(days=KID_ET_UNPROTECTED_DAM_DAY)
        assert task.breeding_record_id == br["id"]
        assert task.title_args["dam_tag"] == "KLC-1-F"
        assert template_names_for_task(task.title, task.category) == (ET,)
    assert await pending_duties(farm_id, POST_KIDDING_ET_TT_KEY) == []
    assert await pending_duties(farm_id, POST_KIDDING_TT_KEY) == []
    async with get_sessionmaker()() as db:
        stored = (
            await db.execute(select(KiddingRecord).where(KiddingRecord.id == kidding["id"]))
        ).scalar_one()
        assert (stored.dam_et_status, stored.dam_tt_status) == ("BOOSTED", "NOT_BOOSTED")


async def test_an_unvaccinated_doe_protects_no_kid_and_owes_et_tt_after_kidding(
    client: httpx.AsyncClient,
) -> None:
    """No ET or tetanus dose on record: NOT_BOOSTED for both, no kid is
    protected (colostrum or not), every live kid gets ET at 7 days old, and
    she owes one ET + TT dose at the first vaccination session (the 1st or
    the 15th) on or after kidding + 14. Her pre-kidding duties close at the
    kidding as before."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await pregnancy_bred_on(client, headers, "KLC-2", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    kidding = await kid_on(
        client,
        headers,
        json_int(br["id"]),
        ekd,
        [{"sex": "M", "colostrum_within_2h": True}, {"sex": "F", "colostrum_within_2h": True}],
    )
    assert (kidding["dam_et_status"], kidding["dam_tt_status"]) == ("NOT_BOOSTED", "NOT_BOOSTED")
    assert [kid["colostral_et_protected"] for kid in await kids_of(kidding)] == [False, False]
    assert len(await pending_duties(farm_id, KID_EARLY_ET_KEY)) == 2
    (owed,) = await pending_duties(farm_id, POST_KIDDING_ET_TT_KEY)
    assert owed.animal_id == doe
    assert owed.breeding_record_id == br["id"]
    assert owed.due_date == next_vaccination_session(ekd + timedelta(days=14))
    assert owed.due_date.day in (1, 15)
    assert owed.title_args == {
        "tag": "KLC-2-F",
        "kidding_date": iso(ekd),
        "due_date": iso(owed.due_date),
    }
    assert combined_product_components(owed.title, owed.category) == (ET, TT)
    async with get_sessionmaker()() as db:
        pre_kidding = (
            (
                await db.execute(
                    select(Task).where(
                        Task.breeding_record_id == br["id"],
                        Task.title_key.in_(["pre_kidding_vaccine", "pre_kidding_vaccine_booster"]),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert pre_kidding and {task.status for task in pre_kidding} == {"SKIPPED"}


async def test_a_lapsed_doe_given_one_window_dose_is_not_boosted_and_owes_her_second(
    client: httpx.AsyncClient,
) -> None:
    """Her course was two years ago (more than 12 months between boosters
    restarts it): the in-window dose is her new course's first dose. Her kids
    are unprotected and she owes ET + TT after kidding."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await pregnancy_bred_on(client, headers, "KLC-3", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await seed_dose(farm_id, doe, ET, ekd - timedelta(days=800))
    await seed_dose(farm_id, doe, ET, ekd - timedelta(days=772))
    await seed_dose(farm_id, doe, PRE_KIDDING, ekd - timedelta(days=30))
    kidding = await kid_on(
        client, headers, json_int(br["id"]), ekd, [{"sex": "F", "colostrum_within_2h": True}]
    )
    assert kidding["dam_et_status"] == "NOT_BOOSTED"
    assert [kid["colostral_et_protected"] for kid in await kids_of(kidding)] == [False]
    assert len(await pending_duties(farm_id, POST_KIDDING_ET_TT_KEY)) == 1


async def test_an_et_only_window_dose_leaves_the_tetanus_owed_after_kidding(
    client: httpx.AsyncClient,
) -> None:
    """H06-PARTIAL: a primed doe given an ET-only vial in her window (her
    pre-kidding ET + TT duty still open at kidding): BOOSTED for ET, so her
    kids that suckled are protected, but the vial's tetanus half was never
    given: a tetanus duty at the first session from kidding + 14."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await pregnancy_bred_on(client, headers, "KLC-4", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await seed_dose(farm_id, doe, ET, ekd - timedelta(days=250))
    await seed_dose(farm_id, doe, ET, ekd - timedelta(days=30))
    kidding = await kid_on(
        client, headers, json_int(br["id"]), ekd, [{"sex": "F", "colostrum_within_2h": True}]
    )
    assert (kidding["dam_et_status"], kidding["dam_tt_status"]) == ("BOOSTED", "NOT_BOOSTED")
    assert [kid["colostral_et_protected"] for kid in await kids_of(kidding)] == [True]
    assert await pending_duties(farm_id, KID_EARLY_ET_KEY) == []
    assert await pending_duties(farm_id, POST_KIDDING_ET_TT_KEY) == []
    (owed,) = await pending_duties(farm_id, POST_KIDDING_TT_KEY)
    assert owed.animal_id == doe
    assert owed.due_date == next_vaccination_session(ekd + timedelta(days=14))
    assert template_names_for_task(owed.title, owed.category) == (TT,)


async def test_a_primed_doe_that_missed_her_window_dose_waits_for_her_next_round(
    client: httpx.AsyncClient,
) -> None:
    """H06-PARTIAL: a primed doe with nothing in her window is NOT_BOOSTED
    (her kids get ET at 7 days old) and owes no dose after kidding: her next
    ET + TT comes with the herd's rounds."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await pregnancy_bred_on(client, headers, "KLC-5", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await seed_dose(farm_id, doe, ET, ekd - timedelta(days=300))
    await seed_dose(farm_id, doe, PRE_KIDDING, ekd - timedelta(days=250))
    kidding = await kid_on(
        client, headers, json_int(br["id"]), ekd, [{"sex": "M", "colostrum_within_2h": True}]
    )
    assert kidding["dam_et_status"] == "NOT_BOOSTED"
    assert len(await pending_duties(farm_id, KID_EARLY_ET_KEY)) == 1
    assert await pending_duties(farm_id, POST_KIDDING_ET_TT_KEY) == []
    assert await pending_duties(farm_id, POST_KIDDING_TT_KEY) == []


# ---------------------------------------------------------------------------
# Q6: the kid's early course in the rounds and on its schedule
# ---------------------------------------------------------------------------
KIDDING_DAY = date(2027, 2, 20)


async def test_an_unprotected_kids_day_7_et_is_its_early_course_and_skips_the_2_month_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two litters born 20 February 2027 to a BOOSTED dam each: one kid had
    colostrum within 2 h (protected), one did not (unprotected, though its
    dam is BOOSTED). The unprotected kid's day-7 ET, recorded through its duty
    on 27 February with no next-due date, gets its booster dated 27 March
    with the farm-protocol authority. It is its early course: the April
    booster round lists it and the May 2-month ET round does not; the
    protected kid has no day-7 duty and is on the May round."""
    pin_business_day(monkeypatch, KIDDING_DAY)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    bred = KIDDING_DAY - timedelta(days=150)
    kids: dict[str, int] = {}
    for tag, colostrum in (("PROT", True), ("UNPROT", False)):
        doe, br = await pregnancy_bred_on(client, headers, f"KLC-{tag}", bred)
        await seed_dose(farm_id, doe, ET, KIDDING_DAY - timedelta(days=200))
        await seed_dose(farm_id, doe, PRE_KIDDING, KIDDING_DAY - timedelta(days=30))
        kidding = await kid_on(
            client,
            headers,
            json_int(br["id"]),
            KIDDING_DAY,
            [{"sex": "F", "colostrum_within_2h": colostrum}],
        )
        assert kidding["dam_et_status"] == "BOOSTED"
        (kid,) = await kids_of(kidding)
        assert kid["colostral_et_protected"] is colostrum
        kids[tag] = json_int(kid["animal_id"])
    (duty,) = await pending_duties(farm_id, KID_EARLY_ET_KEY)
    assert duty.animal_id == kids["UNPROT"]

    day_7 = KIDDING_DAY + timedelta(days=7)
    pin_business_day(monkeypatch, day_7)
    resp = await record_dose(
        client,
        headers,
        kids["UNPROT"],
        day_7,
        task_id=duty.id,
        disease_target="Enterotoxaemia (ET) + Tetanus (TT)",
        product_name="Raksha ET + TT",
    )
    assert resp.status_code == 201, resp.text
    (event,) = resp.json()
    assert event["next_due_date"] == iso(day_7 + timedelta(days=KID_EARLY_ET_BOOSTER_DAYS))
    assert event["next_due_authority"] == KID_EARLY_ET_NEXT_DUE_AUTHORITY
    assert event["schedule_template_name"] == ET
    assert await pending_duties(farm_id, KID_EARLY_ET_KEY) == []

    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, kids["UNPROT"])
        assert animal is not None
        (et_row,) = [
            row
            for row in await vaccination_schedule_for_animal(db, animal)
            if row["template"].name == ET
        ]
        assert et_row["latest_dose_id"] == event["id"]
        assert et_row["below_min_age_dose"] is False
        assert et_row["next_due"] == day_7 + timedelta(days=KID_EARLY_ET_BOOSTER_DAYS)
        (tt_row,) = [
            row
            for row in await vaccination_schedule_for_animal(db, animal)
            if row["template"].name == TT
        ]
        assert tt_row["last_done"] == day_7

    april = date(2027, 4, 1)
    pin_business_day(monkeypatch, april)
    await run_ensure(farm_id)
    assert kids["UNPROT"] in await month_round_targets(farm_id, BOOSTER_KEY, [ET], april)
    may = date(2027, 5, 1)
    pin_business_day(monkeypatch, may)
    await run_ensure(farm_id)
    first_dose = await month_round_targets(farm_id, FIRST_DOSE_KEY, [ET], may)
    assert kids["PROT"] in first_dose
    assert kids["UNPROT"] not in first_dose


async def test_a_dose_recorded_another_way_closes_the_kids_early_et_duty(
    client: httpx.AsyncClient,
) -> None:
    """A kid's ET recorded on its own page (not through its duty) answers the
    duty: it closes, attributed to nobody, so nobody gives a second dose."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    _doe, br = await pregnancy_bred_on(client, headers, "KLC-6", today() - timedelta(days=160))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    kidding = await kid_on(client, headers, json_int(br["id"]), ekd, [{"sex": "F"}])
    (kid,) = await kids_of(kidding)
    kid_id = json_int(kid["animal_id"])
    duty = await duty_of(farm_id, KID_EARLY_ET_KEY, kid_id)
    resp = await record_dose(
        client,
        headers,
        kid_id,
        ekd + timedelta(days=7),
        disease_target="ET",
        schedule_template_name=ET,
        et_repeat_acknowledged=True,
    )
    assert resp.status_code == 201, resp.text
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, duty.id)
        assert closed is not None
        assert (closed.status, closed.completed_by_id) == ("DONE", None)


async def test_a_dose_recorded_another_way_closes_the_dams_owed_et_tt(
    client: httpx.AsyncClient,
) -> None:
    """The dam's ET + TT owed after kidding closes at her next ET dose
    recorded any other way (a round, a camp), dated after the kidding."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await pregnancy_bred_on(client, headers, "KLC-7", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await kid_on(client, headers, json_int(br["id"]), ekd, [{"sex": "F"}])
    (owed,) = await pending_duties(farm_id, POST_KIDDING_ET_TT_KEY)
    # The dam's dose on her kidding day falls in her quiet period (QUIET_PERIOD).
    resp = await record_dose(
        client,
        headers,
        doe,
        ekd,
        given_anyway={doe: {"QUIET_PERIOD"}},
        disease_target="ET + TT",
        schedule_template_name=ET,
    )
    assert resp.status_code == 201, resp.text
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, owed.id)
        assert closed is not None
        assert closed.status == "DONE"


# ---------------------------------------------------------------------------
# Q6: the booster as a duty of its own while the kid is in quarantine
# ---------------------------------------------------------------------------
async def quarantine_litter(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    *,
    bought: date,
    kidded: date,
) -> tuple[int, int, int]:
    """A doe bought in kid on ``bought`` kids in her purchase quarantine on
    ``kidded``: (batch id, dam id, kid id)."""
    pin_business_day(monkeypatch, bought)
    batch_id, (dam,) = await buy_batch(client, headers, bought)
    body = await pregnancy(client, headers, dam, bought - timedelta(days=120), bought)
    pin_business_day(monkeypatch, kidded)
    kidding = await kid_on(client, headers, json_int(body["id"]), kidded, [{"sex": "F"}])
    (kid,) = await kids_of(kidding)
    return batch_id, dam, json_int(kid["animal_id"])


async def test_a_kid_still_in_quarantine_on_its_booster_date_gets_a_booster_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kidded on quarantine day 4: its day-7 dose on day 11, its booster on
    day 39, before the batch's day-45 release: a booster duty of its own on
    that date, 28 days after the dose.

    quarantine-v2 round A, repair 1 re-baseline (S1, INV8, RA-19): she kids
    on the day of her batch's ET + TT dose 1, which her quiet period then
    holds, and the day-25 booster does not list her (she has no dose 1), so
    no batch step will give her ET + TT: she owes her own after kidding (v1's
    day-20 ET + Tetanus was still to come and stood in for it)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    bought = date(2027, 2, 1)
    _batch, dam, kid = await quarantine_litter(
        client, headers, monkeypatch, bought=bought, kidded=bought + timedelta(days=3)
    )
    assert [duty.animal_id for duty in await pending_duties(farm_id, POST_KIDDING_ET_TT_KEY)] == [
        dam
    ]
    duty = await duty_of(farm_id, KID_EARLY_ET_KEY, kid)
    dose_day = duty.due_date
    pin_business_day(monkeypatch, dose_day)
    resp = await record_dose(client, headers, kid, dose_day, task_id=duty.id, disease_target="ET")
    assert resp.status_code == 201, resp.text
    booster = await duty_of(farm_id, KID_EARLY_ET_BOOSTER_KEY, kid)
    assert booster.due_date == dose_day + timedelta(days=KID_EARLY_ET_BOOSTER_DAYS)
    assert booster.title_args["dose_date"] == iso(dose_day)
    assert template_names_for_task(booster.title, booster.category) == (ET,)
    # The booster recorded through it completes the course.
    pin_business_day(monkeypatch, booster.due_date)
    resp = await record_dose(
        client, headers, kid, booster.due_date, task_id=booster.id, disease_target="ET"
    )
    assert resp.status_code == 201, resp.text
    assert await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY) == []
    del dam


async def test_a_kid_released_before_its_booster_date_gets_it_from_the_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kidded on quarantine day 20: its booster falls after the batch's
    day-45 release, so the monthly booster round asks for it, as for any kid."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    bought = date(2027, 2, 1)
    _batch, _dam, kid = await quarantine_litter(
        client, headers, monkeypatch, bought=bought, kidded=bought + timedelta(days=20)
    )
    duty = await duty_of(farm_id, KID_EARLY_ET_KEY, kid)
    pin_business_day(monkeypatch, duty.due_date)
    resp = await record_dose(
        client, headers, kid, duty.due_date, task_id=duty.id, disease_target="ET"
    )
    assert resp.status_code == 201, resp.text
    assert await pending_duties(farm_id, KID_EARLY_ET_BOOSTER_KEY) == []


# ---------------------------------------------------------------------------
# Q14: drying off
# ---------------------------------------------------------------------------
async def test_a_dam_with_no_live_kid_gets_fourteen_daily_udder_checks(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await pregnancy_bred_on(client, headers, "KLC-8", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await kid_on(client, headers, json_int(br["id"]), ekd, [{"sex": "F", "status": "STILLBORN"}])
    checks = await pending_duties(farm_id, DRY_OFF_UDDER_CHECK_KEY)
    assert [task.due_date for task in checks] == [
        ekd + timedelta(days=day) for day in range(1, DRY_OFF_UDDER_CHECK_DAYS + 1)
    ]
    assert {task.animal_id for task in checks} == {doe}
    assert {task.category for task in checks} == {"HEALTH_CHECK"}
    assert [task.title_args["day"] for task in checks] == list(
        range(1, DRY_OFF_UDDER_CHECK_DAYS + 1)
    )


async def test_a_live_litter_gets_no_udder_checks_until_its_last_kid_dies(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await pregnancy_bred_on(client, headers, "KLC-9", today() - timedelta(days=160))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    kidding = await kid_on(client, headers, json_int(br["id"]), ekd, [{"sex": "F"}])
    assert await pending_duties(farm_id, DRY_OFF_UDDER_CHECK_KEY) == []
    (kid,) = await kids_of(kidding)
    died = today() - timedelta(days=2)
    resp = await client.post(
        f"/api/animals/{kid['animal_id']}/status",
        json={"new_status": "DEAD", "date": iso(died), "mortality_cause": "UNKNOWN"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    checks = await pending_duties(farm_id, DRY_OFF_UDDER_CHECK_KEY)
    assert [task.due_date for task in checks] == [
        died + timedelta(days=day) for day in range(1, DRY_OFF_UDDER_CHECK_DAYS + 1)
    ]
    assert {task.animal_id for task in checks} == {doe}


# ---------------------------------------------------------------------------
# LITTER-CHECKS
# ---------------------------------------------------------------------------
async def test_the_litter_checks_state_the_registers_rules(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    _doe, br = await pregnancy_bred_on(client, headers, "KLC-10", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await kid_on(client, headers, json_int(br["id"]), ekd, [{"sex": "F"}])
    (day_28,) = await pending_duties(farm_id, KID_COCCIDIOSIS_CHECK_KEY)
    (weaning,) = await pending_duties(farm_id, KID_WEANING_PARASITE_CHECK_KEY)
    assert day_28.due_date == ekd + timedelta(days=KID_COCCIDIOSIS_CHECK_DAY)
    assert day_28.title_args == {"tag": "KLC-10-F", "due_date": iso(day_28.due_date)}
    assert f"{KID_OPG_RECHECK:,}+/g, no scours" in day_28.title
    assert f"recount in {KID_OPG_RECOUNT_DAYS} days" in day_28.title
    assert "watery/bloody scours: coccidiosis drug + fluids today" in day_28.title
    assert f"{KID_WEANING_EPG_TREAT_ALL}+ eggs/g: deworm every kid" in weaning.title
    assert "else only FAMACHA 3+" in weaning.title
    for duty in (day_28, weaning):
        assert len(duty.title) <= 200


async def confirm(
    client: httpx.AsyncClient, headers: Headers, kidding_id: object, on: date | None
) -> httpx.Response:
    return await client.post(
        f"/api/kidding/{kidding_id}/coccidiosis",
        json={"confirmed_on": None if on is None else iso(on)},
        headers=headers,
    )


async def check_of(farm_id: int, breeding_id: object) -> Task:
    async with get_sessionmaker()() as db:
        return (
            await db.execute(
                select(Task).where(
                    Task.farm_id == farm_id,
                    Task.breeding_record_id == breeding_id,
                    Task.title_key == KID_COCCIDIOSIS_CHECK_KEY,
                )
            )
        ).scalar_one()


async def test_a_confirmed_case_puts_toltrazuril_at_day_28_for_its_windows_litters(
    client: httpx.AsyncClient,
) -> None:
    """Litter A (kidded 30 days ago) has coccidiosis confirmed at 28 days
    old. Litter B, kidded 20 days ago, still has its day-28 check pending: it
    now gives toltrazuril 20 mg/kg once to each kid up to 6 weeks and 20 kg
    not yet treated. Litter A's own check keeps the sample rule: its kids
    were treated with the pen on confirmation. Litter E, kidded 78 days ago
    (48 days before A), is in another window and keeps the sample rule.
    Litter C, kidded today (30 days after A), gets toltrazuril at its
    kidding. Withdrawing the confirmation puts B and C back on the sample
    rule.

    Re-baselined by the verification round 1 repair (register LITTER-CHECKS:
    toltrazuril "for its remaining litters", "once", "to 6 weeks/20 kg"):
    the flagged title is per kid, and the case litter keeps the sample rule
    (tests/test_kidding_litter_and_colostrum_round2.py R2-PW-01, R2-PW-08)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    litters: dict[str, JsonObject] = {}
    for name, kidded_days_ago in (("A", 30), ("B", 20), ("E", 78)):
        _doe, br = await pregnancy_bred_on(
            client, headers, f"KLC-PW-{name}", today() - timedelta(days=kidded_days_ago + 150)
        )
        litters[name] = await kid_on(
            client,
            headers,
            json_int(br["id"]),
            today() - timedelta(days=kidded_days_ago),
            [{"sex": "F"}],
        )
    resp = await confirm(client, headers, litters["A"]["id"], today() - timedelta(days=2))
    assert resp.status_code == 200, resp.text
    assert resp.json()["coccidiosis_confirmed_on"] == iso(today() - timedelta(days=2))
    b_check = await check_of(farm_id, litters["B"]["breeding_record_id"])
    e_check = await check_of(farm_id, litters["E"]["breeding_record_id"])
    a_check = await check_of(farm_id, litters["A"]["breeding_record_id"])
    assert b_check.title_args.get("toltrazuril") is True
    assert "toltrazuril 20 mg/kg once, kids to 6 weeks/20 kg not yet treated" in b_check.title
    assert "toltrazuril" not in e_check.title_args
    assert "toltrazuril" not in e_check.title
    assert a_check.status == "PENDING"
    assert "toltrazuril" not in a_check.title_args
    assert a_check.title == coccidiosis_check_title("KLC-PW-A-F", toltrazuril=False)

    _doe, br_c = await pregnancy_bred_on(client, headers, "KLC-PW-C", today() - timedelta(days=150))
    litter_c = await kid_on(client, headers, json_int(br_c["id"]), today(), [{"sex": "M"}])
    c_check = await check_of(farm_id, litter_c["breeding_record_id"])
    assert c_check.title_args.get("toltrazuril") is True
    assert COCCIDIOSIS_PROBLEM_WINDOW_DAYS == 46

    resp = await confirm(client, headers, litters["A"]["id"], None)
    assert resp.status_code == 200, resp.text
    assert resp.json()["coccidiosis_confirmed_on"] is None
    for breeding_id in (litters["B"]["breeding_record_id"], litter_c["breeding_record_id"]):
        check = await check_of(farm_id, breeding_id)
        assert "toltrazuril" not in check.title_args
        assert "pooled kid dung for oocysts" in check.title


async def test_a_case_confirmed_last_year_marks_the_same_window_this_year(
    client: httpx.AsyncClient,
) -> None:
    """A litter kidded a year ago had coccidiosis confirmed: a litter kidded
    today, the same window next year, gets toltrazuril at day 28; a case two
    years ago does not reach it."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    year_ago = add_months(today(), -12)
    _doe, old = await pregnancy_bred_on(client, headers, "KLC-LY", year_ago - timedelta(days=150))
    old_litter = await kid_on(client, headers, json_int(old["id"]), year_ago, [{"sex": "F"}])
    resp = await confirm(client, headers, old_litter["id"], year_ago + timedelta(days=30))
    assert resp.status_code == 200, resp.text
    _doe, br = await pregnancy_bred_on(client, headers, "KLC-TY", today() - timedelta(days=150))
    litter = await kid_on(client, headers, json_int(br["id"]), today(), [{"sex": "F"}])
    assert (await check_of(farm_id, litter["breeding_record_id"])).title_args.get("toltrazuril")

    other = await owner_with_farm(client, "two-years@farm.in")
    other_farm = int(other["X-Farm-Id"])
    two_years_ago = add_months(today(), -24)
    _doe, older = await pregnancy_bred_on(
        client, other, "KLC-2Y", two_years_ago - timedelta(days=150)
    )
    older_litter = await kid_on(client, other, json_int(older["id"]), two_years_ago, [{"sex": "F"}])
    assert (await confirm(client, other, older_litter["id"], two_years_ago)).status_code == 200
    _doe, now = await pregnancy_bred_on(client, other, "KLC-NOW", today() - timedelta(days=150))
    now_litter = await kid_on(client, other, json_int(now["id"]), today(), [{"sex": "F"}])
    assert (
        "toltrazuril"
        not in (await check_of(other_farm, now_litter["breeding_record_id"])).title_args
    )


async def test_a_confirmation_is_dated_after_the_kidding_and_needs_health_manage(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    _doe, br = await pregnancy_bred_on(client, headers, "KLC-11", today() - timedelta(days=160))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    litter = await kid_on(client, headers, json_int(br["id"]), ekd, [{"sex": "F"}])
    assert (
        await confirm(client, headers, litter["id"], ekd - timedelta(days=1))
    ).status_code == 422
    assert (
        await confirm(client, headers, litter["id"], today() + timedelta(days=2))
    ).status_code == 422
    assert (await confirm(client, headers, 2_000_000_000, today())).status_code == 404
    worker = await kidding_manager_headers(client, headers, "kidding-recorder@farm.in")
    assert (await confirm(client, worker, litter["id"], today())).status_code == 403


# ---------------------------------------------------------------------------
# The migration, both ways
# ---------------------------------------------------------------------------
def _migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("kidding_litter_and_colostrum_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(connection: Connection, direction: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def _columns(connection: Connection, table: str) -> set[str]:
    return {
        str(name)
        for (name,) in connection.execute(
            text("SELECT column_name FROM information_schema.columns WHERE table_name = :table"),
            {"table": table},
        )
    }


NEW_KIDDING_COLUMNS = {
    "dam_et_status",
    "dam_tt_status",
    "coccidiosis_confirmed_on",
    "coccidiosis_recorded_by_id",
    "coccidiosis_recorded_at",
}


async def test_the_migration_drops_and_restores_the_columns(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    _doe, br = await pregnancy_bred_on(client, headers, "KLC-MIG", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    litter = await kid_on(client, headers, json_int(br["id"]), ekd, [{"sex": "F"}])
    assert (await confirm(client, headers, litter["id"], today())).status_code == 200
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_apply, "downgrade")
            assert not NEW_KIDDING_COLUMNS & await connection.run_sync(_columns, "kidding_records")
            assert "colostral_et_protected" not in await connection.run_sync(
                _columns, "kid_entries"
            )
            await connection.run_sync(_apply, "upgrade")
            assert await connection.run_sync(_columns, "kidding_records") >= NEW_KIDDING_COLUMNS
            row = (
                await connection.execute(
                    text(
                        "SELECT dam_et_status, coccidiosis_confirmed_on FROM kidding_records "
                        "WHERE id = :id"
                    ),
                    {"id": litter["id"]},
                )
            ).one()
            assert tuple(row) == (None, None)
            # The constraints are back: a status outside the vocabulary, a
            # confirmation without its record time, and a stillborn kid's flag.
            for statement in (
                "UPDATE kidding_records SET dam_et_status = 'MAYBE' WHERE id = :id",
                "UPDATE kidding_records SET coccidiosis_confirmed_on = date WHERE id = :id",
            ):
                savepoint = await connection.begin_nested()
                with pytest.raises(Exception, match="check constraint"):
                    await connection.execute(text(statement), {"id": litter["id"]})
                await savepoint.rollback()
        finally:
            await transaction.rollback()


async def test_a_stillborn_kid_cannot_carry_a_colostral_flag(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    _doe, br = await pregnancy_bred_on(client, headers, "KLC-SB", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    litter = await kid_on(
        client, headers, json_int(br["id"]), ekd, [{"sex": "F", "status": "STILLBORN"}]
    )
    (kid,) = await kids_of(litter)
    assert kid["colostral_et_protected"] is None
    async with get_sessionmaker()() as db:
        with pytest.raises(Exception, match="ck_kid_entries_stillborn_no_colostral_flag"):
            await db.execute(
                text("UPDATE kid_entries SET colostral_et_protected = false WHERE id = :id"),
                {"id": kid["id"]},
            )
            await db.commit()


async def test_every_alive_kid_of_a_kidding_has_its_flag_stored(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    _doe, br = await pregnancy_bred_on(client, headers, "KLC-12", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    litter = await kid_on(
        client,
        headers,
        json_int(br["id"]),
        ekd,
        [
            {"sex": "F"},
            {
                "sex": "M",
                "status": "DIED",
                "mortality_reported_at": iso(ekd),
            },
        ],
    )
    async with get_sessionmaker()() as db:
        flags = (
            await db.execute(
                select(KidEntry.status, KidEntry.colostral_et_protected)
                .where(KidEntry.kidding_record_id == litter["id"])
                .order_by(KidEntry.id)
            )
        ).all()
    assert [tuple(row) for row in flags] == [("ALIVE", False), ("DIED", False)]
    # A kid that died at birth gets no day-7 duty.
    assert len(await pending_duties(int(headers["X-Farm-Id"]), KID_EARLY_ET_KEY)) == 1


# ---------------------------------------------------------------------------
# The English catalog says what the server's titles say
# ---------------------------------------------------------------------------
EN_TS = BACKEND_DIR.parent / "frontend" / "src" / "lib" / "i18n" / "en.ts"


def _english_catalog(key: str) -> str:
    if not EN_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/i18n/en.ts not present")
    source = EN_TS.read_text(encoding="utf-8")
    found = re.search(
        rf'^\s*"taskGen\.{re.escape(key)}":\s*\n?\s*"((?:[^"\\]|\\.)*)",', source, re.M
    )
    assert found is not None, key
    return found.group(1)


def test_the_english_catalog_titles_the_kiddings_duties_as_the_server_does() -> None:
    """The duty board renders each duty from its key: the English catalog,
    filled with the duty's args, must say exactly what the server's stored
    title says (a tag short enough to need no fitting)."""
    tag, dam = "G-7-K1", "G-7"
    server = {
        "kid_coccidiosis_check": (
            coccidiosis_check_title(dam, toltrazuril=False),
            {"tag": dam},
        ),
        "kid_coccidiosis_check_problem_window": (
            coccidiosis_check_title(dam, toltrazuril=True),
            {"tag": dam},
        ),
    }
    for key, (title, args) in server.items():
        assert _english_catalog(key).format(**args) == title, key
    catalog = {
        key: _english_catalog(key)
        for key in (
            "kid_weaning_parasite_check",
            "kid_early_et",
            "kid_early_et_booster",
            "post_kidding_et_tt",
            "post_kidding_tt",
            "dry_off_udder_check",
        )
    }
    assert catalog["kid_weaning_parasite_check"].format(tag=dam) == (
        f"Weaning parasite check: {dam}'s kids — FAMACHA every kid, pooled dung sample for worm "
        f"eggs and coccidia; {KID_WEANING_EPG_TREAT_ALL}+ eggs/g: deworm every kid, else only "
        "FAMACHA 3+; coccidia as at 4 weeks"
    )
    assert (
        catalog["kid_early_et"]
        .format(tag=tag, dam_tag=dam)
        .startswith(
            f"{KID_EARLY_ET_TITLE}: {tag} ({dam}'s litter), {KID_ET_UNPROTECTED_DAM_DAY} days old"
        )
    )
    assert catalog["kid_early_et_booster"].startswith(f"{KID_EARLY_ET_BOOSTER_TITLE}: {{tag}}")
    assert catalog["post_kidding_et_tt"].startswith(f"{POST_KIDDING_ET_TT_TITLE}: {{tag}}")
    # Re-baselined by the verification round 1 repair: the tetanus a dam owes
    # after kidding has one server title for both callers (her pre-kidding
    # dose, or her ET-only answer after kidding: register H06-PARTIAL).
    assert catalog["post_kidding_tt"].format(tag=dam) == post_kidding_tt_title(dam)
    assert (
        catalog["dry_off_udder_check"]
        .format(tag=dam, day=1, days=14)
        .startswith(f"Drying-off udder check: {dam}, day 1 of {DRY_OFF_UDDER_CHECK_DAYS}")
    )
