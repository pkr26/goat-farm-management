"""herd-round-deferrals-and-spacing (S-CENSUS, R1, R12): a round's unit the
one deferral rule left out is settled, never "asked".

Every reader that decides whether an open round still asks a goat for a
component goes through ``component_settled_clause`` (coverage OR a deferral
row) or ``round_counts``: the also-asked-by marks, the young-stock
still-needed clause, the void's askers and completion then all agree. This
census scans backend/app for every function that reads
``HealthRoundCoverage.component`` directly; each one is a writer, a
coverage-only rule or a display, named below with its role. A new direct
reader fails here until it is put on the settled clause or added with its
reason.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

# (file, top-level function) -> why it reads coverage itself.
ALLOWED: dict[tuple[str, str], str] = {
    ("api/health.py", "_bulk_target_snapshot"): (
        "a pen review lists the units still needing coverage; its deferred goats are filtered "
        "by the stored rows and the live rule beside it"
    ),
    ("api/health.py", "_round_out"): "display: each target's covered components",
    ("services/health_rounds.py", "component_settled_clause"): "the settled clause itself",
    # Verification round 3 (RI12): the settled clause's decision branch. A
    # person's 'Not eligible' or 'No dose owed' on one list ends another
    # list's ask only for the vaccines she had no coverage of on its own list.
    # herd-vaccines-01-cadence verification round 1: the waiver test itself,
    # shared by the settled clause's decision branch (_decision_conditions)
    # and a farm's first rounds' hold (standing_decision_clause).
    ("services/health_rounds.py", "_waiver_conditions"): (
        "a person's decision is about the vaccines she had no coverage of on the list it was "
        "recorded on (the owed waiver's test)"
    ),
    ("services/health_rounds.py", "_settled_units"): "round_counts' coverage-or-deferral units",
    ("services/health_rounds.py", "settled_components"): "coverage-or-deferral per target",
    ("services/health_rounds.py", "_unsettled_round_units"): (
        "the deferral writer: the units with neither coverage nor a row"
    ),
    ("services/health_rounds.py", "batch_duties_asking"): (
        "a batch duty's own dose evidence (its protocol records), not a round's ask"
    ),
    ("services/health_rounds.py", "owed_doses"): "an owed dose is settled by coverage on its list",
    # herd-round-deferrals-and-spacing repair 1: owed_doses' source read
    # (an OTHER exclusion owes only the components she has no coverage of).
    ("services/health_rounds.py", "_owed_sources"): (
        "an OTHER exclusion owes only a component with no coverage on its list"
    ),
    ("services/health_rounds.py", "precredit_owed_session_coverage"): "a coverage writer",
    ("services/health_rounds.py", "precredit_recent_coverage"): "a coverage writer",
    ("services/health_rounds.py", "require_round_targets"): (
        "a record's completion check stays coverage-only (plan D4)"
    ),
    ("services/health_void.py", "_primed_credits"): "void internals: the coverage a void removes",
    ("services/health_void.py", "_recover_from_same_day_twins"): "void internals",
    ("services/health_void.py", "void_health_events"): "void internals",
    ("services/young_stock.py", "precredit_course_coverage"): "a coverage writer",
}

# The 'asks' readers, which must use the settled clause.
SETTLED_READERS: dict[str, tuple[str, ...]] = {
    "services/health_rounds.py": (
        "_round_still_asks",
        "other_rounds_asking",
        "round_counts",
    ),
}


def _direct_readers() -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    for path in sorted(APP.rglob("*.py")):
        relative = path.relative_to(APP).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                continue
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Attribute)
                    and inner.attr == "component"
                    and isinstance(inner.value, ast.Name)
                    and inner.value.id == "HealthRoundCoverage"
                ):
                    key = (relative, node.name)
                    found[key] = found.get(key, 0) + 1
    return found


def _function(relative: str, name: str) -> ast.AST:
    tree = ast.parse((APP / relative).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name:
            return node
    raise AssertionError(f"{name} not found in app/{relative}")


def test_only_the_named_writers_and_rules_read_coverage_components_directly() -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-CENSUS
    """
    readers = set(_direct_readers())
    assert readers - set(ALLOWED) == set(), (
        "a new reader of HealthRoundCoverage.component: put it on component_settled_clause, "
        "or name its role in ALLOWED"
    )
    assert set(ALLOWED) - readers == set(), "an ALLOWED entry no longer reads coverage: drop it"


def test_the_asks_readers_go_through_the_settled_clause() -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-CENSUS
    """
    for relative, names in SETTLED_READERS.items():
        for name in names:
            node = _function(relative, name)
            called = {
                inner.id if isinstance(inner, ast.Name) else inner.attr
                for inner in ast.walk(node)
                if isinstance(inner, ast.Name | ast.Attribute)
            }
            assert called & {"component_settled_clause", "_round_still_asks", "_settled_units"}, (
                name
            )
            assert (relative, name) not in _direct_readers(), name
