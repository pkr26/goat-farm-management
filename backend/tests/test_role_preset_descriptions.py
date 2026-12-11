"""Role preset descriptions must tell the truth about their permissions (ui-bug-01, UI-032).

The owner assigns roles from the preset descriptions: the Team page shows
them on every role card and in the Add-worker role picker. Before ui-bug-01
the Farm Manager text said "No payroll, simulations or team admin" while the
preset granted simulation.view (Planner, Simulation, Ops Simulation) and
finance.view (the ledger and P&L); the app has no payroll at all, and the
Accountant text spoke of "parlour duties", a dairy word on a meat-goat farm.
The owner's decisions 2 and 3 (UI audit, 25 Nov 2026; NIST SP 800-53 AC-5 and
AC-6, ISO/IEC 27001:2022 A.5.3, A.5.15 and A.5.18) took Plan and Money off
the Manager preset, and the texts were rewritten to match.

The guards (tests D1-D5 of the plan):

- no description uses a word for a feature this farm does not have;
- no description denies a capability its own preset holds (``CLAIMS``), and
  none claims one it lacks (``POSITIVE_CLAIMS``);
- every preset's (code, description, sorted permissions) is frozen below, so
  a permission change cannot ship without someone re-reading the text;
- every Farm Manager text the app writes comes from one rule,
  app.permissions.manager_description().

New app symbols are imported inside the tests, so on a tree without them each
test fails on its own instead of the module failing to collect.
"""

from __future__ import annotations

import ast
import itertools
import re
import subprocess

import pytest

from app.permissions import ROLE_PRESETS
from tests.conftest import BACKEND_DIR

# Words for features this goat-meat farm app does not have.
FOREIGN_WORDS = ("payroll", "parlour", "parlor", "milking")

# A negative claim in a description ("No money, planning or team admin")
# names capabilities the role must NOT hold. Each phrase maps to the
# permission-code prefixes it denies.
CLAIMS: dict[str, tuple[str, ...]] = {
    "planning": ("simulation.",),
    "simulation": ("simulation.",),
    "team admin": ("team.manage",),
    "money": ("finance.",),
    "finance": ("finance.",),
}

# A positive claim names capabilities the role MUST hold, all of them.
POSITIVE_CLAIMS: dict[str, tuple[str, ...]] = {
    "the whole team's duties": ("tasks.view_all",),
    "sees money and planning": ("finance.view", "simulation.view"),
}

# A negation opens a claim that runs to the end of its sentence or clause.
NEGATION = re.compile(r"\b(?:no|not|never|without)\b(?P<clause>[^.;]*)", re.IGNORECASE)

# The texts earlier releases seeded on the Farm Manager and the Accountant,
# frozen here and cross-checked against git history below.
OLD_GOAT = (
    "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
    "purchases and duties. No payroll, simulations or team admin."
)
OLD_MILK = (
    "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
    "milking, purchases and duties. No payroll, simulations or team admin."
)
OLD_DUTIES03 = (
    "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
    "purchases and duties, and sees the whole team's duties. No payroll, "
    "simulations or team admin."
)
OLD_ACCOUNTANT = "Records income and expenses and watches the P&L; no herd or parlour duties."
# (commit, preset code) whose seeded text each frozen literal is.
GIT_TEXTS: tuple[tuple[str, str, str], ...] = (
    ("896a6201", "MANAGER", OLD_GOAT),
    ("b85a879f", "MANAGER", OLD_MILK),
    ("32b21e41", "MANAGER", OLD_DUTIES03),
    ("32b21e41", "ACCOUNTANT", OLD_ACCOUNTANT),
)

AREAS = "Runs day-to-day operations: herd, breeding, health, feeding, purchases and duties"
TEAM_DUTIES = ", and sees the whole team's duties"
NEW_TEXT = f"{AREAS}{TEAM_DUTIES}. No money, planning or team admin."
NEW_NO_TEAM_DUTIES = f"{AREAS}. No money, planning or team admin."
GIVE_BACK_TEXT = f"{AREAS}{TEAM_DUTIES}. Also sees money and planning; no team admin."
GIVE_BACK_NO_TEAM_DUTIES = f"{AREAS}. Also sees money and planning; no team admin."
NEUTRAL_TEXT = f"{AREAS}{TEAM_DUTIES}."
NEUTRAL_NO_TEAM_DUTIES = f"{AREAS}."
NEW_ACCOUNTANT = "Records income and expenses and watches the P&L; no herd duties."

# The codes the Farm Manager text speaks of, beside the daily operations.
TEXT_CODES = (
    "finance.view",
    "finance.manage",
    "simulation.view",
    "simulation.manage",
    "team.manage",
    "tasks.view_all",
)


def denied_but_held(description: str, permissions: list[str] | set[str]) -> list[str]:
    """Every (phrase, permission) where the text denies what the role holds."""
    contradictions: list[str] = []
    for match in NEGATION.finditer(description):
        clause = match.group("clause").lower()
        for phrase, prefixes in CLAIMS.items():
            if phrase not in clause:
                continue
            held = sorted(code for code in permissions if code.startswith(prefixes))
            contradictions.extend(f"{phrase!r} denied but {code} held" for code in held)
    return contradictions


def claimed_but_missing(description: str, permissions: list[str] | set[str]) -> list[str]:
    """Every (phrase, permission) where the text claims what the role lacks."""
    text = description.lower()
    return [
        f"{phrase!r} claimed but {code} missing"
        for phrase, codes in POSITIVE_CLAIMS.items()
        if phrase in text
        for code in codes
        if code not in permissions
    ]


def foreign_words(description: str) -> list[str]:
    text = description.lower()
    return [word for word in FOREIGN_WORDS if word in text]


def untrue(description: str | None, permissions: list[str] | set[str]) -> list[str]:
    """Everything a role card would say that is not true of ``permissions``."""
    if description is None:
        return []
    return [
        *foreign_words(description),
        *denied_but_held(description, permissions),
        *claimed_but_missing(description, permissions),
    ]


def _preset(code: str) -> list[str]:
    return list(next(p for p in ROLE_PRESETS if p["code"] == code)["permissions"])


def combinations() -> list[set[str]]:
    """The 64 ways the text codes can sit on the daily-operations bundle."""
    base = set(_preset("MANAGER")) - {"tasks.view_all"}
    return [
        base | set(extra)
        for size in range(len(TEXT_CODES) + 1)
        for extra in itertools.combinations(TEXT_CODES, size)
    ]


# --------------------------------------------------------------------------
# D1-D3: the presets as they are seeded
# --------------------------------------------------------------------------


def test_no_preset_description_names_a_feature_the_farm_does_not_have() -> None:
    """D1 (spec test a): no 'payroll', 'parlour', 'parlor' or 'milking'."""
    from app.permissions import MANAGER_PRESET_TEXTS

    found = {
        preset["code"]: words
        for preset in ROLE_PRESETS
        if (words := foreign_words(preset["description"]))
    }
    assert found == {}
    assert [text for text in MANAGER_PRESET_TEXTS if foreign_words(text)] == []


def test_no_preset_description_denies_a_capability_its_preset_holds() -> None:
    """D2 (spec test b): fails on the pre-fix Manager, which denied 'simulations'
    while holding simulation.view."""
    failures = {
        preset["code"]: found
        for preset in ROLE_PRESETS
        if (found := denied_but_held(preset["description"], preset["permissions"]))
    }
    assert failures == {}


def test_no_preset_description_claims_a_capability_its_preset_lacks() -> None:
    """D3, the preset half."""
    failures = {
        preset["code"]: found
        for preset in ROLE_PRESETS
        if (found := claimed_but_missing(preset["description"], preset["permissions"]))
    }
    assert failures == {}


def test_the_claims_checkers_are_not_blind() -> None:
    """D3, the self-test: the old texts fail on the old bundle, and the new
    texts fail where they would lie."""
    from app.permissions import MANAGER_GIVE_BACK_DESCRIPTION, manager_description

    new_bundle = _preset("MANAGER")
    old_bundle = [*new_bundle, "finance.view", "simulation.view"]
    for old in (OLD_GOAT, OLD_MILK, OLD_DUTIES03):
        assert denied_but_held(old, old_bundle) == [
            "'simulation' denied but simulation.view held"
        ], old
    new_text = manager_description(new_bundle)
    assert new_text == NEW_TEXT
    assert denied_but_held(new_text, ["finance.view"]) == ["'money' denied but finance.view held"]
    assert denied_but_held(new_text, ["team.manage"]) == [
        "'team admin' denied but team.manage held"
    ]
    assert claimed_but_missing(MANAGER_GIVE_BACK_DESCRIPTION, new_bundle) == [
        "'sees money and planning' claimed but finance.view missing",
        "'sees money and planning' claimed but simulation.view missing",
    ]
    assert claimed_but_missing(NEW_TEXT, set(new_bundle) - {"tasks.view_all"}) == [
        '"the whole team\'s duties" claimed but tasks.view_all missing'
    ]


# --------------------------------------------------------------------------
# D4: the snapshot
# --------------------------------------------------------------------------

# Frozen (code, description, sorted permissions) for every preset; see the
# docstring of the test below before editing it.
PRESET_SNAPSHOT: list[tuple[str, str, list[str]]] = [
    (
        "MANAGER",
        NEW_TEXT,
        [
            "animals.create",
            "animals.move",
            "animals.status",
            "animals.view",
            "animals.weight",
            "breeding.manage",
            "breeding.view",
            "buckets.view",
            "dashboard.view",
            "feeding.manage",
            "feeding.rations",
            "feeding.view",
            "health.manage",
            "health.view",
            "kidding.manage",
            "kidding.view",
            "purchases.manage",
            "purchases.view",
            "reports.view",
            "tasks.complete",
            "tasks.create",
            "tasks.verify",
            "tasks.view",
            "tasks.view_all",
        ],
    ),
    (
        "MOVER",
        "Moves animals between buckets; completes bucket-move duties and records "
        "weights on weigh days.",
        [
            "animals.move",
            "animals.view",
            "animals.weight",
            "buckets.view",
            "dashboard.view",
            "tasks.complete",
            "tasks.view",
        ],
    ),
    (
        "VET",
        "Examines animals, records health events, ultrasounds, vaccinations and "
        "kiddings, and runs the quarantine health protocol for purchase batches.",
        [
            "animals.view",
            "animals.weight",
            "breeding.manage",
            "breeding.view",
            "buckets.view",
            "dashboard.view",
            "health.manage",
            "health.view",
            "kidding.manage",
            "kidding.view",
            "purchases.view",
            "tasks.complete",
            "tasks.view",
        ],
    ),
    (
        "BUYER",
        "Buys new stock, creates purchase batches and runs the 45-day "
        "quarantine intake with the vet.",
        [
            "animals.create",
            "animals.view",
            "buckets.view",
            "dashboard.view",
            "health.view",
            "purchases.manage",
            "purchases.view",
            "tasks.complete",
            "tasks.view",
        ],
    ),
    (
        "FEEDER",
        "Runs the 3-shift feeding plan, records dispensing and feed mixing.",
        [
            "buckets.view",
            "dashboard.view",
            "feeding.manage",
            "feeding.view",
            "tasks.complete",
            "tasks.view",
        ],
    ),
    (
        "CLEANER",
        "Performs cleaning duties and marks them done.",
        ["dashboard.view", "tasks.complete", "tasks.view"],
    ),
    (
        "CLEANER_MANAGER",
        "Verifies cleaning duties done by cleaners; rejects sloppy work.",
        ["dashboard.view", "tasks.complete", "tasks.verify", "tasks.view"],
    ),
    (
        "ACCOUNTANT",
        NEW_ACCOUNTANT,
        [
            "animals.view",
            "dashboard.view",
            "finance.manage",
            "finance.view",
            "reports.view",
            "tasks.complete",
            "tasks.view",
        ],
    ),
    (
        "VIEWER",
        "Read-only access across the farm for investors, consultants and lenders.",
        [
            "animals.view",
            "breeding.view",
            "buckets.view",
            "dashboard.view",
            "feeding.view",
            "finance.view",
            "health.view",
            "kidding.view",
            "purchases.view",
            "reports.view",
            "simulation.view",
            "tasks.view",
        ],
    ),
]


def test_preset_texts_and_bundles_match_the_reviewed_snapshot() -> None:
    """D4 (spec test c): a preset's permissions cannot change without its text being re-read.

    A failure here means a preset's text or bundle changed. Re-read the
    description against the new bundle, fix whichever is wrong, and update
    PRESET_SNAPSHOT in the same change; keep the CLAIMS and POSITIVE_CLAIMS
    tests above green. Earlier clusters did exactly that: ui-bug-03
    (feeding.rations split off feeding.manage) and duties-03 (tasks.view_all
    for the Farm Manager, whose text then says "sees the whole team's
    duties"). The Farm Manager text is manager_description() of the bundle.

    seed_default_roles never rewrites a stored preset, so a later cluster also
    ships the data migration existing farms need. If that migration changes
    stored roles, it records each change in role_preset_changes under its own
    revision id (and its own notice_kind if it asks the owner anything),
    inverts only its own records on downgrade, and never derives a decision
    from security_events ledger events (ui-bug-01's lesson).
    """
    current = [
        (preset["code"], preset["description"], sorted(preset["permissions"]))
        for preset in ROLE_PRESETS
    ]
    assert current == PRESET_SNAPSHOT


# --------------------------------------------------------------------------
# D5: one text rule
# --------------------------------------------------------------------------


def test_every_farm_manager_text_comes_from_one_rule() -> None:
    from app.permissions import (
        MANAGER_GIVE_BACK_DESCRIPTION,
        MANAGER_GIVE_BACK_PERMISSIONS,
        MANAGER_PRESET_TEXTS,
        manager_description,
    )

    manager = _preset("MANAGER")
    assert next(p for p in ROLE_PRESETS if p["code"] == "MANAGER")["description"] == (
        manager_description(manager)
    )
    assert MANAGER_GIVE_BACK_PERMISSIONS == ("finance.view", "simulation.view")
    assert (
        manager_description([*manager, *MANAGER_GIVE_BACK_PERMISSIONS])
        == MANAGER_GIVE_BACK_DESCRIPTION
    )
    assert MANAGER_GIVE_BACK_DESCRIPTION == GIVE_BACK_TEXT
    six = {
        NEW_TEXT,
        NEW_NO_TEAM_DUTIES,
        GIVE_BACK_TEXT,
        GIVE_BACK_NO_TEAM_DUTIES,
        NEUTRAL_TEXT,
        NEUTRAL_NO_TEAM_DUTIES,
    }
    assert set(MANAGER_PRESET_TEXTS) == six
    assert len(six) == 6
    assert all(len(text) <= 255 for text in six)  # roles.description is String(255)
    produced = {manager_description(held) for held in combinations()}
    assert produced == six


@pytest.mark.parametrize("held", combinations(), ids=lambda held: "+".join(sorted(held))[-60:])
def test_the_composed_text_is_true_of_every_combination(held: set[str]) -> None:
    from app.permissions import manager_description

    text = manager_description(held)
    assert untrue(text, held) == []
    # And it picks the most informative clause that is true.
    money_or_plan = {c for c in held if c.startswith(("finance.", "simulation."))}
    if not money_or_plan and "team.manage" not in held:
        assert text.endswith("No money, planning or team admin.")
    elif {"finance.view", "simulation.view"} <= held and "team.manage" not in held:
        assert text.endswith("Also sees money and planning; no team admin.")
    else:
        assert text.endswith("duties.")
    assert ("whole team's duties" in text) == ("tasks.view_all" in held)


def test_retired_codes_never_change_the_text() -> None:
    from app.permissions import manager_description

    for held in combinations()[:8]:
        assert manager_description([*held, "milk.view", "milk.manage", "milk.quality"]) == (
            manager_description(held)
        )


def _seeded_text(commit: str, code: str) -> str:
    """The description ROLE_PRESETS seeded for ``code`` at ``commit``."""
    present = subprocess.run(
        ["git", "cat-file", "-e", f"{commit}^{{commit}}"],
        cwd=BACKEND_DIR,
        capture_output=True,
        check=False,
    )
    if present.returncode != 0:
        pytest.skip(f"git history without {commit}")
    source = subprocess.run(
        ["git", "show", f"{commit}:backend/app/permissions.py"],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    for node in ast.walk(ast.parse(source)):
        target: ast.expr | None = node.target if isinstance(node, ast.AnnAssign) else None
        if isinstance(node, ast.Assign):
            target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == "ROLE_PRESETS":
            assert isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None
            assert isinstance(node.value, ast.List)
            for element in node.value.elts:
                assert isinstance(element, ast.Dict)
                fields = {
                    key.value: value
                    for key, value in zip(element.keys, element.values, strict=True)
                    if isinstance(key, ast.Constant)
                }
                code_node = fields.get("code")
                if isinstance(code_node, ast.Constant) and code_node.value == code:
                    value = ast.literal_eval(fields["description"])
                    assert isinstance(value, str)
                    return value
    raise AssertionError(f"no {code} preset at {commit}")


@pytest.mark.parametrize(("commit", "code", "frozen"), GIT_TEXTS)
def test_the_frozen_old_texts_are_the_seeded_ones(commit: str, code: str, frozen: str) -> None:
    assert _seeded_text(commit, code) == frozen


def test_the_app_recognises_every_text_it_ever_wrote_and_never_writes_a_legacy_one() -> None:
    from app.permissions import (
        LEGACY_MANAGER_TEXTS,
        MANAGER_APP_TEXTS,
        MANAGER_PRESET_TEXTS,
        manager_description,
    )

    assert {OLD_GOAT, OLD_MILK, OLD_DUTIES03} == LEGACY_MANAGER_TEXTS
    assert MANAGER_APP_TEXTS == MANAGER_PRESET_TEXTS | LEGACY_MANAGER_TEXTS
    assert len(MANAGER_APP_TEXTS) == 9
    assert not {manager_description(held) for held in combinations()} & LEGACY_MANAGER_TEXTS


def test_the_save_normaliser_rewrites_only_the_apps_own_texts() -> None:
    from app.permissions import (
        MANAGER_APP_TEXTS,
        manager_description,
        normalise_manager_description,
    )

    for held in combinations():
        for text in MANAGER_APP_TEXTS:
            assert normalise_manager_description(text, held) == manager_description(held)
        for own in ("Our supervisor", "Runs the sheds. No money.", "", None):
            assert normalise_manager_description(own, held) == own
