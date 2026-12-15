"""Independent tests for planning-01: the Bakrid festival calendar follows the
plan's start month (be-simulation-economics-1, be-simulation-planning-1,
be-simulation-api-1, fe-simulation-planner-1, x-time-money-units-1).

sales.festival_sale_months counts simulation months from
meta.start_year_month. Before planning-01 the preset's list, worked out for
its fixed 2026-08 start ([10, 22, 33, ...] = May 2027, May 2028, Apr 2029),
was kept unchanged whenever the Planner, the editor, a plan PATCH or a saved
plan moved the start month, so the +35% Bakrid price landed on Aug 2027, Aug
2028, Jul 2029 (the monsoon trough) for a 2026-11 start.
sales.festival_months_anchor now records the start month an embedded-calendar
list was derived for (null: the user's own list).

The oracles here are independent of the code under test:
- NEAR_TERM_BAKRID is the India Bakrid (Eid al-Adha) calendar month for
  2026-2032, typed from the published dates (27/28 May 2026, 17 May 2027,
  5/6 May 2028, 24/25 Apr 2029, 14 Apr 2030, 3/4 Apr 2031, 22/23 Mar 2032),
  not read from app.simulation.market;
- the equivalence oracle: a document whose list the server derives for its
  start month must run, plan and report exactly like the same document with
  that start month's Bakrid months pinned as an explicit list, and unlike the
  same document with the preset's 2026-08 months pinned (the pre-fix
  behaviour).
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from datetime import date
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import ValidationError
from sqlalchemy import Connection, text

import app.api._run_limits as run_limits
import app.services.simulation_calibration as calibration_service
from app.db import get_engine, get_sessionmaker
from app.simulation.assumptions import SimulationAssumptions
from app.simulation.defaults import PRESET_FACTORIES, System, get_preset
from app.simulation.engine import run_simulation
from app.simulation.market import BAKRID_DATES_BY_YEAR, festival_month_labels

from .conftest import BACKEND_DIR, owner_with_farm
from .type_helpers import JsonObject, json_object

# India Bakrid months, 2026-2032 (see the module docstring).
NEAR_TERM_BAKRID = ("2026-05", "2027-05", "2028-05", "2029-04", "2030-04", "2031-04", "2032-03")
# The preset's own list: Bakrid 17 May 2027 is month (2027-2026)*12 + 5 - 8 + 1
# = 10 of a 2026-08 start, 5 May 2028 month 22, 24 Apr 2029 month 33, ...
PRESET_MONTHS = [10, 22, 33, 45, 57, 68, 80, 91, 103, 115]
SYSTEMS: tuple[System, ...] = ("stall_fed", "semi_intensive")


def _year_month_at(start: str, month: int) -> str:
    """Simulation month -> calendar YYYY-MM (month 1 = start)."""
    total = int(start[:4]) * 12 + int(start[5:7]) - 1 + month - 1
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _month_of(start: str, year_month: str) -> int:
    """Calendar YYYY-MM -> simulation month (month 1 = start)."""
    return (int(year_month[:4]) - int(start[:4])) * 12 + int(year_month[5:7]) - int(start[5:7]) + 1


def _table_bakrid_months(start: str, horizon: int) -> list[int]:
    """Every Bakrid month the embedded table holds, counted from ``start``
    (computed here from the raw date table, not via bakrid_festival_months)."""
    months = {
        _month_of(start, f"{year:04d}-{month:02d}")
        for year, dates in BAKRID_DATES_BY_YEAR.items()
        for month, _day in dates
    }
    return sorted(month for month in months if 1 <= month <= horizon)


def _starts(first: str, count: int) -> list[str]:
    return [_year_month_at(first, offset + 1) for offset in range(count)]


def _preset_document(
    start: str, horizon: int = 120, breed: str = "osmanabadi", system: System = "stall_fed"
) -> dict[str, Any]:
    """The preset as built (as GET /api/simulation/defaults serves it in
    August 2026: the endpoint starts it in the farm's current month,
    ui-bug-11), with the start month (and horizon) moved the way the Planner
    and the editor move them: the festival list and its anchor sent back
    unchanged."""
    document = get_preset(breed, system).model_dump(mode="json")
    document["meta"]["start_year_month"] = start
    document["meta"]["horizon_months"] = horizon
    return document


def _with_list(
    document: dict[str, Any], months: list[int] | None, anchor: str | None = None
) -> dict[str, Any]:
    pinned = copy.deepcopy(document)
    pinned["sales"]["festival_sale_months"] = months
    pinned["sales"]["festival_months_anchor"] = anchor
    return pinned


def _validated(document: dict[str, Any]) -> SimulationAssumptions:
    return SimulationAssumptions.model_validate(document)


# ---------------------------------------------------------------------------
# The model: an embedded-calendar list always lands on the real Bakrid months
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("breed", sorted(PRESET_FACTORIES))
def test_every_preset_moved_to_any_start_month_prices_the_real_bakrid_months(breed: str) -> None:
    """The finding's default path for every breed and system: the preset with
    only the start month (and a 5-year horizon) moved. Every start month from
    2026-01 to 2027-12 must price exactly the India Bakrid months inside its
    window, whatever month the preset's list was derived for."""
    for system in SYSTEMS:
        for start in _starts("2026-01", 24):
            validated = _validated(_preset_document(start, 60, breed, system))
            sales = validated.sales
            assert sales.festival_sale_months is not None, (breed, system, start)
            priced = [_year_month_at(start, month) for month in sales.festival_sale_months]
            window = [
                year_month
                for year_month in NEAR_TERM_BAKRID
                if 1 <= _month_of(start, year_month) <= 60
            ]
            assert priced == window, (breed, system, start)
            assert sales.festival_months_anchor == start, (breed, system, start)


def test_a_chain_of_start_and_horizon_moves_always_lands_on_the_bakrid_table() -> None:
    """Each step is what the editor or a plan PATCH sends after the previous
    save: the validated document with only meta moved. Forward, backward,
    across the 2039 double Bakrid, short and long horizons."""
    document = _preset_document("2026-08")
    steps = [
        ("2026-11", 120),
        ("2027-03", 24),
        ("2025-10", 240),
        ("2038-06", 24),  # Jan 2039 and Dec 2039 both fall in this window
        ("2036-01", 36),
        ("2026-08", 120),
    ]
    for start, horizon in steps:
        document["meta"]["start_year_month"] = start
        document["meta"]["horizon_months"] = horizon
        validated = _validated(document)
        assert validated.sales.festival_sale_months == _table_bakrid_months(start, horizon), start
        assert validated.sales.festival_months_anchor == start, start
        document = validated.model_dump(mode="json")
    double = _table_bakrid_months("2038-06", 24)
    assert [_year_month_at("2038-06", month) for month in double] == ["2039-01", "2039-12"]


def test_a_users_list_with_a_null_anchor_is_never_rederived() -> None:
    """The user's own months stay as written even when they are exactly a
    prefix of the start month's own Bakrid chain (the old prefix rule
    re-expanded such a list) and across horizon changes; only months past the
    horizon leave the run."""
    own = _with_list(_preset_document("2026-11", 240), [7, 19])
    for horizon in (240, 120, 24):
        own["meta"]["horizon_months"] = horizon
        validated = _validated(own)
        assert validated.sales.festival_sale_months == [7, 19], horizon
        assert validated.sales.festival_months_anchor is None, horizon
    own["meta"]["horizon_months"] = 12
    assert _validated(own).sales.festival_sale_months == [7]


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        # The preset's 2026-08 list under the Planner's month: re-derived.
        ("2026-11", PRESET_MONTHS, "derive"),
        ("2027-06", PRESET_MONTHS[:2], "derive"),
        # A shortened list of the document's own calendar: re-derived (as before).
        ("2026-11", [7], "derive"),
        # The user's own lists: kept exactly.
        ("2026-11", [3, 15], "keep"),
        ("2026-11", [7, 20], "keep"),
        # May every year (a hand-typed guess): not the lunar calendar.
        ("2027-02", [4, 16, 28], "keep"),
        # The explicit "no festival months".
        ("2026-11", [], "keep"),
    ],
)
def test_documents_without_the_anchor_key_are_read_narrowly(
    start: str, months: list[int], expected: str
) -> None:
    """Stored rows and old clients carry no anchor key: only the document's
    own Bakrid chain or the preset's 2026-08 chain counts as the calendar."""
    document = _with_list(_preset_document(start), months)
    del document["sales"]["festival_months_anchor"]
    sales = _validated(document).sales
    if expected == "derive":
        assert sales.festival_sale_months == _table_bakrid_months(start, 120)
        assert sales.festival_months_anchor == start
    else:
        assert sales.festival_sale_months == months
        assert sales.festival_months_anchor is None


@pytest.mark.parametrize(
    "variant",
    ["auto_moved", "auto_backward", "user", "user_past_horizon", "empty", "dates", "free"],
)
def test_validated_documents_survive_a_json_round_trip_unchanged(variant: str) -> None:
    """What the server stores (model_dump_json) and reads back
    (model_validate_json) must be the same document: no drift between a save,
    a reopen, a run echo and a DPR."""
    document = _preset_document("2026-11")
    if variant == "auto_backward":
        document["meta"]["start_year_month"] = "2025-12"
    elif variant == "user":
        document = _with_list(document, [3, 15, 27])
    elif variant == "user_past_horizon":
        document = _with_list(document, [7, 130])
    elif variant == "empty":
        document = _with_list(document, [])
    elif variant == "dates":
        document["sales"]["festival_date_overrides"] = ["2027-05-17", "2028-05-05"]
    elif variant == "free":
        document["meta"]["start_year_month"] = "2051-03"
        document["meta"]["horizon_months"] = 24
    first = _validated(document)
    stored = first.model_dump_json()
    second = SimulationAssumptions.model_validate_json(stored)
    assert second.model_dump(mode="json") == first.model_dump(mode="json")
    assert SimulationAssumptions.model_validate_json(second.model_dump_json()).model_dump(
        mode="json"
    ) == first.model_dump(mode="json")


@pytest.mark.parametrize(
    "bad", [202608, "2026-08 ", " 2026-08", "2026-08-01", "2026/08", "2026-00"]
)
def test_the_anchor_is_a_strict_year_month(bad: object) -> None:
    document = _preset_document("2026-11")
    document["sales"]["festival_months_anchor"] = bad
    with pytest.raises(ValidationError):
        _validated(document)


def test_the_run_prices_bakrid_only_in_the_calendar_months_that_hold_it() -> None:
    """be-simulation-economics-1 end to end in the engine: a 36-month run from
    2026-11 puts the +35% on May 2027, May 2028 and Apr 2029, never on Aug
    2027 / Aug 2028 / Jul 2029; the run equals the run of the explicit
    correct list and differs from the run of the stale preset list."""
    moved = _preset_document("2026-11", 36)
    auto = run_simulation(_validated(moved), with_break_even=False)
    explicit = run_simulation(
        _validated(_with_list(moved, _table_bakrid_months("2026-11", 36))), with_break_even=False
    )
    stale = run_simulation(_validated(_with_list(moved, [10, 22, 33])), with_break_even=False)
    none = run_simulation(_validated(_with_list(moved, [])), with_break_even=False)
    uplift = 1.0 + _validated(moved).sales.eid_price_uplift

    for row, base in zip(auto.months, none.months, strict=True):
        calendar = _year_month_at("2026-11", row.month)
        festival = calendar in NEAR_TERM_BAKRID
        assert row.meat_price_per_kg == pytest.approx(
            base.meat_price_per_kg * (uplift if festival else 1.0)
        ), calendar

    assert [row.model_dump() for row in auto.months] == [
        row.model_dump() for row in explicit.months
    ]
    assert auto.metrics.npv == pytest.approx(explicit.metrics.npv)
    assert auto.metrics.npv != pytest.approx(stale.metrics.npv)
    stale_uplifted = {
        _year_month_at("2026-11", row.month)
        for row, base in zip(stale.months, none.months, strict=True)
        if row.meat_price_per_kg > base.meat_price_per_kg * 1.0001
    }
    assert stale_uplifted == {"2027-08", "2028-08", "2029-07"}
    assert {_year_month_at("2026-11", m) for m in _table_bakrid_months("2026-11", 36)} == {
        "2027-05",
        "2028-05",
        "2029-04",
    }


def test_the_narrative_and_warnings_name_the_calendar_months_of_a_users_list() -> None:
    """A user's own list is not the embedded calendar: its caveat names the
    calendar months its numbers land on from THIS start month."""
    own = _with_list(_preset_document("2026-11", 36), [3, 15])
    result = run_simulation(_validated(own), with_break_even=False)
    assert (
        "Custom festival months are tied to Jan 2027 (month 3), Jan 2028 (month 15); "
        "re-check them after moving the start month."
    ) in result.warnings
    assert not any(w.startswith("Embedded future festival dates") for w in result.warnings)
    revenue = {section.key: section for section in result.narrative_report}["revenue_mix"]
    assert any(
        "applies in Jan 2027 (month 3), Jan 2028 (month 15)" in paragraph
        for paragraph in revenue.paragraphs
    ), revenue.paragraphs


# ---------------------------------------------------------------------------
# The API: Planner, saved plans, DPR, scenarios, calibration
# ---------------------------------------------------------------------------
async def _defaults(client: httpx.AsyncClient, headers: dict[str, str]) -> JsonObject:
    resp = await client.get("/api/simulation/defaults", headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def _moved(assumptions: JsonObject, start: str) -> JsonObject:
    """The Planner page's anchoredAssumptions() for an untouched preset."""
    moved = copy.deepcopy(assumptions)
    moved["meta"]["start_year_month"] = start
    return moved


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
        "before": plan["before"],
        "after": plan["after"],
        "purchases": plan["recommended_purchases"],
        "stage_plan": report["stage_plan"],
        "actions": report["actions"],
        "festival_year_months": report["festival_year_months"],
    }


@pytest.mark.usefixtures("defaults_in_august_2026")
async def test_the_planners_default_flow_plans_like_the_real_bakrid_calendar(
    client: httpx.AsyncClient,
) -> None:
    """fe-simulation-planner-1 / be-simulation-planning-1, through HTTP: the
    Planner in Nov 2026 sends the defaults with the start moved to 2026-11
    and targets the Bakrids of 2027 and 2028. Prices, fills, gap-closing
    purchases, the stage plan and the to-do list must equal the plan of the
    same document with the real 2026-11 Bakrid months pinned, and must differ
    from the plan of the preset's months pinned (the pre-fix result: the
    finding's 'Buy ~17 does' instead of ~7)."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    assert defaults["sales"]["festival_months_anchor"] == "2026-08"
    assert defaults["sales"]["festival_sale_months"] == PRESET_MONTHS
    targets: list[JsonObject] = [
        {"year_month": "2027-05", "animal_class": "male_grower", "count": 10.0},
        {"year_month": "2028-05", "animal_class": "male_grower", "count": 20.0},
    ]
    # planning-02's Qurbani age gate off (0): the May-2027 target cannot fill
    # (no grower stands in month 7 yet), and its quote is for a mid-class
    # 7-month grower, whom the gate prices at the base price in any month;
    # this test pins the months the calendar prices, not the age.
    defaults["sales"]["festival_min_age_months"] = 0
    moved = _moved(defaults, "2026-11")
    auto = await _plan(client, headers, moved, targets)
    explicit = await _plan(
        client, headers, _with_list(moved, _table_bakrid_months("2026-11", 120)), targets
    )
    stale = await _plan(client, headers, _with_list(moved, PRESET_MONTHS), targets)

    assert auto["festival_year_months"][:4] == ["2027-05", "2028-05", "2029-04", "2030-04"]
    assert _decisions(auto) == _decisions(explicit)
    assert stale["festival_year_months"][:4] == ["2027-08", "2028-08", "2029-07", "2030-07"]
    auto_targets = json_object(auto["plan"])["before"]["targets"]
    stale_targets = json_object(stale["plan"])["before"]["targets"]
    for fixed, old in zip(auto_targets, stale_targets, strict=True):
        assert fixed["price_per_head"] > old["price_per_head"] * 1.2, (fixed, old)
    assert (
        json_object(auto["plan"])["recommended_purchases"]
        != json_object(stale["plan"])["recommended_purchases"]
    )


async def _create_plan(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    name: str,
    start: str,
    assumptions: JsonObject,
) -> JsonObject:
    resp = await client.post(
        "/api/planner/plans",
        json={
            "name": name,
            "start_year_month": start,
            "targets": [{"year_month": "2028-05", "animal_class": "male_grower", "count": 20.0}],
            "assumptions": assumptions,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def _patch_plan(
    client: httpx.AsyncClient, headers: dict[str, str], plan: JsonObject, **fields: Any
) -> JsonObject:
    resp = await client.patch(
        f"/api/planner/plans/{plan['id']}",
        json={"expected_revision": plan["revision"], **fields},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


async def _stored(table: str, row_id: int) -> JsonObject:
    async with get_sessionmaker()() as session:
        stored = (
            await session.execute(
                text(f"SELECT assumptions::text FROM {table} WHERE id = :id"), {"id": row_id}
            )
        ).scalar_one()
    return json_object(json.loads(stored))


async def test_the_planners_save_and_update_buttons_store_the_real_calendar_and_its_dpr(
    client: httpx.AsyncClient,
) -> None:
    """Save sends start 2026-11 with the defaults' 2026-08 list; Update (the
    page's full PATCH) sends the opened plan's document with the start moved
    to 2026-09 and its 2026-11 list unchanged. Each stored document carries
    its own start month's Bakrid months, and the DPR (the bank document)
    prices exactly the stored document."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    created = await _create_plan(client, headers, "Bakrid", "2026-11", _moved(defaults, "2026-11"))
    stored = await _stored("planner_plans", created["id"])
    assert stored["sales"]["festival_sale_months"] == _table_bakrid_months("2026-11", 120)
    assert stored["sales"]["festival_months_anchor"] == "2026-11"
    assert created["assumptions"] == stored

    opened = json_object(created["assumptions"])
    updated = await _patch_plan(
        client,
        headers,
        created,
        start_year_month="2026-09",
        assumptions=_moved(opened, "2026-09"),
    )
    stored = await _stored("planner_plans", created["id"])
    assert stored["meta"]["start_year_month"] == "2026-09"
    assert stored["sales"]["festival_sale_months"] == _table_bakrid_months("2026-09", 120)
    assert stored["sales"]["festival_months_anchor"] == "2026-09"
    assert updated["assumptions"] == stored
    assert updated["start_year_month"] == "2026-09"

    resp = await client.get(f"/api/planner/plans/{created['id']}/dpr", headers=headers)
    assert resp.status_code == 200, resp.text
    expected = run_simulation(
        _validated(_with_list(stored, _table_bakrid_months("2026-09", 120)))
    ).metrics.npv
    stale = run_simulation(_validated(_with_list(stored, [12, 24, 35]))).metrics.npv
    assert f"| NPV @ 12% | ₹{expected:,.0f} |" in resp.text
    assert f"₹{stale:,.0f}" not in resp.text


async def test_an_assumptions_only_patch_keeps_the_users_months_on_their_calendar_months(
    client: httpx.AsyncClient,
) -> None:
    """The plan's start column is authoritative. A client that sends a
    document counted from another start month (2027-01) without a new start
    month gets its own months re-counted onto the plan's 2026-11: Jan 2027
    and Jan 2028 stay Jan 2027 and Jan 2028 (months 3 and 15)."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    own = _with_list(_moved(defaults, "2026-11"), [3, 15])
    created = await _create_plan(client, headers, "Own months", "2026-11", own)
    assert json_object(created["assumptions"])["sales"]["festival_sale_months"] == [3, 15]

    january = _with_list(_moved(defaults, "2027-01"), [1, 13])
    updated = await _patch_plan(client, headers, created, assumptions=january)
    sales = json_object(updated["assumptions"])["sales"]
    assert updated["start_year_month"] == "2026-11"
    assert json_object(updated["assumptions"])["meta"]["start_year_month"] == "2026-11"
    assert sales["festival_sale_months"] == [3, 15]
    assert sales["festival_months_anchor"] is None

    # An embedded-calendar document counted from 2027-01 is worked out for
    # the plan's 2026-11 instead.
    calendar = _moved(defaults, "2027-01")
    again = await _patch_plan(client, headers, updated, assumptions=calendar)
    sales = json_object(again["assumptions"])["sales"]
    assert sales["festival_sale_months"] == _table_bakrid_months("2026-11", 120)
    assert sales["festival_months_anchor"] == "2026-11"


async def test_anchor_only_patches_move_dates_keep_empty_lists_and_round_trip_own_months(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)

    # Confirmed dates: the months are worked out from the dates at each start.
    dated = _moved(defaults, "2026-11")
    dated["sales"]["festival_date_overrides"] = ["2027-05-17", "2028-05-05"]
    dated["sales"]["festival_date_source"] = "Hyderabad moon-sighting committee"
    plan = await _create_plan(client, headers, "Dated", "2026-11", dated)
    assert json_object(plan["assumptions"])["sales"]["festival_sale_months"] == [7, 19]
    plan = await _patch_plan(client, headers, plan, start_year_month="2027-01")
    sales = json_object(plan["assumptions"])["sales"]
    assert sales["festival_sale_months"] == [5, 17]
    assert sales["festival_date_overrides"] == ["2027-05-17", "2028-05-05"]
    assert sales["festival_months_anchor"] is None

    # The explicit "no festival months" stays off at every start.
    off = await _create_plan(
        client, headers, "No festival", "2026-11", _with_list(_moved(defaults, "2026-11"), [])
    )
    off = await _patch_plan(client, headers, off, start_year_month="2026-08")
    assert json_object(off["assumptions"])["sales"]["festival_sale_months"] == []
    assert json_object(off["assumptions"])["sales"]["festival_months_anchor"] is None

    # The user's own months move with the start and come back unchanged.
    own = await _create_plan(
        client,
        headers,
        "Own",
        "2026-11",
        _with_list(_moved(defaults, "2026-11"), [3, 15, 30]),
    )
    own = await _patch_plan(client, headers, own, start_year_month="2026-09")
    assert json_object(own["assumptions"])["sales"]["festival_sale_months"] == [5, 17, 32]
    own = await _patch_plan(client, headers, own, start_year_month="2026-11")
    assert json_object(own["assumptions"])["sales"]["festival_sale_months"] == [3, 15, 30]
    # A PATCH to the same start month changes no month.
    own = await _patch_plan(client, headers, own, start_year_month="2026-11")
    assert json_object(own["assumptions"])["sales"]["festival_sale_months"] == [3, 15, 30]
    assert json_object(own["assumptions"])["sales"]["festival_months_anchor"] is None

    # The embedded calendar follows every move, there and back.
    auto = await _create_plan(client, headers, "Auto", "2026-11", _moved(defaults, "2026-11"))
    for start in ("2027-03", "2025-11", "2026-11"):
        auto = await _patch_plan(client, headers, auto, start_year_month=start)
        sales = json_object(auto["assumptions"])["sales"]
        assert sales["festival_sale_months"] == _table_bakrid_months(start, 120), start
        assert sales["festival_months_anchor"] == start, start


@pytest.mark.usefixtures("defaults_in_august_2026")
async def test_an_anchor_only_patch_of_a_pre_fix_saved_plan_lands_on_the_real_calendar(
    client: httpx.AsyncClient,
) -> None:
    """Plans saved before planning-01 carry no anchor key: the preset's list
    under the plan's 2026-11 start (the default Planner save), and the
    owner's own Sankranti months (Jan 2027 = 3, Jan 2028 = 15). Moving each
    plan's start must give the real Bakrid months to the first and keep the
    owner's two January months on January to the second."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    preset = await _create_plan(
        client, headers, "Old preset", "2026-11", _moved(defaults, "2026-11")
    )
    own = await _create_plan(
        client, headers, "Old own", "2026-11", _with_list(_moved(defaults, "2026-11"), [3, 15])
    )
    old_preset = _moved(defaults, "2026-11")
    del old_preset["sales"]["festival_months_anchor"]
    old_own = _with_list(_moved(defaults, "2026-11"), [3, 15])
    del old_own["sales"]["festival_months_anchor"]
    async with get_sessionmaker()() as session:
        for plan, document in ((preset, old_preset), (own, old_own)):
            await session.execute(
                text("UPDATE planner_plans SET assumptions = CAST(:doc AS jsonb) WHERE id = :id"),
                {"doc": json.dumps(document), "id": plan["id"]},
            )
        await session.commit()

    moved = await _patch_plan(client, headers, preset, start_year_month="2027-01")
    sales = json_object(moved["assumptions"])["sales"]
    assert sales["festival_sale_months"] == _table_bakrid_months("2027-01", 120)
    assert sales["festival_months_anchor"] == "2027-01"
    assert (await _stored("planner_plans", preset["id"]))["sales"] == sales

    kept = await _patch_plan(client, headers, own, start_year_month="2026-09")
    sales = json_object(kept["assumptions"])["sales"]
    assert sales["festival_sale_months"] == [5, 17]
    assert sales["festival_months_anchor"] is None
    assert [_year_month_at("2026-09", month) for month in [5, 17]] == ["2027-01", "2028-01"]


async def test_another_farm_cannot_read_or_move_a_plans_calendar(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    plan = await _create_plan(client, headers, "Mine", "2026-11", _moved(defaults, "2026-11"))
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Beta Farm")
    resp = await client.patch(
        f"/api/planner/plans/{plan['id']}",
        json={"expected_revision": plan["revision"], "start_year_month": "2027-01"},
        headers=other,
    )
    assert resp.status_code == 404, resp.text
    resp = await client.get(f"/api/planner/plans/{plan['id']}/dpr", headers=other)
    assert resp.status_code == 404, resp.text
    stored = await _stored("planner_plans", plan["id"])
    assert stored["meta"]["start_year_month"] == "2026-11"
    assert stored["sales"]["festival_sale_months"] == _table_bakrid_months("2026-11", 120)


@pytest.mark.usefixtures("defaults_in_august_2026")
async def test_scenarios_store_run_and_compare_on_their_own_start_months_calendar(
    client: httpx.AsyncClient,
) -> None:
    """The Simulation editor's save, a saved scenario's run and the compare
    view, including a row stored before planning-01 (no anchor key, the
    preset's 2026-08 list under a 2026-11 start)."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    resp = await client.post(
        "/api/simulation/scenarios",
        json={"name": "Moved", "assumptions": _moved(defaults, "2026-11")},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    saved = json_object(resp.json())
    stored = await _stored("simulation_scenarios", saved["id"])
    assert stored["sales"]["festival_sale_months"] == _table_bakrid_months("2026-11", 120)
    assert stored["sales"]["festival_months_anchor"] == "2026-11"

    old = _moved(defaults, "2026-11")
    del old["sales"]["festival_months_anchor"]
    async with get_sessionmaker()() as session:
        old_id = (
            await session.execute(
                text(
                    "INSERT INTO simulation_scenarios (farm_id, name, notes, assumptions) "
                    "VALUES (:farm, 'Pre-fix', '', CAST(:doc AS jsonb)) RETURNING id"
                ),
                {"farm": int(headers["X-Farm-Id"]), "doc": json.dumps(old)},
            )
        ).scalar_one()
        await session.commit()

    resp = await client.get(f"/api/simulation/scenarios/{old_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    sales = json_object(resp.json())["assumptions"]["sales"]
    assert sales["festival_sale_months"] == _table_bakrid_months("2026-11", 120)
    assert sales["festival_months_anchor"] == "2026-11"

    resp = await client.post(f"/api/simulation/scenarios/{old_id}/run", headers=headers)
    assert resp.status_code == 200, resp.text
    run = json_object(resp.json())
    assert run["executed_assumptions"]["sales"]["festival_sale_months"] == (
        _table_bakrid_months("2026-11", 120)
    )

    resp = await client.get(
        f"/api/simulation/scenarios/compare?ids={saved['id']},{old_id}", headers=headers
    )
    assert resp.status_code == 200, resp.text
    compared = json_object(resp.json())
    npvs = [result["metrics"]["npv"] for result in compared["results"]]
    assert npvs[0] == pytest.approx(npvs[1])
    assert npvs[1] == pytest.approx(run["metrics"]["npv"])


async def test_use_farm_records_anchors_the_calendar_to_the_farms_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calibration now goes through the same validation rule: the farm's month
    (pinned to 20 Nov 2026) is the start, and the Bakrid list is that month's."""

    def farm_today(_timezone: str = "Asia/Kolkata") -> date:
        return date(2026, 11, 20)

    monkeypatch.setattr(calibration_service, "today", farm_today)
    headers = await owner_with_farm(client)
    resp = await client.get("/api/simulation/calibration", headers=headers)
    assert resp.status_code == 200, resp.text
    assumptions = json_object(resp.json())["assumptions"]
    assert assumptions["meta"]["start_year_month"] == "2026-11"
    assert assumptions["sales"]["festival_sale_months"] == _table_bakrid_months("2026-11", 120)
    assert assumptions["sales"]["festival_months_anchor"] == "2026-11"


async def test_the_run_echo_and_warnings_follow_the_runs_own_start(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    moved = _moved(defaults, "2027-02")
    moved["meta"]["horizon_months"] = 48
    resp = await client.post("/api/simulation/run", json={"assumptions": moved}, headers=headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    sales = body["executed_assumptions"]["sales"]
    # From 2027-02: May 2027 = 4, May 2028 = 16, Apr 2029 = 27, Apr 2030 = 39.
    assert sales["festival_sale_months"] == [4, 16, 27, 39]
    assert sales["festival_months_anchor"] == "2027-02"
    assert any(w.startswith("Embedded future festival dates") for w in body["warnings"])
    assert not any(w.startswith("Custom festival months") for w in body["warnings"])

    own = _with_list(moved, [4, 16])
    resp = await client.post("/api/simulation/run", json={"assumptions": own}, headers=headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    assert body["executed_assumptions"]["sales"]["festival_sale_months"] == [4, 16]
    assert body["executed_assumptions"]["sales"]["festival_months_anchor"] is None
    assert (
        "Custom festival months are tied to May 2027 (month 4), May 2028 (month 16); "
        "re-check them after moving the start month."
    ) in body["warnings"]


# ---------------------------------------------------------------------------
# The data revision
# ---------------------------------------------------------------------------
REVISION = "b8d0f2a4c6e1"
MIGRATION = BACKEND_DIR / "alembic" / "versions" / f"{REVISION}_festival_months_provenance.py"


def _migration() -> ModuleType:
    spec = spec_from_file_location("planning_01_independent_revision", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_revision(connection: Connection, direction: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def _scenario_rows(connection: Connection) -> dict[str, tuple[Any, int]]:
    rows = connection.execute(
        text("SELECT name, assumptions::text, revision FROM simulation_scenarios")
    )
    return {str(name): (json.loads(document), int(rev)) for name, document, rev in rows}


def _keyless(start: str, months: object) -> dict[str, Any]:
    """A document as a release before planning-01 stored it."""
    document = get_preset("osmanabadi").model_dump(mode="json")
    document["meta"]["start_year_month"] = start
    del document["sales"]["festival_months_anchor"]
    document["sales"]["festival_sale_months"] = months
    return document


# A user's own annual festival list, typed before planning-01 in the editor's
# comma-separated box: the same calendar month two years running. Each one is
# also the first two months of some 2026 start month's Bakrid chain, which the
# upgrade must not mistake it for.
OWN_ANNUAL_LISTS: dict[str, tuple[str, list[int], list[str]]] = {
    # Sankranti: Jan 2027 and Jan 2028 from a 2026-11 start.
    "sankranti": ("2026-11", [3, 15], ["2027-01", "2028-01"]),
    # Dasara: Oct 2027 and Oct 2028 from a 2026-12 start.
    "dasara": ("2026-12", [11, 23], ["2027-10", "2028-10"]),
}


@pytest.mark.parametrize("name", sorted(OWN_ANNUAL_LISTS))
async def test_the_upgrade_never_turns_a_users_annual_festival_list_into_bakrid(
    client: httpx.AsyncClient, name: str
) -> None:
    """Before planning-01 the editor stored the owner's typed months as-is.
    The application itself reads these keyless rows as the owner's own (they
    are a prefix of neither the document's own Bakrid chain nor the preset's
    2026-08 chain). The upgrade must leave them that way: after it, the
    scenario must still price the owner's two calendar months, not the
    embedded Bakrid calendar."""
    start, months, calendar = OWN_ANNUAL_LISTS[name]
    assert [_year_month_at(start, month) for month in months] == calendar
    keyless = _keyless(start, months)
    assert _validated(copy.deepcopy(keyless)).sales.festival_sale_months == months

    owner = await owner_with_farm(client, email=f"{name}@farm.in")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.execute(
                text(
                    "INSERT INTO simulation_scenarios "
                    "(farm_id, name, notes, assumptions, revision) "
                    "VALUES (:farm, :name, '', CAST(:doc AS jsonb), 2)"
                ),
                {"farm": int(owner["X-Farm-Id"]), "name": name, "doc": json.dumps(keyless)},
            )
            await connection.run_sync(_run_revision, "upgrade")
            rows = await connection.run_sync(_scenario_rows)
        finally:
            await transaction.rollback()
    document, revision = rows[name]
    read = _validated(document).sales
    assert read.festival_sale_months == months, (
        f"upgrade tagged {document['sales'].get('festival_months_anchor')!r}; the app now "
        f"prices {[_year_month_at(start, m) for m in read.festival_sale_months or []]} "
        f"instead of the owner's {calendar}"
    )
    assert read.festival_months_anchor is None
    assert revision == 2


async def test_the_upgrade_leaves_malformed_and_unrelated_rows_alone_and_reruns_cleanly(
    client: httpx.AsyncClient,
) -> None:
    """Rows a hand edit or an old bug could have left: the upgrade must not
    fail on them or touch them, must tag the preset's list wherever it sits,
    and an upgrade -> downgrade -> upgrade cycle must land on the same rows."""
    preset_short = _keyless("2026-08", PRESET_MONTHS[:5])
    preset_short["meta"]["horizon_months"] = 60
    no_sales = _keyless("2026-11", PRESET_MONTHS)
    del no_sales["sales"]
    documents: dict[str, Any] = {
        "string_list": _keyless("2026-11", "10, 22"),
        "object_list": _keyless("2026-11", {"10": 22}),
        "nested_list": _keyless("2026-11", [[10], [22]]),
        "mixed_list": _keyless("2026-11", [10, "22"]),
        "null_items": _keyless("2026-11", [None, None]),
        "no_sales": no_sales,
        "preset_moved": _keyless("2027-02", PRESET_MONTHS),
        "preset_short": preset_short,
        "three_marches": _keyless("2026-08", [8, 20, 32]),
    }
    owner = await owner_with_farm(client, email="malformed@farm.in")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            for name, document in documents.items():
                await connection.execute(
                    text(
                        "INSERT INTO simulation_scenarios "
                        "(farm_id, name, notes, assumptions, revision) "
                        "VALUES (:farm, :name, '', CAST(:doc AS jsonb), 1)"
                    ),
                    {"farm": int(owner["X-Farm-Id"]), "name": name, "doc": json.dumps(document)},
                )
            await connection.run_sync(_run_revision, "upgrade")
            first = await connection.run_sync(_scenario_rows)
            await connection.run_sync(_run_revision, "downgrade")
            stripped = await connection.run_sync(_scenario_rows)
            await connection.run_sync(_run_revision, "upgrade")
            second = await connection.run_sync(_scenario_rows)
        finally:
            await transaction.rollback()

    untouched = (
        "string_list",
        "object_list",
        "nested_list",
        "mixed_list",
        "null_items",
        "no_sales",
        "three_marches",
    )
    for name in untouched:
        assert first[name] == (documents[name], 1), name
    for name in ("preset_moved", "preset_short"):
        document, revision = first[name]
        assert document["sales"]["festival_months_anchor"] == "2026-08", name
        assert revision == 1, name
    for name, (document, _revision) in stripped.items():
        sales = document.get("sales")
        assert not isinstance(sales, dict) or "festival_months_anchor" not in sales, name
    assert {name: row[0] for name, row in second.items()} == {
        name: row[0] for name, row in first.items()
    }
    # What the application reads from the tagged rows: the real calendar.
    moved = _validated(first["preset_moved"][0]).sales
    assert moved.festival_sale_months == _table_bakrid_months("2027-02", 120)
    short = _validated(first["preset_short"][0]).sales
    assert short.festival_sale_months == _table_bakrid_months("2026-08", 60)


# Dasara (Vijayadashami) falls on 20 Oct 2026, 9 Oct 2027 and 27 Sep 2028: on
# the Hindu lunisolar calendar it steps 12 and then 11 months, exactly like the
# Bakrid chain every candidate start month opens with (May 2027, May 2028, Apr
# 2029). Typed as the owner's own festival list in a three-year plan started in
# February to May 2026 (April is the start of the Indian financial year), it is
# the whole Bakrid chain of a 2026-09 to 2026-12 start cut to that horizon.
DASARA_2026_2028 = ("2026-10", "2027-10", "2028-09")


@pytest.mark.parametrize("start", ["2026-02", "2026-03", "2026-04", "2026-05"])
async def test_the_upgrade_never_turns_a_users_dasara_list_into_bakrid(
    client: httpx.AsyncClient, start: str
) -> None:
    """The owner's own Dasara months, stored before planning-01 in a 36-month
    plan. The application reads the keyless row as the owner's own list (it is
    a prefix of neither the document's own Bakrid chain nor the preset's). The
    upgrade must leave it that way: the plan must keep pricing Oct 2026, Oct
    2027 and Sep 2028, not the Bakrid months, and the row must not change."""
    months = [_month_of(start, year_month) for year_month in DASARA_2026_2028]
    keyless = _keyless(start, months)
    keyless["meta"]["horizon_months"] = 36
    before = _validated(copy.deepcopy(keyless)).sales
    assert before.festival_sale_months == months
    assert before.festival_months_anchor is None

    owner = await owner_with_farm(client, email=f"dasara-{start}@farm.in")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.execute(
                text(
                    "INSERT INTO simulation_scenarios "
                    "(farm_id, name, notes, assumptions, revision) "
                    "VALUES (:farm, 'Dasara', '', CAST(:doc AS jsonb), 1)"
                ),
                {"farm": int(owner["X-Farm-Id"]), "doc": json.dumps(keyless)},
            )
            await connection.run_sync(_run_revision, "upgrade")
            rows = await connection.run_sync(_scenario_rows)
        finally:
            await transaction.rollback()
    document, revision = rows["Dasara"]
    read = _validated(document).sales
    assert read.festival_sale_months == months, (
        f"upgrade tagged {document['sales'].get('festival_months_anchor')!r}; the plan now "
        f"prices {[_year_month_at(start, m) for m in read.festival_sale_months or []]} "
        f"instead of the owner's Dasara {list(DASARA_2026_2028)}"
    )
    assert read.festival_months_anchor is None
    assert document == keyless
    assert revision == 1


# ---------------------------------------------------------------------------
# Round 3
# ---------------------------------------------------------------------------
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _label(start: str, month: int) -> str:
    """A festival month as the run names it: "May 2027 (month 7)"."""
    year_month = _year_month_at(start, month)
    return f"{_MONTH_NAMES[int(year_month[5:7]) - 1]} {year_month[:4]} (month {month})"


# The engine's calendar range (1900-2200) bounds the START month only
# (MetaAssumptions.start_year_month; the editor's month input takes up to
# "2200-12"): a run that starts in 2200 runs 12-240 months into 2201 and later,
# and before planning-01 it ran. Its festival months are plain calendar
# months: from 2200-06, month 3 is Aug 2200 and month 15 is Aug 2201; from
# 2200-01, May 2200 is month 5 and May 2201 month 17.
LATE_RUNS: dict[str, tuple[str, list[int] | None, int, list[int]]] = {
    # The owner's own list: the run warning names its calendar months.
    "own_list": ("2200-06", [3, 15], 0, [3, 15]),
    # The legacy recurring Gregorian festival month (eid_month): the embedded
    # Bakrid table ends in 2050, so the list stays None and May carries the
    # premium every year.
    "eid_month": ("2200-01", None, 5, [5, 17]),
}


@pytest.mark.parametrize("name", sorted(LATE_RUNS))
async def test_a_run_whose_festival_months_reach_past_2200_still_answers(
    client: httpx.AsyncClient, name: str
) -> None:
    """planning-01 names festival months by calendar month in the run
    warnings and the narrative. A schema-valid run that starts in 2200 (the
    editor accepts it) has festival months in 2201: the run must still answer
    200, as it did before planning-01, naming those months, not refuse the
    plan as "not simulable" because a month label falls after 2200."""
    start, months, eid_month, priced = LATE_RUNS[name]
    labels = [_label(start, month) for month in priced]
    assert labels[-1].endswith(f"2201 (month {priced[-1]})")
    headers = await owner_with_farm(client, email=f"late-{name.replace('_', '-')}@farm.in")
    document = _with_list(_preset_document(start, 24), months)
    document["sales"]["eid_month"] = eid_month
    validated = _validated(copy.deepcopy(document)).sales
    assert validated.festival_sale_months == months
    assert validated.festival_months_anchor is None

    resp = await client.post("/api/simulation/run", json={"assumptions": document}, headers=headers)
    assert resp.status_code == 200, (
        f"POST /api/simulation/run answered {resp.status_code} for a valid {start} start "
        f"with festival months {months} (eid_month {eid_month}): {resp.text[:300]}"
    )
    body = json_object(resp.json())
    texts = [*body["warnings"]] + [
        paragraph
        for section in body["narrative_report"]
        for paragraph in json_object(section)["paragraphs"]
    ]
    for label in labels:
        assert any(label in text for text in texts), (label, texts)


async def test_a_saved_scenario_moved_away_and_back_through_update_is_stored_as_it_was(
    client: httpx.AsyncClient,
) -> None:
    """The Simulation editor's Update sends the document it loaded with only
    the start month changed: the embedded calendar's list and anchor as loaded
    (the server works them out), and the owner's own list re-counted by the
    editor. Moving a saved scenario to 2027-03 and back to 2026-11 must store
    the very document first saved, and every stored version must price the
    Bakrid months of its own start month."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    resp = await client.post(
        "/api/simulation/scenarios",
        json={"name": "There and back", "assumptions": _moved(defaults, "2026-11")},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    created = json_object(resp.json())
    first = await _stored("simulation_scenarios", created["id"])
    loaded = json_object(created["assumptions"])
    assert loaded == first

    async def update(row: JsonObject, assumptions: JsonObject) -> JsonObject:
        resp = await client.patch(
            f"/api/simulation/scenarios/{row['id']}",
            json={"expected_revision": row["revision"], "assumptions": assumptions},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        return json_object(resp.json())

    moved = await update(created, _moved(loaded, "2027-03"))
    stored = await _stored("simulation_scenarios", created["id"])
    assert stored["sales"]["festival_sale_months"] == _table_bakrid_months("2027-03", 120)
    assert stored["sales"]["festival_months_anchor"] == "2027-03"
    # Back to 2026-11 with the list the editor still holds (the one it
    # loaded, anchored to 2026-11), then once more from the reloaded copy.
    back = await update(moved, loaded)
    assert await _stored("simulation_scenarios", created["id"]) == first
    reloaded = json_object(back["assumptions"])
    again = await update(back, _moved(_moved(reloaded, "2027-03"), "2026-11"))
    assert await _stored("simulation_scenarios", created["id"]) == first
    assert again["revision"] == created["revision"] + 3

    # The owner's own months (Jan 2027 and Jan 2028 from 2026-11), re-counted
    # by the editor to 2027-02 (months 0 and 12: Jan 2027 falls before the
    # plan) and back: the server keeps each list exactly as sent.
    own = await update(again, _with_list(loaded, [3, 15]))
    own = await update(own, _with_list(_moved(loaded, "2027-02"), [12]))
    sales = (await _stored("simulation_scenarios", created["id"]))["sales"]
    assert sales["festival_sale_months"] == [12]
    assert sales["festival_months_anchor"] is None
    await update(own, _with_list(loaded, [3, 15]))
    sales = (await _stored("simulation_scenarios", created["id"]))["sales"]
    assert sales["festival_sale_months"] == [3, 15]
    assert sales["festival_months_anchor"] is None


@pytest.mark.usefixtures("defaults_in_august_2026")
async def test_reading_a_pre_fix_row_never_writes_it(client: httpx.AsyncClient) -> None:
    """Stored documents are corrected when read (list, detail, run, compare,
    DPR), never rewritten by a read: a row stored before planning-01 keeps
    its bytes and its revision until the owner saves it, so an editor tab
    that opened it cannot hit a conflict it did not cause."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    old = _moved(defaults, "2026-11")
    del old["sales"]["festival_months_anchor"]
    plan = await _create_plan(client, headers, "Old plan", "2026-11", _moved(defaults, "2026-11"))
    async with get_sessionmaker()() as session:
        scenario_id = (
            await session.execute(
                text(
                    "INSERT INTO simulation_scenarios (farm_id, name, notes, assumptions) "
                    "VALUES (:farm, 'Old scenario', '', CAST(:doc AS jsonb)) RETURNING id"
                ),
                {"farm": int(headers["X-Farm-Id"]), "doc": json.dumps(old)},
            )
        ).scalar_one()
        await session.execute(
            text("UPDATE planner_plans SET assumptions = CAST(:doc AS jsonb) WHERE id = :id"),
            {"doc": json.dumps(old), "id": plan["id"]},
        )
        await session.commit()

    async def revisions() -> tuple[int, int]:
        async with get_sessionmaker()() as session:
            scenario = (
                await session.execute(
                    text("SELECT revision FROM simulation_scenarios WHERE id = :id"),
                    {"id": scenario_id},
                )
            ).scalar_one()
            planned = (
                await session.execute(
                    text("SELECT revision FROM planner_plans WHERE id = :id"), {"id": plan["id"]}
                )
            ).scalar_one()
        return int(scenario), int(planned)

    before = await revisions()
    for path in (
        "/api/simulation/scenarios",
        f"/api/simulation/scenarios/{scenario_id}",
        f"/api/simulation/scenarios/compare?ids={scenario_id}",
        "/api/planner/plans",
        f"/api/planner/plans/{plan['id']}",
        f"/api/planner/plans/{plan['id']}/dpr",
    ):
        resp = await client.get(path, headers=headers)
        assert resp.status_code == 200, (path, resp.text)
    resp = await client.post(f"/api/simulation/scenarios/{scenario_id}/run", headers=headers)
    assert resp.status_code == 200, resp.text
    run_sales = json_object(resp.json())["executed_assumptions"]["sales"]
    assert run_sales["festival_sale_months"] == _table_bakrid_months("2026-11", 120)
    assert run_sales["festival_months_anchor"] == "2026-11"

    assert await _stored("simulation_scenarios", scenario_id) == old
    assert await _stored("planner_plans", plan["id"]) == old
    assert await revisions() == before


async def test_the_planner_carries_the_bakrid_calendar_to_its_last_target(
    client: httpx.AsyncClient,
) -> None:
    """A plan whose last target lies past the document's horizon runs on a
    horizon extended to that target; the embedded calendar (anchored to the
    plan's start) must reach every Bakrid of the extended plan, and the
    report must name them: from 2026-11 with a 24-month document and a
    2030-04 target, May 2027, May 2028, Apr 2029 and Apr 2030."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    short = _moved(defaults, "2026-11")
    short["meta"]["horizon_months"] = 24
    report = await _plan(
        client,
        headers,
        short,
        [{"year_month": "2030-04", "animal_class": "male_grower", "count": 10.0}],
    )
    assert report["festival_year_months"] == ["2027-05", "2028-05", "2029-04", "2030-04"]


async def test_the_dpr_of_a_plan_whose_own_festival_months_reach_past_2200_downloads(
    client: httpx.AsyncClient,
) -> None:
    """The bank document of a schema-valid plan started in 2200-06 (the plan
    schema takes start months through 2200-12) whose own festival months are
    Aug 2200 and Aug 2201: it downloaded before planning-01 and must still
    download, never a 500."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    own = _with_list(_moved(defaults, "2200-06"), [3, 15])
    own["meta"]["horizon_months"] = 24
    resp = await client.post(
        "/api/planner/plans",
        json={
            "name": "Late plan",
            "start_year_month": "2200-06",
            "targets": [{"year_month": "2200-12", "animal_class": "male_grower", "count": 5.0}],
            "assumptions": own,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    plan = json_object(resp.json())
    assert json_object(plan["assumptions"])["sales"]["festival_sale_months"] == [3, 15]
    resp = await client.get(f"/api/planner/plans/{plan['id']}/dpr", headers=headers)
    assert resp.status_code == 200, (
        f"GET /dpr answered {resp.status_code} for a valid 2200-06 plan: {resp.text[:300]}"
    )
    assert "| NPV @ 12% |" in resp.text


# ---------------------------------------------------------------------------
# Round 4
# ---------------------------------------------------------------------------
@pytest.fixture()
def fresh_run_state() -> Iterator[None]:
    """The run budget and the per-farm run locks are module-level state, and
    user and farm ids restart at 1 after every test's TRUNCATE: the round-4
    tests below run many plans and 240-month runs, so they start from an
    empty budget and never inherit another test's spend."""
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()
    yield
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()


def test_r4_festival_labels_name_every_month_any_valid_run_reaches() -> None:
    """Round 3 fixed market.festival_month_labels, the one helper behind the
    run's custom-list warning and the narrative's Bakrid paragraph. Sweep the
    top of the schema's range: from every start month 2180-01 to 2200-12 (a
    run from 2200-12 reaches Nov 2220) every month 1-240 must be named by the
    month arithmetic done here, never refused; and the bottom (1900) too."""
    every_month = list(range(1, 241))
    for start in [*_starts("2180-01", 252), *_starts("1900-01", 24)]:
        assert festival_month_labels(start, every_month) == [
            _label(start, month) for month in every_month
        ], start


# The latest run the schema takes: start 2200-12, 240 months (Dec 2200 to Nov
# 2220). From 2200-12, Jan 2201 is month 2, Nov 2201 month 12 and Nov 2220
# month 240. Each way an owner can set festival months, with the months the
# run must price.
LATEST_START = "2200-12"
LATEST_SOURCES: dict[str, tuple[dict[str, Any], list[int]]] = {
    "own_list": (
        {"festival_sale_months": [1, 2, 240], "festival_months_anchor": None},
        [1, 2, 240],
    ),
    # The legacy recurring Gregorian month: the embedded Bakrid table ends in
    # 2050, so the list stays None and every November carries the premium.
    "eid_month": (
        {"festival_sale_months": None, "festival_months_anchor": None, "eid_month": 11},
        list(range(12, 241, 12)),
    ),
    "confirmed_dates": (
        {
            "festival_date_overrides": ["2201-01-15", "2220-11-02"],
            "festival_date_source": "Hyderabad moon-sighting committee",
        },
        [2, 240],
    ),
}


def _latest_document(source: str) -> dict[str, Any]:
    document = _preset_document(LATEST_START, 240)
    document["sales"].update(copy.deepcopy(LATEST_SOURCES[source][0]))
    return document


def _texts(body: JsonObject) -> list[str]:
    """Every warning and narrative paragraph of a run result."""
    return [*body["warnings"]] + [
        paragraph
        for section in body["narrative_report"]
        for paragraph in json_object(section)["paragraphs"]
    ]


@pytest.mark.parametrize("source", sorted(LATEST_SOURCES))
async def test_r4_every_scenario_path_answers_the_latest_valid_run(
    client: httpx.AsyncClient, fresh_run_state: None, source: str
) -> None:
    """Round 3's defect sat in the engine's warnings and narrative, which every
    run path builds. Beyond the ad-hoc /run: saving the scenario, running the
    saved scenario and comparing it must all answer, price the same months and
    name them, for each way the owner sets festival months."""
    headers = await owner_with_farm(client, email=f"latest-{source.replace('_', '-')}@farm.in")
    document = _latest_document(source)
    months = LATEST_SOURCES[source][1]
    labels = [_label(LATEST_START, month) for month in (months[0], months[-1])]
    assert labels[-1] == "Nov 2220 (month 240)"

    resp = await client.post("/api/simulation/run", json={"assumptions": document}, headers=headers)
    assert resp.status_code == 200, resp.text[:300]
    adhoc = json_object(resp.json())
    for label in labels:
        assert any(label in text for text in _texts(adhoc)), (label, _texts(adhoc))

    resp = await client.post(
        "/api/simulation/scenarios",
        json={"name": f"Latest {source}", "assumptions": document},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text[:300]
    scenario = json_object(resp.json())
    stored = await _stored("simulation_scenarios", scenario["id"])
    assert _validated(copy.deepcopy(stored)).sales.festival_sale_months == (
        None if source == "eid_month" else months
    )

    resp = await client.post(f"/api/simulation/scenarios/{scenario['id']}/run", headers=headers)
    assert resp.status_code == 200, resp.text[:300]
    saved_run = json_object(resp.json())
    assert saved_run["metrics"]["npv"] == pytest.approx(adhoc["metrics"]["npv"])
    for label in labels:
        assert any(label in text for text in _texts(saved_run)), label

    resp = await client.get(
        f"/api/simulation/scenarios/compare?ids={scenario['id']}", headers=headers
    )
    assert resp.status_code == 200, resp.text[:300]
    compared = json_object(resp.json())
    assert compared["results"][0]["metrics"]["npv"] == pytest.approx(adhoc["metrics"]["npv"])


# A plan started in 2200-06 (the plan schema takes start months through
# 2200-12; targets must fall after the start and by 2200-12) whose festival
# months reach 2201, set each way the owner can: Aug 2200 is month 3 and Aug
# 2201 month 15 from 2200-06; from 2200-03 they are months 6 and 18.
LATE_PLAN_SALES: dict[str, dict[str, Any]] = {
    "own_list": {"festival_sale_months": [3, 15], "festival_months_anchor": None},
    "confirmed_dates": {
        "festival_date_overrides": ["2200-08-10", "2201-08-01"],
        "festival_date_source": "Hyderabad moon-sighting committee",
    },
    # Every August (the legacy recurring month): the list stays None.
    "eid_month": {"festival_sale_months": None, "festival_months_anchor": None, "eid_month": 8},
}


@pytest.mark.parametrize("source", sorted(LATE_PLAN_SALES))
async def test_r4_a_late_plans_plan_save_update_and_dpr_all_answer(
    client: httpx.AsyncClient, fresh_run_state: None, source: str
) -> None:
    """The Planner's own paths with festival months past 2200: Plan, Save,
    the page's Update (start moved earlier, the owner's own months re-counted
    by the page, as anchoredAssumptions does) and the DPR. Each answers like
    any other valid plan (round 3 turned the DPR into a 500), and the festival
    months stay on Aug 2200 and Aug 2201."""
    headers = await owner_with_farm(client, email=f"late-plan-{source.replace('_', '-')}@farm.in")
    defaults = await _defaults(client, headers)
    document = _moved(defaults, "2200-06")
    document["meta"]["horizon_months"] = 24
    document["sales"].update(copy.deepcopy(LATE_PLAN_SALES[source]))
    targets: list[JsonObject] = [
        {"year_month": "2200-12", "animal_class": "male_grower", "count": 5.0}
    ]

    report = await _plan(client, headers, document, targets)
    assert report["festival_year_months"] == ["2200-08", "2201-08"]

    resp = await client.post(
        "/api/planner/plans",
        json={
            "name": f"Late {source}",
            "start_year_month": "2200-06",
            "targets": targets,
            "assumptions": document,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text[:300]
    plan = json_object(resp.json())
    resp = await client.get(f"/api/planner/plans/{plan['id']}/dpr", headers=headers)
    assert resp.status_code == 200, resp.text[:300]
    assert "| NPV @ 12% |" in resp.text

    opened = _moved(json_object(plan["assumptions"]), "2200-03")
    if source == "own_list":
        opened["sales"]["festival_sale_months"] = [6, 18]
    plan = await _patch_plan(client, headers, plan, start_year_month="2200-03", assumptions=opened)
    sales = _validated(await _stored("planner_plans", plan["id"])).sales
    if source == "eid_month":
        # Every August, counted from 2200-03 over the 24-month horizon.
        assert sales.festival_sale_months is None
        assert sales.eid_month == 8
        priced = [month for month in range(1, 25) if _year_month_at("2200-03", month)[5:] == "08"]
    else:
        assert sales.festival_sale_months is not None
        priced = sales.festival_sale_months
    assert priced == [6, 18]
    assert [_year_month_at("2200-03", month) for month in priced] == ["2200-08", "2201-08"]
    resp = await client.get(f"/api/planner/plans/{plan['id']}/dpr", headers=headers)
    assert resp.status_code == 200, resp.text[:300]
    assert "| NPV @ 12% |" in resp.text


async def test_r4_the_dpr_of_a_plan_whose_last_month_is_jan_2201_downloads(
    client: httpx.AsyncClient, fresh_run_state: None
) -> None:
    """The earliest start month the round-3 defect reached: a 20-year plan
    started in 2181-02 ends in Jan 2201 (month 240). With the legacy January
    festival its last festival month is Jan 2201; the bank document must
    download."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    document = _moved(defaults, "2181-02")
    document["meta"]["horizon_months"] = 240
    document["sales"].update(
        {"festival_sale_months": None, "festival_months_anchor": None, "eid_month": 1}
    )
    assert _year_month_at("2181-02", 240) == "2201-01"
    resp = await client.post(
        "/api/planner/plans",
        json={
            "name": "Twenty years to 2201",
            "start_year_month": "2181-02",
            "targets": [{"year_month": "2182-05", "animal_class": "male_grower", "count": 5.0}],
            "assumptions": document,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text[:300]
    plan = json_object(resp.json())
    resp = await client.get(f"/api/planner/plans/{plan['id']}/dpr", headers=headers)
    assert resp.status_code == 200, resp.text[:300]
    assert "| NPV @ 12% |" in resp.text


# Normal use. The Planner's start month is at most the farm's current month
# (its month input's max), so a plan starts in the past year or so; today is
# 13 Dec 2026. Two targets at the Bakrids of 2027 and 2028.
PLANNER_TARGETS: list[JsonObject] = [
    {"year_month": "2027-05", "animal_class": "male_grower", "count": 10.0},
    {"year_month": "2028-05", "animal_class": "male_grower", "count": 10.0},
]


def _month_before(year_month: str, months: int) -> str:
    total = int(year_month[:4]) * 12 + int(year_month[5:7]) - 1 - months
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


async def _plan_with(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    assumptions: JsonObject,
    *,
    close_gaps: bool,
) -> JsonObject:
    resp = await client.post(
        "/api/planner/plan",
        json={
            "assumptions": assumptions,
            "targets": PLANNER_TARGETS,
            "close_gaps": close_gaps,
            "risk_runs": 0,
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text[:300]
    return json_object(resp.json())


async def test_r4_the_planner_from_any_recent_start_sells_and_holds_males_at_the_real_bakrid(
    client: httpx.AsyncClient, fresh_run_state: None
) -> None:
    """The Planner's default path for every start month from Dec 2025 to Dec
    2026 (today), the defaults sent with only the start moved, exactly as the
    page sends them:
    - the plan names the real Bakrid months (NEAR_TERM_BAKRID, typed from the
      published dates), and prices, fills, gap-closing purchases, stage plan
      and to-do list equal the plan of those months pinned by hand;
    - the festival hold (5 months by default since planning-02, keeping only
      males who are 12 by the festival) moves males INTO real Bakrid months,
      out of the three to five months before them only: the 9-month
      finishers of one or two months before would be only 10-11 at Bakrid,
      too young for a Qurbani buyer, so they sell at once. Compared with the
      same plan without the hold, a month that sells less is three to five
      months before a Bakrid, and a month that sells more is a Bakrid month
      or one of the three months after a Bakrid target: since planning-02 a
      Bakrid-month target takes the held males first, so the younger growers
      it took without the hold stay to finish (at 9 months) in the next one
      to three months."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    assert defaults["sales"]["festival_hold_months"] == 5
    assert defaults["sales"]["festival_min_age_months"] == 12
    for start in _starts("2025-12", 13):
        moved = _moved(defaults, start)
        auto = await _plan_with(client, headers, moved, close_gaps=True)
        pinned = await _plan_with(
            client, headers, _with_list(moved, _table_bakrid_months(start, 120)), close_gaps=True
        )
        near = [ym for ym in NEAR_TERM_BAKRID if _month_of(start, ym) >= 1]
        assert auto["festival_year_months"][: len(near)] == near, start
        assert _decisions(auto) == _decisions(pinned), start

        held = await _plan_with(client, headers, moved, close_gaps=False)
        unheld = copy.deepcopy(moved)
        unheld["sales"]["festival_hold_months"] = 0
        sold_at_once = await _plan_with(client, headers, unheld, close_gaps=False)
        more: set[str] = set()
        fewer: set[str] = set()
        for row, base in zip(held["stage_plan"], sold_at_once["stage_plan"], strict=True):
            assert row["year_month"] == base["year_month"]
            if row["sales_head"] > base["sales_head"] + 1e-6:
                more.add(row["year_month"])
            elif row["sales_head"] < base["sales_head"] - 1e-6:
                fewer.add(row["year_month"])
        hold_window = {_month_before(ym, back) for ym in NEAR_TERM_BAKRID for back in (3, 4, 5)}
        after_target = {
            _month_before(str(target["year_month"]), -after)
            for target in PLANNER_TARGETS
            for after in (1, 2, 3)
        }
        assert more, (start, "the festival hold moved no male into a Bakrid month")
        assert more & set(NEAR_TERM_BAKRID), (start, sorted(more))
        assert more <= set(NEAR_TERM_BAKRID) | after_target, (start, sorted(more))
        assert fewer <= hold_window, (start, sorted(fewer))


@pytest.mark.parametrize("start", ["2026-12", "2026-04"])
async def test_r4_a_plan_saved_this_month_reopens_updates_and_downloads_on_the_bakrid_months(
    client: httpx.AsyncClient, fresh_run_state: None, start: str
) -> None:
    """Save from today's month (2026-12), and from the April financial-year
    start (2026-04, where the May 2026 Bakrid is month 2): the stored plan,
    the plan as reopened, and the bank DPR all carry that start month's real
    Bakrid months. The page's Update (start moved a month earlier, the opened
    document sent back) stores the new start's months, and the DPR follows."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    created = await _create_plan(client, headers, f"Saved {start}", start, _moved(defaults, start))
    stored = await _stored("planner_plans", created["id"])
    near = [ym for ym in NEAR_TERM_BAKRID if _month_of(start, ym) >= 1]
    assert [_year_month_at(start, month) for month in stored["sales"]["festival_sale_months"]][
        : len(near)
    ] == near
    assert stored["sales"]["festival_months_anchor"] == start

    resp = await client.get(f"/api/planner/plans/{created['id']}", headers=headers)
    assert resp.status_code == 200, resp.text[:300]
    assert json_object(resp.json())["assumptions"] == stored

    async def dpr_text() -> str:
        resp = await client.get(f"/api/planner/plans/{created['id']}/dpr", headers=headers)
        assert resp.status_code == 200, resp.text[:300]
        return resp.text

    expected = run_simulation(
        _validated(_with_list(stored, _table_bakrid_months(start, 120)))
    ).metrics.npv
    stale = run_simulation(_validated(_with_list(stored, PRESET_MONTHS))).metrics.npv
    assert expected != pytest.approx(stale)
    dpr = await dpr_text()
    assert f"| NPV @ 12% | ₹{expected:,.0f} |" in dpr
    assert f"₹{stale:,.0f}" not in dpr

    earlier = _month_before(start, 1)
    opened = json_object(created["assumptions"])
    await _patch_plan(
        client, headers, created, start_year_month=earlier, assumptions=_moved(opened, earlier)
    )
    moved = await _stored("planner_plans", created["id"])
    assert moved["sales"]["festival_sale_months"] == _table_bakrid_months(earlier, 120)
    assert moved["sales"]["festival_months_anchor"] == earlier
    expected = run_simulation(
        _validated(_with_list(moved, _table_bakrid_months(earlier, 120)))
    ).metrics.npv
    assert f"| NPV @ 12% | ₹{expected:,.0f} |" in await dpr_text()


async def test_r4_the_owners_festival_settings_survive_save_reopen_update_and_runs(
    client: httpx.AsyncClient, fresh_run_state: None
) -> None:
    """Everything the owner sets about festivals in this month's plan must
    survive the ordinary saves: their own months (Dasara: Oct 2027 = month 11
    and Sep 2028 = month 22 from 2026-12), the premium (25%), the hold (one
    month), confirmed dates with their source, and the explicit 'no festival
    months'. Scenario save, reopen, Update and run; plan save, reopen and the
    Planner's Update with the start moved to 2026-10 (the page re-counts the
    owner's months: 13 and 24)."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    own = _with_list(_moved(defaults, "2026-12"), [11, 22])
    own["sales"]["eid_price_uplift"] = 0.25
    own["sales"]["festival_hold_months"] = 1
    dated = _moved(defaults, "2026-12")
    dated["sales"]["festival_date_overrides"] = ["2027-05-17", "2028-05-05"]
    dated["sales"]["festival_date_source"] = "Hyderabad Ruet-e-Hilal committee"
    off = _with_list(_moved(defaults, "2026-12"), [])
    expected_at_start = {"own": [11, 22], "dated": [6, 18], "off": []}
    expected_moved = {"own": [13, 24], "dated": [8, 20], "off": []}

    for name, document in (("own", own), ("dated", dated), ("off", off)):
        resp = await client.post(
            "/api/simulation/scenarios",
            json={"name": f"Scenario {name}", "assumptions": document},
            headers=headers,
        )
        assert resp.status_code == 201, resp.text[:300]
        scenario = json_object(resp.json())
        resp = await client.get(f"/api/simulation/scenarios/{scenario['id']}", headers=headers)
        assert resp.status_code == 200, resp.text[:300]
        reopened = json_object(json_object(resp.json())["assumptions"])
        resp = await client.patch(
            f"/api/simulation/scenarios/{scenario['id']}",
            json={"expected_revision": scenario["revision"], "assumptions": reopened},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text[:300]
        resp = await client.post(f"/api/simulation/scenarios/{scenario['id']}/run", headers=headers)
        assert resp.status_code == 200, resp.text[:300]
        run_body = json_object(resp.json())
        for sales in (
            reopened["sales"],
            (await _stored("simulation_scenarios", scenario["id"]))["sales"],
            run_body["executed_assumptions"]["sales"],
        ):
            assert sales["festival_sale_months"] == expected_at_start[name], (name, sales)
            assert sales["festival_months_anchor"] is None, name
            assert sales["eid_price_uplift"] == document["sales"]["eid_price_uplift"], name
            assert sales["festival_hold_months"] == document["sales"]["festival_hold_months"]
            assert (
                sales["festival_date_overrides"] == (document["sales"]["festival_date_overrides"])
            ), name
            assert sales["festival_date_source"] == document["sales"]["festival_date_source"]
        if name == "own":
            assert (
                "Custom festival months are tied to Oct 2027 (month 11), Sep 2028 (month 22); "
                "re-check them after moving the start month."
            ) in run_body["warnings"]

        plan = await _create_plan(client, headers, f"Plan {name}", "2026-12", document)
        resp = await client.get(f"/api/planner/plans/{plan['id']}", headers=headers)
        assert resp.status_code == 200, resp.text[:300]
        opened = _moved(json_object(json_object(resp.json())["assumptions"]), "2026-10")
        if name == "own":
            opened["sales"]["festival_sale_months"] = [13, 24]
        await _patch_plan(client, headers, plan, start_year_month="2026-10", assumptions=opened)
        sales = (await _stored("planner_plans", plan["id"]))["sales"]
        assert sales["festival_sale_months"] == expected_moved[name], (name, sales)
        assert [_year_month_at("2026-10", month) for month in sales["festival_sale_months"]] == [
            _year_month_at("2026-12", month) for month in expected_at_start[name]
        ]
        assert sales["festival_months_anchor"] is None, name
        assert sales["eid_price_uplift"] == document["sales"]["eid_price_uplift"], name
        assert sales["festival_hold_months"] == document["sales"]["festival_hold_months"]
        assert sales["festival_date_overrides"] == document["sales"]["festival_date_overrides"]
        assert sales["festival_date_source"] == document["sales"]["festival_date_source"]
        resp = await client.get(f"/api/planner/plans/{plan['id']}/dpr", headers=headers)
        assert resp.status_code == 200, resp.text[:300]


async def test_r4_use_farm_records_today_then_run_and_plan_from_the_farms_months(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, fresh_run_state: None
) -> None:
    """'Use farm records' today (13 Dec 2026): the calibrated document's
    Bakrid months are 2026-12's, its run names them as calendar months, and
    the Planner (which keeps the farm's start month or an earlier one) plans
    the calibrated document from 2026-06 on the real Bakrid months, exactly
    like the same document with those months pinned."""

    def farm_today(_timezone: str = "Asia/Kolkata") -> date:
        return date(2026, 12, 13)

    monkeypatch.setattr(calibration_service, "today", farm_today)
    headers = await owner_with_farm(client)
    resp = await client.get("/api/simulation/calibration", headers=headers)
    assert resp.status_code == 200, resp.text[:300]
    calibrated = json_object(json_object(resp.json())["assumptions"])
    assert calibrated["meta"]["start_year_month"] == "2026-12"
    assert calibrated["sales"]["festival_months_anchor"] == "2026-12"
    # From 2026-12: May 2027 = 6, May 2028 = 18, Apr 2029 = 29, Apr 2030 = 41.
    assert calibrated["sales"]["festival_sale_months"][:4] == [6, 18, 29, 41]
    assert calibrated["sales"]["festival_sale_months"] == _table_bakrid_months("2026-12", 120)

    resp = await client.post(
        "/api/simulation/run", json={"assumptions": calibrated}, headers=headers
    )
    assert resp.status_code == 200, resp.text[:300]
    body = json_object(resp.json())
    assert body["executed_assumptions"]["sales"]["festival_sale_months"][:4] == [6, 18, 29, 41]
    assert any(
        text.startswith(
            "Bakrid pricing (+35% on the base rate) applies in May 2027 (month 6), "
            "May 2028 (month 18), Apr 2029 (month 29), Apr 2030 (month 41)"
        )
        for text in _texts(body)
    ), _texts(body)

    moved = _moved(calibrated, "2026-06")
    auto = await _plan_with(client, headers, moved, close_gaps=True)
    pinned = await _plan_with(
        client, headers, _with_list(moved, _table_bakrid_months("2026-06", 120)), close_gaps=True
    )
    assert auto["festival_year_months"][:3] == ["2027-05", "2028-05", "2029-04"]
    assert _decisions(auto) == _decisions(pinned)


async def test_r4_the_editors_start_month_edit_moves_the_bakrid_price_spike_with_it(
    client: httpx.AsyncClient, fresh_run_state: None
) -> None:
    """x-time-money-units-1's own scenario: the Simulation editor's defaults
    with the start edited from 2026-08 to this month, 2026-12 (the editor
    sends the preset's list and anchor unchanged). The +35% spike must sit on
    May 2027 (month 6), May 2028 (month 18) and Apr 2029 (month 29), never on
    Sep 2027 (month 10), Sep 2028 (22) and Aug 2029 (33), the preset's numbers
    counted from December; and the narrative must name those calendar months."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    moved = _moved(defaults, "2026-12")
    moved["meta"]["horizon_months"] = 36

    async def run(document: JsonObject) -> JsonObject:
        resp = await client.post(
            "/api/simulation/run", json={"assumptions": document}, headers=headers
        )
        assert resp.status_code == 200, resp.text[:300]
        return json_object(resp.json())

    edited = await run(moved)
    flat = await run(_with_list(moved, []))
    uplift = 1.0 + float(defaults["sales"]["eid_price_uplift"])
    spikes: list[str] = []
    for row, base in zip(edited["months"], flat["months"], strict=True):
        year_month = _year_month_at("2026-12", row["month"])
        festival = year_month in NEAR_TERM_BAKRID
        assert row["meat_price_per_kg"] == pytest.approx(
            base["meat_price_per_kg"] * (uplift if festival else 1.0)
        ), year_month
        if festival:
            spikes.append(year_month)
    assert spikes == ["2027-05", "2028-05", "2029-04"]
    assert any(
        text.startswith(
            "Bakrid pricing (+35% on the base rate) applies in May 2027 (month 6), "
            "May 2028 (month 18), Apr 2029 (month 29)"
        )
        for text in _texts(edited)
    ), _texts(edited)
