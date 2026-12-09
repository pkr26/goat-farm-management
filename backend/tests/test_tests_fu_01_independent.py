"""tests-fu-01, independent tester: the staged mutation contracts and the
pen-ration permission boundary.

Item 5: a staged contract is only worth anything if the campaign's own
selector (``select_staged_contracts``, reached through
``mutate_domains.contract_oracles``) hands its oracles to a mutant inside the
symbol it is keyed on. These tests resolve every key the way the selector
does, at a real line of the symbol, rather than only checking that the name
exists somewhere; they also check that the feed reorder contracts moved off
services/cadence.py (feeding-05) onto services/feed_reorder.py with the
renamed scan-conservation ids, and that pytest can address every oracle id
the re-keyed entries name.

Item 4: a pen's fixed ration (POST/DELETE /api/feeding/settings) needs
feeding.rations. The Feeder's feeding.manage is not enough; a custom role
with feeding.manage alone is refused the same way, a custom role with
feeding.rations alone is allowed, and the Farm Manager preset is allowed.
"""

from __future__ import annotations

import ast
import importlib
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import httpx

from .conftest import owner_with_farm, provisioned_worker_login
from .test_feeding_bucket_ration import _history, _save, _setting
from .test_tasks_extended import WORKER_PW, add_worker, make_custom_role, worker_headers

BACKEND = Path(__file__).resolve().parents[1]
MUTATION = BACKEND / "mutation"
if str(MUTATION) not in sys.path:
    sys.path.insert(0, str(MUTATION))
staged_contracts: ModuleType = importlib.import_module("staged_contracts")
mutate_domains: ModuleType = importlib.import_module("mutate_domains")

FEED_REORDER = "app/services/feed_reorder.py"
CADENCE = "app/services/cadence.py"
SCAN_BUDGET = (
    "tests/test_mutation38_cadence_native_scan_conservation.py::"
    "test_feed_reorder_scan_counts_within_the_documented_hundred_ingredient_budget"
)
SCAN_STRICT = (
    "tests/test_mutation38_cadence_native_scan_conservation.py::"
    "test_reorder_threshold_is_strict_and_later_low_stock_recounts_the_same_duty"
)
# The ids feeding-05 renamed; no staged contract may still name them.
RETIRED_IDS = (
    "test_feed_reorder_scan_conserves_the_documented_first_hundred_ingredient_duties",
    "test_reorder_threshold_is_strict_and_existing_identity_does_not_starve_later_stock",
)


# ---------------------------------------------------------------------------
# Item 5: staged contracts
# ---------------------------------------------------------------------------


_TREES: dict[str, ast.Module] = {}


def _tree(file: str) -> ast.Module:
    if file not in _TREES:
        path = BACKEND / file
        assert path.is_file(), f"staged contract names a missing file: {file}"
        _TREES[file] = ast.parse(path.read_text())
    return _TREES[file]


def _lines_of_defs(
    tree: ast.Module,
    name: str,
    kinds: tuple[type[ast.FunctionDef] | type[ast.AsyncFunctionDef] | type[ast.ClassDef], ...],
) -> list[int]:
    """The last body line of every def/class called ``name`` (any depth)."""
    return [
        node.body[-1].lineno
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and isinstance(node, kinds)
        and node.name == name
    ]


def _assigned_line(body: list[ast.stmt], name: str) -> int | None:
    for node in body:
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            return node.lineno
    return None


def _all_oracles() -> set[str]:
    ids: set[str] = set()
    for table in (
        staged_contracts.FUNCTION_ORACLES,
        staged_contracts.CLASS_ORACLES,
        staged_contracts.FIELD_ORACLES,
        staged_contracts.ASSIGNMENT_ORACLES,
    ):
        for oracles in table.values():
            ids.update(oracles)
    return ids


def test_every_staged_contract_is_selected_by_a_mutant_inside_its_own_symbol() -> None:
    """For each key: a mutant on a line of that symbol is handed every one of
    the key's oracles by the selector the campaign really uses. A key whose
    symbol is gone, or is defined somewhere the selector never looks (a
    class-level name keyed as a module assignment, a module name keyed as a
    class field), fails here."""
    unreachable: list[tuple[str, ...]] = []
    function_kinds = (ast.FunctionDef, ast.AsyncFunctionDef)
    for (file, name), oracles in staged_contracts.FUNCTION_ORACLES.items():
        tree = _tree(file)
        lines = _lines_of_defs(tree, name, function_kinds)
        if not lines or not all(
            set(oracles) <= set(staged_contracts.select_staged_contracts(file, tree, line))
            for line in lines
        ):
            unreachable.append(("function", file, name))
    for (file, name), oracles in staged_contracts.CLASS_ORACLES.items():
        tree = _tree(file)
        lines = _lines_of_defs(tree, name, (ast.ClassDef,))
        if not lines or not all(
            set(oracles) <= set(staged_contracts.select_staged_contracts(file, tree, line))
            for line in lines
        ):
            unreachable.append(("class", file, name))
    for (file, class_name, field), oracles in staged_contracts.FIELD_ORACLES.items():
        tree = _tree(file)
        owners = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and node.name == class_name
        ]
        field_lines = [
            line for owner in owners if (line := _assigned_line(owner.body, field)) is not None
        ]
        if not field_lines or not all(
            set(oracles) <= set(staged_contracts.select_staged_contracts(file, tree, line))
            for line in field_lines
        ):
            unreachable.append(("field", file, class_name, field))
    for (file, name), oracles in staged_contracts.ASSIGNMENT_ORACLES.items():
        tree = _tree(file)
        assigned = _assigned_line(tree.body, name)
        if assigned is None or not set(oracles) <= set(
            staged_contracts.select_staged_contracts(file, tree, assigned)
        ):
            unreachable.append(("assignment", file, name))
    assert unreachable == []


def test_the_feed_reorder_contracts_left_cadence_for_feed_reorder() -> None:
    functions = staged_contracts.FUNCTION_ORACLES
    assignments = staged_contracts.ASSIGNMENT_ORACLES
    # Nothing is keyed on the symbols feeding-05 removed from cadence.py.
    assert (CADENCE, "_ensure_feed_reorders") not in functions
    assert (CADENCE, "_MAX_REORDER_INGREDIENTS") not in assignments
    cadence_tree = _tree(CADENCE)
    assert not _lines_of_defs(
        cadence_tree, "_ensure_feed_reorders", (ast.FunctionDef, ast.AsyncFunctionDef)
    )
    assert _assigned_line(cadence_tree.body, "_MAX_REORDER_INGREDIENTS") is None

    # The four feed_reorder.py symbols the spec names all carry contracts.
    sync = set(functions[(FEED_REORDER, "sync_feed_reorder_duty")])
    count = set(functions[(FEED_REORDER, "low_stock_item_count")])
    same_day = set(functions[(FEED_REORDER, "_closed_by_a_person_today")])
    budget = set(assignments[(FEED_REORDER, "_MAX_REORDER_INGREDIENTS")])
    # The renamed scan-conservation ids moved with the old entries.
    assert {SCAN_BUDGET, SCAN_STRICT} <= sync
    assert SCAN_BUDGET in budget
    # Oracles from both feeding-05 suites, on the sync and on the day rule.
    for oracles in (sync, same_day):
        assert any(o.startswith("tests/test_feeding_05_reorder_duty.py::") for o in oracles)
        assert any(o.startswith("tests/test_feeding_05_independent.py::") for o in oracles)
    assert any(o.startswith("tests/test_feeding_05_") for o in count)
    # No staged oracle anywhere still names a retired test id.
    assert [o for o in _all_oracles() if any(old in o for old in RETIRED_IDS)] == []


def test_a_mutant_in_each_reorder_symbol_gets_its_contracts_through_contract_oracles() -> None:
    """End to end through mutate_domains.contract_oracles (what generate()
    calls per mutant), at every statement line of each re-keyed symbol, not
    just one line."""
    tree = _tree(FEED_REORDER)
    by_name = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for name in ("sync_feed_reorder_duty", "low_stock_item_count", "_closed_by_a_person_today"):
        expected = set(staged_contracts.FUNCTION_ORACLES[(FEED_REORDER, name)])
        node = by_name[name]
        statement_lines = sorted(
            {stmt.lineno for stmt in ast.walk(node) if isinstance(stmt, ast.stmt)} - {node.lineno}
        )
        assert statement_lines, name
        for line in statement_lines:
            got = set(mutate_domains.contract_oracles(FEED_REORDER, tree, line))
            assert expected <= got, (name, line, sorted(expected - got))
    budget_line = _assigned_line(tree.body, "_MAX_REORDER_INGREDIENTS")
    assert budget_line is not None
    assert set(mutate_domains.contract_oracles(FEED_REORDER, tree, budget_line)) == set(
        staged_contracts.ASSIGNMENT_ORACLES[(FEED_REORDER, "_MAX_REORDER_INGREDIENTS")]
    )
    # A neighbouring helper that carries no contract selects none of them.
    neighbour = by_name["feed_reorder_title"]
    assert mutate_domains.contract_oracles(FEED_REORDER, tree, neighbour.body[-1].lineno) == []


def test_pytest_collects_exactly_the_reorder_oracle_ids() -> None:
    """The runner hands these ids to pytest verbatim: each must be a node id
    pytest resolves, not only a function name found in the file."""
    ids: set[str] = set()
    for (file, _name), oracles in staged_contracts.FUNCTION_ORACLES.items():
        if file == FEED_REORDER:
            ids.update(oracles)
    for (file, _name), oracles in staged_contracts.ASSIGNMENT_ORACLES.items():
        if file == FEED_REORDER:
            ids.update(oracles)
    ids.update(
        oracle
        for oracle in staged_contracts.FUNCTION_ORACLES[(CADENCE, "ensure_cadence_tasks")]
        if "reorder" in oracle or "test_feeding_05_" in oracle
    )
    assert len(ids) >= 15
    assert all("::" in oracle for oracle in ids)
    env = {**os.environ, "GOATFARM_TEST_DB": "goatfarm_tests_fu_01_collect_only_test"}
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            *sorted(ids),
        ],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    # A parametrised oracle collects as one item per case; each id must
    # resolve to at least one item, and nothing else is collected.
    collected = {
        line.strip().split("[", 1)[0] for line in result.stdout.splitlines() if "::" in line
    }
    assert collected == ids


# ---------------------------------------------------------------------------
# Item 4: the pen-ration boundary is feeding.rations, not feeding.manage
# ---------------------------------------------------------------------------


async def _custom_worker(
    client: httpx.AsyncClient, owner: dict[str, str], role: str, codes: list[str], email: str
) -> tuple[dict[str, str], int]:
    rid = await make_custom_role(client, owner, role, codes)
    await add_worker(client, owner, rid, email)
    headers, user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}, user_id


def _refused_for_rations(response: httpx.Response) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Missing permission: feeding.rations"


async def test_the_feeder_feeds_but_cannot_fix_or_reset_any_pens_ration(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    assert (await _save(client, owner, "RESTING", 2.4)).status_code == 204
    feeder, _ = await worker_headers(client, owner, "FEEDER", "fu01-feeder@farm.in")
    # The Feeder is a working feeding user: the plan opens for her.
    plan = await client.get("/api/feeding/plan", headers=feeder)
    assert plan.status_code == 200, plan.text
    # Refused for the missing feeding.rations, on a pen with a fixed ration
    # and on pens without one (no existence probe: 403 before 404).
    for bucket in ("RESTING", "MALE_KIDS", "QUARANTINE", "PREGNANCY_LATE"):
        _refused_for_rations(await _save(client, feeder, bucket, 0.5))
        _refused_for_rations(await client.delete(f"/api/feeding/settings/{bucket}", headers=feeder))
    # A refused save on an unknown bucket is still the permission refusal.
    _refused_for_rations(await _save(client, feeder, "MOON", 0.5))
    row = await _setting(farm_id, "RESTING")
    assert row is not None and row.daily_kg_per_head == 2.4
    assert await _setting(farm_id, "MALE_KIDS") is None
    assert [(h.bucket, h.reason, h.new_kg) for h in await _history(farm_id)] == [
        ("RESTING", "SET", 2.4)
    ]


async def test_a_custom_role_is_judged_on_feeding_rations_not_feeding_manage(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    crew, _ = await _custom_worker(
        client, owner, "Feed crew", ["feeding.view", "feeding.manage"], "fu01-crew@farm.in"
    )
    planner, planner_id = await _custom_worker(
        client,
        owner,
        "Ration planner",
        ["feeding.view", "feeding.rations"],
        "fu01-planner@farm.in",
    )
    # feeding.manage alone: refused both ways.
    _refused_for_rations(await _save(client, crew, "MALE_KIDS", 1.2))
    assert await _setting(farm_id, "MALE_KIDS") is None
    # feeding.rations without feeding.manage (feeding.view is its required
    # companion): saves and resets, attributed to that worker.
    saved = await _save(client, planner, "MALE_KIDS", 1.2)
    assert saved.status_code == 204, saved.text
    _refused_for_rations(await client.delete("/api/feeding/settings/MALE_KIDS", headers=crew))
    row = await _setting(farm_id, "MALE_KIDS")
    assert row is not None and row.daily_kg_per_head == 1.2
    reset = await client.delete("/api/feeding/settings/MALE_KIDS", headers=planner)
    assert reset.status_code == 204, reset.text
    assert await _setting(farm_id, "MALE_KIDS") is None
    history = await _history(farm_id)
    assert [(h.reason, h.previous_kg, h.new_kg, h.changed_by_id) for h in history] == [
        ("SET", None, 1.2, planner_id),
        ("RESET", 1.2, None, planner_id),
    ]


async def test_the_farm_manager_preset_keeps_pen_rations(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager, manager_id = await worker_headers(client, owner, "MANAGER", "fu01-mgr@farm.in")
    assert (await _save(client, manager, "BREEDING", 1.6)).status_code == 204
    assert (
        await client.delete("/api/feeding/settings/BREEDING", headers=manager)
    ).status_code == 204
    # Reset of a pen with no fixed ration is a 404 for someone allowed.
    missing = await client.delete("/api/feeding/settings/BREEDING", headers=manager)
    assert missing.status_code == 404, missing.text
    assert [(h.reason, h.changed_by_id) for h in await _history(farm_id)] == [
        ("SET", manager_id),
        ("RESET", manager_id),
    ]


async def test_rations_on_one_farm_never_reach_another_farm(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, email="fu01-a@farm.in", farm_name="Farm A")
    owner_b = await owner_with_farm(client, email="fu01-b@farm.in", farm_name="Farm B")
    farm_b = int(owner_b["X-Farm-Id"])
    assert (await _save(client, owner_b, "RESTING", 2.0)).status_code == 204
    manager_a, _ = await worker_headers(client, owner_a, "MANAGER", "fu01-mgr-a@farm.in")
    # Farm A's manager, pointed at farm B, is no member there.
    crossed = manager_a | {"X-Farm-Id": str(farm_b)}
    refused_save = await _save(client, crossed, "RESTING", 0.1)
    assert refused_save.status_code in (403, 404), refused_save.text
    refused_reset = await client.delete("/api/feeding/settings/RESTING", headers=crossed)
    assert refused_reset.status_code in (403, 404), refused_reset.text
    row = await _setting(farm_b, "RESTING")
    assert row is not None and row.daily_kg_per_head == 2.0
