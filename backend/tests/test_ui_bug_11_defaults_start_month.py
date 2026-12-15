"""ui-bug-11 (UI-080): the breed defaults start in the farm's current month.

GET /api/simulation/defaults used to serve every preset with the model's
static start month, 2026-08, so a new simulation opened months in the past
(three on the 26 Nov 2026 demo) and its Bakrid list counted from August. The
endpoint now moves the start to the current calendar month, in the timezone of
the farm the request names when the caller belongs to it (the India default
otherwise), and validating the moved document works the Bakrid calendar out
for that month (planning-01). The endpoint stays global reference data: it
needs no farm and no permission, and a farm the caller cannot open is ignored,
never refused, so the answer says nothing about another tenant's farm.

The model's own default (MetaAssumptions.start_year_month, "2026-08") stays:
the engine's golden tests and planning-01's reading of keyless festival lists
are built on it. Saved plans and scenarios keep the month they were saved
with.

The clock is frozen through the endpoint module's ``today`` (the instant is
fixed; the farm's timezone still decides the date), the way the suite pins
farm dates elsewhere.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

import app.api.simulation as simulation_api
from app.simulation.assumptions import MetaAssumptions, SimulationAssumptions
from app.simulation.defaults import PRESET_FACTORIES, SYSTEMS, System, get_preset
from app.simulation.market import bakrid_festival_months
from app.utils import DEFAULT_BUSINESS_TIMEZONE

from .conftest import owner_with_farm, provisioned_worker_login, register
from .type_helpers import JsonObject, json_object

WORKER_PW = "workerpass123"

# Every production system, typed for get_preset (SYSTEMS is its list of names).
ALL_SYSTEMS: tuple[System, ...] = ("stall_fed", "semi_intensive")
assert list(ALL_SYSTEMS) == SYSTEMS

# 26 Nov 2026, 11:30 IST: the demo day the audit saw the 2026-08 start on.
DEMO_DAY = datetime(2026, 11, 26, 6, 0, tzinfo=UTC)
# 30 Nov 2026, 20:00 UTC: already 1 Dec (01:30) in India, still 30 Nov (12:00)
# in California.
MONTH_EDGE = datetime(2026, 11, 30, 20, 0, tzinfo=UTC)


def _freeze_clock(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    """Freeze the endpoint's farm-date clock at ``instant``: each timezone
    still reads its own calendar date from it."""

    def frozen_today(timezone_name: str = DEFAULT_BUSINESS_TIMEZONE) -> date:
        return instant.astimezone(ZoneInfo(timezone_name)).date()

    monkeypatch.setattr(simulation_api, "today", frozen_today)


@pytest.fixture()
def freeze(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    def apply(instant: datetime) -> None:
        _freeze_clock(monkeypatch, instant)

    return apply


async def _defaults(
    client: httpx.AsyncClient, headers: dict[str, str], **params: str
) -> JsonObject:
    resp = await client.get("/api/simulation/defaults", params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def _start(document: JsonObject) -> str:
    meta = json_object(document["meta"])
    start = meta["start_year_month"]
    assert isinstance(start, str)
    return start


async def _worker_on(
    client: httpx.AsyncClient, owner: dict[str, str], email: str
) -> tuple[dict[str, str], int]:
    """A worker with a role on the owner's farm (no simulation permission: the
    endpoint needs none): their headers and membership id."""
    resp = await client.post(
        "/api/team/roles",
        json={"name": f"Role {email}", "permissions": ["dashboard.view"]},
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    resp = await client.post(
        "/api/team/workers",
        json={
            "email": email,
            "role_id": resp.json()["id"],
            "password": WORKER_PW,
            "name": "Worker",
        },
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    membership_id = resp.json()["id"]
    assert isinstance(membership_id, int)
    headers, _user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}, membership_id


async def _farm_in(
    client: httpx.AsyncClient, headers: dict[str, str], name: str, timezone: str
) -> dict[str, str]:
    resp = await client.post(
        "/api/auth/farms", json={"name": name, "timezone": timezone}, headers=headers
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["timezone"] == timezone
    return {"Authorization": headers["Authorization"], "X-Farm-Id": str(resp.json()["id"])}


# ---------------------------------------------------------------------------
# The farm's current month
# ---------------------------------------------------------------------------
async def test_defaults_start_in_the_farms_current_month(
    client: httpx.AsyncClient, freeze: Callable[[datetime], None]
) -> None:
    """With the clock frozen at 26 Nov 2026 in Asia/Kolkata the preset starts
    in 2026-11, and its Bakrid list is worked out for that month: May 2027 is
    month 7 of a November start (it was month 10 of the old August start)."""
    freeze(DEMO_DAY)
    owner = await owner_with_farm(client)
    document = await _defaults(client, owner)

    assert _start(document) == "2026-11"
    sales = json_object(document["sales"])
    horizon = json_object(document["meta"])["horizon_months"]
    assert isinstance(horizon, int)
    assert sales["festival_sale_months"] == bakrid_festival_months("2026-11", horizon)
    assert sales["festival_months_anchor"] == "2026-11"
    assert sales["festival_sale_months"] != bakrid_festival_months("2026-08", horizon)
    # May 2027 is the first Bakrid of the plan, in month 7 of a 2026-11 start.
    festival_months = sales["festival_sale_months"]
    assert isinstance(festival_months, list)
    assert festival_months[0] == 7


async def test_every_preset_moves_only_its_start_month_and_bakrid_calendar(
    client: httpx.AsyncClient, freeze: Callable[[datetime], None]
) -> None:
    """Every breed and production system: the start month and the Bakrid list
    worked out for it are the only differences from the preset itself."""
    freeze(DEMO_DAY)
    owner = await owner_with_farm(client)
    for breed in sorted(PRESET_FACTORIES):
        for system in ALL_SYSTEMS:
            served = await _defaults(client, owner, breed=breed, system=system)
            preset = get_preset(breed, system).model_dump(mode="json")
            assert _start(served) == "2026-11", (breed, system)
            horizon = preset["meta"]["horizon_months"]
            expected: dict[str, Any] = {
                **preset,
                "meta": {**preset["meta"], "start_year_month": "2026-11"},
                "sales": {
                    **preset["sales"],
                    "festival_sale_months": bakrid_festival_months("2026-11", horizon),
                    "festival_months_anchor": "2026-11",
                },
            }
            assert served == expected, (breed, system)
            # The served document is a fixed point of the model: sending it
            # back unchanged (a run, a save) keeps the same month and list.
            again = SimulationAssumptions.model_validate(served).model_dump(mode="json")
            assert again == served, (breed, system)


async def test_the_start_month_follows_the_farms_timezone(
    client: httpx.AsyncClient, freeze: Callable[[datetime], None]
) -> None:
    """At 20:00 UTC on 30 Nov it is already December on an Indian farm and
    still November on a farm in California. The farm the request names decides,
    for its owner and for a worker on it; without a farm the India default
    (the app's default farm timezone) decides."""
    freeze(MONTH_EDGE)
    owner = await owner_with_farm(client)
    assert _start(await _defaults(client, owner)) == "2026-12"

    california = await _farm_in(client, owner, "Valley Farm", "America/Los_Angeles")
    assert _start(await _defaults(client, california)) == "2026-11"
    california_sales = json_object((await _defaults(client, california))["sales"])
    assert california_sales["festival_months_anchor"] == "2026-11"

    worker, _membership_id = await _worker_on(client, california, "valley.worker@farm.in")
    assert _start(await _defaults(client, worker)) == "2026-11"

    no_farm = {"Authorization": owner["Authorization"]}
    assert _start(await _defaults(client, no_farm)) == "2026-12"


async def test_a_farm_the_caller_cannot_open_is_ignored_not_refused(
    client: httpx.AsyncClient, freeze: Callable[[datetime], None]
) -> None:
    """The endpoint needs no farm, so a header it cannot use falls back to the
    India default with a 200: another owner's farm (its timezone never leaks),
    an unknown id, a malformed, duplicated or out-of-range value."""
    freeze(MONTH_EDGE)
    stranger = await register(client, "stranger@farm.in")
    other = await _farm_in(client, stranger, "Other Valley", "America/Los_Angeles")
    assert _start(await _defaults(client, other)) == "2026-11"

    caller = await owner_with_farm(client, "caller@farm.in", "Caller Farm")
    bearer = caller["Authorization"]
    for header in (other["X-Farm-Id"], "999999", "abc", "+5", "0", "99999999999999999999"):
        document = await _defaults(client, {"Authorization": bearer, "X-Farm-Id": header})
        assert _start(document) == "2026-12", header

    resp = await client.get(
        "/api/simulation/defaults",
        headers=[
            ("Authorization", bearer),
            ("X-Farm-Id", other["X-Farm-Id"]),
            ("X-Farm-Id", caller["X-Farm-Id"]),
        ],
    )
    assert resp.status_code == 200, resp.text
    assert _start(json_object(resp.json())) == "2026-12"


async def test_a_deactivated_worker_gets_the_default_timezone(
    client: httpx.AsyncClient, freeze: Callable[[datetime], None]
) -> None:
    """Only an active membership opens a farm: once deactivated, the worker's
    farm header is ignored like any other farm's."""
    freeze(MONTH_EDGE)
    owner = await owner_with_farm(client)
    california = await _farm_in(client, owner, "Valley Farm", "America/Los_Angeles")
    worker, membership_id = await _worker_on(client, california, "leaver@farm.in")
    assert _start(await _defaults(client, worker)) == "2026-11"

    resp = await client.put(
        f"/api/team/workers/{membership_id}/status",
        json={"is_active": False},
        headers=california,
    )
    assert resp.status_code == 200, resp.text
    # The account keeps its password session (it may belong to other farms),
    # so the farmless endpoint still answers, in the default timezone.
    assert _start(await _defaults(client, worker)) == "2026-12"


# ---------------------------------------------------------------------------
# What does not move
# ---------------------------------------------------------------------------
def test_the_models_own_start_month_stays_for_the_engine() -> None:
    """The engine's golden tests and planning-01's reading of keyless lists
    are built on the model's 2026-08 default; only the endpoint moves it."""
    assert MetaAssumptions().start_year_month == "2026-08"
    for breed in sorted(PRESET_FACTORIES):
        for system in ALL_SYSTEMS:
            preset = get_preset(breed, system)
            assert preset.meta.start_year_month == "2026-08", (breed, system)
            assert preset.sales.festival_months_anchor == "2026-08", (breed, system)


async def test_saved_plans_and_scenarios_keep_their_stored_month(
    client: httpx.AsyncClient, freeze: Callable[[datetime], None]
) -> None:
    """A plan and a scenario saved for September 2026 read back, and run, in
    September 2026 although the defaults now start in November."""
    freeze(DEMO_DAY)
    owner = await owner_with_farm(client)
    defaults = await _defaults(client, owner)
    assert _start(defaults) == "2026-11"
    september = {
        **defaults,
        "meta": {**json_object(defaults["meta"]), "start_year_month": "2026-09"},
    }

    resp = await client.post(
        "/api/simulation/scenarios",
        json={"name": "September start", "assumptions": september},
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    scenario_id = resp.json()["id"]
    resp = await client.get(f"/api/simulation/scenarios/{scenario_id}", headers=owner)
    assert resp.status_code == 200, resp.text
    assert resp.json()["assumptions"]["meta"]["start_year_month"] == "2026-09"
    # Worked out again for its own September start, not the defaults' month.
    assert resp.json()["assumptions"]["sales"]["festival_months_anchor"] == "2026-09"

    resp = await client.post(
        "/api/planner/plans",
        json={
            "name": "September plan",
            "start_year_month": "2026-09",
            "targets": [{"year_month": "2027-05", "animal_class": "male_grower", "count": 5}],
            "assumptions": september,
        },
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    plan_id = resp.json()["id"]
    resp = await client.get(f"/api/planner/plans/{plan_id}", headers=owner)
    assert resp.status_code == 200, resp.text
    assert resp.json()["start_year_month"] == "2026-09"
    assert resp.json()["assumptions"]["meta"]["start_year_month"] == "2026-09"

    # Later visits (a new month) still read them in September.
    freeze(datetime(2027, 2, 3, 6, 0, tzinfo=UTC))
    assert _start(await _defaults(client, owner)) == "2027-02"
    resp = await client.get(f"/api/planner/plans/{plan_id}", headers=owner)
    assert resp.json()["start_year_month"] == "2026-09"
    resp = await client.get(f"/api/simulation/scenarios/{scenario_id}", headers=owner)
    assert resp.json()["assumptions"]["meta"]["start_year_month"] == "2026-09"
