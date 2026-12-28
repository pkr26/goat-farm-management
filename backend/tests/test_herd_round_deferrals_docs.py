"""herd-round-deferrals-and-spacing: the documents say what the one deferral
rule does (R16, R17, R28).

* the field guide holds the crew's procedure P1 'Before you vaccinate' word
  for word as the health page shows it (frontend en catalog), and it is the
  only list of the reasons; P2 (the owed list), P3 (the vet review) and P4
  (a pregnant doe in quarantine) point to it;
* the old texts the rule replaced are gone from every page;
* the domain model, the data-retention page, the Bakrid guard and the gap
  report say how the rows, the owed rounds and the exclusion kinds behave.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.models.enums import DeferralReason, ExclusionKind
from app.services.cadence import CADENCE_HERD_ROUND_KEYS
from app.services.health import OWED_DOSE_SESSION_ROUND_KEY

REPO = Path(__file__).resolve().parents[2]
DOCS = REPO / "docs"
GUIDE = DOCS / "field-workflows.md"
EN = REPO / "frontend" / "src" / "lib" / "i18n" / "en.ts"

# dated-repeats-and-young-stock-guards re-baseline: the kids' second-dose
# season (JUVENILE_SECOND_DOSE_SEASON) is a ninth bullet, before the last one.
REASON_BULLETS = (
    "diseaseHold",
    "mayBeInKid",
    "nearKidding",
    "earlyPregnancy",
    "bakridLot",
    "spacing",
    # quarantine-v2 re-baseline: the quarantine drench spacing and the
    # release day (R11, R32).
    "quarantineDrench",
    "releasedToday",
    "marketReady",
    "secondDoseSeason",
    "notFit",
)


def squash(text: str) -> str:
    return " ".join(text.split())


def en(key: str) -> str:
    source = EN.read_text(encoding="utf-8")
    match = re.search(rf'^  "{re.escape(key)}":\s*\n?\s*"((?:[^"\\]|\\.)*)"', source, re.M)
    assert match is not None, key
    value: str = json.loads(f'"{match.group(1)}"')
    return value


def section(text: str, heading: str) -> str:
    assert f"\n{heading}\n" in text, heading
    return text.split(f"\n{heading}\n", 1)[1].split("\n## ", 1)[0]


def test_the_field_guide_holds_before_you_vaccinate_word_for_word() -> None:
    """Approved test matrix scenario.

    matrix: HRDS-D2
    """
    p1 = section(GUIDE.read_text(encoding="utf-8"), "## Before you vaccinate")
    items = [line for line in p1.splitlines() if re.match(r"^(\d\.|   -) ", line)]
    expected = [f"1. {en('health.vaxGuide.step1')}"]
    expected += [f"   - {en(f'health.vaxGuide.reason.{key}')}" for key in REASON_BULLETS]
    expected += [f"{number}. {en(f'health.vaxGuide.step{number}')}" for number in (2, 3, 4)]
    expected += [
        f"   - {en(f'health.vaxGuide.step4{part}')}" for part in ("Drench", "Fever", "Other")
    ]
    # herd-vaccines-01-cadence re-baseline (pa-23 part 1): eight steps in the
    # order of work, step 5 with its seven handling bullets.
    expected += [f"5. {en('health.vaxGuide.step5')}"]
    expected += [
        f"   - {en(f'health.vaxGuide.step5{part}')}"
        for part in ("Cold", "Live", "Needle", "Site", "Dose", "Sharps", "NeedleStick")
    ]
    expected += [f"{number}. {en(f'health.vaxGuide.step{number}')}" for number in (6, 7, 8)]
    assert items == expected
    # One bullet per crew-facing reason group: each persisted reason has one
    # (the frontend's REASON_BULLET maps them, vaccine-deferrals.test.ts).
    assert len(REASON_BULLETS) == 11 and len(DeferralReason) == 15  # quarantine-v2: two new


def test_p2_p3_and_p4_point_to_before_you_vaccinate() -> None:
    """Approved test matrix scenario.

    matrix: HRDS-D2
    """
    guide = GUIDE.read_text(encoding="utf-8")
    for heading in (
        "## Working an Owed doses list",
        "## When the vet is asked to examine a goat",
        "## A pregnant doe in quarantine",
    ):
        assert "](#before-you-vaccinate)" in section(guide, heading), heading
    owed = squash(section(guide, "## Working an Owed doses list"))
    assert "Nobody can be added to it." in owed
    assert "In February, June, August and October" in owed
    p4 = squash(section(guide, "## A pregnant doe in quarantine"))
    assert "A batch duty doses only the goats its review lists." in p4
    assert '"Left out today"' in p4
    # The go-live step the rule needs.
    going_live = squash(section(guide, "## Going live with health records"))
    assert "Record each adult doe's last kidding, service or scan." in going_live


def test_the_old_texts_are_gone_from_every_page() -> None:
    """Approved test matrix scenario.

    matrix: HRDS-D3
    """
    for page in sorted(DOCS.glob("*.md")):
        flat = squash(page.read_text(encoding="utf-8"))
        for phrase in (
            "excluded with a reason and comes back in next month's round",
            "ask the vet before this live vaccine",
            "always vaccinate at a government camp or in an outbreak",
            "Always vaccinate at a government camp or in an outbreak",
            "A batch duty is recorded for every goat it lists",
            "No animal is left out for early pregnancy",
            "No round or duty leaves out a doe that may be pregnant",
            "in_vaccine_quiet_period",
        ):
            assert phrase not in flat, (page.name, phrase)
    guide = squash(GUIDE.read_text(encoding="utf-8"))
    assert (
        "At a government camp, the goats the app lists are vaccinated without waiting. Never "
        "vaccinate a sick goat, or its pen while a disease hold is open; vaccinate other pens "
        "only if the AHD vet agrees."
    ) in guide
    # The en strings say the same camp sentence (R28).
    for key in (
        "health.form.drenchGapVaccineWarning",
        "health.form.drenchGapVaccineWarningOne",
        "health.form.drenchGapAnimalDrench",
        "health.form.drenchGapAnimalDrenchNoProduct",
    ):
        assert en(key).endswith(
            "Only a warning: at a government camp, the goats the app lists are vaccinated "
            "without waiting. Never vaccinate a sick goat, or its pen while a disease hold is "
            "open; vaccinate other pens only if the AHD vet agrees."
        ), key


def test_the_domain_model_and_retention_say_how_rows_and_owed_rounds_behave() -> None:
    """Approved test matrix scenario.

    matrix: HRDS-D3
    """
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    assert "## Vaccine deferrals and owed doses" in (DOCS / "domain.md").read_text()
    for phrase in (
        "completion requires, for every required animal/component, coverage, a deferral",
        "the round closes when every target has every programme, a deferral or an attributed "
        "exclusion",
        "an exclusion of kind OTHER, the repair's and the round panel's default, leaves the "
        "dose owed",
        "is listed, and a deferral row leaves her out from the day her quiet period starts",
    ):
        assert phrase in domain, phrase
    for kind in ExclusionKind:
        assert kind.value in domain, kind
    assert OWED_DOSE_SESSION_ROUND_KEY in CADENCE_HERD_ROUND_KEYS
    retention = squash((DOCS / "data-retention.md").read_text(encoding="utf-8"))
    assert f"`{OWED_DOSE_SESSION_ROUND_KEY}`" in retention
    assert "a mark recorded with no duty (a one-goat form) stays with the animal" in retention
    for kind in ExclusionKind:
        assert kind.value in retention, kind


def test_the_guard_and_the_gap_report_name_what_this_cluster_built() -> None:
    """Approved test matrix scenario.

    matrix: HRDS-D3
    """
    guard = squash((REPO / "backend" / "app" / "services" / "bakrid_guard.py").read_text())
    assert "Since herd-round-deferrals-and-spacing every vaccine list reads it" in guard
    assert "belongs to tst-scores" in guard
    report = squash((REPO / "backend" / "scripts" / "report_vaccination_gaps.py").read_text())
    assert "the farm's next owed-dose round (the 1st or the 15th" in report


def test_the_docs_state_the_sale_males_fmd_hold_as_built() -> None:
    """D-MARKET-DOCS (R17): the deferrals table's MARKET_READY_FMD row is the
    rule's docs_owed_from; CAL-FMD names fmd_sale_stock_clause and says a
    weigh-in dip or a withdrawal does not end the hold unless the withdrawal
    rules out a sale within 60 days; CAL-BAKRID says the same; domain.md
    describes the first-list hold. The code references resolve.

    matrix: HRDS-D-MARKET-DOCS
    """
    from app.models import DeferralReason
    from app.services import dashboard, vaccine_deferrals

    signoff = squash((DOCS / "clinical-signoff.md").read_text(encoding="utf-8"))
    (market,) = [
        rule
        for rule in vaccine_deferrals.DEFERRAL_RULES
        if rule.reason == DeferralReason.MARKET_READY_FMD
    ]
    assert (
        f"| `MARKET_READY_FMD` | {market.docs_vaccines} | {market.docs_lists} | "
        f"{market.docs_owed_from} |"
    ) in signoff
    assert "60 days after the first list since his last FMD dose that left him out" in (
        market.docs_owed_from
    )
    for phrase in (
        "a male ready for sale (`fmd_sale_stock_clause` in `backend/app/services/dashboard.py`: "
        "MALE_KIDS, 8 months or older, 24 kg or more, not kept as a sire)",
        "A weigh-in under 24 kg or a withdrawal does not end the sale male's hold, unless the "
        "withdrawal runs 59 or more days past the day, so no sale can fall within the 60 days.",
        "a weigh-in dip or a withdrawal does not end that hold, unless the withdrawal rules out "
        "any sale within the 60 days.",
    ):
        assert squash(phrase) in signoff, phrase
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    for phrase in (
        "gets no FMD for 60 days after the first list since his last FMD dose that left him out",
        "A weigh-in under 24 kg or a withdrawal does not end it, unless the withdrawal still "
        "runs 59 or more days past the day",
        "`GET /api/health/fitness-marks`",
    ):
        assert squash(phrase) in domain, phrase
    assert callable(dashboard.fmd_sale_stock_clause)
    assert callable(vaccine_deferrals.in_sale_stream)
    assert callable(vaccine_deferrals.held_until)


def _numbered_steps(body: str) -> list[str]:
    """A section's numbered steps ('1. ...' and its indented continuation
    lines, up to a blank line or the next step), whitespace squashed."""
    steps: list[str] = []
    current: list[str] | None = None
    for line in body.splitlines():
        if re.match(r"^\d\. ", line):
            if current is not None:
                steps.append(squash(" ".join(current)))
            current = [line]
        elif current is not None and line.startswith("   ") and line.strip():
            current.append(line)
        elif current is not None:
            steps.append(squash(" ".join(current)))
            current = None
    if current is not None:
        steps.append(squash(" ".join(current)))
    return steps


def test_the_crew_procedures_p2_p3_and_p4_are_written_as_approved() -> None:
    """D-CREW-PROCEDURES (verification round 2): the approved crew procedures
    are written in the field guide as approved (D14, R16), their only
    surface besides the titles and the round panel. P2, 'Working an Owed
    doses list': the session days, PPR and goat pox in one handling on
    opposite sides of the neck, the ending kinds (which end every dose of
    those vaccines she was owed, from any list, and, recorded on whichever
    list, stop every other open list asking her for those vaccines while its
    other vaccines stay asked: RI12 as revised in verification round 3,
    which replaced 'record it on the owed list: the app refuses it on any
    other'), putting a list off by leaving it open and what a skip
    does on each kind of list (a skipped owed list keeps its goats owed; any
    other skipped round owes none of the doses it left out), and the
    quarantine pen worked last with its own boots and tools. P3, the vet
    review, and P4, the quarantine dose days, step by step; P4's mark
    durations are the rule's. None of the three holds a reason list.

    matrix: HRDS-D-CREW-PROCEDURES, HRDS-D2
    """
    from app.services.vaccine_deferrals import BATCH_FEVER_RECHECK_DAYS, FITNESS_RECHECK_MIN_DAYS

    guide = GUIDE.read_text(encoding="utf-8")
    p2 = _numbered_steps(section(guide, "## Working an Owed doses list"))
    p3 = _numbered_steps(section(guide, "## When the vet is asked to examine a goat"))
    p4 = _numbered_steps(section(guide, "## A pregnant doe in quarantine"))
    # quarantine-v2 re-baseline: P4 gains the catch-ups and the drench and
    # release-day facts (five facts).
    assert [len(p2), len(p3), len(p4)] == [5, 4, 5], (p2, p3, p4)
    approved_p2 = (
        (
            "1. Open it from its duty on the 1st or 15th, or on the Bakrid catch-up day.",
            "In February, June, August and October, owed PPR, goat pox, FMD, HS and CCPP "
            "doses come on the 15th, after the worm check's drench",
        ),
        # herd-vaccines-01-cadence re-baseline (pa-23 part 1): P1 has eight
        # steps, and its step 5 holds the one wording of the injection sites.
        ("2. Work it with [Before you vaccinate](#before-you-vaccinate), steps 2 to 7.",),
        (
            '3. To stop asking for one goat\'s owed dose, leave her out with "Not eligible" '
            '(the vet\'s decision, or too young) or, for the owner only, "No dose owed", on '
            "whichever list you are working.",
            "Either one ends every dose of that list's vaccines she was owed until that day, "
            "whichever list left her out, and every other open list that asks her for one of "
            "those vaccines stops asking her for it",
            "its other vaccines are still asked.",
            "Leaving her out for any other reason keeps her dose owed, and she is listed "
            "again at the next 1st or 15th.",
        ),
        (
            "4. To put off a whole list (no vaccine in stock, a disease on the farm), leave "
            "it open.",
            'Skipping an "Owed doses" list keeps its goats owed: they are listed again at '
            "the next 1st or 15th.",
            "Skipping any other vaccine round means the herd does not get that dose this "
            "time, so the goats it left out are not asked again for it.",
        ),
        (
            "5. A goat in the quarantine pen (a kid born there) is worked last, with that "
            "pen's own boots and tools.",
        ),
    )
    approved_p3 = (
        ("1. Examine the goat that failed the vaccination check twice.",),
        (
            f'2. Use the duty\'s "{en("tasks.recordTreatment")}" link, which opens her own record',
            "so the withdrawal is set. Or keep her waiting, or mark her a cull candidate.",
        ),
        (
            '3. Her owed vaccines stay on the "Owed doses" lists until she is fit',
            "or until they are stopped as in [Working an Owed doses "
            "list](#working-an-owed-doses-list) step 3.",
        ),
        ("4. Tap Done.",),
    )
    approved_p4 = (
        (
            "1. The duty closes when the listed goats are recorded, even when the app left "
            "some out, and the batch release still runs. A goat under a disease hold is left "
            "out, and the release waits for her clearance.",
        ),
        (
            "2. A goat left out of a quarantine dose gets it on a catch-up list for the batch "
            "on a later handling day (day 11, 18, 25, 30, 32, 39 or 53, then every 7 days)",
            "A goat left out for a pregnancy rule, her quiet period or the Bakrid lot gets no "
            'catch-up: her dose is owed after her release, on the herd\'s "Owed doses" lists',
        ),
        (
            "3. A fever or illness mark on a quarantine dose day lasts 1 week, so she is "
            "checked again at the next handling day; any other sign lasts 2 weeks, then 1 "
            "week after each later failed check on a live vaccine (days 11 → 25 → 32 → 39).",
        ),
        (
            "4. No vaccine but ET + TT while a goat's quarantine drench is owed, nor within a "
            "week before or after it; no vaccine on the day she leaves quarantine.",
        ),
        (
            "5. A goat still in the quarantine pen is worked last, with that pen's own boots "
            "and tools.",
        ),
    )
    for name, steps, approved in (
        ("P2", p2, approved_p2),
        ("P3", p3, approved_p3),
        ("P4", p4, approved_p4),
    ):
        for number, (step, phrases) in enumerate(zip(steps, approved, strict=True), start=1):
            assert step.startswith(phrases[0]), (name, number, step)
            for phrase in phrases[1:]:
                assert phrase in step, (name, number, phrase)
    # P4's durations are the rule's (a fever or illness on a batch list, any
    # other sign).
    assert (BATCH_FEVER_RECHECK_DAYS, FITNESS_RECHECK_MIN_DAYS) == (7, 14)
    # No reason list outside P1: none of P1's step-1 bullets is repeated.
    for heading in (
        "## Working an Owed doses list",
        "## When the vet is asked to examine a goat",
        "## A pregnant doe in quarantine",
    ):
        flat = squash(section(guide, heading))
        for key in REASON_BULLETS:
            assert en(f"health.vaxGuide.reason.{key}") not in flat, (heading, key)
