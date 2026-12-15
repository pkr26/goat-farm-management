"""planning-02 repair: the dashboard's Bakrid advice is given only in the
DEFAULT_FESTIVAL_HOLD_MONTHS (5) calendar months before Bakrid, the
projection's default festival hold, so it never asks the owner to wait more
than that from today.

Without the window the advice counted every male of Qurbani age on the NEXT
Bakrid however far away it was: two weeks after a Bakrid the next one is
about 11.5 months off, and a male the same page called market ready was told
to wait for it. These tests freeze the farm-local date across the whole
yearly cycle (Bakrid day, the day after, the long gap before the next
window, the window's exact edges, a month-end festival and the calendar's
end), not only the months just before a festival. Inside the window the
payload is exactly the one planning-02 introduced.

New symbols (bakrid_advice_festival, DEFAULT_FESTIVAL_HOLD_MONTHS) are
imported inside the tests that use them, so the file still collects on a
tree without them and each test reports its own result.
"""

import ast
import calendar
import inspect
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal, Farm, WeightRecord
from app.services.dashboard import bakrid_hold_advisory, next_bakrid_date
from app.utils import add_months

from .conftest import owner_with_farm

HOLD = 5  # written out: the projection's default festival hold, in months
DOMAIN_MD = Path(__file__).resolve().parents[2] / "docs" / "domain.md"


def _freeze(monkeypatch: pytest.MonkeyPatch, frozen: date) -> None:
    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return frozen

    monkeypatch.setattr("app.services.dashboard.today", frozen_today)


def _male(farm_id: int, tag: str, born: date, **fields: Any) -> Animal:
    values: dict[str, Any] = {
        "farm_id": farm_id,
        "tag_number": tag,
        "sex": "M",
        "status": "ACTIVE",
        "source": "PURCHASED",
        "current_bucket": "MALE_KIDS",
        "date_of_birth": born,
    }
    values.update(fields)
    return Animal(**values)


async def _store(rows: list[Animal]) -> None:
    async with get_sessionmaker()() as db:
        db.add_all(rows)
        await db.commit()


async def _weigh(farm_id: int, animal: Animal, on: date, kg: float) -> None:
    async with get_sessionmaker()() as db:
        db.add(WeightRecord(farm_id=farm_id, animal_id=animal.id, date=on, weight_kg=kg))
        await db.commit()


async def _advice(farm_id: int) -> dict[str, Any] | None:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return await bakrid_hold_advisory(db, farm)


async def _dashboard(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> tuple[list[tuple[str, str]], dict[str, Any] | None]:
    response = await client.get("/api/dashboard", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    suggestions = [(s["animal"]["tag_number"], s["to"]) for s in body["suggestions"]]
    return suggestions, body["advisory"]


def _hold(count: int, festival: str, young: int) -> dict[str, Any]:
    return {
        "key": "bakrid_hold",
        "args": {
            "count": count,
            "festival_date": festival,
            "min_age_months": 12,
            "too_young_count": young,
        },
    }


# Bakrid 2027-05-17: the advice opens on add_months(2027-05-17, -5) = 2026-12-17.
def _herd_2027(farm_id: int) -> list[Animal]:
    return [
        _male(farm_id, "Q-FINISHED", date(2025, 12, 1)),  # 17 on the day, finished
        _male(farm_id, "Q-KID", date(2026, 4, 1)),  # 13 on the day, 8.5 months today
        _male(farm_id, "Y-KID", date(2026, 7, 1)),  # 10 on the day: too young
    ]


async def test_no_bakrid_advice_the_day_before_the_window_opens(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch, date(2026, 12, 16))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store(_herd_2027(farm_id))
    assert await _advice(farm_id) is None


async def test_the_advice_opens_exactly_the_default_hold_before_bakrid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch, date(2026, 12, 17))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store(_herd_2027(farm_id))
    assert await _advice(farm_id) == _hold(2, "2027-05-17", 1)


# Bakrid 2028-05-05: the advice opens on add_months(2028-05-05, -5) = 2027-12-05.
def _herd_2028(farm_id: int) -> list[Animal]:
    return [
        _male(farm_id, "Q-23", date(2026, 5, 17)),  # 23 on 2028-05-05
        _male(farm_id, "Q-20", date(2026, 9, 1)),  # 20
        _male(farm_id, "Q-13", date(2027, 4, 1)),  # 13, unfinished on every day below
        _male(farm_id, "Y-NEW", date(2027, 5, 10)),  # 11: too young
    ]


@pytest.mark.parametrize(
    "frozen",
    [
        date(2027, 5, 17),  # Bakrid day itself: the next one is 2028-05-05
        date(2027, 5, 18),
        date(2027, 10, 1),
        # 5 completed months before 2028-05-05, but 5 months 29 days by the
        # calendar: the window is counted in calendar dates.
        date(2027, 11, 6),
        date(2027, 12, 4),  # the last day before the window
    ],
)
async def test_on_and_after_bakrid_the_next_one_is_too_far_for_any_advice(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, frozen: date
) -> None:
    _freeze(monkeypatch, frozen)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store(_herd_2028(farm_id))
    assert await _advice(farm_id) is None


async def test_the_next_window_opens_the_default_hold_before_the_next_bakrid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch, date(2027, 12, 5))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store(_herd_2028(farm_id))
    assert await _advice(farm_id) == _hold(3, "2028-05-05", 1)


@pytest.mark.parametrize(
    ("frozen", "expected"),
    [
        (date(2027, 6, 1), None),
        (
            date(2027, 12, 5),
            {
                "key": "bakrid_too_young",
                "args": {"count": 1, "festival_date": "2028-05-05", "min_age_months": 12},
            },
        ),
    ],
    ids=["newborn-11-months-out", "window-open"],
)
async def test_a_too_young_notice_waits_for_the_window_too(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    frozen: date,
    expected: dict[str, Any] | None,
) -> None:
    """A kid 12 days old is 11 months on Bakrid 2028: too young. He finishes
    within 3 months of the festival, so the window (5 months) still gives the
    notice at least 2 months before he finishes."""
    _freeze(monkeypatch, frozen)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store([_male(farm_id, "NEWBORN", date(2027, 5, 20))])
    assert await _advice(farm_id) == expected


async def test_the_month_end_bakrid_window_edges(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bakrid 2034-02-28: the advice opens on 2033-09-28."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store([_male(farm_id, "Q", date(2033, 2, 28)), _male(farm_id, "Y", date(2033, 5, 28))])
    _freeze(monkeypatch, date(2033, 9, 27))
    assert await _advice(farm_id) is None
    _freeze(monkeypatch, date(2033, 9, 28))
    assert await _advice(farm_id) == _hold(1, "2034-02-28", 1)


@pytest.mark.parametrize(
    ("born", "frozen", "expected"),
    [
        (date(2026, 3, 17), date(2026, 12, 16), None),
        (date(2026, 3, 17), date(2026, 12, 17), _hold(1, "2027-05-17", 0)),
        # He finishes on 2026-12-01; the month-granular projection holds him
        # (Bakrid's month is 5 months after his finish month). The window
        # counts him 16 days later.
        (date(2026, 3, 1), date(2026, 12, 1), None),
        (date(2026, 3, 1), date(2026, 12, 17), _hold(1, "2027-05-17", 0)),
    ],
    ids=["finish-on-opening-day-eve", "finish-on-opening-day", "k5-finish-day", "k5-opening-day"],
)
async def test_a_male_the_projection_would_hold_is_counted_by_the_window_opening(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    born: date,
    frozen: date,
    expected: dict[str, Any] | None,
) -> None:
    _freeze(monkeypatch, frozen)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store([_male(farm_id, "HELD", born)])
    assert await _advice(farm_id) == expected


async def test_a_heavy_male_the_projection_would_hold_is_only_market_ready_until_the_window(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The documented SELL-only stretch. Born 2026-03-01, he weighs 24 kg at 8
    months (2026-11-01), so the sale rule calls him market ready from that
    day. The projection holds him for Bakrid 2027 (he finishes in December,
    5 months before May; 14 months old on the day), but the advice opens
    only on 2026-12-17: for 46 days the dashboard shows him only as SELL. If
    he is meant for a Qurbani buyer, the owner keeps him (docs/domain.md)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    male = _male(farm_id, "K5-HEAVY", date(2026, 3, 1))
    await _store([male])
    await _weigh(farm_id, male, date(2026, 11, 1), 24.0)
    for frozen in (date(2026, 11, 1), date(2026, 12, 16)):
        _freeze(monkeypatch, frozen)
        assert await _dashboard(client, headers) == ([("K5-HEAVY", "SELL")], None), frozen
    _freeze(monkeypatch, date(2026, 12, 17))
    assert await _dashboard(client, headers) == (
        [("K5-HEAVY", "SELL")],
        _hold(1, "2027-05-17", 0),
    )


async def test_inside_the_window_a_ready_male_keeps_his_sell_suggestion_beside_the_advice(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 2027-01-01 a male 9 months old at 26 kg is market ready and will be
    13 on Bakrid (2027-05-17), four and a half months away: both appear."""
    _freeze(monkeypatch, date(2027, 1, 1))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    male = _male(farm_id, "READY-IN", date(2026, 3, 20))
    await _store([male])
    await _weigh(farm_id, male, date(2026, 12, 28), 26.0)
    assert await _dashboard(client, headers) == (
        [("READY-IN", "SELL")],
        _hold(1, "2027-05-17", 0),
    )


async def test_inside_the_window_a_male_ready_for_months_is_market_ready_and_counted(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scale of the overlap the docs describe: the advice counts males up
    to 23 months old on Bakrid day (the plan's 12-24 band, an owner
    decision), so on the day the window opens an 18-month male at 34 kg is
    both market ready and in the Bakrid count. The wait the advice implies
    is still at most 5 months from today; the projection itself never keeps
    a male this long."""
    _freeze(monkeypatch, date(2026, 12, 17))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    male = _male(farm_id, "OLD-18", date(2025, 5, 18))
    await _store([male])
    await _weigh(farm_id, male, date(2026, 12, 10), 34.0)
    assert await _dashboard(client, headers) == (
        [("OLD-18", "SELL")],
        _hold(1, "2027-05-17", 0),
    )


def test_every_day_of_the_calendar_keeps_the_advice_inside_the_default_hold() -> None:
    """Every day from mid-2025 to past the calendar's last Bakrid. The advice
    is shown exactly on the days from add_months(Bakrid, -5) to the day
    before Bakrid. Said forward, the way the owner reads it: on every day
    shown, Bakrid is at most 5 calendar months away; on every day not shown
    that has a next Bakrid, it is further than that."""
    from app.services.dashboard import bakrid_advice_festival
    from app.simulation.market import bakrid_occurrences

    day = date(2025, 6, 1)
    shown: list[int] = []
    while day <= date(2050, 9, 30):
        upcoming = next_bakrid_date(day)
        festival = bakrid_advice_festival(day)
        if upcoming is None or day < add_months(upcoming, -HOLD):
            assert festival is None, day
            if upcoming is not None:
                assert add_months(day, HOLD) < upcoming, day
        else:
            assert festival == upcoming, day
            assert add_months(day, HOLD) >= festival, day
            shown.append((festival - day).days)
        day += timedelta(days=1)
    windows = [
        (o.observed_on - add_months(o.observed_on, -HOLD)).days for o in bakrid_occurrences()
    ]
    # No gaps and no overlaps (the two 2039 festivals included).
    assert len(shown) == sum(windows) == 3964
    # The longest wait the advice can imply is 153 days, the shortest 1.
    assert (max(shown), min(shown)) == (153, 1)
    assert bakrid_advice_festival(date(2050, 8, 28)) is None


def test_the_advice_window_is_the_projections_default_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.models import MEAT_SALE_AGE_MONTHS
    from app.services.dashboard import bakrid_advice_festival
    from app.simulation import assumptions
    from app.simulation.assumptions import (
        DEFAULT_FESTIVAL_HOLD_MONTHS,
        QURBANI_MIN_AGE_MONTHS,
        GrowthAssumptions,
        SalesAssumptions,
    )

    assert SalesAssumptions().festival_hold_months == DEFAULT_FESTIVAL_HOLD_MONTHS == HOLD
    assert SalesAssumptions().festival_min_age_months == QURBANI_MIN_AGE_MONTHS
    assert GrowthAssumptions().sale_age_months == MEAT_SALE_AGE_MONTHS[1]
    # The field defaults name the shared constants, so a literal written back
    # in place of either cannot pass for the single source.
    tree = ast.parse(inspect.getsource(assumptions))
    sales = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "SalesAssumptions"
    )
    defaults: dict[str, str] = {}
    for node in sales.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and isinstance(node.value, ast.Call)
        ):
            for keyword in node.value.keywords:
                if keyword.arg == "default" and isinstance(keyword.value, ast.Name):
                    defaults[node.target.id] = keyword.value.id
    assert defaults.get("festival_hold_months") == "DEFAULT_FESTIVAL_HOLD_MONTHS"
    assert defaults.get("festival_min_age_months") == "QURBANI_MIN_AGE_MONTHS"
    # The dashboard reads the constant when it is called, not a copy taken
    # at import.
    monkeypatch.setattr("app.services.dashboard.DEFAULT_FESTIVAL_HOLD_MONTHS", 6)
    assert bakrid_advice_festival(date(2026, 11, 17)) == date(2027, 5, 17)
    assert bakrid_advice_festival(date(2026, 11, 16)) is None


def test_the_domain_model_states_the_advice_window_and_what_it_asks() -> None:
    """docs/domain.md is the owner's statement of the rule: it names the
    window and the most the advice asks him to wait, from the same constants
    the code reads, so a change to the hold cannot leave the page behind."""
    from app.services.dashboard import BAKRID_ADVICE_MAX_AGE_MONTHS
    from app.simulation.assumptions import DEFAULT_FESTIVAL_HOLD_MONTHS

    months = DEFAULT_FESTIVAL_HOLD_MONTHS
    domain = re.sub(r"\s+", " ", DOMAIN_MD.read_text(encoding="utf-8"))
    assert f"Bakrid advice appears only in the {months} months before Bakrid" in domain
    assert f"never asks you to wait more than {months} months from today" in domain
    oldest = BAKRID_ADVICE_MAX_AGE_MONTHS - 1
    assert f"up to {oldest} months old on the day" in domain
    assert "12–24 months old on the next Bakrid" not in domain


def _v4_births(day: date) -> list[date]:
    """test_mutation38_dashboard_native_contract_v4's birth set, on ``day``."""
    festival = next_bakrid_date(day)
    assert festival is not None
    start = add_months(festival, -2)
    births = {
        add_months(edge, -9)
        for edge in (
            start - timedelta(days=1),
            start,
            festival,
            festival + timedelta(days=1),
            add_months(festival, -3),
        )
    }
    for index in range(9):
        month = add_months(day, -index)
        month_end = date(month.year, month.month, calendar.monthrange(month.year, month.month)[1])
        if month_end <= day:
            births.add(month_end)
    return sorted(birth for birth in births if birth <= day)


@pytest.mark.parametrize(
    ("frozen", "expected"),
    [
        (date(2027, 6, 1), None),
        (date(2028, 8, 30), None),
        (date(2027, 12, 5), _hold(2, "2028-05-05", 6)),
        (date(2033, 9, 28), _hold(2, "2034-02-28", 5)),
    ],
)
async def test_the_month_end_birth_set_follows_the_window_on_frozen_days(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    frozen: date,
    expected: dict[str, Any] | None,
) -> None:
    _freeze(monkeypatch, frozen)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store(
        [_male(farm_id, f"V4-{index}", born) for index, born in enumerate(_v4_births(frozen))]
    )
    assert await _advice(farm_id) == expected
