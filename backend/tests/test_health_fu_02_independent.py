"""health-fu-02, independent cases: pen treatment sets flag recent doses.

An unlinked pen review (``repeat_check``) lists, in sets of 250 in animal-id
order, the animals not yet recorded with the product for the review's date.
health-fu-02 makes such a review report the animals it lists that already
have the same type and product recorded in the 7 days around a set continued
another day (``recent_doses``), and another product of the same type on the
review's date (``same_day_other_products``); the writer refuses a recent dose
without ``recent_dose_acknowledged``.

These cases are written from the spec's failure scenario (a pen of 400 male
kids, set 1 of 250 recorded yesterday, the dialog reopened today) and from
the paths the new "Use <date>" button opens: it moves the review's date back
to the flagged dose's date, so the review must still see the doses recorded
after that date.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select

from app.api import health as health_api
from app.db import get_sessionmaker
from app.models import Animal, HealthEvent
from app.schemas.health import HealthBulkTargetPreviewOut, HealthEventIn
from app.utils import today

from .conftest import owner_with_farm
from .test_health_pen_sets import _seed_pen
from .test_health_safety import wait_for_lock_waiter

PRODUCT = "Oxytetracycline LA"
# medicine-fu-01 (pa-22): an antibiotic or NSAID record names the prescribing
# vet and the prescription's reference; the other products' rows take no
# prescription state and ignore the reference.
RX = {"vet_name": "Dr Rao", "prescription_ref": "Rx 1"}
RECENT_DOSE_DETAIL = (
    "Some of these animals already have this product recorded in the last 7 days; "
    "confirm the vet ordered a repeat"
)
SAME_DAY_REPEAT_DETAIL = (
    "Some of these animals already have this product recorded for this date; review again"
)


def _iso(value: date) -> str:
    return value.isoformat()


def _review(
    on: date,
    *,
    product: str = PRODUCT,
    kind: str = "TREATMENT",
    bucket: str = "MALE_KIDS",
) -> dict[str, object]:
    return {
        "scope": "bucket",
        "bucket": bucket,
        "repeat_check": {"type": kind, "date": _iso(on), "product_name": product},
        "allow_partial": True,
    }


def _pen_write(
    animal_ids: list[int],
    on: date,
    *,
    product: str | None = PRODUCT,
    kind: str = "TREATMENT",
    bucket: str = "MALE_KIDS",
    **extra: object,
) -> dict[str, object]:
    return {
        "scope": "bucket",
        "bucket": bucket,
        "type": kind,
        "product_name": product,
        "date": _iso(on),
        "expected_animal_ids": animal_ids,
        **RX,
        **extra,
    }


def _animal_write(
    animal_id: int, on: date, *, product: str = PRODUCT, kind: str = "TREATMENT"
) -> dict[str, object]:
    return {
        "scope": "animal",
        "animal_id": animal_id,
        "type": kind,
        "product_name": product,
        "date": _iso(on),
        **RX,
    }


async def _preview(
    client: httpx.AsyncClient, headers: dict[str, str], payload: dict[str, object]
) -> dict[str, Any]:
    response = await client.post("/api/health/events/preview", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict)
    return body


async def _post(
    client: httpx.AsyncClient, headers: dict[str, str], payload: dict[str, object]
) -> httpx.Response:
    return await client.post("/api/health/events", headers=headers, json=payload)


async def _doses(farm_id: int, *, product: str = PRODUCT) -> dict[int, list[date]]:
    """Each animal's recorded dates of this product (any type), oldest first."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthEvent.animal_id, HealthEvent.date)
                .where(
                    HealthEvent.farm_id == farm_id,
                    func.lower(func.btrim(HealthEvent.product_name)) == product.lower(),
                )
                .order_by(HealthEvent.animal_id, HealthEvent.date)
            )
        ).all()
    doses: dict[int, list[date]] = {}
    for animal_id, dose_date in rows:
        assert animal_id is not None
        doses.setdefault(int(animal_id), []).append(dose_date)
    return doses


async def _event_count(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(HealthEvent)
                    .where(HealthEvent.farm_id == farm_id)
                )
            ).scalar_one()
        )


def _flagged(review: dict[str, Any]) -> dict[int, str]:
    return {int(row["animal_id"]): str(row["date"]) for row in review["recent_doses"]}


# --- the spec's scenario, end to end ---------------------------------------


async def test_spec_scenario_400_male_kids_set_one_yesterday_reopened_today(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu02-ind-spec@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 400, prefix="SPEC")
    d1, d2 = today() - timedelta(days=1), today()

    first = await _preview(client, owner, _review(d1))
    assert first["target_animal_ids"] == pen[:250]
    assert first["recent_doses"] == [] and first["same_day_other_products"] == []
    assert (await _post(client, owner, _pen_write(pen[:250], d1))).status_code == 201

    # D2: the same 250 are listed again (nothing recorded for D2), each one
    # flagged with its D1 dose and the product as recorded.
    reopened = await _preview(client, owner, _review(d2))
    assert reopened["target_animal_ids"] == pen[:250]
    assert reopened["already_recorded_count"] == 0
    assert reopened["has_more"] is True
    assert reopened["recent_doses"] == [
        {"animal_id": animal_id, "date": _iso(d1), "product_name": PRODUCT}
        for animal_id in pen[:250]
    ]

    # Dosing that list is refused without the vet's word, and nothing is written.
    before = await _event_count(farm_id)
    refused = await _post(client, owner, _pen_write(pen[:250], d2))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL
    assert await _event_count(farm_id) == before

    # "Use D1": the 250 drop out and the 150 never dosed are listed, unflagged.
    finish = await _preview(client, owner, _review(d1))
    assert finish["target_animal_ids"] == pen[250:]
    assert finish["already_recorded_count"] == 250
    assert finish["has_more"] is False
    assert finish["recent_doses"] == []
    assert (await _post(client, owner, _pen_write(pen[250:], d1))).status_code == 201

    # Every animal of the pen has exactly one dose, on D1.
    assert await _doses(farm_id) == {animal_id: [d1] for animal_id in pen}


async def test_the_flag_reads_any_record_of_the_animal_not_only_pen_sets(
    client: httpx.AsyncClient,
) -> None:
    """A sick kid treated on its own yesterday is flagged in today's pen review."""
    owner = await owner_with_farm(client, email="hfu02-ind-single@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 6, prefix="ONE")
    yesterday = today() - timedelta(days=1)
    single = await _post(
        client, owner, _animal_write(pen[3], yesterday, product="oxytetracycline la")
    )
    assert single.status_code == 201, single.text

    review = await _preview(client, owner, _review(today()))
    assert review["target_animal_ids"] == pen
    assert review["recent_doses"] == [
        {"animal_id": pen[3], "date": _iso(yesterday), "product_name": "oxytetracycline la"}
    ]
    refused = await _post(client, owner, _pen_write(pen, today()))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL
    acknowledged = await _post(
        client, owner, _pen_write(pen, today(), recent_dose_acknowledged=True)
    )
    assert acknowledged.status_code == 201, acknowledged.text


async def test_the_report_covers_only_the_set_it_lists(client: httpx.AsyncClient) -> None:
    """recent_doses is computed over the listed set; the next set gets its own."""
    owner = await owner_with_farm(client, email="hfu02-ind-sets@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 300, prefix="SET")
    three_days = today() - timedelta(days=3)
    assert (await _post(client, owner, _animal_write(pen[280], three_days))).status_code == 201

    first = await _preview(client, owner, _review(today()))
    assert first["target_animal_ids"] == pen[:250]
    assert first["recent_doses"] == []
    assert (await _post(client, owner, _pen_write(pen[:250], today()))).status_code == 201

    second = await _preview(client, owner, _review(today()))
    assert second["target_animal_ids"] == pen[250:]
    assert second["already_recorded_count"] == 250
    assert _flagged(second) == {pen[280]: _iso(three_days)}
    refused = await _post(client, owner, _pen_write(pen[250:], today()))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL


async def test_a_dose_recorded_between_review_and_write_is_caught_by_the_writer(
    client: httpx.AsyncClient,
) -> None:
    """The review saw no recent dose; another tablet records yesterday's set
    before this one saves: the writer re-checks and refuses."""
    owner = await owner_with_farm(client, email="hfu02-ind-stale@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 12, prefix="STALE")
    yesterday = today() - timedelta(days=1)

    stale = await _preview(client, owner, _review(today()))
    assert stale["recent_doses"] == []
    # The other tablet: the same pen under yesterday's date.
    assert (await _post(client, owner, _pen_write(pen[:5], yesterday))).status_code == 201

    before = await _event_count(farm_id)
    refused = await _post(client, owner, _pen_write(stale["target_animal_ids"], today()))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL
    assert await _event_count(farm_id) == before


async def test_the_tick_never_waives_the_same_day_repeat(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="hfu02-ind-sameday@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 4, prefix="SD")
    assert (await _post(client, owner, _pen_write(pen, today()))).status_code == 201
    repeated = await _post(client, owner, _pen_write(pen, today(), recent_dose_acknowledged=True))
    assert repeated.status_code == 409, repeated.text
    assert repeated.json()["detail"] == SAME_DAY_REPEAT_DETAIL
    assert await _doses(farm_id) == {animal_id: [today()] for animal_id in pen}


async def test_a_needless_tick_is_harmless_and_animal_scope_ignores_the_window(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu02-ind-needless@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 3, prefix="ND")
    # No recent dose: a tick sent anyway changes nothing.
    first = await _post(
        client, owner, _pen_write(pen, today() - timedelta(days=2), recent_dose_acknowledged=True)
    )
    assert first.status_code == 201, first.text
    # One animal's own record is not a pen set (out of scope): not refused.
    single = await _post(client, owner, _animal_write(pen[0], today()))
    assert single.status_code == 201, single.text


async def test_the_writer_matches_the_product_like_the_review(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="hfu02-ind-match@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 3, prefix="MT")
    two_days = today() - timedelta(days=2)
    assert (
        await _post(client, owner, _pen_write(pen, two_days, product=" oxytetracycline LA "))
    ).status_code == 201

    # Case and padding: the same product, refused.
    padded = await _post(client, owner, _pen_write(pen, today(), product="OXYTETRACYCLINE LA  "))
    assert padded.status_code == 409, padded.text
    assert padded.json()["detail"] == RECENT_DOSE_DETAIL
    # The same product under another type is another treatment. (A vitamin:
    # medicine-register's repair (I18) refuses a deworming record that names
    # only an antibiotic, since it gives no dewormer.)
    dewormed = await _post(client, owner, _pen_write(pen, today(), kind="VITAMIN"))
    assert dewormed.status_code == 201, dewormed.text
    # Another product of the same type is not refused.
    other = await _post(client, owner, _pen_write(pen, today(), product="Meloxicam"))
    assert other.status_code == 201, other.text


async def test_the_review_reports_a_vaccine_round_dose_typed_the_same(
    client: httpx.AsyncClient,
) -> None:
    """A dose recorded by any path (here a row as a linked round writes it)
    is a recent dose of the same type and product."""
    owner = await owner_with_farm(client, email="hfu02-ind-vaccine@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 3, prefix="VAC", bucket="FOUNDATION", sex="F")
    five = today() - timedelta(days=5)
    async with get_sessionmaker()() as db:
        db.add(
            HealthEvent(
                farm_id=farm_id,
                animal_id=pen[1],
                date=five,
                type="VACCINE",
                product_name="PPR vaccine",
            )
        )
        await db.commit()
    review = await _preview(
        client, owner, _review(today(), product="ppr vaccine", kind="VACCINE", bucket="FOUNDATION")
    )
    assert review["target_animal_ids"] == pen
    assert review["recent_doses"] == [
        {"animal_id": pen[1], "date": _iso(five), "product_name": "PPR vaccine"}
    ]


async def test_departed_and_other_pen_animals_are_not_reported(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu02-ind-departed@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 4, prefix="DP")
    elsewhere = await _seed_pen(farm_id, 2, prefix="DP-F", bucket="FOUNDATION", sex="F")
    yesterday = today() - timedelta(days=1)
    for animal_id in [pen[0], elsewhere[0]]:
        assert (await _post(client, owner, _animal_write(animal_id, yesterday))).status_code == 201
    async with get_sessionmaker()() as db:
        sold = await db.get(Animal, pen[0])
        assert sold is not None
        sold.status = "SOLD"
        sold.status_date = today()
        await db.commit()

    review = await _preview(client, owner, _review(today()))
    assert review["target_animal_ids"] == pen[1:]
    assert review["recent_doses"] == []
    assert review["same_day_other_products"] == []


async def test_other_products_the_same_day_are_reported_for_the_listed_set_only(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu02-ind-others@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 400, prefix="OP")
    on = today()
    # Set 1 typed "Oxytet LA"; set 2 is about to be typed in full.
    assert (
        await _post(client, owner, _pen_write(pen[:250], on, product="Oxytet LA"))
    ).status_code == 201
    review = await _preview(client, owner, _review(on))
    assert review["target_animal_ids"] == pen[:250]
    assert review["already_recorded_count"] == 0
    assert review["recent_doses"] == []
    assert review["same_day_other_products"] == [
        {"animal_id": animal_id, "product_name": "Oxytet LA"} for animal_id in pen[:250]
    ]
    # Typing the recorded name drops them out: the review then lists set 2.
    retyped = await _preview(client, owner, _review(on, product="oxytet la"))
    assert retyped["target_animal_ids"] == pen[250:]
    assert retyped["already_recorded_count"] == 250
    assert retyped["same_day_other_products"] == []


async def test_a_second_farm_never_sees_or_trips_on_the_first_farms_doses(
    client: httpx.AsyncClient,
) -> None:
    alpha = await owner_with_farm(client, email="hfu02-ind-alpha@farm.in", farm_name="Alpha")
    beta = await owner_with_farm(client, email="hfu02-ind-beta@farm.in", farm_name="Beta")
    alpha_pen = await _seed_pen(int(alpha["X-Farm-Id"]), 3, prefix="AL")
    beta_pen = await _seed_pen(int(beta["X-Farm-Id"]), 3, prefix="BE")
    yesterday = today() - timedelta(days=1)
    assert (await _post(client, alpha, _pen_write(alpha_pen, yesterday))).status_code == 201

    review = await _preview(client, beta, _review(today()))
    assert review["target_animal_ids"] == beta_pen
    assert review["recent_doses"] == []
    assert (await _post(client, beta, _pen_write(beta_pen, today()))).status_code == 201
    # Alpha's own animals cannot be named in Beta's write.
    crossed = await _post(client, beta, _pen_write(alpha_pen, today()))
    assert crossed.status_code != 201


def test_the_new_fields_are_additive_with_safe_defaults() -> None:
    preview_fields = HealthBulkTargetPreviewOut.model_fields
    assert preview_fields["recent_doses"].is_required() is False
    assert preview_fields["same_day_other_products"].is_required() is False
    event_field = HealthEventIn.model_fields["recent_dose_acknowledged"]
    assert event_field.is_required() is False
    assert event_field.default is False
    assert health_api.RECENT_DOSE_DETAIL == RECENT_DOSE_DETAIL


# --- the "Use <date>" path: a review moved back to the flagged date ---------


async def test_use_date_review_still_flags_animals_treated_after_that_date(
    client: httpx.AsyncClient,
) -> None:
    """A pen's set 1 was recorded three days ago; two days later five sick
    kids of the rest of the pen were treated on their own with the same
    product. Today the dialog flags set 1 with its date, and "Use <that date>"
    reviews the pen on it: the five, treated after that date, must not be
    listed as needing the dose with no warning."""
    owner = await owner_with_farm(client, email="hfu02-ind-usedate@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 300, prefix="UD")
    set_day = today() - timedelta(days=3)
    sick_day = today() - timedelta(days=1)
    first = await _preview(client, owner, _review(set_day))
    assert first["target_animal_ids"] == pen[:250]
    assert (await _post(client, owner, _pen_write(pen[:250], set_day))).status_code == 201
    sick = pen[260:265]
    for animal_id in sick:
        assert (await _post(client, owner, _animal_write(animal_id, sick_day))).status_code == 201

    reopened = await _preview(client, owner, _review(today()))
    assert reopened["target_animal_ids"] == pen[:250]
    assert set(_flagged(reopened).values()) == {_iso(set_day)}

    # The button "Use <set_day>" moves the review to that date.
    finish = await _preview(client, owner, _review(set_day))
    assert finish["target_animal_ids"] == pen[250:]
    assert finish["already_recorded_count"] == 250
    # The five sick kids had the product yesterday: they must be flagged, and
    # a write without the vet's tick must not dose them again.
    flagged = _flagged(finish)
    written = await _post(client, owner, _pen_write(pen[250:], set_day))
    twice = sorted(
        animal_id for animal_id, dates in (await _doses(farm_id)).items() if len(dates) > 1
    )
    assert (flagged, written.status_code, twice) == (
        dict.fromkeys(sick, _iso(sick_day)),
        409,
        [],
    ), written.text[:300]
    assert written.json()["detail"] == RECENT_DOSE_DETAIL


async def test_a_set_backdated_after_it_was_recorded_today_is_not_written_twice(
    client: httpx.AsyncClient,
) -> None:
    """A set recorded under today's date, then reviewed and written again with
    the date box set back to yesterday (as "Use <date>" does): the review
    must still see today's doses, and the writer must not record each animal
    a second time without the vet's tick."""
    owner = await owner_with_farm(client, email="hfu02-ind-backdated@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 20, prefix="BD")
    yesterday = today() - timedelta(days=1)
    assert (await _post(client, owner, _pen_write(pen, today()))).status_code == 201

    review = await _preview(client, owner, _review(yesterday))
    assert review["target_animal_ids"] == pen
    flagged = _flagged(review)
    written = await _post(client, owner, _pen_write(pen, yesterday))
    doses = await _doses(farm_id)
    assert (flagged, written.status_code, doses) == (
        dict.fromkeys(pen, _iso(today())),
        409,
        {animal_id: [today()] for animal_id in pen},
    ), written.text[:300]
    assert written.json()["detail"] == RECENT_DOSE_DETAIL


# --- round 2: races, the "Use <date>" chain, doses on both sides ------------


def _within_window(dose_day: date, on: date) -> bool:
    return dose_day != on and abs((dose_day - on).days) <= health_api.RECENT_DOSE_WINDOW_DAYS


async def test_two_tablets_saving_one_set_under_two_dates_at_once_dose_each_animal_once(
    client: httpx.AsyncClient,
) -> None:
    """One tablet saves the pen's set under yesterday, another the same set
    under today, at the same moment. Whichever commits second must see the
    first one's doses under the animal locks and be refused."""
    owner = await owner_with_farm(client, email="hfu02-ind2-race@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 20, prefix="R2RACE")
    yesterday = today() - timedelta(days=1)

    holder = get_sessionmaker()()
    await holder.execute(select(Animal.id).where(Animal.id == pen[0]).with_for_update())
    requests = [
        asyncio.create_task(_post(client, owner, _pen_write(pen, yesterday))),
        asyncio.create_task(_post(client, owner, _pen_write(pen, today()))),
    ]
    try:
        await wait_for_lock_waiter(2)
        await holder.rollback()
        async with asyncio.timeout(10):
            responses = await asyncio.gather(*requests)
    finally:
        await holder.rollback()
        await holder.close()
        for request in requests:
            if not request.done():
                request.cancel()
    assert sorted(response.status_code for response in responses) == [201, 409]
    refused = next(response for response in responses if response.status_code == 409)
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL
    doses = await _doses(farm_id)
    assert set(doses) == set(pen)
    assert all(len(dates) == 1 for dates in doses.values()), doses


async def test_following_each_reviews_latest_date_never_writes_a_second_dose_unticked(
    client: httpx.AsyncClient,
) -> None:
    """Set 1 (250 of 300) three days ago; five kids of the rest treated on
    their own yesterday. The crew follows every review's "Use <latest
    flagged date>" and tries to save each listed set without the tick. Every
    review must flag exactly the listed animals with the product within 7
    days of its date (each with its latest such dose), every unticked save
    of a flagged set must be refused, and nobody may end up with two doses."""
    owner = await owner_with_farm(client, email="hfu02-ind2-chain@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 300, prefix="R2CH")
    set_day = today() - timedelta(days=3)
    sick_day = today() - timedelta(days=1)
    assert (await _post(client, owner, _pen_write(pen[:250], set_day))).status_code == 201
    sick = pen[260:265]
    for animal_id in sick:
        assert (await _post(client, owner, _animal_write(animal_id, sick_day))).status_code == 201

    on = today()
    visited: list[date] = []
    for _ in range(4):
        visited.append(on)
        doses = await _doses(farm_id)
        review = await _preview(client, owner, _review(on))
        listed = review["target_animal_ids"]
        expected = {
            animal_id: _iso(max(day for day in doses[animal_id] if _within_window(day, on)))
            for animal_id in listed
            if any(_within_window(day, on) for day in doses.get(animal_id, []))
        }
        assert _flagged(review) == expected, on
        if not expected:
            break
        written = await _post(client, owner, _pen_write(listed, on))
        assert written.status_code == 409, written.text
        assert written.json()["detail"] == RECENT_DOSE_DETAIL
        on = date.fromisoformat(max(expected.values()))
    after = await _doses(farm_id)
    assert all(len(dates) == 1 for dates in after.values()), after
    assert sorted(after) == sorted([*pen[:250], *sick]), visited


async def test_a_backdated_review_reports_each_animals_latest_dose_on_either_side(
    client: httpx.AsyncClient,
) -> None:
    """Reviewed three days back: an animal dosed five days ago and yesterday
    is reported with yesterday (the latest, after the review's date); one
    dosed only five days ago with that day; one dosed eleven days ago (8
    before the review's date) not at all."""
    owner = await owner_with_farm(client, email="hfu02-ind2-sides@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 4, prefix="R2SD")
    five, one, eleven = (today() - timedelta(days=n) for n in (5, 1, 11))
    for animal_id, day in ((pen[0], five), (pen[0], one), (pen[1], five), (pen[2], eleven)):
        assert (await _post(client, owner, _animal_write(animal_id, day))).status_code == 201

    on = today() - timedelta(days=3)
    review = await _preview(client, owner, _review(on))
    assert review["target_animal_ids"] == pen
    assert review["recent_doses"] == [
        {"animal_id": pen[0], "date": _iso(one), "product_name": PRODUCT},
        {"animal_id": pen[1], "date": _iso(five), "product_name": PRODUCT},
    ]
    refused = await _post(client, owner, _pen_write(pen, on))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL
    # The animals with no dose in the window are written without the tick.
    clean = await _post(client, owner, _pen_write(pen[2:], on))
    assert clean.status_code == 201, clean.text


async def test_a_pen_write_with_no_date_is_checked_on_the_farm_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu02-ind2-nodate@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 5, prefix="R2ND")
    yesterday = today() - timedelta(days=1)
    assert (await _post(client, owner, _pen_write(pen[:2], yesterday))).status_code == 201

    undated = {key: value for key, value in _pen_write(pen, today()).items() if key != "date"}
    refused = await _post(client, owner, undated)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL
    accepted = await _post(client, owner, {**undated, "recent_dose_acknowledged": True})
    assert accepted.status_code == 201, accepted.text
    assert await _doses(farm_id) == {
        **{animal_id: [yesterday, today()] for animal_id in pen[:2]},
        **{animal_id: [today()] for animal_id in pen[2:]},
    }


async def test_a_dung_check_set_is_tracked_like_a_dose(client: httpx.AsyncClient) -> None:
    """A FECAL_EXAM pen set continued two days later flags its animals; the
    same name recorded as another type does not."""
    owner = await owner_with_farm(client, email="hfu02-ind2-fecal@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 6, prefix="R2FE")
    check = "McMaster egg count"
    two_days = today() - timedelta(days=2)
    first = await _post(
        client, owner, _pen_write(pen[:3], two_days, product=check, kind="FECAL_EXAM")
    )
    assert first.status_code == 201, first.text
    exam = await _post(client, owner, _pen_write(pen[3:4], two_days, product=check, kind="EXAM"))
    assert exam.status_code == 201, exam.text

    review = await _preview(client, owner, _review(today(), product=check, kind="FECAL_EXAM"))
    assert review["target_animal_ids"] == pen
    assert _flagged(review) == dict.fromkeys(pen[:3], _iso(two_days))
    refused = await _post(client, owner, _pen_write(pen, today(), product=check, kind="FECAL_EXAM"))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL
    rest = await _post(
        client, owner, _pen_write(pen[3:], today(), product=check, kind="FECAL_EXAM")
    )
    assert rest.status_code == 201, rest.text
