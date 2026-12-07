"""Independent tests for breeding-05 (fe-livestock-5).

The Ultrasound result and Record loss dialogs now default to, and cap their
date at, the earlier of the farm's today and the recorded service date + 200
days (the longest goat gestation). Those dialogs are frontend only, and their
own tests answer from MSW mocks, so nothing there proves that the payload a
worker sends untouched is one the real server accepts.

These cases send exactly the bodies the dialogs build to the real API:

* a farm service past day 200: the loss dialog's default body closes the
  pregnancy, the doe leaves the pregnancy pens and can be served again (the
  finding's failure scenario), while one day later is still refused;
* the scan dialog's default "not pregnant" body at day 200 is accepted, one
  day later refused, and "not sure" there is refused (the dialog says the
  recheck window is closed);
* a pregnancy recorded from an estimated service date (breeding-01): its loss
  stops at the estimate + 200, not at the confirmation + 200 (the dialog caps
  at the former), while its kidding may still be recorded up to the
  confirmation + 200 (the dialog's "she may yet kid" hint), inclusive on that
  last day and closed the day after;
* an estimated record confirmed exactly 200 days after its estimate: the loss
  dialog's earliest and latest day coincide, and that one day is accepted.

Dates are offsets from the farm's own calendar day, so every assertion is
relative and deterministic.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import text

from app.db import get_sessionmaker
from app.models.species import GOAT_PROFILE
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_extended import (
    all_tasks,
    bred_doe,
    get_animal,
    get_breeding,
    iso,
    make_breeding,
    make_buck,
    make_doe,
    post_kidding,
    tasks_by_category,
    ultrasound,
)
from .type_helpers import Headers, JsonObject, json_int, json_object

MAX_GESTATION = GOAT_PROFILE.max_gestation_days
PREGNANCY_PENS = {"PREGNANCY_EARLY", "PREGNANCY_LATE", "DELIVERY"}


def ceiling(service: date) -> date:
    return service + timedelta(days=MAX_GESTATION)


def loss_body(loss_date: date) -> dict[str, object]:
    """What PregnancyLossDialog posts when only the date is set."""
    return {"loss_date": iso(loss_date), "cause": "UNKNOWN", "notes": None}


async def post_loss(
    client: httpx.AsyncClient, headers: Headers, record_id: int, loss_date: date
) -> httpx.Response:
    return await client.post(
        f"/api/breeding/{record_id}/abort", json=loss_body(loss_date), headers=headers
    )


async def post_scan(
    client: httpx.AsyncClient, headers: Headers, record_id: int, body: dict[str, object]
) -> httpx.Response:
    """What UltrasoundDialog posts: {result, date[, kid_count | recheck_on]}."""
    return await client.post(f"/api/breeding/{record_id}/ultrasound", json=body, headers=headers)


async def confirmed_farm_service(
    client: httpx.AsyncClient, headers: Headers, tag: str, days_ago: int
) -> JsonObject:
    """A herd service `days_ago` days back, confirmed at its day-32 check."""
    service = today() - timedelta(days=days_ago)
    _doe, _buck, br = await bred_doe(client, headers, tag, service)
    confirmed = await ultrasound(
        client, headers, json_int(br["id"]), date=iso(service + timedelta(days=32)), kid_count=2
    )
    assert confirmed.status_code == 200, confirmed.text
    return json_object(confirmed.json())


async def estimated_pregnancy(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    tag: str,
    *,
    estimate: date,
    confirmed_on: date,
    recorded_on: date,
) -> JsonObject:
    """A doe bought in kid, recorded (breeding-01) on `recorded_on`.

    The endpoint refuses an estimate more than 200 days before the day it is
    recorded, so a pregnancy whose estimate is now older than that was
    recorded earlier: only that day is moved back, every date in the body is
    real and in the past.
    """
    doe = await make_doe(client, headers, tag)
    with monkeypatch.context() as patch:
        patch.setattr("app.api.breeding.today", lambda *_args, **_kwargs: recorded_on)
        resp = await client.post(
            "/api/breeding/unrecorded-service",
            json={
                "doe_id": doe["id"],
                "estimated_service_date": iso(estimate),
                "confirmed_on": iso(confirmed_on),
            },
            headers=headers,
        )
    assert resp.status_code == 201, resp.text
    body = json_object(resp.json())
    assert body["service_date_estimated"] is True
    assert body["ultrasound_result_date"] == iso(confirmed_on)
    assert body["outcome"] == "CONFIRMED_PREGNANT"
    return body


# ---------------------------------------------------------------------------
# A. A farm service past day 200: the loss dialog's default body
# ---------------------------------------------------------------------------
async def test_loss_dialog_default_closes_a_pregnancy_past_day_200_and_frees_the_doe(
    client: httpx.AsyncClient,
) -> None:
    """The finding's failure scenario, end to end: a doe confirmed at day 32
    never kids (a false pregnancy). At day 230 the owner opens Record loss and
    saves it untouched. Before the fix the dialog sent today (always refused);
    now it sends the service + 200, which closes the pregnancy, takes her out
    of the pregnancy pens and lets her be served again."""
    owner = await owner_with_farm(client)
    br = await confirmed_farm_service(client, owner, "B5-FALSE", days_ago=230)
    record_id = json_int(br["id"])
    service = date.fromisoformat(str(br["breeding_date"]))
    doe_id = json_int(br["doe_id"])
    assert (await get_animal(client, owner, doe_id))["current_bucket"] in PREGNANCY_PENS

    # What the old dialog sent: refused, and the record stays open.
    old_default = await post_loss(client, owner, record_id, today())
    assert old_default.status_code == 422, old_default.text
    assert "200-day gestation window" in old_default.json()["detail"]

    saved = await post_loss(client, owner, record_id, ceiling(service))
    assert saved.status_code == 200, saved.text
    closed = json_object(saved.json())
    assert closed["outcome"] == "ABORTED"
    assert closed["loss_date"] == iso(ceiling(service))
    assert closed["loss_cause"] == "UNKNOWN"
    assert closed["loss_notes"] is None

    doe = await get_animal(client, owner, doe_id)
    assert doe["current_bucket"] == "RESTING"
    assert doe["current_bucket"] not in PREGNANCY_PENS
    # She is no longer held by an unresolved pregnancy: a new service of
    # hers is accepted.
    buck = await make_buck(client, owner, "B5-FALSE-NEXT")
    again = await make_breeding(client, owner, doe_id, json_int(buck["id"]))
    assert again["outcome"] == "PENDING"


async def test_loss_one_day_after_the_ceiling_is_refused_and_the_ceiling_itself_is_not(
    client: httpx.AsyncClient,
) -> None:
    """The dialog's cap is inclusive: day 200 saves, day 201 does not. A cap
    one day early would refuse a true loss on day 200; one day late would let
    the dialog send a date the server refuses."""
    owner = await owner_with_farm(client)
    br = await confirmed_farm_service(client, owner, "B5-EDGE", days_ago=215)
    record_id = json_int(br["id"])
    service = date.fromisoformat(str(br["breeding_date"]))

    late = await post_loss(client, owner, record_id, ceiling(service) + timedelta(days=1))
    assert late.status_code == 422, late.text
    assert "200-day gestation window" in late.json()["detail"]
    assert (await get_breeding(client, owner, record_id))["outcome"] == "CONFIRMED_PREGNANT"

    on_the_day = await post_loss(client, owner, record_id, ceiling(service))
    assert on_the_day.status_code == 200, on_the_day.text
    assert on_the_day.json()["loss_date"] == iso(ceiling(service))


# ---------------------------------------------------------------------------
# B. A service still waiting for its scan past day 200
# ---------------------------------------------------------------------------
async def test_scan_dialog_default_not_pregnant_body_on_day_200_is_accepted(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    service = today() - timedelta(days=230)
    _doe, _buck, br = await bred_doe(client, owner, "B5-SCAN", service)
    record_id = json_int(br["id"])

    old_default = await post_scan(
        client, owner, record_id, {"result": "NOT_PREGNANT", "date": iso(today())}
    )
    assert old_default.status_code == 409, old_default.text
    late = await post_scan(
        client,
        owner,
        record_id,
        {"result": "NOT_PREGNANT", "date": iso(ceiling(service) + timedelta(days=1))},
    )
    assert late.status_code == 409, late.text
    assert "200-day gestation window" in late.json()["detail"]
    assert (await get_breeding(client, owner, record_id))["outcome"] == "PENDING"

    saved = await post_scan(
        client, owner, record_id, {"result": "NOT_PREGNANT", "date": iso(ceiling(service))}
    )
    assert saved.status_code == 200, saved.text
    body = json_object(saved.json())
    assert body["outcome"] == "FAILED"
    assert body["ultrasound_result_date"] == iso(ceiling(service))


async def test_not_sure_on_day_200_is_refused_as_the_dialog_says(
    client: httpx.AsyncClient,
) -> None:
    """Past day 60 there is no "check again" (breeding-04): the dialog shows
    breeding.scan.validation.recheckClosed for Not sure on the day-200
    default, and the server refuses the same body."""
    owner = await owner_with_farm(client)
    service = today() - timedelta(days=230)
    _doe, _buck, br = await bred_doe(client, owner, "B5-UNSURE", service)
    record_id = json_int(br["id"])

    unsure = await post_scan(
        client,
        owner,
        record_id,
        {
            "result": "INCONCLUSIVE",
            "date": iso(ceiling(service)),
            "recheck_on": iso(ceiling(service) + timedelta(days=14)),
        },
    )
    assert unsure.status_code == 422, unsure.text
    stored = await get_breeding(client, owner, record_id)
    assert stored["outcome"] == "PENDING"
    assert stored["ultrasound_done"] is False


# ---------------------------------------------------------------------------
# C. A pregnancy recorded from an estimated service date (breeding-01)
# ---------------------------------------------------------------------------
async def test_estimated_service_loss_stops_at_the_estimate_plus_200_not_the_confirmation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loss dialog caps an estimated record at breeding_date + 200 even
    though her kidding window runs from the confirmation. That matches the
    server: one day past the estimate + 200 is refused although it is well
    inside the confirmation + 200."""
    owner = await owner_with_farm(client)
    estimate = today() - timedelta(days=215)
    confirmed_on = today() - timedelta(days=150)
    br = await estimated_pregnancy(
        client,
        owner,
        monkeypatch,
        "B5-EST",
        estimate=estimate,
        confirmed_on=confirmed_on,
        recorded_on=today() - timedelta(days=15),
    )
    record_id = json_int(br["id"])
    assert br["breeding_date"] == iso(estimate)

    past_estimate = await post_loss(client, owner, record_id, ceiling(estimate) + timedelta(days=1))
    assert ceiling(estimate) + timedelta(days=1) < ceiling(confirmed_on)
    assert past_estimate.status_code == 422, past_estimate.text
    assert "200-day gestation window" in past_estimate.json()["detail"]
    old_default = await post_loss(client, owner, record_id, today())
    assert old_default.status_code == 422, old_default.text
    assert (await get_breeding(client, owner, record_id))["outcome"] == "CONFIRMED_PREGNANT"

    saved = await post_loss(client, owner, record_id, ceiling(estimate))
    assert saved.status_code == 200, saved.text
    assert saved.json()["outcome"] == "ABORTED"
    assert saved.json()["loss_date"] == iso(ceiling(estimate))


async def test_estimated_service_past_its_ceiling_can_still_kid_until_confirmation_plus_200(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loss dialog tells a worker that such a doe "may yet kid: a kidding
    can be recorded up to {confirmation + 200}" while that day is today or
    later, and gives the plain limit from the day after. The server agrees on
    both sides of that line."""
    owner = await owner_with_farm(client)
    # Her kidding window ends today: a kidding today is accepted.
    last_day = await estimated_pregnancy(
        client,
        owner,
        monkeypatch,
        "B5-KID-LAST",
        estimate=today() - timedelta(days=230),
        confirmed_on=today() - timedelta(days=MAX_GESTATION),
        recorded_on=today() - timedelta(days=30),
    )
    assert ceiling(date.fromisoformat(str(last_day["ultrasound_result_date"]))) == today()
    kidded = await post_kidding(
        client, owner, json_int(last_day["id"]), date=iso(today()), kids=[{"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text

    # Her kidding window ended yesterday: a kidding today is refused, so the
    # dialog's plain hint is the true one.
    closed = await estimated_pregnancy(
        client,
        owner,
        monkeypatch,
        "B5-KID-CLOSED",
        estimate=today() - timedelta(days=231),
        confirmed_on=today() - timedelta(days=MAX_GESTATION + 1),
        recorded_on=today() - timedelta(days=31),
    )
    refused = await post_kidding(
        client, owner, json_int(closed["id"]), date=iso(today()), kids=[{"sex": "F"}]
    )
    assert refused.status_code == 422, refused.text
    assert (await get_breeding(client, owner, json_int(closed["id"])))[
        "outcome"
    ] == "CONFIRMED_PREGNANT"
    # Its loss is still recordable on the estimate + 200.
    estimate = date.fromisoformat(str(closed["breeding_date"]))
    saved = await post_loss(client, owner, json_int(closed["id"]), ceiling(estimate))
    assert saved.status_code == 200, saved.text


async def test_estimated_record_confirmed_on_its_estimate_plus_200_has_one_loss_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Confirmed exactly 200 days after the estimate, the loss dialog's
    earliest day (the confirmation) and latest day (the estimate + 200) are
    the same day. That one day is accepted; the day after is not."""
    owner = await owner_with_farm(client)
    estimate = today() - timedelta(days=230)
    confirmed_on = ceiling(estimate)
    br = await estimated_pregnancy(
        client,
        owner,
        monkeypatch,
        "B5-ONE-DAY",
        estimate=estimate,
        confirmed_on=confirmed_on,
        recorded_on=confirmed_on,
    )
    record_id = json_int(br["id"])

    after = await post_loss(client, owner, record_id, confirmed_on + timedelta(days=1))
    assert after.status_code == 422, after.text
    before = await post_loss(client, owner, record_id, confirmed_on - timedelta(days=1))
    assert before.status_code == 422, before.text
    saved = await post_loss(client, owner, record_id, confirmed_on)
    assert saved.status_code == 200, saved.text
    assert saved.json()["loss_date"] == iso(confirmed_on)


# ---------------------------------------------------------------------------
# D. Round 2: a Pregnant answer back-filled past day 200 (breeding-05 r1)
# ---------------------------------------------------------------------------
# Past the service + 200 days the scan dialog takes a Pregnant answer only up
# to her expected kidding day (service + 150) and tells the worker "her
# kidding can be recorded only from that day on". These cases hold that copy
# to the real server.
GESTATION = GOAT_PROFILE.gestation_days


async def test_pregnant_scan_on_the_dialogs_latest_day_leaves_kidding_recordable_from_it(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    service = today() - timedelta(days=230)
    _doe, _buck, br = await bred_doe(client, owner, "B5R2-DUE", service)
    record_id = json_int(br["id"])
    due = service + timedelta(days=GESTATION)

    scan = await post_scan(
        client, owner, record_id, {"result": "PREGNANT", "date": iso(due), "kid_count": 2}
    )
    assert scan.status_code == 200, scan.text
    body = json_object(scan.json())
    assert body["outcome"] == "CONFIRMED_PREGNANT"
    assert body["ultrasound_result_date"] == iso(due)
    assert body["expected_kidding_date"] == iso(due)

    # "Her kidding can be recorded only from that day on."
    before = await post_kidding(
        client, owner, record_id, date=iso(due - timedelta(days=1)), kids=[{"sex": "F"}]
    )
    assert before.status_code == 409, before.text
    assert "predate the pregnancy confirmation" in before.json()["detail"]
    assert (await get_breeding(client, owner, record_id))["has_kidding"] is False

    on_the_day = await post_kidding(client, owner, record_id, date=iso(due), kids=[{"sex": "F"}])
    assert on_the_day.status_code == 201, on_the_day.text
    assert on_the_day.json()["date"] == iso(due)


async def test_pregnant_scan_on_its_real_day_keeps_the_whole_kidding_window_open(
    client: httpx.AsyncClient,
) -> None:
    """The worker enters the day she was really scanned (day 40): a kidding
    at the start of the normal window (day 145), before the expected kidding
    day, is still recordable."""
    owner = await owner_with_farm(client)
    service = today() - timedelta(days=230)
    _doe, _buck, br = await bred_doe(client, owner, "B5R2-REAL", service)
    record_id = json_int(br["id"])

    scan = await post_scan(
        client,
        owner,
        record_id,
        {"result": "PREGNANT", "date": iso(service + timedelta(days=40)), "kid_count": 1},
    )
    assert scan.status_code == 200, scan.text
    kidded = await post_kidding(
        client,
        owner,
        record_id,
        date=iso(service + timedelta(days=145)),
        kids=[{"sex": "M"}],
    )
    assert kidded.status_code == 201, kidded.text
    assert kidded.json()["date"] == iso(service + timedelta(days=145))


# ---------------------------------------------------------------------------
# E. Round 3: the dialog's limits held to the server for the remaining rows
# ---------------------------------------------------------------------------
async def _drop_planned_check(record_id: int) -> None:
    """A legacy PENDING row with no planned check (ultrasound_date NULL)."""
    async with get_sessionmaker()() as db:
        await db.execute(
            text("UPDATE breeding_records SET ultrasound_date = NULL WHERE id = :id"),
            {"id": record_id},
        )
        await db.commit()


async def test_r3_legacy_record_without_a_planned_check_takes_the_dialogs_pregnant_range(
    client: httpx.AsyncClient,
) -> None:
    """Past day 200 a legacy service with no planned check opens its scan
    dialog with a Pregnant range of [service day, service + 150] (no day-32
    floor, as on the server). Both ends must be accepted by the real server,
    and a kidding on the latest end stays recordable."""
    owner = await owner_with_farm(client)
    service = today() - timedelta(days=230)
    due = service + timedelta(days=GESTATION)

    _d1, _b1, latest = await bred_doe(client, owner, "B5R3-LEG-DUE", service)
    latest_id = json_int(latest["id"])
    await _drop_planned_check(latest_id)
    on_due = await post_scan(
        client, owner, latest_id, {"result": "PREGNANT", "date": iso(due), "kid_count": 2}
    )
    assert on_due.status_code == 200, on_due.text
    assert on_due.json()["outcome"] == "CONFIRMED_PREGNANT"
    assert on_due.json()["ultrasound_result_date"] == iso(due)
    kidded = await post_kidding(client, owner, latest_id, date=iso(due), kids=[{"sex": "F"}])
    assert kidded.status_code == 201, kidded.text

    _d2, _b2, earliest = await bred_doe(client, owner, "B5R3-LEG-MIN", service)
    earliest_id = json_int(earliest["id"])
    await _drop_planned_check(earliest_id)
    on_service_day = await post_scan(
        client, owner, earliest_id, {"result": "PREGNANT", "date": iso(service), "kid_count": 1}
    )
    assert on_service_day.status_code == 200, on_service_day.text
    assert on_service_day.json()["ultrasound_result_date"] == iso(service)


async def test_r3_a_repeated_default_loss_is_refused_and_changes_nothing(
    client: httpx.AsyncClient,
) -> None:
    """A second Save of the loss dialog's untouched day-200 body (a retry after
    a lost response) must not move the loss date or schedule a second
    re-breeding prompt."""
    owner = await owner_with_farm(client)
    br = await confirmed_farm_service(client, owner, "B5R3-TWICE", days_ago=240)
    record_id = json_int(br["id"])
    service = date.fromisoformat(str(br["breeding_date"]))

    first = await post_loss(client, owner, record_id, ceiling(service))
    assert first.status_code == 200, first.text
    after_first = await get_breeding(client, owner, record_id)
    rebreed_first = tasks_by_category(await all_tasks(client, owner), "REBREED")

    second = await post_loss(client, owner, record_id, ceiling(service))
    assert second.status_code == 409, second.text
    assert await get_breeding(client, owner, record_id) == after_first
    assert after_first["loss_date"] == iso(ceiling(service))
    rebreed_second = tasks_by_category(await all_tasks(client, owner), "REBREED")
    assert [t["id"] for t in rebreed_second] == [t["id"] for t in rebreed_first]


async def test_r3_another_farms_owner_cannot_close_the_pregnancy_with_the_default_body(
    client: httpx.AsyncClient,
) -> None:
    """Tenancy: the loss dialog's day-200 body sent with another farm's
    credentials is a 404 and leaves the pregnancy open."""
    owner = await owner_with_farm(client)
    br = await confirmed_farm_service(client, owner, "B5R3-TEN", days_ago=230)
    record_id = json_int(br["id"])
    service = date.fromisoformat(str(br["breeding_date"]))
    other = await owner_with_farm(client, "other@farm.in", "Beta Farm")

    stranger = await post_loss(client, other, record_id, ceiling(service))
    assert stranger.status_code == 404, stranger.text
    stranger_scan = await post_scan(
        client, other, record_id, {"result": "NOT_PREGNANT", "date": iso(ceiling(service))}
    )
    assert stranger_scan.status_code == 404, stranger_scan.text
    assert (await get_breeding(client, owner, record_id))["outcome"] == "CONFIRMED_PREGNANT"
