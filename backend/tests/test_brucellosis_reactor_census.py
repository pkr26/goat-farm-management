"""quarantine-v2 round B, repair 1 (IR18, RB-47): brucellosis_case
.is_reactor_case is the only reactor test: no module of app/ but
services/brucellosis_case compares an investigation's kind with
RBPT_REACTOR (a case started by a swollen testicle can be a reactor)."""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
ALLOWED = {"services/brucellosis_case.py"}


def _kind_comparisons(tree: ast.AST) -> int:
    found = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        sides = [node.left, *node.comparators]
        has_kind = any(isinstance(side, ast.Attribute) and side.attr == "kind" for side in sides)
        has_value = any(
            isinstance(side, ast.Constant) and side.value == "RBPT_REACTOR" for side in sides
        )
        if has_kind and has_value:
            found += 1
    return found


def test_rb47_no_kind_comparison_with_rbpt_reactor_outside_the_case_module() -> None:
    offenders = [
        path.relative_to(APP).as_posix()
        for path in sorted(APP.rglob("*.py"))
        if path.relative_to(APP).as_posix() not in ALLOWED
        and _kind_comparisons(ast.parse(path.read_text(), filename=str(path)))
    ]
    assert offenders == [], offenders


def test_rb47_the_census_finds_a_kind_comparison() -> None:
    assert _kind_comparisons(ast.parse("ok = investigation.kind == 'RBPT_REACTOR'")) == 1
