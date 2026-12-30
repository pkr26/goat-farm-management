"""quarantine-v2 round B, repair 1 (IR11, RB-28): every WeightRecord writer
in app/ applies the one species cap (models/species credible_weight_problem),
and only the arrival check's void deletes weight records (it removes the
weights it wrote)."""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
DELETE_ALLOWED = {"services/quarantine_arrival.py"}


def _calls(node: ast.AST) -> list[str]:
    names: list[str] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            func = child.func
            if isinstance(func, ast.Name):
                names.append(func.id)
            elif isinstance(func, ast.Attribute):
                names.append(func.attr)
    return names


def _writers_and_deletes() -> tuple[list[tuple[str, str, bool]], list[str]]:
    writers: list[tuple[str, str, bool]] = []
    deletes: list[str] = []
    for path in sorted(APP.rglob("*.py")):
        relative = path.relative_to(APP).as_posix()
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef):
                calls = _calls(node)
                if "WeightRecord" in calls:
                    writers.append((relative, node.name, "credible_weight_problem" in calls))
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "delete"
                and any(isinstance(arg, ast.Name) and arg.id == "WeightRecord" for arg in node.args)
            ):
                deletes.append(relative)
    return writers, deletes


def test_rb28_every_weight_writer_applies_the_cap() -> None:
    writers, _deletes = _writers_and_deletes()
    assert {(path, name) for path, name, _ok in writers} >= {
        ("api/animals.py", "record_weight"),
        ("services/purchases.py", "create_purchase_batch"),
        ("services/quarantine_arrival.py", "record_arrival_inspection"),
    }
    skipping = [(path, name) for path, name, ok in writers if not ok]
    assert skipping == [], f"weight writers that skip credible_weight_problem: {skipping}"


def test_rb28_only_the_arrival_void_deletes_weight_records() -> None:
    _writers, deletes = _writers_and_deletes()
    assert set(deletes) <= DELETE_ALLOWED, deletes


def test_rb28_the_census_catches_a_writer_that_skips_the_cap() -> None:
    source = "async def careless(db):\n    db.add(WeightRecord(animal_id=1, weight_kg=999))\n"
    tree = ast.parse(source)
    (function,) = [node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)]
    calls = _calls(function)
    assert "WeightRecord" in calls and "credible_weight_problem" not in calls
