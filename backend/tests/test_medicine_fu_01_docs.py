"""medicine-fu-01 (T48): the text ties of the new crew procedures.

The numbers the recheck procedure (P8), the tick count (P5 step 5), the duty
texts and the reserve antibiotic step (P2 step 3) say are the reference's
constants; the labels a step quotes are the form's own, in English and
Telugu; the Bakrid caution's clauses are P2 step 13's; the tick question's
hint is P5 step 5 itself; and no caution, procedure or duty title says
'pyrethroids only' once the farm's tick drug may have moved on (the base
external-parasite title, the pyrethroid state's, keeps its wording).
"""

import json
import re
from pathlib import Path

from app.models import medicine_reference as ref

REPO = Path(__file__).resolve().parents[2]
I18N = REPO / "frontend" / "src" / "lib" / "i18n"
PANEL = REPO / "frontend" / "src" / "components" / "medicine-panel.tsx"


def catalog(language: str) -> dict[str, str]:
    text = (I18N / f"{language}.ts").read_text(encoding="utf-8")
    return {
        json.loads(key): json.loads(value)
        for key, value in re.findall(r'^\s*("[^"]+"):\s*\n?\s*(".*?"),\s*$', text, re.M)
    }


EN = catalog("en")
TE = catalog("te")


def test_the_numbers_are_the_references() -> None:
    assert (ref.TICK_RECHECK_FROM_DAYS, ref.TICK_RECHECK_TO_DAYS) == (5, 7)
    assert ref.ACARICIDE_MIN_EFFICACY_PERCENT == 90
    assert ref.TICK_CHECK_MIN_TICKS_BEFORE == 20
    assert ref.TICK_CHECK_GOATS == 5
    assert ref.RESERVE_BAKRID_WINDOW_DAYS == 6 * 7
    window = f"{ref.TICK_RECHECK_FROM_DAYS} to {ref.TICK_RECHECK_TO_DAYS} days"
    goats = f"the {ref.TICK_CHECK_GOATS} goats"
    assert window in EN["tickCheck.procedure.step1"]
    assert goats in EN["tickCheck.procedure.step1"]
    assert window in EN["health.medicine.acaricide.step11"]
    assert window in EN["tickCheck.description"]
    assert f"pick {goats} with the most ticks" in EN["health.medicine.acaricide.step5"]
    tenth = 100 - ref.ACARICIDE_MIN_EFFICACY_PERCENT
    assert f"at least {100 // tenth - 1} in {100 // tenth}" in EN["tickCheck.procedure.step5"]
    assert (
        f"at least {ref.TICK_CHECK_MIN_TICKS_BEFORE} counted before"
        in EN["tickCheck.procedure.step5"]
    )
    assert f"{100 // tenth - 1} in {100 // tenth}" in EN["tickCheck.confirmBody"]
    assert goats in EN["taskGen.tick_recheck_uncounted"]
    assert f"note {ref.TICK_CHECK_GOATS} goats' ear tags" in EN["tasks.recordTreatmentHintTicks"]
    weeks = ref.RESERVE_BAKRID_WINDOW_DAYS // 7
    assert f"within {weeks} weeks of Bakrid" in EN["health.medicine.procedure.step3"]
    assert f"within {weeks} weeks of Bakrid" in EN["health.medicine.cultureOnly.BAKRID_LOT"]
    assert f"{weeks} వారాల" in TE["health.medicine.procedure.step3"]
    # The Telugu says the same numbers.
    assert "5 నుంచి 7 రోజుల" in TE["tickCheck.procedure.step1"]
    assert "10 లో 9" in TE["tickCheck.procedure.step5"]
    assert "కనీసం 20" in TE["tickCheck.procedure.step5"]


def test_the_quoted_labels_are_the_forms() -> None:
    for language, texts in (("en", EN), ("te", TE)):
        step2 = texts["health.medicine.procedure.step2"]
        for label in (
            "health.form.vetLabel",
            "health.medicine.prescriptionRef",
            "health.form.diseaseTargetLabel",
            "health.form.doseLabel",
        ):
            assert f"'{texts[label]}'" in step2, (language, label)
        assert (
            f"'{texts['health.medicine.prescriptionMissing']}'"
            in texts["health.medicine.procedure.step3"]
        ), language
        hold = texts["health.medicine.holdUntil"]
        quoted = hold.replace("{date}", "").strip() if language == "en" else "ఈ తేదీ వరకు అమ్మవద్దు"
        assert f"'{quoted}'" in texts["health.medicine.procedure.step11"], language
        assert (
            f"'{texts['health.medicine.tick.answer.TEST_DIP']}'"
            in texts["health.medicine.acaricide.step4"]
        ), language
        assert (
            f"'{texts['health.medicine.authority']}'" in texts["health.medicine.procedure.step10"]
        ), language
        assert (
            f"'{texts['health.medicine.prohibitedGiven']}'"
            in texts["health.medicine.prohibited.step3"]
        ), language


def test_the_bakrid_clauses_are_p2_step_13s() -> None:
    step13 = EN["health.medicine.procedure.step13"]
    antibiotic = EN["health.medicine.caution.bakridAntibiotic"]
    for clause in (
        "first-line antibiotic for the illness, as the vet prescribed",
        "never a reserve antibiotic",
    ):
        assert clause in step13, clause
        assert clause in antibiotic, clause
    assert "shorter hold" not in antibiotic
    assert "shorter hold" in EN["health.medicine.caution.bakridDrench"]
    assert "shorter hold" in step13
    assert "shorter hold" not in EN["health.medicine.caution.bakridWithdrawal"]


def test_the_tick_count_hint_is_p5_step_5() -> None:
    panel = PANEL.read_text(encoding="utf-8")
    hint = re.search(r'data-testid="medicine-tick-hint">\s*\{t\("([^"]+)"\)\}', panel, re.S)
    assert hint is not None
    assert hint.group(1) == "health.medicine.acaricide.step5"
    prescription = re.search(
        r'data-testid="medicine-prescription-hint">\s*\{t\("([^"]+)"\)\}', panel, re.S
    )
    assert prescription is not None and prescription.group(1) == "health.medicine.procedure.step2"
    reserve = re.search(r'data-testid="medicine-reserve-hint">\s*\{t\("([^"]+)"\)\}', panel, re.S)
    assert reserve is not None and reserve.group(1) == "health.medicine.procedure.step3"


def test_nothing_but_the_base_check_title_says_pyrethroids_only() -> None:
    families = (
        "health.medicine.caution.",
        "health.medicine.procedure.",
        "health.medicine.acaricide.",
        "taskGen.",
    )
    saying = sorted(
        key
        for key, value in EN.items()
        if key.startswith(families) and re.search(r"pyrethroids? only", value, re.I)
    )
    assert saying == ["taskGen.ectoparasite_check_round"], saying


def test_d1_the_domain_paragraph_states_how_a_batchs_tick_duties_stand() -> None:
    """medicine-fu-01 repair: a batch's tick duties are not protocol duties
    (the mechanism, not a husbandry rule: whether ticks hold a release is
    the quarantine protocol's own rule), and a failure re-treats the batch
    goats where they are. The paragraph is hard-wrapped, so whitespace is
    squashed before matching."""
    domain = (REPO / "docs" / "domain.md").read_text(encoding="utf-8")
    paragraph = " ".join(
        domain.split("### Medicines and withdrawals\n", 1)[1].split("\n### ", 1)[0].split()
    )
    assert "are not duties of its quarantine protocol" in paragraph
    assert "whether ticks hold a batch's release is the quarantine protocol's own rule" in (
        paragraph
    )
    assert "the pens they are in once they have left it" in paragraph
    assert "is done on the pens its goats went to" in paragraph
    assert "never hold the batch's release" not in paragraph
