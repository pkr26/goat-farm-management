"""hfu-09: every health-record reader declares whether it sees voided records.

A voided health record stays in the log, struck through, and no dose,
withdrawal, schedule, round or chronology reader may count it. The parked
hfu-09 kept a hand list of readers plus a session hook; the hook could not
reach the ``exists()`` subqueries and ``INSERT ... SELECT`` statements the
round pre-credits read doses through, and every reader added later (hfu-10,
hfu-17, health-fu-02/03/04, breeding-02) inherited the gap.

This census walks every function in backend/app (models excluded) and
backend/scripts, statement by statement (U01):

* an alias is ``HealthEvent``, a name bound by ``aliased(HealthEvent, ...)``,
  or a parameter annotated ``type[HealthEvent]``;
* a statement is the maximal method chain rooted in a call to select,
  exists, union_all, insert, update or delete, or ``db.get(HealthEvent,
  ...)``;
* every alias a statement references must be live-filtered inside it
  (``live_health_event(alias)``; no argument means HealthEvent) or passed to
  a LIVE_HELPER that filters it itself, unless the function is a declared
  history read (HISTORY_READERS);
* a condition builder (a function returning a clause, ColumnElement) that
  references an alias must apply the filter itself, or be a FRAGMENT whose
  caller's statement filters;
* no allowlist entry may be stale, and no raw SQL outside alembic names the
  table.

U10: the void path never commits or alerts, so the preview's rollback undoes
everything it did.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
ROOTS = frozenset({"select", "exists", "union_all", "insert", "update", "delete"})

# Alias-taking helpers that apply live_health_event to their alias argument.
LIVE_HELPERS: dict[str, str] = {"app.services.young_stock._valid_dose": "event"}
# History reads: they list voided records too, on purpose.
HISTORY_READERS: dict[str, str] = {
    "app.api.health.list_events": "the health log lists voided records, struck through, "
    "and counts them in total",
    "app.api.health.clear_movement_restriction": "the clearance reads the placing record's "
    "authority_notified_at, which a voided suspicion keeps",
    "app.api.animals.animal_profile": "the animal's health list and count keep voided records",
    "app.api.health._void_core": "the void reads its targets, voided or not, to refuse them",
    "app.services.quarantine_treatments.voided_doses": "quarantine-v2 round B, repair 5: a wrong "
    "dose is owed again from the day after its void, unless 'ask for it again' was unticked",
}
# Clause fragments whose caller's statement applies the live filter.
FRAGMENTS: dict[str, str] = {
    "app.api.health._same_product": "a product comparison joined into a live statement",
}
# Functions that name HealthEvent in a statement but read no record.
NOT_A_READER: dict[str, str] = {}


@dataclass(frozen=True)
class Finding:
    function: str
    line: int
    alias: str


def _python_files() -> Iterator[tuple[str, Path]]:
    for path in sorted((BACKEND / "app").rglob("*.py")):
        if "models" in path.relative_to(BACKEND / "app").parts[:1]:
            continue
        yield ".".join(path.relative_to(BACKEND).with_suffix("").parts), path
    for path in sorted((BACKEND / "scripts").glob("*.py")):
        yield "scripts." + path.stem, path


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            return func.attr
    return None


def _is_alias_annotation(annotation: ast.expr | None) -> bool:
    if annotation is None:
        return False
    text = ast.unparse(annotation).replace(" ", "")
    return text in {"type[HealthEvent]", "Type[HealthEvent]"}


def _returns_clause(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return function.returns is not None and "ColumnElement" in ast.unparse(function.returns)


def _aliases(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    aliases = {"HealthEvent"}
    for argument in [*function.args.args, *function.args.kwonlyargs]:
        if _is_alias_annotation(argument.annotation):
            aliases.add(argument.arg)
    for node in ast.walk(function):
        if (
            isinstance(node, ast.Assign)
            and _call_name(node.value) == "aliased"
            and isinstance(node.value, ast.Call)
            and node.value.args
            and isinstance(node.value.args[0], ast.Name)
            and node.value.args[0].id == "HealthEvent"
        ):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    aliases.add(target.id)
    return aliases


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    return parents


def _maximal_statements(
    function: ast.FunctionDef | ast.AsyncFunctionDef, parents: dict[ast.AST, ast.AST]
) -> list[ast.AST]:
    """The outermost statement chains of the function (nested functions
    inlined): a root call climbed through every ``.method(...)`` applied to
    it, keeping only chains no other chain contains."""
    chains: list[ast.AST] = []
    for node in ast.walk(function):
        name = _call_name(node)
        is_root = isinstance(node, ast.Call) and (
            (isinstance(node.func, ast.Name) and node.func.id in ROOTS)
            or (
                name == "get"
                and node.args
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id == "HealthEvent"
            )
        )
        if not is_root:
            continue
        top: ast.AST = node
        while True:
            parent = parents.get(top)
            if (
                isinstance(parent, ast.Attribute)
                and parent.value is top
                and isinstance(parents.get(parent), ast.Call)
                and parents[parent].func is parent  # type: ignore[attr-defined]
            ):
                top = parents[parent]
                continue
            if isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Invert):
                top = parent
                continue
            break
        chains.append(top)
    nested: set[int] = set()
    for chain in chains:
        for other in chains:
            if other is not chain and any(node is chain for node in ast.walk(other)):
                nested.add(id(chain))
    return [chain for chain in chains if id(chain) not in nested]


def _filtered(node: ast.AST, alias: str) -> bool:
    for call in ast.walk(node):
        name = _call_name(call)
        if not isinstance(call, ast.Call):
            continue
        if name == "live_health_event":
            if not call.args and alias == "HealthEvent":
                return True
            if call.args and isinstance(call.args[0], ast.Name) and call.args[0].id == alias:
                return True
        if (
            name is not None
            and any(helper.rsplit(".", 1)[1] == name for helper in LIVE_HELPERS)
            and call.args
            and isinstance(call.args[0], ast.Name)
            and call.args[0].id == alias
        ):
            return True
    return False


def _not_reads(node: ast.AST) -> set[int]:
    """Names that read no record: type annotations, and the class an
    ``aliased(HealthEvent)`` call makes an alias of."""
    skipped: set[int] = set()
    for sub in ast.walk(node):
        annotations: list[ast.AST] = []
        if isinstance(sub, ast.arg) and sub.annotation is not None:
            annotations.append(sub.annotation)
        if isinstance(sub, ast.FunctionDef | ast.AsyncFunctionDef) and sub.returns is not None:
            annotations.append(sub.returns)
        if isinstance(sub, ast.AnnAssign):
            annotations.append(sub.annotation)
        if _call_name(sub) == "aliased" and isinstance(sub, ast.Call) and sub.args:
            annotations.append(sub.args[0])
        for annotation in annotations:
            skipped.update(id(name) for name in ast.walk(annotation))
    return skipped


def _referenced(node: ast.AST, aliases: set[str]) -> set[str]:
    skipped = _not_reads(node)
    return {
        sub.id
        for sub in ast.walk(node)
        if isinstance(sub, ast.Name) and sub.id in aliases and id(sub) not in skipped
    }


def census(files: list[tuple[str, Path]]) -> tuple[list[Finding], set[str], set[str]]:
    """(unfiltered statements, every function that reads an alias in a
    statement, every condition builder over an alias)."""
    findings: list[Finding] = []
    readers: set[str] = set()
    builders: set[str] = set()
    for module, path in files:
        source = path.read_text(encoding="utf-8")
        if "HealthEvent" not in source:
            continue
        tree = ast.parse(source)
        parents = _parents(tree)

        def visit(body: list[ast.stmt], prefix: str, parents: dict[ast.AST, ast.AST]) -> None:
            for item in body:
                if isinstance(item, ast.ClassDef):
                    visit(item.body, f"{prefix}.{item.name}", parents)
                elif isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                    check(item, f"{prefix}.{item.name}", parents)

        def check(
            function: ast.FunctionDef | ast.AsyncFunctionDef,
            name: str,
            parents: dict[ast.AST, ast.AST],
        ) -> None:
            aliases = _aliases(function)
            if _returns_clause(function):
                used = _referenced(function, aliases)
                if used:
                    builders.add(name)
                    if name in FRAGMENTS:
                        return
                    for alias in sorted(used):
                        if not _filtered(function, alias):
                            findings.append(Finding(name, function.lineno, alias))
                return
            for statement in _maximal_statements(function, parents):
                used = _referenced(statement, aliases)
                if not used:
                    continue
                readers.add(name)
                if name in HISTORY_READERS or name in NOT_A_READER:
                    continue
                line = getattr(statement, "lineno", function.lineno)
                for alias in sorted(used):
                    if not _filtered(statement, alias):
                        findings.append(Finding(name, line, alias))

        visit(tree.body, module, parents)
    return findings, readers, builders


def test_u01_every_health_record_reader_is_live_or_a_declared_history_read() -> None:
    findings, readers, builders = census(list(_python_files()))
    assert findings == [], "\n".join(
        f"{finding.function}:{finding.line} reads {finding.alias} without live_health_event"
        for finding in findings
    )
    # The census really reaches the readers the void depends on.
    for expected in (
        "app.api.animals._change_status_mutation",
        "app.api.finance._reconcile_source_record",
        "app.api.health._record_event_mutation",
        "app.api.health._bulk_target_snapshot",
        "app.api.health._pen_set_dose_report",
        "app.api.health._round_out",
        "app.services.chronology.require_status_after_recorded_facts",
        "app.services.chronology.require_purchase_before_recorded_facts",
        "app.services.dashboard.ready_to_move_suggestions",
        "app.services.health.et_dose_dates",
        "app.services.health.load_dose_evidence",
        "app.services.health_rounds.batch_duty_doses",
        "app.services.health_rounds.precredit_recent_coverage",
        "app.services.young_stock.precredit_course_coverage",
        "scripts.repair_round_quarantine_targets._validly_dosed",
        "scripts.report_vaccination_gaps.past_boosters",
    ):
        assert expected in readers, expected
    for expected in (
        "app.services.young_stock._valid_dose",
        "app.services.health_rounds._recent_dose_conditions",
        "app.api.health._recent_dose_clause",
        "app.services.breeding._uncleared_hold_began_after_sql",
    ):
        assert expected in builders, expected


def test_u01_no_allowlist_entry_is_stale_and_live_helpers_filter_themselves() -> None:
    _findings, readers, builders = census(list(_python_files()))
    for name in HISTORY_READERS:
        assert name in readers, f"stale history read: {name}"
    for name in NOT_A_READER:
        assert name in readers, f"stale entry: {name}"
    for name in FRAGMENTS:
        assert name in builders, f"stale fragment: {name}"
    for helper, parameter in LIVE_HELPERS.items():
        module, function = helper.rsplit(".", 1)
        path = BACKEND / Path(*module.split(".")).with_suffix(".py")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        (node,) = [
            item
            for item in tree.body
            if isinstance(item, ast.FunctionDef) and item.name == function
        ]
        assert node.args.args[0].arg == parameter
        assert _filtered(node, parameter), helper


def test_u01_the_census_flags_a_planted_unfiltered_reader(tmp_path: Path) -> None:
    planted = tmp_path / "planted.py"
    planted.write_text(
        "from sqlalchemy import exists, select\n"
        "from sqlalchemy.orm import aliased\n"
        "from app.models import Animal, HealthEvent, live_health_event\n\n\n"
        "async def plain(db):\n"
        "    return await db.execute(select(HealthEvent).where(HealthEvent.farm_id == 1))\n\n\n"
        "async def aliased_exists(db):\n"
        "    other = aliased(HealthEvent)\n"
        "    return await db.execute(\n"
        "        select(Animal.id).where(\n"
        "            exists().where(other.animal_id == Animal.id), live_health_event()\n"
        "        )\n"
        "    )\n\n\n"
        "async def filtered(db):\n"
        "    return await db.execute(select(HealthEvent).where(live_health_event()))\n",
        encoding="utf-8",
    )
    findings, readers, _builders = census([("planted", planted)])
    assert {(finding.function, finding.alias) for finding in findings} == {
        ("planted.plain", "HealthEvent"),
        ("planted.aliased_exists", "other"),
    }
    assert "planted.filtered" in readers


def test_u01_no_raw_sql_outside_alembic_names_health_events() -> None:
    offenders: list[str] = []
    for module, path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if _call_name(node) != "text" or not isinstance(node, ast.Call):
                continue
            for argument in node.args:
                literal = ast.unparse(argument)
                if re.search(r"\bhealth_events\b", literal):
                    offenders.append(f"{module}:{node.lineno}")
    assert offenders == []


@pytest.mark.parametrize(
    "path",
    ["app/services/health_void.py"],
)
def test_u10_the_void_never_commits_or_alerts(path: str) -> None:
    source = (BACKEND / path).read_text(encoding="utf-8")
    for forbidden in ("commit(", "emit_alert", "enqueue_alert"):
        assert forbidden not in source, forbidden


def test_u10_the_void_core_never_commits_or_alerts() -> None:
    tree = ast.parse((BACKEND / "app" / "api" / "health.py").read_text(encoding="utf-8"))
    (core,) = [
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_void_core"
    ]
    source = ast.unparse(core)
    for forbidden in ("commit(", "emit_alert", "enqueue_alert"):
        assert forbidden not in source, forbidden
