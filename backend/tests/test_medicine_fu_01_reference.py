"""medicine-fu-01: the reference's antibiotic categories, the new recognised
drugs, India's animal-use bans, the tick verdict and the Bakrid kinds (test
matrix T01, T02, T04, T06).

Principles audit pa-22 parts 1-2 (EMA AMEG categories; OD-16's Bakrid line for
drenches only) and pa-27 parts 2 and 8 (the tick recheck's verdict; the
tick-fever drugs). The register's FSSAI transcription stays as it is; India's
later animal-use bans are a second transcribed constant.
"""

from collections.abc import Sequence
from decimal import Decimal

import pytest

from app.models import medicine_reference as ref
from app.models.species import GOAT_PROFILE

from .test_signoff_answers_independent import FSSAI_PROHIBITED

# ---------------------------------------------------------------------------
# T01: AMEG categories and the combination rule
# ---------------------------------------------------------------------------
AMEG = {
    "oxytetracycline": "D",
    "penicillin": "D",
    "amoxicillin": "D",
    "ampicillin": "D",
    "cloxacillin": "D",
    "doxycycline": "D",
    "chlortetracycline": "D",
    "tetracycline": "D",
    "sulphonamide": "D",
    "tylosin": "C",
    "tilmicosin": "C",
    "tulathromycin": "C",
    "florfenicol": "C",
    "lincomycin": "C",
    "aminoglycoside": "C",
    "cefalexin": "C",
    "enrofloxacin": "B",
    "quinolone": "B",
    "ceftiofur": "B",
    "cephalosporin": "B",
}


def test_t01_every_antibiotic_has_its_ameg_category_and_nothing_else_has_one() -> None:
    assert set(ref.ANTIBIOTICS) == set(AMEG)
    for code in ref.ALL_SUBSTANCES:
        assert ref.importance_of(code) == AMEG.get(code), code
    assert ref.importance_of("not-a-code") is None
    assert tuple(code for code in ref.ALL_SUBSTANCES if AMEG.get(code) == "B") == ref.RESERVE_CODES
    assert (
        *ref.ANTIBIOTICS,
        *ref.NSAIDS,
        *ref.TICK_FEVER_DRUGS,
        *ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES,
    ) == ref.PAPERWORK_SUBSTANCES
    assert ref.AMINOPENICILLINS == ("amoxicillin", "ampicillin")
    assert ref.CEPHALOSPORINS_3RD_4TH == ("ceftiofur", "cephalosporin")
    assert ref.BETA_LACTAMASE_INHIBITORS == ("clavulanate", "sulbactam", "tazobactam")
    # 42: tylosin injection's goat-table value, the longest of a category C
    # or D antibiotic (6 weeks).
    assert ref.RESERVE_BAKRID_WINDOW_DAYS == 42
    assert ref.MEDICINE_MEAT_WITHDRAWAL_DAYS[("tylosin", "INJECTION")] == 42


@pytest.mark.parametrize(
    ("codes", "category"),
    [
        (["amoxicillin"], "D"),
        (["amoxicillin", "clavulanate"], "C"),
        (["ampicillin", "sulbactam"], "C"),
        (["cephalosporin"], "B"),
        (["cephalosporin", "tazobactam"], "A"),
        (["ceftiofur", "tazobactam"], "A"),
        (["enrofloxacin"], "B"),
        (["quinolone"], "B"),
        (["cefalexin"], "C"),
        (["doxycycline"], "D"),
        (["tetracycline"], "D"),
        (["chlortetracycline"], "D"),
        (["sulphonamide"], "D"),
        (["aminoglycoside"], "C"),
        (["tilmicosin"], "C"),
        (["tulathromycin"], "C"),
        (["florfenicol"], "C"),
        (["lincomycin"], "C"),
        (["oxytetracycline", "tylosin"], "C"),
        (["meloxicam"], None),
        (["clavulanate"], None),
        ([], None),
    ],
)
def test_t01_row_importance_is_the_most_restrictive_with_the_combination_rule(
    codes: list[str], category: str | None
) -> None:
    assert ref.row_importance(codes) == category


# ---------------------------------------------------------------------------
# T02: rule D readings of the new names
# ---------------------------------------------------------------------------
READINGS: dict[str, tuple[str, ...]] = {
    "Enrofloxacin 10%": ("enrofloxacin",),
    "Levofloxacin 500": ("quinolone",),
    "Ofloxacin 200": ("quinolone",),
    "Danofloxacin": ("quinolone",),
    "Ofloxacin + Ornidazole": ("quinolone", "nitroimidazole"),
    "Amoxycillin + Clavulanic acid": ("amoxicillin", "clavulanate"),
    "Ceftriaxone + Tazobactam": ("cephalosporin", "tazobactam"),
    "Piperacillin + Tazobactam": ("tazobactam", "ureidopenicillin"),
    "Cefalexin": ("cefalexin",),
    "Cephalexin": ("cefalexin",),
    "Oxytetracycline LA": ("oxytetracycline",),
    "Terramycin LA": ("oxytetracycline",),
    "Tetracycline HCl": ("tetracycline",),
    "Chlortetracycline": ("chlortetracycline",),
    "Doxycycline": ("doxycycline",),
    "Gentamicin 40 mg/ml": ("aminoglycoside",),
    "Sulphadimidine + Trimethoprim": ("sulphonamide",),
    "Co-trimoxazole": ("sulphamethoxazole",),
    "Pen-Strep": ("streptomycin",),
    "Procaine penicillin + Streptomycin": ("penicillin", "streptomycin"),
    "Meropenem": ("carbapenem",),
    "Faropenem": ("carbapenem",),
    "Linezolid": ("oxazolidinone",),
    "Tigecycline": ("glycylcycline",),
    "Oseltamivir": ("antiviral",),
    "Nitazoxanide": ("nitazoxanide",),
    "Diclofenac": ("diclofenac",),
    "Aceclofenac": ("aceclofenac",),
    "Dexketoprofen": ("ketoprofen",),
    "Nimesulide": ("nimesulide",),
    "Fenvalerate": ("fenvalerate",),
    "Cypermethrin": ("cypermethrin",),
    "Alphacypermethrin": ("cypermethrin",),
    "Permethrin": ("permethrin",),
    "Fipronil": ("fipronil",),
    "Butalex": ("buparvaquone",),
    "Berenil RTU": ("diminazene",),
    "Imizol": ("imidocarb",),
    "Tilmicosin": ("tilmicosin",),
    "Onam": (),
    "advancing": (),
    "methionine": (),
    "betamethasone valerate": (),
    "consolidated": (),
}


@pytest.mark.parametrize(("text", "expected"), sorted(READINGS.items()))
def test_t02_rule_d_reads_the_new_names(text: str, expected: tuple[str, ...]) -> None:
    assert ref.recognized_substances(text) == ref.ordered(expected), text


def test_t02_never_the_shorter_name_inside_a_longer_one() -> None:
    assert "quinolone" not in ref.recognized_substances("Enrofloxacin 10%")
    assert "tetracycline" not in ref.recognized_substances("Oxytetracycline LA")
    assert "tetracycline" not in ref.recognized_substances("Tigecycline")
    assert "diclofenac" not in ref.recognized_substances("Aceclofenac")
    assert "permethrin" not in ref.recognized_substances("Cypermethrin")


def test_t02_the_refused_list_is_fssai_followed_by_indias_animal_use_bans() -> None:
    assert ref.FSSAI_REFUSED_CODES == FSSAI_PROHIBITED
    assert (
        *FSSAI_PROHIBITED,
        *ref.INDIA_ANIMAL_USE_BANS,
    ) == ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES
    assert ref.INDIA_ANIMAL_USE_BANS == (
        "ureidopenicillin",
        "ceftaroline",
        "carbapenem",
        "monobactam",
        "lipopeptide",
        "oxazolidinone",
        "fidaxomicin",
        "plazomicin",
        "glycylcycline",
        "antiviral",
        "nitazoxanide",
        "diclofenac",
        "aceclofenac",
        "ketoprofen",
        "nimesulide",
    )
    refused = set(ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES)
    assert not refused & set(ref.RECORDABLE_SUBSTANCES)
    assert not refused & {code for code, _route in ref.GOAT_WITHDRAWAL_FLOOR_DAYS}
    for code in ref.INDIA_ANIMAL_USE_BANS:
        assert ref.SUBSTANCE_BY_CODE[code].classes == (ref.PROHIBITED,), code


def test_t02_the_new_classes_and_every_code_is_a_plain_code() -> None:
    assert ref.SUBSTANCE_CLASSES[-1] == ref.PROHIBITED
    assert ref.SUBSTANCE_CLASSES[-4:-1] == (
        ref.TICK_FEVER,
        ref.BETA_LACTAMASE_INHIBITOR,
        ref.PHENYLPYRAZOLE,
    )
    assert ref.TICK_FEVER_DRUGS == ("buparvaquone", "diminazene", "imidocarb")
    assert ref.PHENYLPYRAZOLES == ("fipronil",)
    assert set(ref.PYRETHROIDS) == {
        "cypermethrin",
        "deltamethrin",
        "flumethrin",
        "fenvalerate",
        "permethrin",
    }
    assert ref.ACARICIDE_CLASSES == (
        ref.PYRETHROID,
        ref.FORMAMIDINE,
        ref.ORGANOPHOSPHATE,
        ref.PHENYLPYRAZOLE,
    )
    assert set(ref.ACARICIDES) == {
        *ref.PYRETHROIDS,
        *ref.ORGANOPHOSPHATES,
        *ref.FORMAMIDINES,
        *ref.PHENYLPYRAZOLES,
    }
    for code in ref.ALL_SUBSTANCES:
        assert code.isalpha() and code.islower() and len(code) <= 32, code
    # A code is never inside another code unless it is a whole-word code,
    # except two refused names that hold another's letters (a typed class
    # name reads both, and the record is refused either way):
    # dihydrostreptomycin (medicine-register) and ureidopenicillin.
    allowed = {("streptomycin", "dihydrostreptomycin"), ("penicillin", "ureidopenicillin")}
    for code in ref.ALL_SUBSTANCES:
        if ref.SUBSTANCE_BY_CODE[code].word_only:
            continue
        for other in ref.ALL_SUBSTANCES:
            if other != code and code in other:
                assert (code, other) in allowed, (code, other)


# ---------------------------------------------------------------------------
# T04: the tick verdict
# ---------------------------------------------------------------------------
def _goats(before: Sequence[int | None], after: Sequence[int | None]) -> list[ref.TickGoatCount]:
    return [
        ref.TickGoatCount(before=b, after=a, departed=False)
        for b, a in zip(before, after, strict=True)
    ]


BEFORE = [10, 8, 6, 9, 7]


def test_t04_efficacy() -> None:
    assert ref.tick_efficacy_percent(40, 4) == Decimal("90.0")
    assert ref.tick_efficacy_percent(40, 5) == Decimal("87.5")
    assert ref.tick_efficacy_percent(20, 1) == Decimal("95.0")
    assert ref.tick_efficacy_percent(3, 1) == Decimal("66.7")
    assert ref.tick_efficacy_percent(0, 0) is None


def test_t04_counted_verdicts_in_order() -> None:
    worked = ref.tick_verdict("COUNTED", _goats(BEFORE, [1, 1, 1, 1, 0]))
    assert (worked.result, worked.reason, worked.efficacy) == ("WORKED", None, Decimal("90.0"))
    ask = ref.tick_verdict("COUNTED", _goats(BEFORE, [1, 1, 1, 1, 1]))
    assert (ask.result, ask.efficacy) == ("CONFIRM", Decimal("87.5"))
    failed = ref.tick_verdict(
        "COUNTED", _goats(BEFORE, [1, 1, 1, 1, 1]), failure_confirmed=True, application_ok=True
    )
    assert (failed.result, failed.reason, failed.efficacy) == ("FAILED", None, Decimal("87.5"))
    poorly = ref.tick_verdict(
        "COUNTED", _goats(BEFORE, [1, 1, 1, 1, 1]), failure_confirmed=True, application_ok=False
    )
    assert (poorly.result, poorly.reason) == ("UNCLEAR", "APPLICATION")
    few = ref.tick_verdict("COUNTED", _goats([3, 3, 3, 3], [1, 1, 0, 0]))
    assert (few.result, few.reason) == ("UNCLEAR", "FEW_TICKS")
    small = ref.tick_verdict("COUNTED", _goats([5, 5, 5, 5], [0, 0, 0, 1]))
    assert (small.result, small.efficacy) == ("WORKED", Decimal("95.0"))


def test_t04_unclear_reasons() -> None:
    missing = ref.tick_verdict("COUNTED", _goats(BEFORE, [1, 1, None, 1, 0]))
    assert (missing.result, missing.reason) == ("UNCLEAR", "GOAT_NOT_COUNTED")
    gone = [ref.TickGoatCount(before=b, after=None, departed=True) for b in BEFORE]
    none_left = ref.tick_verdict("COUNTED", gone)
    assert (none_left.result, none_left.reason) == ("UNCLEAR", "NONE_LEFT")
    retreated = ref.tick_verdict("COUNTED", _goats(BEFORE, [9, 9, 9, 9, 9]), retreated=True)
    assert (retreated.result, retreated.reason) == ("UNCLEAR", "RETREATED")
    # A departed goat's count is left out of both sums.
    partly = [
        *_goats([10, 8, 6, 9], [1, 1, 1, 0]),
        ref.TickGoatCount(before=7, after=None, departed=True),
    ]
    assert ref.tick_verdict("COUNTED", partly).result == "WORKED"


def test_t04_a_recheck_without_before_counts_never_fails() -> None:
    clean = ref.tick_verdict("NOT_COUNTED", _goats([None] * 3, [0, 0, 0]))
    assert (clean.result, clean.reason, clean.efficacy) == ("WORKED", None, None)
    left = ref.tick_verdict(
        "NOT_COUNTED", _goats([None] * 3, [0, 2, 0]), failure_confirmed=True, application_ok=True
    )
    assert (left.result, left.reason) == ("UNCLEAR", "NO_BEFORE_COUNT")


def test_t04_the_tick_constants() -> None:
    assert ref.TICK_CHECK_GOATS == 5
    assert (ref.TICK_RECHECK_FROM_DAYS, ref.TICK_RECHECK_TO_DAYS) == (5, 7)
    assert ref.ACARICIDE_MIN_EFFICACY_PERCENT == 90
    assert ref.TICK_CHECK_MIN_TICKS_BEFORE == 20
    assert ref.TICK_COUNT_MAX == 999
    assert ref.TICK_CHECK_RECENT_TREATMENT_DAYS == 7
    assert ref.TICK_CHECK_SAME_TREATMENT_DAYS == 1
    assert ref.SPOT_TREAT_ONLY_BUCKETS == ref.NO_LEVAMISOLE_BUCKETS
    assert ref.SPOT_TREAT_ONLY_FROM_GESTATION_DAY == GOAT_PROFILE.pregnancy_late_day == 100
    assert ref.TICK_CHECK_ANSWERS == ("COUNTED", "NOT_COUNTED", "NO_TICKS", "TEST_DIP")
    assert ref.TICK_RESULTS == ("WORKED", "FAILED", "UNCLEAR")
    assert ref.TICK_UNCLEAR_REASONS == (
        "RETREATED",
        "GOAT_NOT_COUNTED",
        "NONE_LEFT",
        "NO_BEFORE_COUNT",
        "FEW_TICKS",
        "APPLICATION",
    )
    assert ref.PRESCRIPTION_STATES == ("PRESCRIBED", "MISSING", "SELLER")
    assert ref.JUSTIFICATION_KINDS == ("CULTURE", "VET_REASON")
    assert ref.ACKNOWLEDGEABLE_CAUTION_KINDS[-5:] == (
        "DOUBLE_DOSE",
        "ACARICIDE_FAILED",
        "IMIDOCARB_SAME_DAY",
        "TICK_FEVER_PREGNANCY",
        "GOAT_FATAL",
    )
    assert ref.PRODUCT_CAUTION_KINDS == (
        "ORGANOPHOSPHATE",
        "NON_PYRETHROID_ACARICIDE",
        "ACARICIDE_FAILED",
        "GOAT_FATAL",
    )
    assert (*ref.ORGANOPHOSPHATES, "imidocarb") == ref.CHOLINESTERASE_INHIBITORS
    assert ref.TICK_FEVER_PREGNANCY_DRUGS == ("buparvaquone", "imidocarb")
    # 90% = 9 in 10, the test the verdict applies (10 x after <= before).
    assert ref.ACARICIDE_MIN_EFFICACY_PERCENT == 100 - 100 // 10


# ---------------------------------------------------------------------------
# T05 (pure half): the farm's tick drug
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("failed", "drug"),
    [
        (set(), "PYRETHROID"),
        ({"PYRETHROID"}, "AMITRAZ"),
        ({"PYRETHROID", "FORMAMIDINE"}, "VET"),
        ({"FORMAMIDINE"}, "PYRETHROID"),
        ({"PYRETHROID", "ORGANOPHOSPHATE"}, "AMITRAZ"),
        ({"PHENYLPYRAZOLE"}, "PYRETHROID"),
    ],
)
def test_t05_the_farm_tick_drug(failed: set[str], drug: str) -> None:
    assert ref.farm_tick_drug(failed) == drug


# ---------------------------------------------------------------------------
# T06: the Bakrid caution's medicine kind
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("event_type", "substances", "route", "kind"),
    [
        ("TREATMENT", ["oxytetracycline"], None, "ANTIBIOTIC"),
        ("DEWORMING", ["fenbendazole", "closantel"], None, "DRENCH"),
        ("TREATMENT", ["ivermectin"], "ORAL", "DRENCH"),
        ("TREATMENT", ["ivermectin"], "SC", "OTHER"),
        ("DEWORMING", ["ivermectin"], "SC", "DRENCH"),
        ("DEWORMING", ["levamisole", "oxytetracycline"], None, "ANTIBIOTIC"),
        ("TREATMENT", ["toltrazuril"], "ORAL", "DRENCH"),
        ("TREATMENT", ["meloxicam"], None, "OTHER"),
        ("TREATMENT", ["amitraz"], None, "OTHER"),
        ("TREATMENT", ["imidocarb"], None, "OTHER"),
        ("DEWORMING", [], None, "DRENCH"),
        ("TREATMENT", [], None, "OTHER"),
        ("VACCINE", [], None, "OTHER"),
    ],
)
def test_t06_the_bakrid_medicine_kind(
    event_type: str, substances: list[str], route: str | None, kind: str
) -> None:
    assert ref.bakrid_medicine_kind(event_type, substances, route) == kind
