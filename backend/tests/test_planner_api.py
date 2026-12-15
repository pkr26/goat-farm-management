"""API tests for the planner module: backward plan, saved-plan CRUD.

The backward-plan payloads anchor ``meta.start_year_month`` explicitly so the
calendar math is deterministic regardless of when the suite runs.
"""

import copy
import json
from typing import Any

import httpx
import pytest
from sqlalchemy import text

import app.api.planner as planner_api
from app.core.config import get_settings
from app.simulation.assumptions import MetaAssumptions
from app.simulation.market import bakrid_festival_months

from .conftest import owner_with_farm, provisioned_worker_login
from .type_helpers import JsonObject, json_object

WORKER_PW = "workerpass123"
START = "2026-01"


async def worker_headers(
    client: httpx.AsyncClient, owner: dict[str, str], permissions: list[str], email: str
) -> dict[str, Any]:
    """Worker with a custom role holding exactly `permissions`, on owner's farm."""
    resp = await client.post(
        "/api/team/roles", json={"name": f"Role {email}", "permissions": permissions}, headers=owner
    )
    assert resp.status_code == 201, resp.text
    role_id = resp.json()["id"]
    resp = await client.post(
        "/api/team/workers",
        json={"email": email, "role_id": role_id, "password": WORKER_PW, "name": "Worker"},
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    headers, _user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}


async def default_assumptions(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    resp = await client.get("/api/simulation/defaults", headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def _plan_document(
    assumptions: JsonObject, targets: list[JsonObject], **extra: object
) -> dict[str, Any]:
    assumptions = {
        **assumptions,
        "meta": {**assumptions.get("meta", {}), "start_year_month": START},
    }
    return {"assumptions": assumptions, "targets": targets, **extra}


# ---------------------------------------------------------------------------
# Contract
# ---------------------------------------------------------------------------
def test_planner_api_contract_exists() -> None:
    from app.api.planner import router

    paths = {getattr(route, "path", "") for route in router.routes}
    assert "/api/planner/plan" in paths
    assert "/api/planner/plans" in paths


# Only the backward-plan surface and saved-plan CRUD live here.
async def test_backward_plan_end_to_end(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    document = _plan_document(
        assumptions,
        [{"year_month": "2028-01", "animal_class": "male_grower", "count": 25.0}],
        close_gaps=True,
        risk_runs=5,
    )
    resp = await client.post("/api/planner/plan", json=document, headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["start_year_month"] == START
    assert body["targets_echo"] == [
        {"year_month": "2028-01", "animal_class": "male_grower", "count": 25.0}
    ]
    # The nested sale-planner report still answers feasibility and risk.
    assert body["plan"]["before"]["targets"][0]["requested"] == 25.0
    assert body["plan"]["gaps_closed"] is True
    assert body["plan"]["after"]["all_met"] is True
    assert body["plan"]["recommended_purchases"]
    assert len(body["plan"]["probabilities"]) == 1
    assert 0.0 <= body["plan"]["probabilities"][0]["p_full"] <= 1.0
    # The backward layer: stage plan ending at the sale month, dated actions,
    # and a requirement chain per target.
    assert body["stage_plan"][-1]["year_month"] == "2028-01"
    kinds = {action["kind"] for action in body["actions"]}
    assert {"purchase", "breed", "expect_births", "sell"} <= kinds
    chain = body["chains"][0]
    assert chain["year_month"] == "2028-01"
    assert chain["steps"][0]["label"].startswith("breedable")
    assert any("Plan runs 2026-01" in note for note in body["notes"])


async def test_backward_plan_rejects_target_at_or_before_start(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    document = _plan_document(
        assumptions, [{"year_month": "2025-12", "animal_class": "male_grower", "count": 5.0}]
    )
    resp = await client.post("/api/planner/plan", json=document, headers=headers)
    assert resp.status_code == 422
    assert "at or before the plan start" in resp.text


async def test_backward_plan_rejects_target_beyond_twenty_years(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    document = _plan_document(
        assumptions, [{"year_month": "2050-01", "animal_class": "male_grower", "count": 5.0}]
    )
    resp = await client.post("/api/planner/plan", json=document, headers=headers)
    assert resp.status_code == 422
    assert "20-year horizon" in resp.text


async def test_backward_plan_rejects_event_cap_overflow_with_422(
    client: httpx.AsyncClient,
) -> None:
    """460 existing purchases + 50 sale targets exceeds the 500-event cap.

    The planner builds the combined event document inside the offloaded
    worker; that ValidationError must surface as a clean 422, never an
    unhandled 500.
    """
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["events"] = [
        {"month": m, "kind": "purchase", "animal_class": "doe", "count": 1}
        for m in range(1, 61)
        for _ in range(8)  # 480 purchases across the horizon
    ][:460]
    document = _plan_document(
        assumptions,
        [{"year_month": "2029-12", "animal_class": "male_grower", "count": 5.0} for _ in range(50)],
    )
    resp = await client.post("/api/planner/plan", json=document, headers=headers)
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert "cannot be represented" in detail
    # (2026-09-28 audit, A5): the embedded pydantic errors are stripped to
    # type/loc/msg like the global 422 handler — the rejected plan document
    # is never reflected back under "input"/"ctx".
    assert "'type'" in detail and "'loc'" in detail and "'msg'" in detail
    assert "'input'" not in detail and "'ctx'" not in detail and "'url'" not in detail


async def test_backward_plan_survives_schema_max_target_count(client: httpx.AsyncClient) -> None:
    """count=100_000 validates as input; the gap-closer must split its
    purchase into schema-legal chunks instead of crashing mid-iteration."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["herd"]["max_breeding_does"] = 0
    document = _plan_document(
        assumptions,
        [{"year_month": "2028-07", "animal_class": "male_grower", "count": 100_000.0}],
        close_gaps=True,
        risk_runs=0,
    )
    resp = await client.post("/api/planner/plan", json=document, headers=headers)
    # count=100_000 is exactly the schema ceiling, so the document validates
    # and the plan returns 200 with chunked purchases — never a 500 and never
    # a spurious 422 (settled 2026-10-01 audit, 10-3).
    assert resp.status_code == 200, resp.text
    for purchase in resp.json()["plan"]["recommended_purchases"]:
        assert purchase["count"] <= 100_000


# ---------------------------------------------------------------------------
# RBAC
# ---------------------------------------------------------------------------
async def test_planner_rbac(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    document = _plan_document(
        assumptions, [{"year_month": "2028-01", "animal_class": "male_grower", "count": 5.0}]
    )
    plan_body = {
        "name": "RBAC plan",
        "start_year_month": START,
        "targets": document["targets"],
        "assumptions": document["assumptions"],
    }

    no_perms = await worker_headers(client, owner, ["dashboard.view"], "nop@plan.in")
    assert (
        await client.post("/api/planner/plan", json=document, headers=no_perms)
    ).status_code == 403
    assert (await client.get("/api/planner/plans", headers=no_perms)).status_code == 403

    viewer = await worker_headers(client, owner, ["simulation.view"], "view@plan.in")
    assert (
        await client.post("/api/planner/plan", json=document, headers=viewer)
    ).status_code == 200
    assert (await client.get("/api/planner/plans", headers=viewer)).status_code == 200
    assert (
        await client.post("/api/planner/plans", json=plan_body, headers=viewer)
    ).status_code == 403

    manager = await worker_headers(
        client, owner, ["simulation.view", "simulation.manage"], "mgr@plan.in"
    )
    created = await client.post("/api/planner/plans", json=plan_body, headers=manager)
    assert created.status_code == 201, created.text


# ---------------------------------------------------------------------------
# Saved plans CRUD
# ---------------------------------------------------------------------------
async def _create_plan(
    client: httpx.AsyncClient, headers: dict[str, str], name: str, assumptions: JsonObject
) -> dict[str, Any]:
    resp = await client.post(
        "/api/planner/plans",
        json={
            "name": name,
            "start_year_month": START,
            "targets": [
                {"year_month": "2028-01", "animal_class": "male_grower", "count": 25.0},
                {"year_month": "2029-01", "animal_class": "doe", "count": 5.0},
            ],
            "assumptions": assumptions,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def test_planner_plan_crud(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)

    created = await _create_plan(client, headers, "Festival 2028", assumptions)
    assert created["name"] == "Festival 2028"
    assert created["start_year_month"] == START
    assert created["revision"] == 1
    assert [t["year_month"] for t in created["targets"]] == ["2028-01", "2029-01"]
    assert created["assumptions"]["meta"]["start_year_month"] == START
    assert created["valid"] is True

    listing = await client.get("/api/planner/plans", headers=headers)
    assert listing.status_code == 200, listing.text
    assert listing.json() == {"items": [created], "total": 1, "limit": 20, "offset": 0}

    fetched = await client.get(f"/api/planner/plans/{created['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == created["id"]

    # Update targets; revision bumps.
    updated = await client.patch(
        f"/api/planner/plans/{created['id']}",
        json={
            "expected_revision": 1,
            "targets": [{"year_month": "2028-01", "animal_class": "male_grower", "count": 40.0}],
        },
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision"] == 2
    assert updated.json()["targets"][0]["count"] == 40.0

    # Stale revision → 409.
    stale = await client.patch(
        f"/api/planner/plans/{created['id']}",
        json={"expected_revision": 1, "notes": "stale"},
        headers=headers,
    )
    assert stale.status_code == 409

    # Duplicate name → 400.
    clash = await _create_plan(client, headers, "Other plan", assumptions)
    rename = await client.patch(
        f"/api/planner/plans/{clash['id']}",
        json={"expected_revision": 1, "name": "Festival 2028"},
        headers=headers,
    )
    assert rename.status_code == 400

    # A DELETE must prove the version it reviewed; a missing token cannot
    # silently fall back to a destructive last-write-wins operation.
    missing_delete_revision = await client.delete(
        f"/api/planner/plans/{created['id']}", headers=headers
    )
    assert missing_delete_revision.status_code == 422, missing_delete_revision.text

    # A stale tab cannot delete the newer accepted target edit.
    stale_delete = await client.delete(
        f"/api/planner/plans/{created['id']}",
        params={"expected_revision": 1},
        headers=headers,
    )
    assert stale_delete.status_code == 409, stale_delete.text
    # Optimistic-concurrency 409s carry the stale-state family code
    # (2026-09-29, RFC 9457-style).
    assert stale_delete.json()["code"] == "STALE_STATE_CONFLICT"

    deleted = await client.delete(
        f"/api/planner/plans/{created['id']}",
        params={"expected_revision": 2},
        headers=headers,
    )
    assert deleted.status_code == 204
    assert (
        await client.get(f"/api/planner/plans/{created['id']}", headers=headers)
    ).status_code == 404


# ---------------------------------------------------------------------------
# DPR export (NABARD/NLM loan application)
# ---------------------------------------------------------------------------
async def test_plan_dpr_export_renders_markdown_with_nlm_basis(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    assumptions["finance"]["nlm_subsidy"] = True
    created = await _create_plan(client, owner, "NLM unit", assumptions)

    resp = await client.get(f"/api/planner/plans/{created['id']}/dpr", headers=owner)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/markdown")
    body = resp.text
    assert body.startswith("# Detailed Project Report — NLM unit")
    assert "National Livestock Mission" in body
    assert "50% back-ended capital subsidy" in body
    assert "| Bank loan |" in body and "| Up-front capital subsidy | ₹0 |" in body
    assert "NPV @ 12%" in body and "DSCR" in body
    assert "| Year | Revenue |" in body

    # A 50+2 opening herd is below the published minimum; an unknown
    # eligible budget and no approval must not create opening grant cash.
    assert "ineligible" in body
    assert "₹260,000" not in body
    assert "land purchase/rent/lease" in body.lower()


async def test_plan_dpr_export_guards(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    created = await _create_plan(client, owner, "DPR guards", assumptions)

    # Unknown or foreign ids both 404.
    assert (await client.get("/api/planner/plans/999999/dpr", headers=owner)).status_code == 404

    # A worker without simulation.view is refused.
    no_perms = await worker_headers(client, owner, ["dashboard.view"], "nodpr@plan.in")
    assert (
        await client.get(f"/api/planner/plans/{created['id']}/dpr", headers=no_perms)
    ).status_code == 403
    viewer = await worker_headers(client, owner, ["simulation.view"], "dprview@plan.in")
    assert (
        await client.get(f"/api/planner/plans/{created['id']}/dpr", headers=viewer)
    ).status_code == 200


@pytest.mark.parametrize("refusal", ["value_error", "validation_error"])
async def test_plan_dpr_answers_a_plan_the_engine_refuses_with_422_not_500(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    """A saved plan the engine refuses is an input problem: its DPR answers
    422, as /run answers the same document, never a 500 (planning-01 round 3:
    a festival month named past 2200 turned the download into a 500). The
    reason leaves out the refused values, and the run slot is free again."""
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    created = await _create_plan(client, owner, f"Refused {refusal}", assumptions)
    dpr = f"/api/planner/plans/{created['id']}/dpr"

    def refuse(*_args: object, **_kwargs: object) -> None:
        if refusal == "value_error":
            raise ValueError("'2201-08' is not a real YYYY-MM (e.g. '2027-01')")
        MetaAssumptions.model_validate({"horizon_months": 7})

    with monkeypatch.context() as patched:
        patched.setattr(planner_api, "run_simulation", refuse)
        resp = await client.get(dpr, headers=owner)
    assert resp.status_code == 422, resp.text
    detail = str(json_object(resp.json())["detail"])
    assert detail.startswith("This plan is not simulable as saved: "), detail
    if refusal == "value_error":
        assert detail.endswith("'2201-08' is not a real YYYY-MM (e.g. '2027-01')"), detail
    else:
        assert "horizon_months" in detail and "greater_than_equal" in detail, detail
        assert "'input'" not in detail and "input_value" not in detail, detail

    resp = await client.get(dpr, headers=owner)
    assert resp.status_code == 200, resp.text


async def test_planner_plan_lock_namespace_is_unique(client: httpx.AsyncClient) -> None:
    """The plan-quota advisory lock must not share a namespace with any other
    feature's farm lock — a collision serializes unrelated writes across
    features."""
    from app.api.simulation import SCENARIO_QUOTA_LOCK_NAMESPACE
    from app.api.team import TEAM_PROVISIONING_LOCK_NAMESPACE
    from app.services.tasks import MANUAL_TASK_QUEUE_LOCK_NAMESPACE

    taken = {
        MANUAL_TASK_QUEUE_LOCK_NAMESPACE,
        TEAM_PROVISIONING_LOCK_NAMESPACE,
        SCENARIO_QUOTA_LOCK_NAMESPACE,
    }
    assert planner_api.PLAN_QUOTA_LOCK_NAMESPACE not in taken


async def test_planner_plan_rejects_out_of_range_years_at_the_schema(
    client: httpx.AsyncClient,
) -> None:
    """Calendar fields are bounded to the engine's 1900-2200 range at the
    schema, so a dead-on-arrival plan can never be stored (regression: year
    0000/9999 plans passed create, then 422'd on every later read)."""
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    for bad_start, bad_target in [("1899-12", "2030-01"), ("2026-01", "9999-12")]:
        resp = await client.post(
            "/api/planner/plans",
            json={
                "name": f"Dead plan {bad_start}",
                "start_year_month": bad_start,
                "targets": [{"year_month": bad_target, "animal_class": "doe", "count": 1.0}],
                "assumptions": assumptions,
            },
            headers=owner,
        )
        assert resp.status_code == 422, resp.text


async def test_planner_plan_accepts_years_through_2200_at_the_schema(
    client: httpx.AsyncClient,
) -> None:
    """The documented 1900-2200 range includes 2120-2199 — the old
    21[0-1]\\d regex alternative silently excluded them (2026-09-28 audit)."""
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    resp = await client.post(
        "/api/planner/plans",
        json={
            "name": "Far-future boundary plan",
            "start_year_month": "2150-06",
            "targets": [{"year_month": "2200-12", "animal_class": "doe", "count": 1.0}],
            "assumptions": assumptions,
        },
        headers=owner,
    )
    assert resp.status_code == 201, resp.text


async def test_planner_plan_patch_answers_422_not_500_on_stale_stored_assumptions(
    client: httpx.AsyncClient,
) -> None:
    """A stored assumptions document that no longer validates must surface as
    422 on PATCH too, not a bare 500 mid-update (regression: the anchor
    re-validation in update_plan was unguarded)."""
    from app.db import get_sessionmaker

    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    created = await _create_plan(client, owner, "Corrupt me", assumptions)

    # Corrupt the stored document behind the API's back.
    async with get_sessionmaker()() as session:
        await session.execute(
            text("UPDATE planner_plans SET assumptions = :doc WHERE id = :id"),
            {"doc": '{"meta": {"start_year_month": "0000-01"}}', "id": created["id"]},
        )
        await session.commit()

    resp = await client.patch(
        f"/api/planner/plans/{created['id']}",
        json={"expected_revision": 1, "start_year_month": "2026-02"},
        headers=owner,
    )
    assert resp.status_code == 422, resp.text
    assert "no longer validate" in resp.text


async def test_planner_assumptions_only_patch_keeps_column_anchor_authoritative(
    client: httpx.AsyncClient,
) -> None:
    """A malicious/stale embedded anchor cannot disagree with saved-plan DPRs."""
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    created = await _create_plan(client, owner, "One anchor", assumptions)
    conflicting_assumptions = {
        **assumptions,
        "meta": {**assumptions["meta"], "start_year_month": "2029-01"},
    }

    patched = await client.patch(
        f"/api/planner/plans/{created['id']}",
        json={"expected_revision": created["revision"], "assumptions": conflicting_assumptions},
        headers=owner,
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["start_year_month"] == START
    assert body["assumptions"]["meta"]["start_year_month"] == START

    fetched = await client.get(f"/api/planner/plans/{created['id']}", headers=owner)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["assumptions"]["meta"]["start_year_month"] == START


async def test_backward_plan_close_gaps_price_tracks_the_loop_bound(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B9 pin: with gap closing on, the charged pass count is derived from
    CLOSE_GAPS_MAX_ITERATIONS (the before/after stage passes, plus the closer's
    initial evaluation, one engine pass per iteration, and the zero-progress
    rollback re-evaluation) — the price cannot drift from the loop bound again."""
    from app.simulation.planner import CLOSE_GAPS_MAX_ITERATIONS

    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    charged: list[int] = []
    monkeypatch.setattr(
        planner_api, "_charge_run_budget", lambda _farm, _user, cost: charged.append(cost)
    )
    targets = [{"year_month": "2028-01", "animal_class": "male_grower", "count": 25.0}]

    flat = await client.post(
        "/api/planner/plan",
        json=_plan_document(assumptions, targets, close_gaps=False, risk_runs=0),
        headers=owner,
    )
    assert flat.status_code == 200, flat.text
    with_gaps = await client.post(
        "/api/planner/plan",
        json=_plan_document(assumptions, targets, close_gaps=True, risk_runs=0),
        headers=owner,
    )
    assert with_gaps.status_code == 200, with_gaps.text

    # The flat plan prices exactly the two deterministic stage passes; the
    # same horizon must then price close_gaps at 2 + (2 + CLOSE_GAPS_MAX_ITERATIONS).
    assert charged[0] % 2 == 0
    horizon = charged[0] // 2
    assert charged == [2 * horizon, (2 + 2 + CLOSE_GAPS_MAX_ITERATIONS) * horizon]


async def test_backward_plan_ceiling_rejection_is_not_charged(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A target past the 20-year horizon must 422 BEFORE the CPU budget is
    charged — a doomed request spends no admission units (regression: the
    ceiling check lived inside the offloaded engine call)."""
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    charged = []
    monkeypatch.setattr(planner_api, "_charge_run_budget", lambda *a: charged.append(a))
    document = _plan_document(
        assumptions, [{"year_month": "2050-01", "animal_class": "male_grower", "count": 5.0}]
    )
    resp = await client.post("/api/planner/plan", json=document, headers=owner)
    assert resp.status_code == 422
    assert "20-year horizon" in resp.text
    assert charged == [], "a rejected plan must not charge the CPU budget"


async def test_backward_plan_accepts_duplicate_targets_same_month_and_class(
    client: httpx.AsyncClient,
) -> None:
    """Three identical targets are three sales: the fills, echo and chains
    stay index-aligned through the engine's queue-based fill matching."""
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    document = _plan_document(
        assumptions,
        [
            {"year_month": "2028-01", "animal_class": "male_grower", "count": 5.0},
            {"year_month": "2028-01", "animal_class": "male_grower", "count": 5.0},
            {"year_month": "2028-01", "animal_class": "male_grower", "count": 5.0},
        ],
    )
    resp = await client.post("/api/planner/plan", json=document, headers=owner)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["targets_echo"]) == 3
    assert len(body["plan"]["before"]["targets"]) == 3
    assert [fill["requested"] for fill in body["plan"]["before"]["targets"]] == [5.0, 5.0, 5.0]
    assert len(body["chains"]) == 3


async def test_planner_plan_farm_scoping(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    created = await _create_plan(client, owner, "Mine", assumptions)

    # A second farm's owner must not see or touch it: unknown and foreign ids
    # both 404, so the response leaks no existence information.
    other = await owner_with_farm(client, email="other-owner@farm.in")
    assert (
        await client.get(f"/api/planner/plans/{created['id']}", headers=other)
    ).status_code == 404
    assert (
        await client.patch(
            f"/api/planner/plans/{created['id']}",
            json={"expected_revision": 1, "notes": "hijack"},
            headers=other,
        )
    ).status_code == 404
    assert (
        await client.delete(
            f"/api/planner/plans/{created['id']}",
            params={"expected_revision": created["revision"]},
            headers=other,
        )
    ).status_code == 404
    listing = await client.get("/api/planner/plans", headers=other)
    assert listing.json()["total"] == 0


async def test_planner_plan_quota(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    monkeypatch.setattr(get_settings(), "max_planner_plans_per_farm", 1)
    await _create_plan(client, owner, "Only one", assumptions)
    resp = await client.post(
        "/api/planner/plans",
        json={
            "name": "Two",
            "start_year_month": START,
            "targets": [{"year_month": "2028-01", "animal_class": "doe", "count": 1.0}],
            "assumptions": assumptions,
        },
        headers=owner,
    )
    assert resp.status_code == 409
    assert "saved-plan limit" in resp.text


# ---------------------------------------------------------------------------
# planning-01: the Bakrid calendar follows the plan's start month
# ---------------------------------------------------------------------------
# GET /api/simulation/defaults works the Bakrid list out for its own start
# month, the farm's current one (ui-bug-11). With its clock frozen in August
# 2026 (defaults_in_august_2026), the presets' own start, that is [10, 22, 33,
# ...] = May 2027, May 2028, Apr 2029. The Planner page (and every
# _plan_document above) moves the start to the plan's month and sends that
# list unchanged. From START = 2026-01 the real Bakrid months
# are May 2026 (month 5), May 2027 (17), May 2028 (29), Apr 2029 (40); the
# preset's months 10, 22, 33 are Oct 2026, Oct 2027, Sep 2028 under a January
# start, where the old rule put the +35% festival price.
START_BAKRID_MONTHS = ["2026-05", "2027-05", "2028-05", "2029-04", "2030-04"]
STALE_PRESET_MONTHS = ["2026-10", "2027-10", "2028-09", "2029-09", "2030-09"]


async def _stored_assumptions(plan_id: int) -> JsonObject:
    from app.db import get_sessionmaker

    async with get_sessionmaker()() as session:
        stored = (
            await session.execute(
                text("SELECT assumptions::text FROM planner_plans WHERE id = :id"), {"id": plan_id}
            )
        ).scalar_one()
    return json_object(json.loads(stored))


@pytest.mark.usefixtures("defaults_in_august_2026")
async def test_backward_plan_prices_the_real_bakrid_month_after_the_start_moves(
    client: httpx.AsyncClient,
) -> None:
    """be-simulation-api-1 / fe-simulation-planner-1: a May-2027 (Bakrid)
    male-grower target is priced at the festival price, and the report names
    the Bakrid months it priced. Festival holds are off so both runs sell the
    same animals: the only difference is the month's price, exactly 1 +
    eid_price_uplift (1.35). planning-02's Qurbani age gate is off too (0):
    with no hold the target draws 6-8-month growers, whom the gate would
    price at the base price in either month; this test pins the month."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assert assumptions["sales"]["festival_months_anchor"] == "2026-08"
    assumptions["sales"]["festival_hold_months"] = 0
    assumptions["sales"]["festival_min_age_months"] = 0
    targets = [{"year_month": "2027-05", "animal_class": "male_grower", "count": 5.0}]

    resp = await client.post(
        "/api/planner/plan",
        json=_plan_document(assumptions, targets, close_gaps=False),
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["festival_year_months"][:5] == START_BAKRID_MONTHS
    assert not set(STALE_PRESET_MONTHS) & set(body["festival_year_months"])

    # The same months pinned as the user's own list: the pre-fix calendar.
    stale = copy.deepcopy(assumptions)
    stale["sales"]["festival_months_anchor"] = None
    stale_resp = await client.post(
        "/api/planner/plan",
        json=_plan_document(stale, targets, close_gaps=False),
        headers=headers,
    )
    assert stale_resp.status_code == 200, stale_resp.text
    stale_body = stale_resp.json()
    assert stale_body["festival_year_months"][:5] == STALE_PRESET_MONTHS

    fill = body["plan"]["before"]["targets"][0]
    stale_fill = stale_body["plan"]["before"]["targets"][0]
    assert fill["filled"] == pytest.approx(stale_fill["filled"])
    assert fill["filled"] > 0.0
    uplift = 1.0 + assumptions["sales"]["eid_price_uplift"]
    assert fill["price_per_head"] == pytest.approx(stale_fill["price_per_head"] * uplift)


async def test_saved_plan_stores_the_bakrid_calendar_of_its_own_start(
    client: httpx.AsyncClient,
) -> None:
    """POST /plans bakes the plan's start month into the stored document; the
    Bakrid list must be worked out for that month, not kept from the preset."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    created = await _create_plan(client, headers, "Bakrid calendar", assumptions)
    expected = bakrid_festival_months(START, 120)
    assert created["assumptions"]["sales"]["festival_sale_months"] == expected
    assert created["assumptions"]["sales"]["festival_months_anchor"] == START
    stored = await _stored_assumptions(created["id"])
    assert stored["sales"]["festival_sale_months"] == expected
    assert stored["sales"]["festival_months_anchor"] == START


async def test_anchor_only_patch_moves_an_auto_list_and_shifts_a_users_list(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)

    auto = await _create_plan(client, headers, "Auto calendar", assumptions)
    moved = await client.patch(
        f"/api/planner/plans/{auto['id']}",
        json={"expected_revision": auto["revision"], "start_year_month": "2026-03"},
        headers=headers,
    )
    assert moved.status_code == 200, moved.text
    sales = moved.json()["assumptions"]["sales"]
    # May 2026 is month 3 from 2026-03, May 2027 month 15.
    assert sales["festival_sale_months"] == bakrid_festival_months("2026-03", 120)
    assert sales["festival_sale_months"][:2] == [3, 15]
    assert sales["festival_months_anchor"] == "2026-03"
    assert (await _stored_assumptions(auto["id"]))["sales"] == sales

    # The user's own months stay on the same calendar months: May 2026 and
    # May 2027 are months 5 and 17 from 2026-01, months 3 and 15 from 2026-03.
    own = copy.deepcopy(assumptions)
    own["meta"]["start_year_month"] = START
    own["sales"]["festival_sale_months"] = [5, 17]
    own["sales"]["festival_months_anchor"] = None
    custom = await _create_plan(client, headers, "Own calendar", own)
    assert custom["assumptions"]["sales"]["festival_sale_months"] == [5, 17]
    shifted = await client.patch(
        f"/api/planner/plans/{custom['id']}",
        json={"expected_revision": custom["revision"], "start_year_month": "2026-03"},
        headers=headers,
    )
    assert shifted.status_code == 200, shifted.text
    sales = shifted.json()["assumptions"]["sales"]
    assert sales["festival_sale_months"] == [3, 15]
    assert sales["festival_months_anchor"] is None
    # A month that falls before the new start leaves the plan: from 2026-07,
    # May 2026 is gone and May 2027 is month 11.
    later = await client.patch(
        f"/api/planner/plans/{custom['id']}",
        json={"expected_revision": shifted.json()["revision"], "start_year_month": "2026-07"},
        headers=headers,
    )
    assert later.status_code == 200, later.text
    assert later.json()["assumptions"]["sales"]["festival_sale_months"] == [11]
    assert later.json()["assumptions"]["sales"]["festival_months_anchor"] is None


async def test_dpr_of_a_stored_pre_fix_plan_runs_on_the_real_bakrid_months(
    client: httpx.AsyncClient,
) -> None:
    """A plan saved before this change stores the preset's 2026-08 list under
    its own start month and no anchor key. Its DPR (the bank document) must
    price the real Bakrid months: NPV of the corrected document, not the
    stale one (-8.73 lakh vs -8.52 lakh for a 2026-11 start)."""
    from app.db import get_sessionmaker
    from app.simulation.assumptions import SimulationAssumptions
    from app.simulation.engine import run_simulation

    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    created = await _create_plan(client, headers, "Old DPR", assumptions)

    old_row = await _stored_assumptions(created["id"])
    old_row["meta"]["start_year_month"] = "2026-11"
    old_row["sales"]["festival_sale_months"] = bakrid_festival_months("2026-08", 120)
    del old_row["sales"]["festival_months_anchor"]
    async with get_sessionmaker()() as session:
        await session.execute(
            text(
                "UPDATE planner_plans SET assumptions = CAST(:doc AS jsonb), "
                "start_year_month = '2026-11' WHERE id = :id"
            ),
            {"doc": json.dumps(old_row), "id": created["id"]},
        )
        await session.commit()

    corrected = copy.deepcopy(old_row)
    corrected["sales"]["festival_sale_months"] = bakrid_festival_months("2026-11", 120)
    corrected["sales"]["festival_months_anchor"] = None
    expected = run_simulation(SimulationAssumptions.model_validate(corrected))
    stale = copy.deepcopy(old_row)
    stale["sales"]["festival_months_anchor"] = None
    stale_npv = run_simulation(SimulationAssumptions.model_validate(stale)).metrics.npv
    assert f"₹{expected.metrics.npv:,.0f}" != f"₹{stale_npv:,.0f}"

    resp = await client.get(f"/api/planner/plans/{created['id']}/dpr", headers=headers)
    assert resp.status_code == 200, resp.text
    assert f"| NPV @ 12% | ₹{expected.metrics.npv:,.0f} |" in resp.text
    assert f"₹{stale_npv:,.0f}" not in resp.text
    reopened = await client.get(f"/api/planner/plans/{created['id']}", headers=headers)
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["assumptions"]["sales"]["festival_sale_months"] == (
        bakrid_festival_months("2026-11", 120)
    )
