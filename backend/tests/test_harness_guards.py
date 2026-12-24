"""tests-speed-01: the test-only speed levers can never reach the product (C7).

The levers live in tests/harness_speed.py behind the pure guard in
tests/harness_guard.py. These tests prove that the guard refuses to load them
outside pytest or without a throwaway database name, that their HERDLY_TEST_*
knobs are read only under backend/tests and can only switch levers off, that a
product process shows no trace of them, and that the image never ships them.
"""

import ast
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
TESTS = BACKEND / "tests"

# bsuite.sh's verdict regexes and mutate_run.first_failure's prefixes: the
# harness line must match none of them.
_BSUITE_SUMMARY = re.compile(
    r"^=+ .*(passed|failed|error).* in [0-9.]+s.*=+$|^[0-9]+ (passed|failed)|[0-9]+ passed"
)
_BSUITE_FAILING = re.compile(r"^(FAILED|ERROR) ")
_MUTATION_PREFIXES = ("Attempt database cleanup failed", "FAILED", "ERROR")


def _child_env(**extra: str) -> dict[str, str]:
    """A copy of this process's environment without pytest's own markers or
    any HERDLY_TEST_* knob, plus ``extra``."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"PYTEST_ADDOPTS", "PYTEST_VERSION", "PYTEST_CURRENT_TEST"}
        and not k.startswith(("COV_", "HERDLY_TEST_"))
    }
    env.update(extra)
    return env


# --- TM-16b: the pure guard ------------------------------------------------------------------


def test_guard_accepts_pytest_with_the_default_test_database() -> None:
    from tests import harness_guard

    assert harness_guard.problem({"PYTEST_VERSION": "9.1.1"}) is None
    assert (
        harness_guard.problem({"PYTEST_VERSION": "9.1.1", "GOATFARM_TEST_DB": "goatfarm_x_test"})
        is None
    )
    assert (
        harness_guard.problem({"PYTEST_VERSION": "9.1.1", "GOATFARM_TEST_DB": "goatfarm_test_ops"})
        is None
    )


@pytest.mark.parametrize(
    ("environ", "reason"),
    [
        ({}, "PYTEST_VERSION"),
        ({"GOATFARM_TEST_DB": "goatfarm_test"}, "PYTEST_VERSION"),
        ({"PYTEST_VERSION": "9.1.1", "GOATFARM_TEST_DB": "goatfarm"}, "'goatfarm'"),
        ({"PYTEST_VERSION": "9.1.1", "GOATFARM_TEST_DB": ""}, "empty"),
        ({"PYTEST_VERSION": "9.1.1", "GOATFARM_TEST_DB": "testing"}, "'testing'"),
    ],
)
def test_guard_refuses_outside_pytest_or_without_a_throwaway_database(
    environ: dict[str, str], reason: str
) -> None:
    from tests import harness_guard

    refusal = harness_guard.problem(environ)
    assert refusal is not None
    assert reason in refusal
    assert "harness" in refusal


def test_guard_module_imports_nothing_from_the_app() -> None:
    tree = ast.parse((TESTS / "harness_guard.py").read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {"collections", "os", "typing", "__future__"}, imported


# --- TM-16: refusal outside pytest, before any app import ------------------------------------

_REFUSAL_PROBE = """
import sys
try:
    import tests.harness_speed  # noqa: F401
except RuntimeError as exc:
    print("REFUSED:", exc)
    loaded = sorted(m for m in sys.modules if m == "app" or m.startswith("app."))
    print("APP_MODULES:", loaded)
    sys.exit(3)
print("LOADED")
"""


@pytest.mark.parametrize(
    "extra",
    [{}, {"PYTEST_VERSION": "9.1.1", "GOATFARM_TEST_DB": "goatfarm"}],
    ids=["no-pytest", "real-database-name"],
)
def test_harness_speed_refuses_to_import_outside_the_test_harness(extra: dict[str, str]) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _REFUSAL_PROBE],
        cwd=BACKEND,
        env=_child_env(**extra),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 3, result.stdout + result.stderr
    assert "REFUSED:" in result.stdout
    assert "harness" in result.stdout
    assert "APP_MODULES: []" in result.stdout, result.stdout


# --- TM-15 (unit part) and TM-17: knobs ------------------------------------------------------


def test_every_knob_is_prefixed_and_unknown_names_raise() -> None:
    from tests import harness_speed

    assert harness_speed.KNOB_NAMES
    assert all(name.startswith("HERDLY_TEST_") for name in harness_speed.KNOB_NAMES)
    with pytest.raises(ValueError, match="bogus"):
        harness_speed.HarnessKnobs.from_env({"HERDLY_TEST_HARNESS_OFF": "bogus"})
    with pytest.raises(ValueError, match="HERDLY_TEST_HARNES_OFF"):
        harness_speed.HarnessKnobs.from_env({"HERDLY_TEST_HARNES_OFF": "all"})
    with pytest.raises(ValueError, match="HERDLY_TEST_COLD_MODULES"):
        harness_speed.HarnessKnobs.from_env({"HERDLY_TEST_COLD_MODULES": "not a module"})


def test_knobs_parse_off_lists_all_and_cold_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests import harness_speed

    levers = set(harness_speed.LEVERS)
    assert "jwt_memo" in levers
    none = harness_speed.HarnessKnobs.from_env({})
    assert none.off == frozenset()
    assert none.cold_modules == frozenset()
    every = harness_speed.HarnessKnobs.from_env({"HERDLY_TEST_HARNESS_OFF": "all"})
    assert every.off == frozenset(levers)
    one = harness_speed.HarnessKnobs.from_env({"HERDLY_TEST_HARNESS_OFF": " jwt_memo , "})
    assert one.off == frozenset({"jwt_memo"})
    assert not one.enabled("jwt_memo")
    assert none.enabled("jwt_memo")
    cold = harness_speed.HarnessKnobs.from_env(
        {"HERDLY_TEST_COLD_MODULES": f"{__name__},tests.test_x"}
    )
    assert cold.cold_modules == frozenset({__name__, "tests.test_x"})
    # The module's own cold check reads the knobs in force plus COLD_MODULES.
    assert frozenset() == harness_speed.COLD_MODULES
    monkeypatch.setattr(harness_speed, "KNOBS", cold)
    assert harness_speed.is_cold(__name__)
    assert not harness_speed.is_cold("tests.test_other")


def test_herdly_test_literals_live_only_in_the_tests_and_the_dev_docs() -> None:
    offenders: list[str] = []
    roots = [BACKEND, REPO / "docs", REPO / "frontend" / "src", REPO / ".github"]
    skip_dirs = {
        ".venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        "campaigns",
        "htmlcov",
    }
    allowed = {TESTS, REPO / "docs" / "development.md"}

    def walk(root: Path) -> Iterator[Path]:
        for path in root.iterdir():
            if path.name in skip_dirs or path.is_symlink():
                continue
            if path.is_dir():
                yield from walk(path)
            elif path.suffix in {".py", ".md", ".ts", ".tsx", ".sh", ".yml", ".yaml", ".toml"}:
                yield path

    for root in roots:
        if not root.exists():
            continue
        for path in walk(root):
            if any(path == a or a in path.parents for a in allowed):
                continue
            if "HERDLY_TEST_" in path.read_text(errors="replace"):
                offenders.append(str(path.relative_to(REPO)))
    assert offenders == []


def test_harness_speed_issues_no_server_level_or_object_statements() -> None:
    source = (TESTS / "harness_speed.py").read_text()
    upper = source.upper()
    assert "ALTER SYSTEM" not in upper
    assert "PG_RELOAD_CONF" not in upper
    tree = ast.parse(source)
    functions = [f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef)]
    # Docstrings are prose (they may name CREATE DATABASE); every other string is checked.
    docstrings = {
        id(owner.body[0].value)
        for owner in ast.walk(tree)
        if isinstance(owner, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and owner.body
        and isinstance(owner.body[0], ast.Expr)
        and isinstance(owner.body[0].value, ast.Constant)
    }
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        if id(node) in docstrings:
            continue
        text = " ".join(node.value.upper().split())
        for statement in ("CREATE ", "DROP ", "ALTER TABLE", "ALTER ROLE", "GRANT ", "REVOKE "):
            assert statement not in text, f"{statement.strip()} statement in harness_speed.py"
        if "ALTER DATABASE" in text:
            owners = [
                f.name for f in functions if f.lineno <= node.lineno <= (f.end_lineno or f.lineno)
            ]
            assert owners == ["set_test_database_option"], owners


# --- TM-18 / TM-19: a product process shows no lever -----------------------------------------

_PRODUCT_PROBE = """
import gc, json, os, sys
import app.main  # noqa: F401
import jwt.algorithms
from fastapi import routing
from app.core.config import Settings

def plain(fn):
    return not hasattr(fn, "__wrapped__") and not any(
        name.startswith("_herdly") for name in getattr(fn, "__dict__", {})
    )

values = {
    "environment": "production",
    "database_url": "postgresql+asyncpg://api@db.example.test/goatfarm",
    "db_sslmode": "verify-full",
    "auth_rate_limit_enabled": True,
    "cookie_secure": True,
    "cors_origins": ["https://app.example.test"],
    "allowed_hosts": ["api.example.test"],
    "min_password_length": 12,
    "idempotency_request_hmac_secret": "worker-contract-request-hmac-" + "x" * 32,
    "totp_encryption_key": "VFRUVFRUVFRUVFRUVFRUVFRUVFRUVFRUVFRUVFRUVFQ",
}
settings = Settings(_env_file=None, **values)
print(json.dumps({
    "prepare_key_plain": plain(jwt.algorithms.RSAAlgorithm.prepare_key),
    "routes_plain": all(
        plain(getattr(routing._IncludedRouter, name))
        for name in ("effective_candidates", "effective_low_priority_routes")
    ),
    "freeze_count": gc.get_freeze_count(),
    "tests_modules": sorted(m for m in sys.modules if m == "tests" or m.startswith("tests.")),
    "settings": settings.model_dump(mode="json"),
}, sort_keys=True))
"""


def _product_run(**extra: str) -> dict[str, object]:
    import json

    env = {
        k: v
        for k, v in _child_env(**extra).items()
        if not k.startswith("GOATFARM_") or k == "GOATFARM_TEST_DB"
    }
    result = subprocess.run(
        [sys.executable, "-c", _PRODUCT_PROBE],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    payload: dict[str, object] = json.loads(result.stdout.strip().splitlines()[-1])
    return payload


def test_a_product_process_shows_no_lever() -> None:
    payload = _product_run()
    assert payload["prepare_key_plain"] is True
    assert payload["routes_plain"] is True
    assert payload["freeze_count"] == 0
    assert payload["tests_modules"] == []


def test_herdly_test_knobs_leave_production_settings_unchanged() -> None:
    plain = _product_run()
    knobs = _product_run(
        HERDLY_TEST_HARNESS_OFF="all",
        HERDLY_TEST_VERIFY_APP_REUSE="1",
        HERDLY_TEST_COLD_MODULES="tests.x",
    )
    assert knobs["settings"] == plain["settings"]
    for payload in (plain, knobs):
        assert payload["prepare_key_plain"] is True
        assert payload["routes_plain"] is True
        assert payload["tests_modules"] == []


# --- TM-20: the levers are never shipped -----------------------------------------------------


def test_no_app_module_imports_the_tests_package() -> None:
    offenders: list[str] = []
    for path in sorted((BACKEND / "app").rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            if any(n == "tests" or n.startswith("tests.") for n in names):
                offenders.append(f"{path.relative_to(BACKEND)}:{getattr(node, 'lineno', 0)}")
    assert offenders == []


def test_the_image_never_ships_the_test_harness() -> None:
    ignored = [
        line.strip()
        for line in (REPO / ".dockerignore").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert "backend/tests" in ignored
    copies = [
        line
        for line in (REPO / "Dockerfile").read_text().splitlines()
        if line.lstrip().upper().startswith(("COPY", "ADD"))
    ]
    assert copies
    assert not [line for line in copies if "tests" in line.split()[1:-1] or "backend/tests" in line]
    assert not [line for line in copies if re.search(r"(^|\s)backend/?(\s|$)", line)]


# --- TM-28: the harness summary line --------------------------------------------------------


def _assert_line_is_unparseable(line: str) -> None:
    assert line.startswith("harness: ")
    assert "::" not in line
    assert not re.search(r"\d+ passed", line)
    assert "failed" not in line.lower()
    assert "error" not in line.lower()
    assert not _BSUITE_SUMMARY.search(line)
    assert not _BSUITE_FAILING.search(line)
    assert not line.strip().startswith(_MUTATION_PREFIXES)


def test_summary_line_is_additive_and_matches_no_parser() -> None:
    from tests import harness_speed

    assert harness_speed.summary_line(counters={}, unaudited={}) is None
    line = harness_speed.summary_line(
        counters={"jwt_memo_hit": 12, "jwt_memo_miss": 1, "jwt_memo_bypass": 0}, unaudited={}
    )
    assert line is not None
    _assert_line_is_unparseable(line)
    assert "jwt key memo hit=12 miss=1 bypass=0" in line
    unaudited = harness_speed.summary_line(
        counters={}, unaudited={"jwt_memo": "PyJWT 2.16.0 (audited 2.15.1)"}
    )
    assert unaudited is not None
    _assert_line_is_unparseable(unaudited)
    assert "unaudited=jwt_memo" in unaudited
    assert "2.16.0" not in unaudited  # the reason stays in UNAUDITED and the named test


_FORCE_COUNTER_PLUGIN = """
def pytest_collection_finish(session):
    import tests.harness_speed as harness_speed
    harness_speed.COUNTERS["jwt_memo_hit"] += 7
"""


def test_collect_only_runs_print_no_harness_line(tmp_path: Path) -> None:
    (tmp_path / "herdly_force_counter.py").write_text(_FORCE_COUNTER_PLUGIN)
    env = _child_env(
        GOATFARM_TEST_DB="goatfarm_tests_speed_01_collect_test",
        PYTHONPATH=str(tmp_path),
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "herdly_force_counter",
            "tests/test_harness_guards.py",
        ],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    assert "::" in result.stdout
    assert "harness:" not in result.stdout + result.stderr


# --- TM-54: at most two nested pytest sessions per full run ----------------------------------


def _nested_pytest_launches(path: Path) -> list[tuple[str, int]]:
    """(enclosing function, line) of every subprocess call whose literal
    argument list runs pytest without --collect-only."""
    tree = ast.parse(path.read_text())
    found: list[tuple[str, int]] = []
    functions = [f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef)]
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name not in {"run", "Popen", "check_output", "check_call", "call"}:
            continue
        literals = [
            c.value
            for arg in node.args
            for c in ast.walk(arg)
            if isinstance(c, ast.Constant) and isinstance(c.value, str)
        ]
        if "pytest" in literals and "--collect-only" not in literals:
            owner = [
                f.name for f in functions if f.lineno <= node.lineno <= (f.end_lineno or f.lineno)
            ]
            found.append((owner[-1] if owner else "<module>", node.lineno))
    return found


def test_the_harness_tests_start_exactly_two_nested_pytest_sessions() -> None:
    launches = {
        path.name: _nested_pytest_launches(path) for path in sorted(TESTS.glob("test_harness_*.py"))
    }
    flat = [(name, owner) for name, found in launches.items() for owner, _line in found]
    assert sorted(flat) == [
        ("test_harness_isolation_canaries.py", "_child_defaults"),
        ("test_harness_isolation_canaries.py", "_child_off"),
    ], (
        "Each nested pytest session creates and drops a database, which forces about three "
        f"cluster-wide checkpoints on the shared PostgreSQL server: {launches}"
    )
