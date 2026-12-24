"""medicine-register: each crew procedure is written once and repeated word for
word (test matrix T49-T51, T71, T76).

The procedures are English catalog strings (frontend/src/lib/i18n/en.ts): the
record form's medicine panel (P2-P6), the Medicines page (P1) and the status
dialog (P7). docs/field-workflows.md repeats them word for word: P1-P4, P6 and
P7 in its 'Medicines and meat withdrawals' section, P5 as the External
parasites bullet. The drug sentence of the worm-check bullet is
health.wormCheck.drugs' sentence, which is also P2 step 8.

medicine-fu-01: P2 has 13 steps (the vet's prescription, a reserve
antibiotic's justification, the spray mark), P4's last two are revised, P5
has 11 (the tick count before a pen is treated, the label's fresh mix, the
recheck) and the tick recheck (P8, tickCheck.procedure, 5 steps) is a list of
its own in 'Medicines and meat withdrawals'. No catalog key goes past a
procedure's count.
"""

import json
import re
from pathlib import Path

from app.models import medicine_reference as ref

REPO = Path(__file__).resolve().parents[2]
EN_TS = REPO / "frontend" / "src" / "lib" / "i18n" / "en.ts"
GUIDE = REPO / "docs" / "field-workflows.md"
DOMAIN = REPO / "docs" / "domain.md"


def en(key: str) -> str:
    text = EN_TS.read_text(encoding="utf-8")
    match = re.search(rf'^\s*{re.escape(json.dumps(key))}:\s*\n?\s*(".*?"),\s*$', text, re.M)
    assert match is not None, key
    value: str = json.loads(match.group(1))
    return value


def steps(prefix: str, count: int) -> list[str]:
    return [en(f"{prefix}.step{index}") for index in range(1, count + 1)]


def squash(text: str) -> str:
    return " ".join(text.split())


def guide() -> str:
    return squash(GUIDE.read_text(encoding="utf-8"))


def section(heading: str) -> str:
    text = GUIDE.read_text(encoding="utf-8")
    assert f"\n## {heading}\n" in text, heading
    return squash(text.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0])


def bullet(lead: str) -> str:
    text = guide()
    start = text.index(f"- **{lead}**")
    end = text.find(" - **", start + 1)
    return text[start : end if end != -1 else None]


P = {
    "P1": ("medicines.procedure", 6),
    "P2": ("health.medicine.procedure", 13),
    "P3": ("health.medicine.cautionProcedure", 4),
    "P4": ("health.medicine.prohibited", 4),
    "P6": ("health.medicine.manure", 3),
    "P7": ("animalDetail.statusDialog.saleHolds", 4),
    # medicine-fu-01: the tick recheck.
    "P8": ("tickCheck.procedure", 5),
}
P5 = ("health.medicine.acaricide", 11)


def has_key(key: str) -> bool:
    return (
        re.search(rf"^\s*{re.escape(json.dumps(key))}:", EN_TS.read_text(encoding="utf-8"), re.M)
        is not None
    )


def test_t50_the_medicines_section_repeats_each_procedure_word_for_word() -> None:
    medicines = section("Medicines and meat withdrawals")
    for name, (prefix, count) in P.items():
        for number, step in enumerate(steps(prefix, count), start=1):
            assert f"{number}. {step}" in medicines, (name, number, step)


def test_no_catalog_step_goes_past_a_procedures_count() -> None:
    # medicine-fu-01: each procedure's count is the catalog's, no key beyond.
    for prefix, count in [*P.values(), P5]:
        assert has_key(f"{prefix}.step{count}"), prefix
        assert not has_key(f"{prefix}.step{count + 1}"), prefix


def test_t71_the_external_parasites_bullet_is_p5_in_the_registers_order() -> None:
    external = bullet("External parasites.")
    p5 = steps(*P5)
    positions = [external.index(step) for step in p5]
    assert positions == sorted(positions)
    # The register's CAL-ECTOPARASITE order with medicine-fu-01's OD-7 steps:
    # look over, the infested goats and their pen-mates, the farm's tick drug
    # (never an organophosphate), the test dip, the tick count before
    # treating, the label's fresh mix, the weather and animal exclusions,
    # late-pregnant does spot-treated only, the quarantine pen last, recorded
    # as a Treatment, and the recheck.
    for at, phrase in enumerate(
        (
            "Look over every goat",
            "their pen-mates",
            "Never an organophosphate",
            "dip 5 to 10 of its goats the day before",
            "pick the 5 goats with the most ticks",
            "Mix the drug fresh at the label's dilution",
            "never a sick, weak, exhausted or thirsty goat",
            "spot-treat her instead",
            "Look over the quarantine pen last, after all the other pens",
            "as a Treatment with the product",
            "do its tick recheck duty",
        )
    ):
        assert phrase in p5[at], (at, phrase)
    assert (ref.TEST_DIP_MIN_GOATS, ref.TEST_DIP_MAX_GOATS) == (5, 10)


def test_t71_the_drug_sentence_is_one_sentence_everywhere() -> None:
    drugs = en("health.wormCheck.drugs")
    sentence = drugs.split(". ")[1].rstrip(".") + "."
    # medicine-fu-01: the drug sentence is P2 step 8 since the prescription
    # steps joined.
    assert en("health.medicine.procedure.step8") == sentence
    assert sentence in bullet("Worm checks, not calendar drenches.")
    assert "Give each drug by mouth, one after the other" not in guide()


def test_t51_the_ties() -> None:
    # The albendazole caution's second sentence is the breeding-pen mark's.
    caution = en("health.medicine.caution.albendazoleFemale").split(". ", 1)[1]
    mark = en("health.review.breedingNoAlbendazole").split(": no albendazole for this doe. ", 1)[1]
    assert caution == mark
    # health.wormCheck.drugs names the routine pairs.
    drugs = en("health.wormCheck.drugs").lower()
    for pair in ref.ROUTINE_DRENCH_PAIRS.values():
        assert f"{pair[0]}, then {pair[1]}" in drugs, pair
    # The young-kid rule: a kid under 2 months by its own weight, the band
    # rule's one exception.
    assert ref.YOUNG_KID_OWN_WEIGHT_MAX_AGE_MONTHS == 2
    # medicine-fu-01: the young-kid rule is P2 step 7 since the prescription
    # steps joined.
    assert "a kid under 2 months, every drug by its own weight" in en(
        "health.medicine.procedure.step7"
    )
    assert "own weighed weight" in en("health.wormCheck.youngKid")
    assert "a kid under 2 months gets every drug by its own weighed weight" in en(
        "medicines.reference.youngKid"
    )


def test_t50_the_field_guide_names_no_refused_drug_and_no_drug_days() -> None:
    text = guide().lower()
    runs, spaced = ref.text_runs(text)
    for item in ref.SUBSTANCES:
        if item.code in ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES:
            for alias in (item.code, *item.aliases, *item.chunk_aliases):
                assert alias not in text.replace(" ", ""), alias
            # A refused class's member read by its suffix stem (round-2
            # repair; its other stems are chunk aliases, above).
            for stem in item.suffix_stems:
                assert not ref.suffix_stem_in_runs(stem, runs, spaced), stem
    for (code, _route), days in ref.MEDICINE_MEAT_WITHDRAWAL_DAYS.items():
        assert re.search(rf"\b{code} {days}(?: days)?\b", text) is None, code
    # medicine-fu-01: nor the goat withdrawal floors.
    for (code, _route), days in ref.GOAT_WITHDRAWAL_FLOOR_DAYS.items():
        assert re.search(rf"\b{code} {days}(?: days)?\b", text) is None, code
    assert "never give a goat" not in text
    assert "count its withdrawal date from the day you actually dose it" not in text
    assert "the form then asks when the doses were given" in text


def test_t76_the_domain_paragraph_states_no_number() -> None:
    text = DOMAIN.read_text(encoding="utf-8")
    paragraph = text.split("### Medicines and withdrawals\n", 1)[1].split("\n### ", 1)[0]
    assert re.search(r"\d", paragraph) is None, paragraph
    assert "](clinical-signoff.md)" in paragraph
