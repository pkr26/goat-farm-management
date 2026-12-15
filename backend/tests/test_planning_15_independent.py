"""planning-15 independent tests: the server facts the Simulation page relies on.

The page (frontend/src/app/(app)/simulation/page.tsx) now keeps an ad-hoc
result current while the editor holds either the payload it sent or the
server's echo of it, keeps a saved run current while the editor holds the
payload it saved that exact revision with, and compares assumption sets with
an identity that treats an absent optional key and an explicit null as one
input (frontend/src/lib/simulation-result-basis.ts). Each rule is sound only
because of a server fact pinned here through the real models and API:

- every nullable assumption defaults to None, and omitting such a key or
  sending null validates to one model, so dropping null keys hides nothing;
- the editor's new event rows carry age_months: null on every kind and class,
  and the server accepts them;
- the server's tidy-ups are deterministic and idempotent, so a payload, its
  echo and the echo's echo run to the same figures (test_simulation_api.py
  covers four tidy-ups; these are the others: a re-derived Bakrid prefix,
  unsorted confirmed dates with one past the horizon, retired dairy keys);
- a scenario PATCH stores exactly the ad-hoc echo of the payload it was sent,
  revisions never repeat, and a saved run reports the revision it executed;
- scenario ids are farm-scoped, so an alias keyed by scenario id cannot be
  satisfied by another farm's run.
"""

import copy
import typing
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from pydantic import BaseModel
from pydantic.fields import FieldInfo

import app.api._run_limits as run_limits
from app.simulation import SimulationAssumptions

from .conftest import owner_with_farm
from .type_helpers import JsonObject, json_object

EVENT_CLASSES = (
    "doe",
    "buck",
    "female_kid",
    "male_kid",
    "female_weaner",
    "male_weaner",
    "female_grower",
    "male_grower",
)

# The nullable assumptions the frontend identity is written against
# (simulation-result-basis.planning-15.independent.test.tsx lists the same).
KNOWN_NULLABLE = {
    ("sales", "festival_sale_months"),
    ("sales", "festival_months_anchor"),
    ("sales", "festival_date_overrides"),
    ("sales", "festival_date_source"),
    ("finance", "nlm_unit_females"),
    ("finance", "nlm_unit_males"),
    ("finance", "nlm_eligible_capital_cost"),
    ("finance", "nlm_approved_subsidy_amount"),
    ("optimization", "maximum_project_cost"),
    ("optimization", "maximum_funding_gap"),
    ("events", "[]", "price_per_head"),
    ("events", "[]", "age_months"),
}

# Nullable keys whose ABSENCE means something different from an explicit
# null on the server (for example a validator reading model_fields_set).
# canonical() in frontend/src/lib/simulation-result-basis.ts drops null keys,
# so it would give both spellings one identity and hide that change from the
# stale-result check: it must keep the null of every key listed here.
# planning-01: an absent sales.festival_months_anchor (a document stored
# before the key existed, or an older client) lets the server infer whether
# the festival list was derived from the Bakrid calendar; an explicit null
# says the list is the user's own. canonical() keeps that null
# (PRESENCE_SENSITIVE_KEYS in simulation-result-basis.ts).
PRESENCE_SENSITIVE: frozenset[tuple[str, ...]] = frozenset({("sales", "festival_months_anchor")})


@pytest.fixture(autouse=True)
def _reset_in_process_run_state() -> Iterator[None]:
    """The run budget window and per-farm run locks are module-level state;
    reset them so this file's runs never inherit another test's spend."""
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()
    yield
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()


def _models_in(annotation: object) -> Iterator[tuple[type[BaseModel], bool]]:
    """Pydantic models inside a field annotation; True when inside a list."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield annotation, False
        return
    in_list = typing.get_origin(annotation) is list
    for inner in typing.get_args(annotation):
        for model, nested_in_list in _models_in(inner):
            yield model, in_list or nested_in_list


def _nullable_fields(
    model: type[BaseModel], prefix: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], FieldInfo]]:
    """Every field, at any depth, whose annotation admits None."""
    for name, field in model.model_fields.items():
        path = (*prefix, name)
        if type(None) in typing.get_args(field.annotation):
            yield path, field
        for nested, in_list in _models_in(field.annotation):
            yield from _nullable_fields(nested, (*path, "[]") if in_list else path)


def _defaults_with_event() -> JsonObject:
    """The model's default assumption set (as the server dumps it, every
    optional key spelled null), a short horizon and one young-stock purchase."""
    data = json_object(SimulationAssumptions().model_dump(mode="json"))
    data["meta"]["horizon_months"] = 24
    data["meta"]["start_year_month"] = "2026-08"
    data["events"] = [
        {
            "month": 3,
            "kind": "purchase",
            "animal_class": "female_grower",
            "count": 4,
            "price_per_head": None,
            "age_months": None,
        }
    ]
    return data


def _holder(data: JsonObject, path: tuple[str, ...]) -> dict[str, Any]:
    """The dict that owns the last key of `path` (events use the first event)."""
    node: Any = data
    for part in path[:-1]:
        node = node[0] if part == "[]" else node[part]
    assert isinstance(node, dict)
    return node


def test_every_nullable_assumption_defaults_to_none() -> None:
    fields = dict(_nullable_fields(SimulationAssumptions))
    # The walk must reach nested sections and list items, not find nothing.
    assert set(fields) >= KNOWN_NULLABLE, sorted(fields)
    # The frontend identity drops null keys because an absent key IS null on
    # the server. A nullable field with any other default (or a required
    # one) would make "absent" and "null" two different inputs.
    offenders = {
        ".".join(path): (repr(field.default), field.default_factory)
        for path, field in fields.items()
        if field.default is not None or field.default_factory is not None
    }
    assert offenders == {}


def test_absent_and_null_optional_keys_validate_to_one_model() -> None:
    """No validator tells a missing optional key from an explicit null: for
    every nullable field outside PRESENCE_SENSITIVE, both spellings validate
    to the identical dump (and so to the identical server fingerprint, which
    hashes that dump)."""
    paths = sorted(path for path, _ in _nullable_fields(SimulationAssumptions))
    assert set(paths) >= KNOWN_NULLABLE
    differing: set[tuple[str, ...]] = set()
    for path in paths:
        omitted = _defaults_with_event()
        del _holder(omitted, path)[path[-1]]
        nulled = _defaults_with_event()
        _holder(nulled, path)[path[-1]] = None
        as_omitted = SimulationAssumptions.model_validate(omitted).model_dump(mode="json")
        as_null = SimulationAssumptions.model_validate(nulled).model_dump(mode="json")
        if as_omitted != as_null:
            differing.add(path)
    assert differing == PRESENCE_SENSITIVE, (
        "An absent key and an explicit null are now different inputs for "
        f"{sorted(differing)}. canonical() in frontend/src/lib/simulation-result-basis.ts "
        "drops null keys, so the Simulation page would read a result as current after "
        "such a change. Keep those keys' null in the identity, then list them in "
        "PRESENCE_SENSITIVE."
    )


async def _defaults(client: httpx.AsyncClient, headers: dict[str, str]) -> JsonObject:
    resp = await client.get("/api/simulation/defaults", headers=headers)
    assert resp.status_code == 200, resp.text
    data = json_object(resp.json())
    data["meta"]["horizon_months"] = 24
    data["meta"]["start_year_month"] = "2026-08"
    return data


async def _run(
    client: httpx.AsyncClient, headers: dict[str, str], assumptions: JsonObject
) -> JsonObject:
    resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def _same_figures(first: JsonObject, second: JsonObject) -> None:
    assert second["assumptions_fingerprint"] == first["assumptions_fingerprint"]
    assert second["metrics"] == first["metrics"]
    assert second["months"] == first["months"]
    assert second["annual_pl"] == first["annual_pl"]


async def test_run_accepts_the_editors_new_event_rows_for_every_kind_and_class(
    client: httpx.AsyncClient,
) -> None:
    """addEvent and applyRecurrence now send age_months: null (and
    price_per_head: null) on every row; Run must still work for each kind
    and class, and the echo must carry exactly those rows back."""
    headers = await owner_with_farm(client)
    sent = await _defaults(client, headers)
    sent["events"] = [
        {
            "month": 3 + index,
            "kind": kind,
            "animal_class": animal_class,
            "count": 1,
            "price_per_head": None,
            "age_months": None,
        }
        for index, (kind, animal_class) in enumerate(
            (kind, animal_class) for kind in ("purchase", "sale") for animal_class in EVENT_CLASSES
        )
    ]
    body = await _run(client, headers, sent)
    echoed = json_object(body["executed_assumptions"])["events"]
    assert echoed == [{**event, "count": 1.0} for event in sent["events"]]


async def test_omitted_and_null_optional_keys_run_as_one_basis(client: httpx.AsyncClient) -> None:
    """Through the API: one payload with every optional key left out (the
    way the editor may send it) and one with every optional key spelled null
    (the way the server echoes it) execute the identical basis."""
    headers = await owner_with_farm(client)
    spelled = await _defaults(client, headers)
    spelled["events"] = [
        {
            "month": 12,
            "kind": "purchase",
            "animal_class": "doe",
            "count": 10,
            "price_per_head": None,
            "age_months": None,
        }
    ]
    for path in KNOWN_NULLABLE:
        _holder(spelled, path)[path[-1]] = None
    left_out = copy.deepcopy(spelled)
    for path in KNOWN_NULLABLE:
        del _holder(left_out, path)[path[-1]]

    first = await _run(client, headers, spelled)
    second = await _run(client, headers, left_out)
    assert second["executed_assumptions"] == first["executed_assumptions"]
    _same_figures(first, second)
    # A null festival list is the Bakrid calendar for a 2026-08 start: months
    # 10 (May 2027) and 22 (May 2028) inside a 24-month horizon.
    echo = json_object(first["executed_assumptions"])
    assert echo["sales"]["festival_sale_months"] == [10, 22]
    assert echo["events"][0]["age_months"] is None


@pytest.mark.usefixtures("defaults_in_august_2026")
async def test_other_tidy_ups_echo_idempotently_to_the_same_figures(
    client: httpx.AsyncClient,
) -> None:
    """The page binds an ad-hoc result to the payload AND to its echo. That is
    safe only if the payload runs to the same figures every time and the echo
    runs to them too. Three tidy-ups test_simulation_api.py does not cover."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)

    # (a) A festival list that is a prefix of the Bakrid chain is re-derived
    # for the horizon: [10] on a 2026-08 start and 24 months becomes [10, 22].
    prefix = copy.deepcopy(defaults)
    prefix["sales"]["festival_sale_months"] = [10]
    prefix["sales"]["festival_date_overrides"] = None
    # (b) Confirmed dates are sorted, and festival months are recomputed from
    # them: 2027-05-17 → (2027 − 2026) × 12 + 5 − 8 + 1 = 10, 2028-05-05 → 22,
    # 2030-04-14 → 45, past the 24-month horizon, so it prices no month.
    dates = copy.deepcopy(defaults)
    dates["sales"]["festival_date_overrides"] = ["2030-04-14", "2028-05-05", "2027-05-17"]
    # (c) Retired dairy keys from an old saved scenario are dropped.
    retired = copy.deepcopy(defaults)
    retired["sales"]["milk_fat_pct"] = 4.5
    retired["reproduction"]["sexed_semen_services"] = 2

    cases: list[tuple[str, JsonObject]] = [
        ("prefix", prefix),
        ("dates", dates),
        ("retired", retired),
    ]
    for label, sent in cases:
        first = await _run(client, headers, sent)
        again = await _run(client, headers, sent)
        # The payload basis: the same payload runs to the same figures.
        assert again["executed_assumptions"] == first["executed_assumptions"], label
        _same_figures(first, again)
        echo = json_object(first["executed_assumptions"])
        assert echo != sent, f"{label}: the server did not tidy this payload"
        # The echo basis: the echo is a fixed point and runs to the same figures.
        rerun = await _run(client, headers, echo)
        assert rerun["executed_assumptions"] == echo, label
        _same_figures(first, rerun)
        if label == "prefix":
            assert echo["sales"]["festival_sale_months"] == [10, 22]
        elif label == "dates":
            assert echo["sales"]["festival_date_overrides"] == [
                "2027-05-17",
                "2028-05-05",
                "2030-04-14",
            ]
            assert echo["sales"]["festival_sale_months"] == [10, 22]
        else:
            assert "milk_fat_pct" not in echo["sales"]
            assert "sexed_semen_services" not in echo["reproduction"]


async def test_a_saved_revision_executes_the_tidied_payload_it_was_updated_with(
    client: httpx.AsyncClient,
) -> None:
    """The page's saved-revision alias: after this editor PATCHes payload P
    and gets revision r back, a saved run that reports revision r describes
    P. True because the PATCH stores exactly the ad-hoc echo of P, the saved
    run executes it, and no other write can produce revision r."""
    headers = await owner_with_farm(client)
    defaults = await _defaults(client, headers)
    created = await client.post(
        "/api/simulation/scenarios",
        json={"name": "Plan A", "assumptions": defaults},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    scenario_id = created.json()["id"]
    first_revision = created.json()["revision"]

    sent = copy.deepcopy(defaults)
    sent["events"] = [
        {
            "month": 12,
            "kind": "purchase",
            "animal_class": "doe",
            "count": 10,
            "price_per_head": None,
        }
    ]
    sent["sales"]["festival_date_overrides"] = ["2027-05-17"]
    sent["sales"]["monthly_meat_price_multipliers"] = [1.0] * 11 + [1.3]
    sent["sales"]["meat_price_per_kg"] = 370.0
    sent["sales"]["breed_price_premium_pct"] = 0.2
    adhoc = await _run(client, headers, sent)
    echo = json_object(adhoc["executed_assumptions"])
    assert echo != sent

    patched = await client.patch(
        f"/api/simulation/scenarios/{scenario_id}",
        json={"assumptions": sent, "expected_revision": first_revision},
        headers=headers,
    )
    assert patched.status_code == 200, patched.text
    revision = patched.json()["revision"]
    assert revision == first_revision + 1
    assert patched.json()["assumptions"] == echo

    fetched = await client.get(f"/api/simulation/scenarios/{scenario_id}", headers=headers)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["assumptions"] == echo
    assert fetched.json()["revision"] == revision

    saved = await client.post(f"/api/simulation/scenarios/{scenario_id}/run", headers=headers)
    assert saved.status_code == 200, saved.text
    saved_body = json_object(saved.json())
    assert saved_body["executed_scenario_revision"] == revision
    assert saved_body["executed_assumptions"] == echo
    _same_figures(adhoc, saved_body)

    # A stale writer cannot produce the same revision number again ...
    stale = await client.patch(
        f"/api/simulation/scenarios/{scenario_id}",
        json={"assumptions": defaults, "expected_revision": first_revision},
        headers=headers,
    )
    assert stale.status_code == 409, stale.text
    # ... and even an identical re-save moves to a new revision, which an
    # alias recorded for `revision` no longer matches.
    resaved = await client.patch(
        f"/api/simulation/scenarios/{scenario_id}",
        json={"assumptions": sent, "expected_revision": revision},
        headers=headers,
    )
    assert resaved.status_code == 200, resaved.text
    assert resaved.json()["revision"] == revision + 1
    rerun = await client.post(f"/api/simulation/scenarios/{scenario_id}/run", headers=headers)
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["executed_scenario_revision"] == revision + 1


async def test_another_farm_cannot_run_or_update_a_scenario_by_its_id(
    client: httpx.AsyncClient,
) -> None:
    """The alias is keyed by scenario id; ids are farm-scoped, so a run or
    update of that id from another farm never answers with this scenario."""
    alpha = await owner_with_farm(client, email="alpha@farm.in", farm_name="Alpha Farm")
    beta = await owner_with_farm(client, email="beta@farm.in", farm_name="Beta Farm")
    defaults = await _defaults(client, alpha)
    created = await client.post(
        "/api/simulation/scenarios",
        json={"name": "Alpha plan", "assumptions": defaults},
        headers=alpha,
    )
    assert created.status_code == 201, created.text
    scenario_id = created.json()["id"]
    revision = created.json()["revision"]

    run = await client.post(f"/api/simulation/scenarios/{scenario_id}/run", headers=beta)
    assert run.status_code == 404, run.text
    patch = await client.patch(
        f"/api/simulation/scenarios/{scenario_id}",
        json={"assumptions": defaults, "expected_revision": revision},
        headers=beta,
    )
    assert patch.status_code == 404, patch.text
    fetched = await client.get(f"/api/simulation/scenarios/{scenario_id}", headers=alpha)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["revision"] == revision
