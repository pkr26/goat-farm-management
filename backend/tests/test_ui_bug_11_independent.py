"""ui-bug-11, independent tests: the breed defaults start in the farm's month.

GET /api/simulation/defaults now serves every preset starting in the current
calendar month of the farm the request names (X-Farm-Id, when the caller may
open it), else in the India default, with the Bakrid list worked out for that
month. These tests attack what the implementer's own file leaves open:

- the clock is frozen one layer lower than the endpoint, at the farm-date
  clock itself (``app.utils.today``), so the real ``today`` runs, with its
  fallback for a corrupt stored timezone, and "Use farm records" (which reads
  the same clock) can be compared with the defaults;
- the month turns exactly at the farm's midnight, across a year end, and at
  the far ends of the date line;
- the move is behaviour-neutral for every plan and run made at any start
  month: the Planner and the Simulation editor move the start month anyway,
  so the old (August-built) and the new defaults must give the same backward
  plan and the same run;
- the served Bakrid months are the real Bakrid months whichever month the
  defaults start in;
- a tablet (PIN) session still cannot read the defaults, a leading-zero
  header still names the farm, and a saved plan or scenario edited after the
  month moved keeps its own month.
"""

import copy
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, tzinfo
from typing import Any, ClassVar, Self

import httpx
import pytest
from sqlalchemy import update

import app.utils as app_utils
from app.db import get_sessionmaker
from app.models import Farm
from app.simulation.defaults import PRESET_FACTORIES, System, get_preset
from app.simulation.market import bakrid_festival_months

from .conftest import owner_with_farm
from .type_helpers import JsonObject, json_object

SYSTEMS: tuple[System, ...] = ("stall_fed", "semi_intensive")

# 26 Nov 2026, 11:30 IST: the demo day of the audit.
DEMO_DAY = datetime(2026, 11, 26, 6, 0, tzinfo=UTC)
# IST is UTC+05:30: the last second of November and the first of December.
LAST_SECOND_OF_NOVEMBER_IST = datetime(2026, 11, 30, 18, 29, 59, tzinfo=UTC)
FIRST_SECOND_OF_DECEMBER_IST = datetime(2026, 11, 30, 18, 30, 0, tzinfo=UTC)
LAST_SECOND_OF_2026_IST = datetime(2026, 12, 31, 18, 29, 59, tzinfo=UTC)
FIRST_SECOND_OF_2027_IST = datetime(2026, 12, 31, 18, 30, 0, tzinfo=UTC)
# 30 Nov 2026, 20:00 UTC: 1 Dec in India, 30 Nov in California.
MONTH_EDGE = datetime(2026, 11, 30, 20, 0, tzinfo=UTC)


class _FarmClock(datetime):
    """``datetime`` whose farm-local ``now(zone)`` is frozen at ``frozen``.

    ``app.utils.today`` reads ``datetime.now(ZoneInfo(farm timezone))``, so
    patching this class into ``app.utils`` freezes every farm date (the
    defaults' month, the calibration's reference date, the herd snapshot)
    while the real ``today`` still runs, fallback included. UTC instants
    (``utcnow``: sessions, audit rows) stay on the real clock."""

    frozen: ClassVar[datetime | None] = None

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        instant = cls.frozen
        if instant is None or tz is None or tz is UTC:
            return super().now(tz)
        return cls.fromtimestamp(instant.timestamp(), tz)


@pytest.fixture()
def farm_clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[datetime], None]]:
    monkeypatch.setattr(app_utils, "datetime", _FarmClock)

    def freeze(instant: datetime) -> None:
        monkeypatch.setattr(_FarmClock, "frozen", instant)

    yield freeze


def _year_month_at(start: str, month: int) -> str:
    """Simulation month -> calendar YYYY-MM (month 1 = start)."""
    total = int(start[:4]) * 12 + int(start[5:7]) - 1 + month - 1
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _calendar_months(start: str, months: list[int]) -> set[str]:
    return {_year_month_at(start, month) for month in months}


async def _get_defaults(
    client: httpx.AsyncClient, headers: dict[str, str], **params: str
) -> JsonObject:
    resp = await client.get("/api/simulation/defaults", params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def _start(document: JsonObject) -> str:
    start = json_object(document["meta"])["start_year_month"]
    assert isinstance(start, str)
    return start


def _festival(document: JsonObject) -> tuple[list[int], str | None]:
    sales = json_object(document["sales"])
    months = sales["festival_sale_months"]
    assert isinstance(months, list)
    anchor = sales["festival_months_anchor"]
    assert anchor is None or isinstance(anchor, str)
    return [int(month) for month in months], anchor


def _moved(document: JsonObject, start: str) -> JsonObject:
    """The Planner's anchoredAssumptions() for an untouched preset: the start
    month moved, the festival list and its anchor sent back as served."""
    moved = copy.deepcopy(document)
    moved["meta"]["start_year_month"] = start
    return moved


def _august_preset(breed: str = "osmanabadi", system: System = "stall_fed") -> JsonObject:
    """What the endpoint served before ui-bug-11: the preset as built."""
    return json_object(get_preset(breed, system).model_dump(mode="json"))


async def _set_farm_timezone(farm_id: int, timezone: str) -> None:
    """Write a stored timezone directly (a legacy or corrupt value the API's
    validator would refuse)."""
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == farm_id).values(timezone=timezone))
        await db.commit()


async def _farm_in(
    client: httpx.AsyncClient, headers: dict[str, str], name: str, timezone: str
) -> dict[str, str]:
    resp = await client.post(
        "/api/auth/farms", json={"name": name, "timezone": timezone}, headers=headers
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": headers["Authorization"], "X-Farm-Id": str(resp.json()["id"])}


async def _plan(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    assumptions: JsonObject,
    targets: list[JsonObject],
) -> JsonObject:
    resp = await client.post(
        "/api/planner/plan",
        json={"assumptions": assumptions, "targets": targets, "close_gaps": True, "risk_runs": 0},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def _decisions(report: JsonObject) -> JsonObject:
    """Everything a farmer acts on in a backward plan."""
    plan = json_object(report["plan"])
    return {
        "start": report["start_year_month"],
        "before": plan["before"],
        "after": plan["after"],
        "purchases": plan["recommended_purchases"],
        "stage_plan": report["stage_plan"],
        "actions": report["actions"],
        "festival_year_months": report["festival_year_months"],
    }


TARGETS: list[JsonObject] = [
    {"year_month": "2027-05", "animal_class": "male_grower", "count": 10.0},
    {"year_month": "2028-05", "animal_class": "male_grower", "count": 20.0},
]


# ---------------------------------------------------------------------------
# The spec scenario, end to end through the Planner
# ---------------------------------------------------------------------------
async def test_on_the_demo_day_the_defaults_plan_on_the_real_bakrid_months(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """26 Nov 2026 in Asia/Kolkata: the defaults start in 2026-11, and the
    Planner sending them as they are prices the real Bakrids (May 2027, May
    2028, Apr 2029, Apr 2030), with the report starting in 2026-11."""
    farm_clock(DEMO_DAY)
    owner = await owner_with_farm(client, "demo-owner@farm.in")
    defaults = await _get_defaults(client, owner)
    assert _start(defaults) == "2026-11"
    months, anchor = _festival(defaults)
    assert anchor == "2026-11"
    assert sorted(_calendar_months("2026-11", months))[:4] == [
        "2027-05",
        "2028-05",
        "2029-04",
        "2030-04",
    ]

    report = await _plan(client, owner, defaults, TARGETS)
    assert report["start_year_month"] == "2026-11"
    assert report["festival_year_months"][:4] == ["2027-05", "2028-05", "2029-04", "2030-04"]


# ---------------------------------------------------------------------------
# Where the month turns
# ---------------------------------------------------------------------------
async def test_the_month_turns_at_the_farms_midnight_and_across_the_year_end(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """The real farm-date clock decides, to the second: 23:59:59 IST on 30 Nov
    is still November, 00:00:00 IST on 1 Dec is December; the same across 31
    Dec -> 1 Jan, where the list is worked out for January 2027 (May 2027 is
    its month 5)."""
    owner = await owner_with_farm(client, "midnight-owner@farm.in")
    for instant, month in (
        (LAST_SECOND_OF_NOVEMBER_IST, "2026-11"),
        (FIRST_SECOND_OF_DECEMBER_IST, "2026-12"),
        (LAST_SECOND_OF_2026_IST, "2026-12"),
        (FIRST_SECOND_OF_2027_IST, "2027-01"),
    ):
        farm_clock(instant)
        document = await _get_defaults(client, owner)
        assert _start(document) == month, instant
        months, anchor = _festival(document)
        horizon = json_object(document["meta"])["horizon_months"]
        assert isinstance(horizon, int)
        assert months == bakrid_festival_months(month, horizon), instant
        assert anchor == month, instant
    farm_clock(FIRST_SECOND_OF_2027_IST)
    january = await _get_defaults(client, owner)
    assert _festival(january)[0][0] == 5


async def test_the_far_ends_of_the_date_line_read_their_own_month(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """At 10:30 UTC on 30 Nov 2026 it is already 1 Dec on Kiritimati (UTC+14),
    still 29 Nov in Pago Pago (UTC-11), and 30 Nov in India."""
    farm_clock(datetime(2026, 11, 30, 10, 30, tzinfo=UTC))
    owner = await owner_with_farm(client, "dateline-owner@farm.in")
    kiritimati = await _farm_in(client, owner, "Line Islands Farm", "Pacific/Kiritimati")
    pago_pago = await _farm_in(client, owner, "Samoa Farm", "Pacific/Pago_Pago")
    assert _start(await _get_defaults(client, kiritimati)) == "2026-12"
    assert _start(await _get_defaults(client, pago_pago)) == "2026-11"
    assert _start(await _get_defaults(client, owner)) == "2026-11"


async def test_a_corrupt_stored_timezone_falls_back_to_india_without_a_500(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """A legacy farm row whose timezone no longer parses (an unknown zone, an
    empty string) answers in the India default like every other farm-date
    read, never a 500: the farm is the caller's own, so the header is used."""
    farm_clock(MONTH_EDGE)
    owner = await owner_with_farm(client, "legacy-owner@farm.in")
    california = await _farm_in(client, owner, "Valley Farm", "America/Los_Angeles")
    assert _start(await _get_defaults(client, california)) == "2026-11"
    farm_id = int(california["X-Farm-Id"])
    for corrupt in ("Mars/Olympus_Mons", "", "../../etc/passwd"):
        await _set_farm_timezone(farm_id, corrupt)
        document = await _get_defaults(client, california)
        assert _start(document) == "2026-12", corrupt
        assert _festival(document)[1] == "2026-12", corrupt


async def test_a_leading_zero_header_names_the_same_farm(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """current_farm accepts '007' as farm 7; so does the timezone hint. A
    value above the int4 key range (10 digits) is ignored without a 500."""
    farm_clock(MONTH_EDGE)
    owner = await owner_with_farm(client, "zeros-owner@farm.in")
    california = await _farm_in(client, owner, "Valley Farm", "America/Los_Angeles")
    padded = {**california, "X-Farm-Id": "000" + california["X-Farm-Id"]}
    assert _start(await _get_defaults(client, padded)) == "2026-11"
    for beyond in ("2147483648", "4294967296", "2147483647"):
        document = await _get_defaults(client, {**california, "X-Farm-Id": beyond})
        assert _start(document) == "2026-12", beyond


# ---------------------------------------------------------------------------
# "Use farm records" and the defaults read the same month
# ---------------------------------------------------------------------------
async def test_farm_records_and_the_defaults_start_in_the_same_month(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """The Planner's two ways to a basis, 'Use farm records' and the breed
    defaults, start in the same month for the same farm and instant: December
    in India and November in California at 20:00 UTC on 30 Nov 2026."""
    farm_clock(MONTH_EDGE)
    owner = await owner_with_farm(client, "records-owner@farm.in")
    california = await _farm_in(client, owner, "Valley Farm", "America/Los_Angeles")
    for headers, month in ((owner, "2026-12"), (california, "2026-11")):
        resp = await client.get(
            "/api/simulation/calibration",
            params={"breed": "osmanabadi", "system": "stall_fed", "lookback_months": 24},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        calibrated = json_object(json_object(resp.json())["assumptions"])
        defaults = await _get_defaults(client, headers)
        assert _start(calibrated) == month
        assert _start(defaults) == month
        assert _festival(calibrated) == _festival(defaults), month


# ---------------------------------------------------------------------------
# The move changes no plan and no run made at any start month
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("breed", "system"), [("osmanabadi", "stall_fed"), ("sirohi", "semi_intensive")]
)
async def test_every_planner_start_month_plans_the_same_as_from_the_august_defaults(
    client: httpx.AsyncClient,
    farm_clock: Callable[[datetime], None],
    breed: str,
    system: System,
) -> None:
    """The Planner moves the start month to its own field before every run
    and save. From the November defaults and from the defaults the endpoint
    served before (built for August 2026), a plan at any start month must be
    the same plan: same prices, fills, purchases, stage plan, to-do list and
    Bakrid months."""
    farm_clock(DEMO_DAY)
    owner = await owner_with_farm(client, f"neutral-{breed}@farm.in")
    november = await _get_defaults(client, owner, breed=breed, system=system)
    assert _start(november) == "2026-11"
    august = _august_preset(breed, system)
    # The first two Bakrids after each start (the embedded calendar begins in
    # 2026: 28 May 2026, 17 May 2027, 5 May 2028).
    first_bakrids = {
        "2026-11": ["2027-05", "2028-05"],
        "2026-08": ["2027-05", "2028-05"],
        "2026-01": ["2026-05", "2027-05"],
        "2025-06": ["2026-05", "2027-05"],
    }
    for start, bakrids in first_bakrids.items():
        new = await _plan(client, owner, _moved(november, start), TARGETS)
        old = await _plan(client, owner, _moved(august, start), TARGETS)
        assert _decisions(new) == _decisions(old), start
        assert new["festival_year_months"][:2] == bakrids, start


async def test_a_simulation_run_at_any_start_month_is_the_same_from_either_defaults(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """The Simulation editor's start-month field moves the start the same way:
    a run of the November defaults and of the August-built defaults at the
    same start month returns the same result, executed document included."""
    farm_clock(DEMO_DAY)
    owner = await owner_with_farm(client, "run-owner@farm.in")
    november = await _get_defaults(client, owner)
    august = _august_preset()
    for start in ("2026-11", "2026-08", "2027-03"):
        results: list[JsonObject] = []
        for document in (november, august):
            resp = await client.post(
                "/api/simulation/run",
                json={"assumptions": _moved(document, start)},
                headers=owner,
            )
            assert resp.status_code == 200, resp.text
            results.append(json_object(resp.json()))
        assert results[0] == results[1], start
        executed = json_object(results[0]["executed_assumptions"])
        assert _start(executed) == start
        assert _festival(executed)[1] == start


# ---------------------------------------------------------------------------
# The served Bakrid months are the real ones, whichever month it is
# ---------------------------------------------------------------------------
async def test_the_served_bakrid_months_are_the_real_calendar_whatever_the_month(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """For every month the defaults may start in over two years, the calendar
    months the served list names are the real Bakrid months: inside the
    window both cover, the same months the August-built list names. Every
    breed and system is checked at three starts."""
    owner = await owner_with_farm(client, "calendar-owner@farm.in")
    reference = _august_preset()
    reference_months, _ = _festival(reference)
    horizon = json_object(reference["meta"])["horizon_months"]
    assert isinstance(horizon, int)
    reference_calendar = _calendar_months("2026-08", reference_months)
    reference_last = _year_month_at("2026-08", horizon)

    starts = [_year_month_at("2026-08", offset) for offset in range(1, 25)]
    for start in starts:
        # The 15th, 12:00 IST, of the month under test.
        year, month = int(start[:4]), int(start[5:7])
        farm_clock(datetime(year, month, 15, 6, 30, tzinfo=UTC))
        breeds = (
            sorted(PRESET_FACTORIES)
            if start in ("2026-12", "2027-05", "2028-06")
            else ["osmanabadi"]
        )
        for breed in breeds:
            for system in SYSTEMS:
                document = await _get_defaults(client, owner, breed=breed, system=system)
                assert _start(document) == start, (start, breed, system)
                months, anchor = _festival(document)
                assert anchor == start, (start, breed, system)
                calendar = _calendar_months(start, months)
                window_end = min(reference_last, _year_month_at(start, horizon))
                in_window = {ym for ym in calendar if ym <= window_end}
                expected = {ym for ym in reference_calendar if start <= ym <= window_end}
                assert in_window == expected, (start, breed, system)


# ---------------------------------------------------------------------------
# Who may read it
# ---------------------------------------------------------------------------
async def _pin_session(client: httpx.AsyncClient, owner: dict[str, str], email: str) -> str:
    role = await client.post(
        "/api/team/roles",
        json={"name": f"Tablet {email}", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={"name": "Tablet worker", "email": email, "role_id": role.json()["id"], "pin": "4321"},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    login = await client.post(
        "/api/auth/worker-login",
        json={
            "farm_id": int(owner["X-Farm-Id"]),
            "membership_id": int(created.json()["id"]),
            "pin": "4321",
        },
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    assert isinstance(token, str)
    return token


async def test_a_tablet_pin_session_still_cannot_read_the_defaults(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """A shared-tablet (PIN) session is refused on farmless routes. Reading
    the farm's timezone for the defaults must not open this route to it, with
    or without the farm header."""
    farm_clock(DEMO_DAY)
    owner = await owner_with_farm(client, "tablet-owner@farm.in")
    token = await _pin_session(client, owner, "tablet-worker@farm.in")
    for headers in (
        {"Authorization": f"Bearer {token}", "X-Farm-Id": owner["X-Farm-Id"]},
        {"Authorization": f"Bearer {token}"},
    ):
        resp = await client.get("/api/simulation/defaults", headers=headers)
        assert resp.status_code == 403, resp.text
        assert "start_year_month" not in resp.text


async def test_unknown_breed_and_system_are_refused_as_before_whatever_the_header(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """The farm lookup never changes the endpoint's own refusals: an unknown
    breed is a 400 and an unknown system a 422, for the caller's farm and for
    a header naming someone else's farm alike."""
    farm_clock(DEMO_DAY)
    owner = await owner_with_farm(client, "refusal-owner@farm.in")
    stranger = await owner_with_farm(client, "refusal-stranger@farm.in", "Stranger Farm")
    foreign = {**owner, "X-Farm-Id": stranger["X-Farm-Id"]}
    for headers in (owner, foreign):
        resp = await client.get(
            "/api/simulation/defaults", params={"breed": "merino"}, headers=headers
        )
        assert resp.status_code == 400, resp.text
        resp = await client.get(
            "/api/simulation/defaults", params={"system": "free_range"}, headers=headers
        )
        assert resp.status_code == 422, resp.text


async def test_repeat_reads_in_one_month_serve_one_document(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """Re-reading within the month (React Query refetches, a second tab)
    serves the identical document, so the Planner's 'untouched defaults'
    comparison and a stale-result check never see a spurious change."""
    farm_clock(DEMO_DAY)
    owner = await owner_with_farm(client, "repeat-owner@farm.in")
    first = await _get_defaults(client, owner)
    farm_clock(datetime(2026, 11, 30, 18, 0, tzinfo=UTC))
    assert await _get_defaults(client, owner) == first


# ---------------------------------------------------------------------------
# Saved work keeps its month when edited after the month moved
# ---------------------------------------------------------------------------
async def test_a_saved_plan_and_scenario_edited_after_the_month_moved_keep_their_month(
    client: httpx.AsyncClient, farm_clock: Callable[[datetime], None]
) -> None:
    """A plan and a scenario saved in September 2026, renamed in February 2027
    (when the defaults start in 2027-02): the rename keeps their own start
    month and the Bakrid list worked out for it."""
    farm_clock(datetime(2026, 9, 10, 6, 0, tzinfo=UTC))
    owner = await owner_with_farm(client, "edit-owner@farm.in")
    september = await _get_defaults(client, owner)
    assert _start(september) == "2026-09"

    resp = await client.post(
        "/api/planner/plans",
        json={
            "name": "September plan",
            "start_year_month": "2026-09",
            "targets": TARGETS,
            "assumptions": september,
        },
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    plan = json_object(resp.json())
    resp = await client.post(
        "/api/simulation/scenarios",
        json={"name": "September scenario", "assumptions": september},
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    scenario = json_object(resp.json())

    farm_clock(datetime(2027, 2, 3, 6, 0, tzinfo=UTC))
    assert _start(await _get_defaults(client, owner)) == "2027-02"

    resp = await client.patch(
        f"/api/planner/plans/{plan['id']}",
        json={"expected_revision": plan["revision"], "name": "September plan, renamed"},
        headers=owner,
    )
    assert resp.status_code == 200, resp.text
    renamed = json_object(resp.json())
    assert renamed["start_year_month"] == "2026-09"
    assumptions = json_object(renamed["assumptions"])
    assert _start(assumptions) == "2026-09"
    assert _festival(assumptions)[1] == "2026-09"

    resp = await client.patch(
        f"/api/simulation/scenarios/{scenario['id']}",
        json={"expected_revision": scenario["revision"], "name": "September scenario, renamed"},
        headers=owner,
    )
    assert resp.status_code == 200, resp.text
    resp = await client.get(f"/api/simulation/scenarios/{scenario['id']}", headers=owner)
    assert resp.status_code == 200, resp.text
    stored: dict[str, Any] = json_object(resp.json())
    assert stored["name"] == "September scenario, renamed"
    assert _start(json_object(stored["assumptions"])) == "2026-09"
    assert _festival(json_object(stored["assumptions"]))[1] == "2026-09"
