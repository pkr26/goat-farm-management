"""medicine-register, verification round 3 repair: a course is judged on every
dose day (register Q14, H07-VALUES, Q18, CAL-DEWORMING; plan I5, R14-R17).

A course given on several days is recorded once, on its first day, with
'Days given' (P2 step 3). Each of its days is a dose of each of the record's
medicines, so each goat's cautions judge every one of them, never the first
day alone, exactly as the same doses recorded day by day are judged:

* levamisole: the gestation on the course's last dose day (Q14: none from
  day 100); a 3-day course begun on day 98 doses her on day 100;
* albendazole: her age (and an open pregnancy) on the course's last dose day
  (H07-VALUES / R16: none for a female 6 months or older on the dose day);
  the check's dose line agrees;
* a salicylanilide given on more than one day of a course repeats itself
  less than 21 days apart (Q18), and each day of a closantel course, this
  record's and every earlier one's, is a dose toward the 3 a year
  (CAL-DEWORMING), in the caution and in closantel_dose_dates alike.

The medicine check returns exactly the write's cautions. The tester's oracles
are test_medicine_register_independent.py::test_r3_*.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx

from app.db import get_sessionmaker
from app.models import BreedingRecord
from app.models import medicine_reference as ref
from app.services.medicines import closantel_dose_dates
from app.utils import add_months, today

from .conftest import owner_with_farm
from .medicine_register_helpers import (
    days_ago,
    make_goat,
    record,
    register_product,
    set_bucket,
    stored,
)

REPO = Path(__file__).resolve().parents[2]
CHECK = "/api/health/events/medicine-check"
D = date(2027, 3, 10)
LEV = "LEVAMISOLE_LATE_PREGNANCY"
ALB = "ALBENDAZOLE_FEMALE"
SAL = "SALICYLANILIDE_REPEAT"
CLO = "CLOSANTEL_YEARLY_LIMIT"


def _jsonable(body: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value.isoformat() if isinstance(value, date) else value for key, value in body.items()
    }


async def check(client: httpx.AsyncClient, owner: dict[str, str], **body: Any) -> dict[str, Any]:
    resp = await client.post(CHECK, json=_jsonable(body), headers=owner)
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = resp.json()
    return out


def cautions(body: dict[str, Any]) -> list[tuple[str, int | None, dict[str, Any]]]:
    return [
        (caution["kind"], caution["animal_id"], caution.get("params") or {})
        for caution in body["cautions"]
    ]


def kinds(resp: httpx.Response) -> list[str]:
    params: dict[str, Any] = resp.json()["params"]
    out: list[str] = params["kinds"]
    return out


async def pregnant_since(animal_id: int, farm_id: int, served: date) -> None:
    """An open, confirmed pregnancy served on ``served``."""
    async with get_sessionmaker()() as db:
        db.add(
            BreedingRecord(
                farm_id=farm_id,
                doe_id=animal_id,
                service_origin="EXTERNAL",
                service_date_estimated=True,
                method="NATURAL",
                breeding_date=served,
                outcome="CONFIRMED_PREGNANT",
                pregnant=True,
                ultrasound_done=True,
                ultrasound_result_date=today(),
                expected_kidding_date=served + timedelta(days=150),
            )
        )
        await db.commit()


# ---------------------------------------------------------------------------
# The pure rules
# ---------------------------------------------------------------------------


def test_r3_a_course_is_a_dose_on_each_of_its_days() -> None:
    assert ref.course_dose_days(D, D) == (D,)
    assert ref.course_dose_days(D, D + timedelta(days=2)) == (
        D,
        D + timedelta(days=1),
        D + timedelta(days=2),
    )
    # A malformed span is its first day only.
    assert ref.course_dose_days(D, D - timedelta(days=1)) == (D,)
    assert len(ref.course_dose_days(D, D + timedelta(days=ref.MAX_COURSE_DAYS - 1))) == 30


def test_r3_each_day_of_a_closantel_course_counts_toward_the_yearly_limit() -> None:
    def days(*offsets: int) -> list[date]:
        return [D + timedelta(days=offset) for offset in offsets]

    # A single dose reads as closantel_window_exceeded does.
    assert ref.closantel_course_exceeded(days(0), days(-300, -200, -100)) == 4
    assert ref.closantel_course_exceeded(days(0), days(-365, -200, -100)) is None
    # The course's own days are doses: two are allowed, four are not.
    assert ref.closantel_course_exceeded(days(0, 1), []) is None
    assert ref.closantel_course_exceeded(days(0, 1, 2), []) is None
    assert ref.closantel_course_exceeded(days(0, 1, 2, 3), []) == 4
    assert ref.closantel_course_exceeded(days(0, 1), days(-100, -50)) == 4
    # An earlier course's second day falls inside the window its first day
    # misses.
    assert ref.closantel_course_exceeded(days(0), days(-365, -364, -200, -100)) == 4
    assert ref.closantel_course_exceeded(days(0), days(-365, -200, -100)) is None
    # A course whose later days reach a window its first day does not.
    assert ref.closantel_course_exceeded(days(0, 1), days(-363, -362)) == 4
    assert ref.closantel_course_exceeded(days(0), days(-365, -364)) is None


def test_r3_a_salicylanilide_on_more_than_one_day_repeats_itself() -> None:
    later = D + timedelta(days=1)
    assert ref.salicylanilide_course_repeats(("closantel",), D, later)
    assert ref.salicylanilide_course_repeats(("fenbendazole", "oxyclozanide"), D, later)
    assert not ref.salicylanilide_course_repeats(("closantel",), D, D)
    assert not ref.salicylanilide_course_repeats(("fenbendazole", "levamisole"), D, later)


# ---------------------------------------------------------------------------
# Q14 / R17: no levamisole from gestation day 100, on any day of a course
# ---------------------------------------------------------------------------


async def test_r3_a_levamisole_course_is_judged_on_its_last_dose_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = (await make_goat(client, owner, "R3-LV", age_days=700))["id"]
    await set_bucket(doe, "PREGNANCY_EARLY")
    # Gestation day 98 today: a 2-day course doses days 98 and 99, a 3-day
    # course days 98 to 100.
    await pregnant_since(doe, farm_id, today() - timedelta(days=98))
    body: dict[str, Any] = {"type": "DEWORMING", "product_name": "Levamisole"}
    assert cautions(await check(client, owner, animal_ids=[doe], **body)) == []
    assert cautions(await check(client, owner, animal_ids=[doe], course_days=2, **body)) == []
    three = await check(client, owner, animal_ids=[doe], course_days=3, **body)
    assert cautions(three) == [(LEV, doe, {"gestation_day": 100, "course_days": 3})]
    refused = await record(client, owner, expect=409, animal_id=doe, course_days=3, **body)
    assert kinds(refused) == [LEV]
    assert await stored(doe) == []
    # A course begun three days ago ended on day 98: no dose on day 100.
    backdated = await check(
        client, owner, animal_ids=[doe], date=days_ago(3), course_days=3, **body
    )
    assert cautions(backdated) == []
    (saved,) = (
        await record(
            client,
            owner,
            animal_id=doe,
            course_days=3,
            medicine_cautions_acknowledged=[{"kind": LEV, "animal_id": doe}],
            **body,
        )
    ).json()
    assert saved["medicine_cautions"] == [LEV]
    assert saved["course_days"] == 3


async def test_r3_a_pen_course_leaves_levamisole_out_for_the_doe_it_would_reach(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    late = (await make_goat(client, owner, "R3-PL", age_days=700))["id"]
    early = (await make_goat(client, owner, "R3-PE", age_days=700))["id"]
    for animal_id in (late, early):
        await set_bucket(animal_id, "PREGNANCY_EARLY")
    await pregnant_since(late, farm_id, today() - timedelta(days=97))
    await pregnant_since(early, farm_id, today() - timedelta(days=60))
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30)])
    pen = sorted([late, early])
    body: dict[str, Any] = {
        "type": "DEWORMING",
        "scope": "bucket",
        "product_ids": [fen["id"], lev["id"]],
        "course_days": 3,
    }
    # The 3-day course ends on day 99 for her: no caution.
    assert cautions(await check(client, owner, animal_ids=pen, **body)) == []
    body["course_days"] = 4
    four = await check(client, owner, animal_ids=pen, **body)
    assert cautions(four) == [(LEV, late, {"gestation_day": 100, "course_days": 4})]
    write: dict[str, Any] = {**body, "bucket": "PREGNANCY_EARLY", "expected_animal_ids": pen}
    refused = await record(client, owner, expect=409, **write)
    assert kinds(refused) == [LEV]
    assert refused.json()["params"]["tags"] == ["R3-PL"]
    omit = [{"animal_id": late, "product_id": lev["id"]}]
    assert cautions(await check(client, owner, animal_ids=pen, omitted_products=omit, **body)) == []
    rows = {
        event["animal_id"]: event
        for event in (await record(client, owner, omitted_products=omit, **write)).json()
    }
    assert rows[late]["substances"] == ["fenbendazole"]
    assert rows[late]["medicine_cautions"] == []
    assert rows[early]["substances"] == ["fenbendazole", "levamisole"]


# ---------------------------------------------------------------------------
# H07-VALUES / R16: no albendazole for a female 6 months or older, on any day
# of a course; the check's dose line agrees
# ---------------------------------------------------------------------------


async def test_r3_an_albendazole_course_is_judged_on_her_age_on_its_last_dose_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    born = add_months(today() + timedelta(days=4), -6)
    # Under 6 months today (month-end clamping moves a date by at most three
    # days), 6 months old on day 5 of a course begun today.
    assert born > add_months(today(), -6)
    female = (
        await make_goat(
            client,
            owner,
            "R3-AB",
            age_days=None,
            bucket="FEMALE_KIDS",
            date_of_birth=born.isoformat(),
            weight_kg=18.0,
        )
    )["id"]
    alb = await register_product(
        client, owner, "Albendazole 2.5%", ingredients=[("albendazole", 25)]
    )
    body: dict[str, Any] = {"type": "DEWORMING", "animal_ids": [female], "product_ids": [alb["id"]]}
    once = await check(client, owner, **body)
    assert cautions(once) == []
    assert [line["note"] for line in once["doses"]] == [None]
    for course in range(2, 6):
        answer = await check(client, owner, course_days=course, **body)
        six = born <= add_months(today() + timedelta(days=course - 1), -6)
        assert (cautions(answer) == [(ALB, female, {})]) is six, course
        assert [line["note"] for line in answer["doses"]] == (
            ["NO_ALBENDAZOLE"] if six else [None]
        ), course
    refused = await record(
        client,
        owner,
        expect=409,
        animal_id=female,
        type="DEWORMING",
        product_ids=[alb["id"]],
        course_days=5,
    )
    assert kinds(refused) == [ALB]
    assert await stored(female) == []


# ---------------------------------------------------------------------------
# Q18 / CAL-DEWORMING / R14 / R15: a closantel course is that many doses
# ---------------------------------------------------------------------------


async def test_r3_a_closantel_course_repeats_itself_and_counts_each_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = (await make_goat(client, owner, "R3-CC", sex="M", age_days=500))["id"]
    body: dict[str, Any] = {"type": "DEWORMING", "product_name": "Closantel"}
    assert cautions(await check(client, owner, animal_ids=[goat], **body)) == []
    two = await check(client, owner, animal_ids=[goat], course_days=2, **body)
    assert cautions(two) == [(SAL, goat, {"course_days": 2})]
    four = await check(client, owner, animal_ids=[goat], course_days=4, **body)
    assert cautions(four) == [(SAL, goat, {"course_days": 4}), (CLO, goat, {"count": 4})]
    refused = await record(client, owner, expect=409, animal_id=goat, course_days=4, **body)
    assert kinds(refused) == [SAL, CLO]
    assert await stored(goat) == []
    (saved,) = (
        await record(
            client,
            owner,
            animal_id=goat,
            date=days_ago(3),
            course_days=4,
            medicine_cautions_acknowledged=[
                {"kind": SAL, "animal_id": goat},
                {"kind": CLO, "animal_id": goat},
            ],
            **body,
        )
    ).json()
    assert saved["medicine_cautions"] == [SAL, CLO]
    # Every day of the course is a dose in the cull list's history.
    async with get_sessionmaker()() as db:
        dates = await closantel_dose_dates(db, farm_id, [goat], today())
        before = await closantel_dose_dates(db, farm_id, [goat], days_ago(2))
    assert dates[goat] == [days_ago(n) for n in (3, 2, 1, 0)]
    # Days after the day asked about are not counted yet.
    assert before[goat] == [days_ago(3), days_ago(2)]


async def test_r3_an_earlier_course_counts_each_of_its_days_toward_the_limit(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "R3-CH", sex="M", age_days=900))["id"]
    control = (await make_goat(client, owner, "R3-CK", sex="M", age_days=900))["id"]
    # An acknowledged 2-day course 200 days ago, then one dose 100 days ago:
    # three doses in the year, so today's is the fourth. The control had the
    # same doses as single records 200 and 100 days ago: today's is its third.
    (course,) = (
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            product_name="Closantel",
            date=days_ago(200),
            course_days=2,
            medicine_cautions_acknowledged=[{"kind": SAL, "animal_id": goat}],
        )
    ).json()
    assert course["medicine_cautions"] == [SAL]
    for animal_id, day in ((goat, 100), (control, 200), (control, 100)):
        await record(
            client,
            owner,
            animal_id=animal_id,
            type="DEWORMING",
            product_name="Closantel",
            date=days_ago(day),
        )
    body: dict[str, Any] = {"type": "DEWORMING", "product_name": "Closantel"}
    fourth = await check(client, owner, animal_ids=[goat], **body)
    assert cautions(fourth) == [(CLO, goat, {"count": 4})]
    assert cautions(await check(client, owner, animal_ids=[control], **body)) == []
    refused = await record(client, owner, expect=409, animal_id=goat, **body)
    assert kinds(refused) == [CLO]
    assert len(await stored(goat)) == 2
    assert (await record(client, owner, expect=None, animal_id=control, **body)).status_code == 201


async def test_r3_a_record_held_to_amproliums_course_counts_its_closantel_each_day(
    client: httpx.AsyncClient,
) -> None:
    """The conservative reading: a record cannot say which medicine was given
    on which day, so with no 'Days given' amprolium's standard 5 days are the
    record's course and its closantel is cautioned as a 5-day course (record
    the closantel on its own record, Days given 1)."""
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "R3-AM", sex="M", age_days=120))["id"]
    amprolium = await register_product(
        client, owner, "Amprolium 20%", ingredients=[("amprolium", 200)]
    )
    closantel = await register_product(
        client, owner, "Closantel 5%", ingredients=[("closantel", 50)]
    )
    both = await check(
        client,
        owner,
        type="TREATMENT",
        animal_ids=[goat],
        product_ids=[amprolium["id"], closantel["id"]],
    )
    assert cautions(both) == [(SAL, goat, {"course_days": 5}), (CLO, goat, {"count": 5})]
    alone = await check(
        client, owner, type="TREATMENT", animal_ids=[goat], product_ids=[closantel["id"]]
    )
    assert cautions(alone) == []


# ---------------------------------------------------------------------------
# The docs state the rule
# ---------------------------------------------------------------------------


def squash(text: str) -> str:
    return " ".join(text.split())


def test_r3_the_docs_state_that_every_dose_day_of_a_course_is_judged() -> None:
    signoff = squash((REPO / "docs" / "clinical-signoff.md").read_text(encoding="utf-8"))
    for sentence in (
        # CAL-DEWORMING.
        "A course recorded once with 'Days given' is a dose of each of its medicines on each of "
        "its days, and each day is judged: a closantel-type drug given on more than one day is "
        "itself a repeat, each day of a closantel course counts toward the limit, and "
        "albendazole's age and levamisole's gestation are read on the course's last dose day.",
        # Q14.
        "and levamisole on any dose day from gestation day `NO_LEVAMISOLE_FROM_GESTATION_DAY` of "
        "an open pregnancy",
        "a course recorded once with 'Days given' is judged on its last dose day.",
        # Q18.
        "(`SALICYLANILIDE_REPEAT`), and so is one given on more than one day of a course recorded "
        "once with 'Days given'",
    ):
        assert sentence in signoff, sentence
    domain = squash((REPO / "docs" / "domain.md").read_text(encoding="utf-8"))
    assert (
        "a course recorded once is a dose of each of its medicines on each of its days, and the "
        "cautions about a drug judge every one of those days." in domain
    )
