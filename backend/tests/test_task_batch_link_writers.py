"""medicine-fu-01 repair: the one writer of Task.purchase_batch_id.

RB08 and RB09 pin the writer itself (its signature, its refusals, the rows
both purchase paths get) and its key set; RB10 is the census below.

Task.purchase_batch_id marks a step of a purchase batch's 45-day quarantine
protocol: the day-45 release takes every other linked row as a
prerequisite, a manual skip of one is refused while anybody of the batch is
in quarantine, batch_protocol_state compares the linked rows with the
schedule and the protocol closure skips them. A duty that is about a batch
but not a protocol step (medicine-fu-01's tick recheck and re-treat, hfu-02's
catch-up round) names the batch in its title_args instead. Only
services._common._add_protocol_task writes the link; spawn_next_occurrence
copies an existing row's (protocol rows never recur: RB08).

The census reads every module of backend/app (models and module-level code
included), backend/scripts (its .sql files too) and every revision in
backend/alembic/versions, and flags each spelling of a write of the link:

* W1: a call of Task or _add_task (by name, or an attribute ending in one)
  with a purchase_batch_id keyword, a literal ``**{...}`` naming it, or any
  other ``**`` splat;
* W2: ``.values(...)`` or ``.on_conflict_do_update(set_=...)`` on a
  statement built from insert, pg_insert or update of Task (or
  ``Task.__table__``, or a ``table("tasks", ...)`` clause), in its chain or
  through a local name, with that keyword, a literal dict (or a list of
  them) naming it, or a splat or positional value it cannot read;
* W3: an assignment to an attribute named purchase_batch_id, whatever the
  receiver (a write to another model's column is declared in
  NON_TASK_WRITES with its reason);
* W4: ``setattr(..., "purchase_batch_id", ...)``;
* W5: SQL text in a string literal (an f-string's literal parts and literal
  concatenations included) or a .sql file: INSERT INTO tasks naming the
  column, or UPDATE tasks naming it in the SET clause;
* W6: a table clause ``table("tasks", ...)`` naming the column (alembic's
  bulk_insert and table-level writes need one).

Blind spots, by design: SQL text interpolated from a variable, and a Task
reached through a name other than Task (a model class passed in as a
parameter). Such a writer needs a reviewer's eye; quarantine-v2's
conditional protocol steps go through _add_protocol_task.
"""

from __future__ import annotations

import ast
import inspect
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import (
    QUARANTINE_CONDITIONAL_TITLE_KEYS,
    QUARANTINE_PROTOCOL_TITLE_KEYS,
    Animal,
    PurchaseBatch,
    QuarantineTaskSpec,
    quarantine_schedule,
)
from app.schemas.tasks import TaskCreateIn
from app.services._common import (
    ProtocolLinkError,
    _add_protocol_task,
    _add_task,
    _default_role_id_for_category,
)
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_unrecorded_service import batch_tasks, buy_batch

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
TICK_KEYS = ("tick_recheck", "tick_retreat", "buy_tick_drug")
LINK = "purchase_batch_id"

# Each writer the census may find, by "<file>::<function>" ("<module>" for
# module-level code), with the reason it is allowed.
ALLOWED_WRITERS: dict[str, str] = {
    "app/services/_common.py::_add_protocol_task": "the one writer of a protocol step's link",
    "app/services/tasks.py::spawn_next_occurrence": (
        "copies a recurring duty's own link to its next occurrence; protocol rows never "
        "recur (no recur_days: RB08)"
    ),
    "alembic/versions/d6a8c0e2f4b7_resume_stalled_cleaning_series.py::<module>": (
        "an applied, immutable revision that copies a stalled recurring series' own row, "
        "link included, as spawn_next_occurrence does"
    ),
}
# Attribute writes (W3, W4) to another model's purchase_batch_id, by
# "<file>::<function>", with the reason the receiver is no Task.
NON_TASK_WRITES: dict[str, str] = {}

STATEMENT_BUILDERS = frozenset({"insert", "pg_insert", "sqlite_insert", "update"})
_INSERT = re.compile(r'\binsert\s+into\s+"?tasks"?\s*\(([^)]*)\)', re.IGNORECASE)
_UPDATE = re.compile(
    r'\bupdate\s+"?tasks"?\s+set\b(.*?)(?=\bwhere\b|\breturning\b|\bfrom\b|;|$)',
    re.IGNORECASE | re.DOTALL,
)
_COLUMN = re.compile(rf"\b{LINK}\b")


@dataclass(frozen=True)
class Finding:
    where: str
    line: int
    rule: str


def census_files(root: Path = BACKEND) -> Iterator[tuple[str, Path]]:
    for sub in ("app", "scripts"):
        for path in sorted((root / sub).rglob("*.py")):
            yield path.relative_to(root).as_posix(), path
    for path in sorted((root / "scripts").rglob("*.sql")):
        yield path.relative_to(root).as_posix(), path
    for path in sorted((root / "alembic" / "versions").glob("*.py")):
        yield path.relative_to(root).as_posix(), path


def _name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_task_table(node: ast.AST) -> bool:
    """Task, models.Task, Task.__table__, or a table("tasks", ...) clause."""
    if _name(node) == "Task":
        return True
    if isinstance(node, ast.Attribute) and node.attr == "__table__":
        return _is_task_table(node.value)
    return (
        isinstance(node, ast.Call)
        and _name(node.func) in ("table", "Table")
        and bool(node.args)
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "tasks"
    )


def _is_task_statement(node: ast.AST, names: set[str]) -> bool:
    """A statement chain rooted in insert/update of Task, or a local name
    bound to one."""
    while True:
        if isinstance(node, ast.Name):
            return node.id in names
        if isinstance(node, ast.Call):
            callee = node.func
            if _name(callee) in STATEMENT_BUILDERS:
                if node.args and _is_task_table(node.args[0]):
                    return True
                if isinstance(callee, ast.Attribute) and _is_task_table(callee.value):
                    return True  # Task.__table__.insert(), tasks_clause.update()
            node = callee
        elif isinstance(node, ast.Attribute):
            node = node.value
        else:
            return False


def _dict_names_link(node: ast.AST) -> bool:
    return isinstance(node, ast.Dict) and any(
        isinstance(key, ast.Constant) and key.value == LINK for key in node.keys
    )


def _literal_without_link(node: ast.AST) -> bool:
    if isinstance(node, ast.Dict):
        return not _dict_names_link(node) and None not in node.keys
    if isinstance(node, (ast.List, ast.Tuple)):
        return all(_literal_without_link(item) for item in node.elts)
    return False


def _values_rules(call: ast.Call) -> list[str]:
    hits: list[str] = []
    for keyword in call.keywords:
        if keyword.arg == LINK:
            hits.append("W2")
        elif keyword.arg is None and not _literal_without_link(keyword.value):
            hits.append("W2" if _dict_names_link(keyword.value) else "W2-opaque")
    for argument in call.args:
        if _dict_names_link(argument) or (
            isinstance(argument, (ast.List, ast.Tuple))
            and any(_dict_names_link(item) for item in argument.elts)
        ):
            hits.append("W2")
        elif not _literal_without_link(argument):
            hits.append("W2-opaque")
    return hits


def _literal_text(node: ast.AST) -> str | None:
    """A string expression's literal text ('{}' for interpolated parts)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "{}"
            for part in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _literal_text(node.left), _literal_text(node.right)
        if left is None and right is None:
            return None
        return (left if left is not None else "{}") + (right if right is not None else "{}")
    return None


def _sql_writes_link(sql: str) -> bool:
    return any(_COLUMN.search(m.group(1)) for m in _INSERT.finditer(sql)) or any(
        _COLUMN.search(m.group(1)) for m in _UPDATE.finditer(sql)
    )


class _Scanner(ast.NodeVisitor):
    def __init__(self, rel: str) -> None:
        self.rel = rel
        self.scope: list[str] = []
        self.names: list[set[str]] = [set()]
        self.findings: list[Finding] = []
        self.docstrings: set[int] = set()

    def _where(self) -> str:
        return f"{self.rel}::{'.'.join(self.scope) or '<module>'}"

    def _hit(self, node: ast.AST, rule: str) -> None:
        self.findings.append(Finding(self._where(), getattr(node, "lineno", 0), rule))

    def _bind(self, body: list[ast.stmt]) -> set[str]:
        names: set[str] = set()
        for _ in range(3):
            for node in body:
                for sub in ast.walk(node):
                    if (
                        isinstance(sub, (ast.Assign, ast.AnnAssign))
                        and sub.value is not None
                        and _is_task_statement(sub.value, names | self.names[-1])
                    ):
                        targets = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
                        names |= {t.id for t in targets if isinstance(t, ast.Name)}
        return names

    def _enter(
        self, node: ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
    ) -> None:
        if node.body and isinstance(node.body[0], ast.Expr):
            self.docstrings.add(id(node.body[0].value))
        self.names.append(self._bind(node.body))
        self.generic_visit(node)
        self.names.pop()

    def visit_Module(self, node: ast.Module) -> None:
        self._enter(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.scope.append(node.name)
        self._enter(node)
        self.scope.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.scope.append(node.name)
        self._enter(node)
        self.scope.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scope.append(node.name)
        self._enter(node)
        self.scope.pop()

    def visit_Call(self, node: ast.Call) -> None:
        callee = _name(node.func)
        if callee in ("Task", "_add_task"):
            for keyword in node.keywords:
                if keyword.arg == LINK:
                    self._hit(node, "W1")
                elif keyword.arg is None and not _literal_without_link(keyword.value):
                    self._hit(node, "W1" if _dict_names_link(keyword.value) else "W1-opaque")
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "values"
            and _is_task_statement(node.func.value, self.names[-1])
        ):
            for rule in _values_rules(node):
                self._hit(node, rule)
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "on_conflict_do_update"
            and _is_task_statement(node.func.value, self.names[-1])
        ):
            for keyword in node.keywords:
                if keyword.arg == "set_" and not _literal_without_link(keyword.value):
                    self._hit(node, "W2" if _dict_names_link(keyword.value) else "W2-opaque")
        if (
            callee == "setattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value == LINK
        ):
            self._hit(node, "W4")
        if _is_task_table(node) and any(
            isinstance(argument, ast.Call)
            and _name(argument.func) in ("column", "Column")
            and argument.args
            and isinstance(argument.args[0], ast.Constant)
            and argument.args[0].value == LINK
            for argument in node.args
        ):
            self._hit(node, "W6")
        self.generic_visit(node)

    def _targets(self, targets: Iterable[ast.expr], node: ast.AST) -> None:
        for target in targets:
            if isinstance(target, (ast.Tuple, ast.List)):
                self._targets(target.elts, node)
            elif isinstance(target, ast.Starred):
                self._targets([target.value], node)
            elif isinstance(target, ast.Attribute) and target.attr == LINK:
                self._hit(node, "W3")

    def visit_Assign(self, node: ast.Assign) -> None:
        self._targets(node.targets, node)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._targets([node.target], node)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self._targets([node.target], node)
        self.generic_visit(node)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        text_ = _literal_text(node)
        if text_ is not None and _sql_writes_link(text_):
            self._hit(node, "W5")
            return
        self.generic_visit(node)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        text_ = _literal_text(node)
        if text_ is not None and _sql_writes_link(text_):
            self._hit(node, "W5")

    def visit_Constant(self, node: ast.Constant) -> None:
        if (
            isinstance(node.value, str)
            and id(node) not in self.docstrings
            and _sql_writes_link(node.value)
        ):
            self._hit(node, "W5")


def census(files: Iterable[tuple[str, Path]]) -> list[Finding]:
    findings: set[Finding] = set()
    for rel, path in files:
        source = path.read_text(encoding="utf-8")
        if path.suffix == ".sql":
            sql = re.sub(r"--[^\n]*", "", source)
            if _sql_writes_link(sql):
                findings.add(Finding(f"{rel}::<module>", 0, "W5"))
            continue
        scanner = _Scanner(rel)
        scanner.visit(ast.parse(source))
        findings.update(scanner.findings)
    return sorted(findings, key=lambda f: (f.where, f.line, f.rule))


def _unexplained(findings: list[Finding]) -> list[Finding]:
    return [
        finding
        for finding in findings
        if not (finding.rule in ("W3", "W4") and finding.where in NON_TASK_WRITES)
    ]


def test_rb10_every_batch_link_writer_is_the_protocol_writer_or_a_declared_copy() -> None:
    findings = census(census_files())
    writers = {finding.where for finding in _unexplained(findings)}
    assert writers == set(ALLOWED_WRITERS), (
        "A new writer of Task.purchase_batch_id: only services._common._add_protocol_task "
        "links a duty to its batch (a quarantine protocol step, which the day-45 release "
        "waits for). Name the batch in title_args instead, or declare a write to another "
        f"model in NON_TASK_WRITES: {sorted(writers ^ set(ALLOWED_WRITERS))}"
    )
    used = {finding.where for finding in findings if finding.rule in ("W3", "W4")}
    assert set(NON_TASK_WRITES) <= used, "stale NON_TASK_WRITES entry"


PLANTED: dict[str, tuple[str, str]] = {
    "w1_keyword": ("async def make(b):\n    return Task(farm_id=1, purchase_batch_id=b)\n", "W1"),
    "w1_attribute": (
        "async def make(b):\n    return models.Task(purchase_batch_id=b)\n",
        "W1",
    ),
    "w1_literal_splat": (
        'async def make(b):\n    return Task(**{"purchase_batch_id": b})\n',
        "W1",
    ),
    "w1_opaque_splat": ("async def make(fields):\n    return Task(**fields)\n", "W1-opaque"),
    "w1_common_add_task": (
        "async def make(db, d, c, b):\n"
        "    return await _common._add_task(db, 1, 't', d, c, purchase_batch_id=b)\n",
        "W1",
    ),
    "w2_dict": (
        "async def make(db, b):\n"
        '    await db.execute(insert(Task).values({"purchase_batch_id": b}))\n',
        "W2",
    ),
    "w2_list_of_dicts": (
        "async def make(db, b):\n"
        '    await db.execute(pg_insert(Task).values([{"purchase_batch_id": b}]))\n',
        "W2",
    ),
    "w2_local_name": (
        "async def make(db, b):\n"
        "    stmt = update(Task)\n"
        "    stmt = stmt.where(Task.id == 1)\n"
        "    await db.execute(stmt.values(purchase_batch_id=b))\n",
        "W2",
    ),
    "w2_opaque_splat": (
        "async def make(db, changes):\n    await db.execute(update(Task).values(**changes))\n",
        "W2-opaque",
    ),
    "w2_upsert_set": (
        "async def make(db, b):\n"
        "    await db.execute(\n"
        "        pg_insert(Task).values(farm_id=1).on_conflict_do_update(\n"
        '            index_elements=["id"], set_={"purchase_batch_id": b}\n'
        "        )\n"
        "    )\n",
        "W2",
    ),
    "w2_table_attribute": (
        "async def make(db, b):\n"
        "    await db.execute(Task.__table__.update().values(purchase_batch_id=b))\n",
        "W2",
    ),
    "w3_module_attribute": ("task.purchase_batch_id = 4\n", "W3"),
    "w3_tuple_target": (
        "def make(task, b):\n    task.title, task.purchase_batch_id = 't', b\n",
        "W3",
    ),
    "w4_setattr": ('def make(task, b):\n    setattr(task, "purchase_batch_id", b)\n', "W4"),
    "w5_text_update": (
        "async def make(db, b):\n"
        '    await db.execute(text("UPDATE tasks SET purchase_batch_id = :b WHERE id = 1"))\n',
        "W5",
    ),
    "w5_concatenated_insert": (
        'SQL = "INSERT INTO tasks (farm_id, " + "purchase_batch_id) VALUES (1, 2)"\n',
        "W5",
    ),
    "w5_fstring_update": (
        "def sql(x, b):\n"
        "    return f\"UPDATE tasks SET title = '{x}', purchase_batch_id = {b} WHERE id = 1\"\n",
        "W5",
    ),
    "w6_table_clause": (
        'tasks = sa.table("tasks", sa.column("id"), sa.column("purchase_batch_id"))\n',
        "W6",
    ),
}
BENIGN = (
    '"""A docstring may say UPDATE tasks SET purchase_batch_id in prose."""\n'
    "async def fine(db, b, x):\n"
    "    Animal(purchase_batch_id=b)\n"
    "    HealthEvent(farm_id=1, purchase_batch_id=b)\n"
    "    TaskOut(purchase_batch_id=b)\n"
    "    await db.execute(update(Animal).values(purchase_batch_id=b))\n"
    "    await db.execute(select(Task).where(Task.purchase_batch_id == b))\n"
    "    await db.execute(text(\"UPDATE tasks SET title = 'x' WHERE purchase_batch_id = :b\"))\n"
    "    await db.execute(update(Task).values(status='SKIPPED', skip_reason=x))\n"
    '    op.create_table("tasks", sa.Column("purchase_batch_id", sa.Integer()))\n'
    '    return f"UPDATE tasks SET {x} WHERE purchase_batch_id IN (1)"\n'
)


def test_rb10_the_census_flags_every_planted_writer_and_nothing_benign(tmp_path: Path) -> None:
    files: list[tuple[str, Path]] = []
    for name, (source, _rule) in PLANTED.items():
        path = tmp_path / f"{name}.py"
        path.write_text(source, encoding="utf-8")
        files.append((name, path))
    sql = tmp_path / "planted.sql"
    sql.write_text(
        "-- UPDATE tasks SET purchase_batch_id in a comment is not a write\n"
        "UPDATE tasks SET purchase_batch_id = 4 WHERE id = 1;\n",
        encoding="utf-8",
    )
    files.append(("planted_sql", sql))
    benign = tmp_path / "benign.py"
    benign.write_text(BENIGN, encoding="utf-8")
    files.append(("benign", benign))
    found = {(f.where.split("::")[0], f.rule) for f in census(files)}
    expected = {(name, rule) for name, (_source, rule) in PLANTED.items()} | {("planted_sql", "W5")}
    assert found == expected


# ---------------------------------------------------------------------------
# RB08, RB09: the one writer of the link and its key set
# ---------------------------------------------------------------------------
async def test_rb08_only_the_protocol_writer_links_a_duty_to_its_batch(
    client: httpx.AsyncClient,
) -> None:
    parameters = inspect.signature(_add_task).parameters
    assert "purchase_batch_id" not in parameters
    # A manual duty can never carry the link, and only a manual duty recurs:
    # spawn_next_occurrence's copy of the link is always a copy of nothing.
    assert "purchase_batch_id" not in TaskCreateIn.model_fields
    for name in ("animal_id", "breeding_record_id", "title_key", "title_args"):
        assert parameters[name].kind is inspect.Parameter.KEYWORD_ONLY, name
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, _goat_ids = await buy_batch(client, owner, today(), count=1)
    other_id, _other_goats = await buy_batch(client, owner, today(), count=1)
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        other = await db.get(PurchaseBatch, other_id)
        assert batch is not None and other is not None
        spec = quarantine_schedule(batch)[0]
        tick: QuarantineTaskSpec = {
            "due_date": spec["due_date"],
            "category": spec["category"],
            "title": spec["title"],
            "title_key": "tick_recheck",
            "title_args": spec["title_args"],
        }
        with pytest.raises(ProtocolLinkError):
            await _add_protocol_task(db, batch, tick)
        with pytest.raises(ProtocolLinkError):
            await _add_protocol_task(db, other, spec)
        await db.rollback()
    created = await client.post(
        "/api/animals",
        json={
            "tag_number": "RB08-ONE",
            "sex": "M",
            "source": "PURCHASED",
            "current_bucket": "QUARANTINE",
            "purchase_date": today().isoformat(),
            "purchase_price": 9000,
            "seller_name": "Bodhan shandy",
            "estimated_dob": (today() - timedelta(days=270)).isoformat(),
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    async with get_sessionmaker()() as db:
        one = await db.get(Animal, int(created.json()["id"]))
        assert one is not None and one.purchase_batch_id is not None
        single_id = one.purchase_batch_id
    for each in (batch_id, single_id):
        async with get_sessionmaker()() as db:
            row = await db.get(PurchaseBatch, each)
            assert row is not None
            expected = quarantine_schedule(row)
            roles = {
                item["category"]: await _default_role_id_for_category(db, farm_id, item["category"])
                for item in expected
            }
        rows = await batch_tasks(farm_id, each)
        # quarantine-v2 re-baseline: the protocol v2's steps (13 for a male).
        assert len(rows) == len(expected) in (13, 14)
        got = sorted(
            ((r.due_date, r.title_key or "", r.title, r.category, r.title_args) for r in rows),
            key=lambda item: (item[0], item[1]),
        )
        want = sorted(
            (
                (i["due_date"], i["title_key"], i["title"], i["category"], i["title_args"])
                for i in expected
            ),
            key=lambda item: (item[0], item[1]),
        )
        assert got == want
        for task in rows:
            assert task.purchase_batch_id == each and task.auto_generated
            assert task.assigned_role_id == roles[task.category]
            assert task.recur_days is None and task.recurring_series_id is None


def _frontend_batch_duty_keys() -> set[str]:
    source = (REPO / "frontend" / "src" / "lib" / "task-title.ts").read_text(encoding="utf-8")
    block = re.search(
        r"export const BATCH_DUTY_KEYS: ReadonlySet<string> = new Set\(\[(.*?)\]\);",
        source,
        re.DOTALL,
    )
    assert block is not None
    return set(re.findall(r'"([a-z0-9_]+)"', block.group(1)))


def test_rb09_the_protocol_keys_are_every_schedules_keys_and_the_frontends() -> None:
    scheduled: set[str] = set()
    # quarantine-v2 re-baseline: a batch bought with HS in its protocol too.
    for sex in ("F", "M", None):
        for hs in (False, True):
            batch = PurchaseBatch(
                id=7, farm_id=1, date=date(2027, 1, 4), sex=sex, hs_in_protocol=hs
            )
            keys = {item["title_key"] for item in quarantine_schedule(batch)}
            assert keys <= QUARANTINE_PROTOCOL_TITLE_KEYS, sex
            scheduled |= keys
    assert scheduled | QUARANTINE_CONDITIONAL_TITLE_KEYS == QUARANTINE_PROTOCOL_TITLE_KEYS
    assert not set(TICK_KEYS) & QUARANTINE_PROTOCOL_TITLE_KEYS
    assert _frontend_batch_duty_keys() == QUARANTINE_PROTOCOL_TITLE_KEYS
