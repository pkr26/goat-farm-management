"""herd-round-deferrals-and-spacing repair 1: the test-matrix census (RI8, RI14).

Every approved matrix id, every id the repair's matrix added and every
sub-id of a multi-part scenario is named by a 'matrix: HRDS-<id>' line in
the docstring of a live test_* function (module-level or in a Test* class,
not skipped and not xfail) in one of CLUSTER_FILES, or mapped to explicit
node ids of other clusters' regression tests (REGRESSION_ONLY). Ids are
comma-separated and match exactly. Only the two process checks are exempt.
The frontend's own ids are held by src/lib/herd-round-deferrals-matrix.test.ts.
The census also refuses imports between the cluster's own test files
(shared helpers live in tests/herd_round_deferrals_helpers.py) and blanket
'Vaccinated anyway' answers in the suites whose helpers repair 1 made strict
(RI9), and checks the contract change is additive (C1).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from .conftest import BACKEND_DIR

TESTS = BACKEND_DIR / "tests"

APPROVED_IDS: tuple[str, ...] = (
    "T-RULE-HOLD", "T-RULE-QUIET", "T-RULE-QUIET-BOUND", "T-RULE-EARLY", "T-RULE-PPR",
    "T-RULE-POSSIBLE", "T-RULE-SPACING", "T-RULE-MARKET", "T-RULE-BAKRID", "T-RULE-FITNESS",
    "T-RULE-NONE", "T-RULE-ORDER", "T-RULE-LISTS", "T-RULE-GIVE-FROM",
    "S-FMD-MARCH", "S-ROUND-CLOSES", "S-REFRESH", "S-LATE-ROUNDS", "S-GOATPOX-ROUND",
    "S-PPR-ROUND", "S-BOOSTER-QUIET", "S-BOOSTER-EARLY", "S-KIDS-FITNESS", "S-KIDS-SPACING",
    "S-ET-MAY-LOT", "S-RELEASE-JOIN", "S-NEW-FARM", "S-VOID-CATCHUP", "S-DEPARTURE",
    "S-DEWORMING-NONE", "S-HOLD-ACCEPTANCE", "S-HOLD-LIFECYCLE", "S-HOLD-QUARANTINE",
    "S-HOLD-BANNER", "S-SPACING-OVERDUE", "S-PROGRESS", "S-FITNESS-ROUTE",
    "S-FITNESS-MARK-STORED", "S-FITNESS-PROPAGATES", "S-FITNESS-VOID", "S-VET-REVIEW",
    "S-PEN-REVIEW-PAGING", "S-PEN-REVIEW-EMPTY", "S-WRITER-STALE",
    "R-BACKDATED", "R-DOSED-ON",
    "B-PPR-DUTY", "B-GOATPOX-DUTY", "B-ET-DUTY", "B-FMD-SPACING", "B-QUARANTINE-FITNESS-DAYS",
    "B-EXACT-SET",
    "R-UNLINKED-PEN", "R-UNLINKED-BATCH", "R-SINGLE-ANIMAL", "R-ANIMAL-DUTY",
    "R-CHECK-ENDPOINT", "R-GUARD-ORDER",
    "X-EXCLUSION-KINDS", "X-OWED-ADDITION-REFUSED", "X-TENANCY",
    "O-SESSION-TIMING", "O-SESSION-DAILY", "O-SESSION-DEDUPE", "O-WORM-MONTH",
    "O-QUARANTINE-GATE", "O-SETTLED", "O-SETTLE-BY-SOURCE", "O-GROUPS", "O-ORDER-SPACING",
    "O-SKIPPED-SOURCE", "O-OVERLAP-HERD", "O-RELEASED-PPR", "O-BAKRID-CATCHUP",
    "O-MARKET-OWED", "O-REDEFER", "O-HAND-EXCLUSION", "O-ASKED-ELSEWHERE", "O-CORRECTIONS",
    "S-CENSUS", "S-CENSUS-VOID",
    "M1", "M2", "M3", "M4", "M5", "M6", "M7",
    "C1", "D1", "D2", "D3", "D-DASH",
)  # fmt: skip
REPAIR_IDS: tuple[str, ...] = (
    "T-RULE-MARKET-CHAIN", "T-RULE-MARKET-DIP", "T-RULE-MARKET-WITHDRAWAL",
    "T-RULE-GIVE-FROM-CHAIN", "MARKET-SINCE", "OWED-DOSES-MARKET-HOLDS",
    "O-MARKET-OWED-CHAIN", "O-MARKET-OWED-BOOSTER", "O-MARKET-OWED-KIDS", "O-MARKET-DIP",
    "O-MARKET-WITHDRAWAL", "O-MARKET-SKIPPED-SOURCE", "O-CORRECTIONS-SIRE",
    "LOADER-OWED-HOLDS", "R-BACKDATED-OWED", "O-SESSION-TIMING-MARKET",
    "S-LATE-ROUNDS-BACKFILL", "S-LATE-ROUNDS-REFRESH", "O-BAKRID-CATCHUP-CORRECTED",
    "O-BAKRID-CATCHUP-SESSION", "O-SETTLE-OPEN-OWED", "O-SETTLE-BY-SOURCE-KIDS",
    "X-ENDING-AFTER-ISSUE", "S-SWEEP-ORDER", "S-SWEEP-LOCKS", "LOADER-COST", "O-PARTS",
    "S-FITNESS-MARKS-LIST", "S-HOLD-BANNER-SINCE", "R-CHECK-ENDPOINT-REST",
    "OPS01-FAILED-GRANT", "OPS01-FOREIGN-GRANTS", "CONTENDED-CADENCE", "HELPERS-STRICT",
    "HELPERS-MODULE", "S-PEN-REVIEW-EMPTY-HERD", "S-FITNESS-ROUTE-REST",
    "S-VET-REVIEW-REST", "S-HOLD-LIFECYCLE-REST", "S-HOLD-QUARANTINE-RELEASE",
    "S-HOLD-BANNER-REST", "S-VOID-CATCHUP-1", "R-ANIMAL-DUTY-REST",
    "R-SINGLE-ANIMAL-CAMP-PPR", "R-GUARD-ORDER-REST", "R-BACKDATED-A", "B-EXACT-SET-REST",
    "B-ET-DUTY-HFU17", "O-SESSION-DAILY-FEVER", "MATRIX-CENSUS", "D-MARKET-DOCS",
)  # fmt: skip
# Verification round 2: a person's ending decision ends the goat's owed dose
# wherever it is recorded, and the anchor never falls back past it; a
# person's skip ends only the doses that list left out (the decided case);
# the crew procedures P2-P4 as approved.
REPAIR2_IDS: tuple[str, ...] = (
    "X-ENDING-ELSEWHERE", "X-ENDING-FALLBACK", "X-SKIP-FALLBACK", "D-CREW-PROCEDURES",
)  # fmt: skip
# Verification round 3 (RI12 as revised): one decision, taken on whichever
# list it is recorded, ends that list's vaccines' asks on every other open
# list that took the goat in before it (an owed list or a herd round, either
# way), and only those vaccines; a stale review is refused, an ended ask
# gets no row, a void reads it, a round it finishes closes, a later list
# asks again.
REPAIR3_IDS: tuple[str, ...] = (
    "X-DECISION-HERD-TO-OWED", "X-DECISION-OWED-TO-HERD", "X-DECISION-HERD-TO-HERD",
    "X-DECISION-COMBINED-KEEPS-TT", "X-DECISION-STALE-REVIEW", "X-DECISION-LATER-LIST",
    "X-DECISION-CLOSES", "X-DECISION-REFRESH-NO-ROW", "X-DECISION-VOID",
)  # fmt: skip
# Verification round 4 (RI12 against R26's OTHER exclusion): a crew's 'not
# found' on a list whose ask a decision had already ended owes nothing for
# the vaccines it ended; the list's other vaccines stay owed, and a list that
# took her in after the decision still owes its own.
REPAIR4_IDS: tuple[str, ...] = (
    "X-DECISION-OTHER-EXCLUSION", "X-DECISION-OTHER-EXCLUSION-COMBINED",
    "X-DECISION-OTHER-EXCLUSION-LATER-LIST",
)  # fmt: skip
# Verification round 5 (convergence): the mark void publishes and is sent
# the Idempotency-Key it requires; the mark's key replays its answer; the
# tablet's outbox closes the cluster's duties as the routes take them; the
# published required-key set equals the routes that refuse a keyless request.
REPAIR5_IDS: tuple[str, ...] = (
    "R5-MARK-VOID-KEY", "R5-MARK-KEY", "R5-TABLET-VET-REVIEW", "R5-REQUIRED-KEY-ROUTES",
)  # fmt: skip
SUB_IDS: tuple[str, ...] = (
    "S-LATE-ROUNDS-BACKFILL", "S-LATE-ROUNDS-REFRESH", "S-LATE-ROUNDS-START",
    "S-LATE-ROUNDS-OVERDUE",
    "S-VOID-CATCHUP-1", "S-VOID-CATCHUP-2",
    "S-HOLD-LIFECYCLE-A", "S-HOLD-LIFECYCLE-B", "S-HOLD-LIFECYCLE-C", "S-HOLD-LIFECYCLE-D",
    "S-HOLD-LIFECYCLE-E", "S-HOLD-LIFECYCLE-F",
    "S-HOLD-QUARANTINE-REVIEW", "S-HOLD-QUARANTINE-RELEASE",
    "S-HOLD-BANNER-REST", "S-HOLD-BANNER-SINCE",
    "S-FITNESS-MARK-STORED-A", "S-FITNESS-MARK-STORED-B", "S-FITNESS-MARK-STORED-C",
    "S-REFRESH-ROWS", "S-REFRESH-LOCKS",
    "R-BACKDATED-A", "R-BACKDATED-B", "R-BACKDATED-C",
    "R-ANIMAL-DUTY-QUIET", "R-ANIMAL-DUTY-AFTER-KIDDING", "R-ANIMAL-DUTY-KID-ET",
    "R-ANIMAL-DUTY-FEVER", "R-ANIMAL-DUTY-HOLD",
    "B-ET-DUTY-QUIET", "B-ET-DUTY-HFU17",
    "O-SETTLE-BY-SOURCE-KIDS", "O-SETTLE-BY-SOURCE-HERD", "O-SETTLE-BY-SOURCE-BATCH",
    "O-SETTLE-BY-SOURCE-BOOSTER",
    "O-CORRECTIONS-HOLD", "O-CORRECTIONS-ABORTION", "O-CORRECTIONS-SCAN",
    "O-CORRECTIONS-RESTING", "O-CORRECTIONS-SIRE",
    "O-SESSION-TIMING-BASE", "O-SESSION-TIMING-MARKET",
    "O-SESSION-DAILY-BASE", "O-SESSION-DAILY-FEVER",
    "O-BAKRID-CATCHUP-BASE", "O-BAKRID-CATCHUP-SESSION",
    "O-MARKET-OWED-SINCE", "O-MARKET-OWED-CHAIN",
)  # fmt: skip
# The process checks no test can hold: the static gates and the full suites.
EXEMPT: frozenset[str] = frozenset({"C1-GATES", "FULL-SUITES"})
MATRIX_IDS: frozenset[str] = (
    frozenset(APPROVED_IDS)
    | frozenset(REPAIR_IDS)
    | frozenset(REPAIR2_IDS)
    | frozenset(REPAIR3_IDS)
    | frozenset(REPAIR4_IDS)
    | frozenset(REPAIR5_IDS)
    | frozenset(SUB_IDS)
)

# The cluster's own test files: none may import from another (RI14).
CLUSTER_OWN_FILES: tuple[str, ...] = (
    "test_vaccine_deferrals_rule.py",
    "test_herd_round_deferrals.py",
    "test_herd_round_deferrals_and_spacing_independent.py",
    "test_herd_round_deferrals_batch_and_records.py",
    "test_herd_round_deferrals_decisions.py",
    "test_herd_round_deferrals_docs.py",
    "test_herd_round_deferrals_fitness_and_kinds.py",
    "test_herd_round_deferrals_market_hold.py",
    "test_herd_round_deferrals_matrix.py",
    "test_herd_round_deferrals_matrix_gaps.py",
    "test_herd_round_deferrals_migration.py",
    "test_herd_round_deferrals_owed_sessions.py",
    "test_herd_round_deferrals_wire_contracts.py",
    "test_round_asks_census.py",
)
# Every file whose tests carry matrix ids: the cluster's own, and the other
# clusters' tests repair 1 edited or that hold an approved id.
CLUSTER_FILES: tuple[str, ...] = (
    *CLUSTER_OWN_FILES,
    "test_ops_01_independent.py",
    "test_background_digest_and_lease_failure_contracts.py",
    "test_hfu_08_course_counting.py",
)
# Ids held by other clusters' regression tests, by node id.
REGRESSION_ONLY: dict[str, tuple[str, ...]] = {
    "S-CENSUS-VOID": (
        "test_health_void_readers.py::test_u01_every_health_record_reader_is_live_or_a_declared_history_read",
        "test_task_batch_link_writers.py::test_rb10_every_batch_link_writer_is_the_protocol_writer_or_a_declared_copy",
    ),
    "D1": ("test_clinical_signoff_doc.py::test_stated_deferrals_equal_the_rule",),
    "R5-REQUIRED-KEY-ROUTES": (
        "test_contract_drift.py::test_every_route_that_requires_an_idempotency_key_publishes_it_required",
        "test_contract_drift.py::test_required_idempotency_key_routes_stay_covered_by_the_frontend_registry",
        "test_contract_drift.py::test_conftest_auto_key_hook_matches_the_spec_required_header_set",
        "test_contract_drift.py::test_the_frontend_registry_keys_only_routes_that_take_a_key",
    ),
}  # fmt: skip
# The suites whose 'Vaccinated anyway' helpers repair 1 made strict (RI9).
STRICT_SUITES: tuple[str, ...] = (
    "test_kidding_litter_and_colostrum.py",
    "test_kidding_litter_and_colostrum_independent.py",
    "test_kidding_litter_and_colostrum_round2.py",
    "test_health_event_void.py",
    "test_e2e_lifecycle_audit.py",
    "test_health_extended.py",
    "test_hfu_16_independent.py",
    "test_medicine_register_repair_bakrid.py",
    "test_medicine_register_independent.py",
)
_ID = re.compile(r"HRDS-([A-Z0-9][A-Z0-9-]*)")
_SKIPPING = {"skip", "skipif", "xfail"}


def _decorator_name(node: ast.expr) -> str:
    target = node.func if isinstance(node, ast.Call) else node
    return target.attr if isinstance(target, ast.Attribute) else ""


def _live_tests(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    found: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    candidates: list[ast.stmt] = list(tree.body)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            candidates.extend(node.body)
    for node in candidates:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("test_"):
            continue
        if any(_decorator_name(item) in _SKIPPING for item in node.decorator_list):
            continue
        found.append(node)
    return found


def _named_ids(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    docstring = ast.get_docstring(function) or ""
    named: list[str] = []
    for line in docstring.splitlines():
        stripped = line.strip()
        if not stripped.startswith("matrix:"):
            continue
        for item in stripped[len("matrix:") :].split(","):
            token = item.strip()
            match = _ID.fullmatch(token)
            assert match is not None, f"{function.name}: malformed matrix id {token!r}"
            named.append(match.group(1))
    return named


def _census() -> dict[str, list[str]]:
    held: dict[str, list[str]] = {}
    for name in CLUSTER_FILES:
        path = TESTS / name
        tree = ast.parse(path.read_text())
        for function in _live_tests(tree):
            for matrix_id in _named_ids(function):
                held.setdefault(matrix_id, []).append(f"{name}::{function.name}")
    return held


def test_every_matrix_id_is_named_by_a_live_test() -> None:
    """MATRIX-CENSUS (RI8): every approved id, every repair id and every
    sub-id is held by a live test's docstring marker in the explicit files
    or mapped to existing regression node ids; an unknown id fails.

    matrix: HRDS-MATRIX-CENSUS
    """
    held = _census()
    unknown = sorted(set(held) - MATRIX_IDS - EXEMPT)
    assert not unknown, f"unknown matrix ids: {unknown}"
    for matrix_id, nodes in REGRESSION_ONLY.items():
        for node in nodes:
            file_name, function_name = node.split("::")
            tree = ast.parse((TESTS / file_name).read_text())
            names = {function.name for function in _live_tests(tree)}
            assert function_name in names, f"{matrix_id}: {node} is not a live test"
        held.setdefault(matrix_id, []).extend(nodes)
    missing = sorted(MATRIX_IDS - set(held))
    assert not missing, f"matrix ids with no live test: {missing}"
    assert not EXEMPT & set(held), "a process check is named by a test"


def test_no_cluster_test_file_imports_another() -> None:
    """HELPERS-MODULE (RI14): the cluster's test files share helpers only
    through tests/herd_round_deferrals_helpers.py.

    matrix: HRDS-HELPERS-MODULE
    """
    own = {name.removesuffix(".py") for name in CLUSTER_OWN_FILES}
    for name in CLUSTER_OWN_FILES:
        tree = ast.parse((TESTS / name).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                module = node.module.split(".")[-1]
                assert module not in own, f"{name} imports {node.module}"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[-1] not in own, f"{name} imports {alias.name}"


def test_no_strict_suite_names_goats_given_anyway_by_default() -> None:
    """HELPERS-STRICT (RI9): the suites repair 1 made strict hold no blanket
    'Vaccinated anyway' answer (a setdefault on every record, or every
    reviewed goat or batch animal named as given); each answer is made at a
    call that documents its reason (post_vaccine_answering, the reviewed
    set, or explicit ids checked against the refusal's reasons).

    matrix: HRDS-HELPERS-STRICT
    """
    blanket = (
        re.compile(r'setdefault\(\s*"vaccine_deferral_given_ids"'),
        re.compile(r'"vaccine_deferral_given_ids":\s*(reviewed|animal_ids|ids)\b'),
        re.compile(r"vaccine_deferral_given_ids=\[animal\[\"id\"\] for animal in"),
        re.compile(r'"vaccine_deferral_given_ids":\s*\[animal\["id"\] for animal in'),
    )
    for name in STRICT_SUITES:
        source = (TESTS / name).read_text()
        for pattern in blanket:
            assert not pattern.search(source), f"{name}: blanket given-anyway ({pattern.pattern})"


def test_the_contract_change_is_additive() -> None:
    """C1: the repair's contract change is additive: FitnessMarkSummaryOut
    gains can_void (boolean, default false), GET /api/health/fitness-marks
    lists FitnessMarkListOut, and the reasons, signs and kinds the rule
    returns stay strings. Verification round 3: HealthRoundTargetOut gains
    ended_elsewhere (an array of EndedElsewhereOut, default empty), and the
    exclusions route no longer answers OWED_ROUND_LISTS_HER_DETAIL.
    Verification round 5: the mark void, new against the baseline, publishes
    the Idempotency-Key it has always required as required.

    matrix: HRDS-C1
    """
    from app.main import app

    schema = app.openapi()
    components = schema["components"]["schemas"]
    summary = components["FitnessMarkSummaryOut"]["properties"]
    assert summary["can_void"] == {"type": "boolean", "title": "Can Void", "default": False}
    assert "can_void" not in components["FitnessMarkSummaryOut"].get("required", [])
    listing = schema["paths"]["/api/health/fitness-marks"]["get"]
    response = listing["responses"]["200"]["content"]["application/json"]["schema"]
    assert response == {"$ref": "#/components/schemas/FitnessMarkListOut"}
    assert set(schema["paths"]["/api/health/fitness-marks"]) >= {"get", "post"}
    deferral = components["VaccineDeferralOut"]["properties"]
    assert deferral["reason"]["type"] == "string"
    assert summary["signs"]["items"]["type"] == "string"
    target = components["HealthRoundTargetOut"]
    assert target["properties"]["ended_elsewhere"]["items"] == {
        "$ref": "#/components/schemas/EndedElsewhereOut"
    }
    assert "ended_elsewhere" not in target.get("required", [])
    ended = components["EndedElsewhereOut"]["properties"]
    assert ended["exclusion_kind"]["type"] == "string"
    assert ended["component"]["type"] == "string"
    import app.schemas.health as health_schemas

    assert not hasattr(health_schemas, "OWED_ROUND_LISTS_HER_DETAIL")
    void_key = [
        parameter
        for parameter in schema["paths"]["/api/health/fitness-marks/{mark_id}/void"]["post"][
            "parameters"
        ]
        if parameter["name"] == "Idempotency-Key"
    ]
    assert [parameter["required"] for parameter in void_key] == [True]


def test_the_census_reads_only_live_test_functions(tmp_path: Path) -> None:
    """The census reads markers only from live test_* functions: a skipped
    or xfail test, a helper and a test with a malformed id do not count."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import pytest\n\n"
        "def helper():\n    '''matrix: HRDS-M1'''\n\n"
        "@pytest.mark.skip\ndef test_skipped():\n    '''matrix: HRDS-M2'''\n\n"
        "@pytest.mark.xfail\ndef test_xfail():\n    '''matrix: HRDS-M3'''\n\n"
        "class TestGroup:\n    def test_in_class(self):\n        '''matrix: HRDS-M4'''\n\n"
        "def test_live():\n    '''matrix: HRDS-M5, HRDS-M6'''\n"
    )
    tree = ast.parse(sample.read_text())
    named = sorted(item for function in _live_tests(tree) for item in _named_ids(function))
    assert named == ["M4", "M5", "M6"]
