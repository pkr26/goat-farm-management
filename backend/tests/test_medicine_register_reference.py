"""medicine-register: the reference values and pure rules (test matrix T01-T09,
T34, T51, T67, T68).

The register's own transcription (tests/test_signoff_answers_independent.py:
GOAT_MEAT_WITHDRAWAL_DAYS and FSSAI_PROHIBITED) holds the code's tables, so the
code cannot drift from the research register of 18 December 2026 (CAL-BAKRID
B-D, CAL-DEWORMING, LITTER-CHECKS, Q18, H07-VALUES, CAL-ECTOPARASITE, Q14).
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.models import medicine_reference as ref
from app.seed import VACCINE_TEMPLATES
from app.services import kidding as kidding_service
from app.services.bakrid_guard import withdrawal_cutoff
from app.services.health_rounds import NO_ALBENDAZOLE_BREEDING_FEMALE_MIN_AGE_MONTHS

from .test_signoff_answers_independent import FSSAI_PROHIBITED, GOAT_MEAT_WITHDRAWAL_DAYS

D = date(2026, 12, 1)


def _transcription_key(name: str) -> tuple[str, ref.RouteClass | None]:
    special: dict[str, tuple[str, ref.RouteClass | None]] = {
        "oral ivermectin": ("ivermectin", "ORAL"),
        "injected ivermectin": ("ivermectin", "INJECTION"),
        "tylosin injection": ("tylosin", "INJECTION"),
        "enrofloxacin injection": ("enrofloxacin", "INJECTION"),
    }
    if name in special:
        return special[name]
    entries = [key for key in ref.MEDICINE_MEAT_WITHDRAWAL_DAYS if key[0] == name]
    assert len(entries) == 1, (name, entries)
    return entries[0]


def test_t01_the_withdrawal_table_is_the_registers_transcription() -> None:
    """T01: every transcription entry equals the code; the code's only other
    entries are ceftiofur and penicillin, 28 days any form (CAL-BAKRID B:
    "ceftiofur, penicillin and other antibiotics without a goat label 28")."""
    covered = set()
    for name, days in GOAT_MEAT_WITHDRAWAL_DAYS.items():
        key = _transcription_key(name)
        assert ref.MEDICINE_MEAT_WITHDRAWAL_DAYS[key] == days, name
        covered.add(key)
    extras = {
        key: days for key, days in ref.MEDICINE_MEAT_WITHDRAWAL_DAYS.items() if key not in covered
    }
    assert extras == {("ceftiofur", None): 28, ("penicillin", None): 28}
    # Fenbendazole, albendazole, levamisole and moxidectin are the oral goat
    # doses; cypermethrin the pour-on.
    assert ref.MEDICINE_MEAT_WITHDRAWAL_DAYS[("fenbendazole", "ORAL")] == 16
    assert ref.MEDICINE_MEAT_WITHDRAWAL_DAYS[("cypermethrin", "TOPICAL")] == 3


def test_t02_the_refused_list_is_fssais_and_never_dosed_or_held() -> None:
    # medicine-fu-01: the register's FSSAI transcription, followed by India's
    # animal-use bans (S.O. 4338(E) 2025 and the NSAID bans), a second
    # transcribed constant.
    assert ref.FSSAI_REFUSED_CODES == FSSAI_PROHIBITED
    assert (
        *FSSAI_PROHIBITED,
        *ref.INDIA_ANIMAL_USE_BANS,
    ) == ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES
    refused = set(ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES)
    assert not refused & {code for code, _route in ref.MEDICINE_MEAT_WITHDRAWAL_DAYS}
    assert not refused & set(ref.GOAT_DRENCH_DOSE_MG_PER_KG)
    assert not refused & set(ref.COCCIDIOSTAT_DOSE_MG_PER_KG)
    assert not refused & set(ref.RECORDABLE_SUBSTANCES)
    assert set(ref.ALL_SUBSTANCES) == set(ref.RECORDABLE_SUBSTANCES) | refused


def test_t03_the_register_literals() -> None:
    assert {
        "fenbendazole": Decimal("10"),
        "levamisole": Decimal("12"),
        "ivermectin": Decimal("0.4"),
        "moxidectin": Decimal("0.4"),
        "closantel": Decimal("10"),
        "albendazole": Decimal("20"),
        "triclabendazole": Decimal("12"),
        "oxyclozanide": Decimal("15"),
    } == ref.GOAT_DRENCH_DOSE_MG_PER_KG
    assert {
        "toltrazuril": Decimal("20"),
        "amprolium": Decimal("50"),
    } == ref.COCCIDIOSTAT_DOSE_MG_PER_KG
    assert ref.SALICYLANILIDES == ("closantel", "rafoxanide", "oxyclozanide", "niclosamide")
    assert ref.SALICYLANILIDE_REPEAT_MIN_DAYS == 21
    assert ref.CLOSANTEL_MAX_DOSES_PER_GOAT_PER_YEAR == 3
    assert ref.CLOSANTEL_DOSE_WINDOW_DAYS == 365
    assert ref.NO_ALBENDAZOLE_FEMALES_FROM_MONTHS == 6
    assert ref.NO_ALBENDAZOLE_FEMALES_FROM_MONTHS == NO_ALBENDAZOLE_BREEDING_FEMALE_MIN_AGE_MONTHS
    assert ref.NO_LEVAMISOLE_FROM_GESTATION_DAY == 100
    assert ref.TOLTRAZURIL_MANURE_SEPARATE_DAYS == 42
    assert ref.TOLTRAZURIL_MANURE_SAME_PLOT_YEARS == 3
    assert ref.FMD_BLEMISH_SALE_CAUTION_DAYS == 60
    assert ref.DEFAULT_MEAT_WITHDRAWAL_DAYS == 28
    assert Decimal("1.5") == ref.OFF_LABEL_WITHDRAWAL_FACTOR
    assert (ref.TEST_DIP_MIN_GOATS, ref.TEST_DIP_MAX_GOATS) == (5, 10)
    assert ref.ROUTINE_DRENCH_PAIRS == {
        "SALE_STOCK_OR_KID": ("fenbendazole", "levamisole"),
        "OTHER": ("fenbendazole", "closantel"),
    }
    assert ref.UNREGISTERED_MIN_WITHDRAWAL_DAYS == ref.DEFAULT_MEAT_WITHDRAWAL_DAYS == 28
    assert (
        max(
            days
            for (code, _r), days in ref.MEDICINE_MEAT_WITHDRAWAL_DAYS.items()
            if code in ref.COCCIDIOSTATS
        )
        == ref.ANTI_COCCIDIAL_UNKNOWN_HOLD_DAYS
    )
    assert ref.ANTI_COCCIDIAL_UNKNOWN_HOLD_DAYS == 116
    deworming = next(row for row in VACCINE_TEMPLATES if row[0] == "Deworming")
    assert ref.YOUNG_KID_OWN_WEIGHT_MAX_AGE_MONTHS == deworming[1] == 2
    assert ref.KID_MAX_AGE_MONTHS == 6
    assert ref.ROUTINE_PAIR_SALE_WITHIN_DAYS == 56
    assert ref.PROHIBITED_GIVEN_HOLD_DAYS == 730


def _medicine(
    route: str | None,
    substances: list[str],
    goat: int | None = None,
    longest: int | None = None,
) -> ref.Withdrawal | None:
    return ref.product_withdrawal(
        kind="MEDICINE",
        route=route,
        substances=substances,
        label_goat_days=goat,
        label_longest_days=longest,
    )


def test_t04_product_withdrawals() -> None:
    def days(item: ref.Withdrawal | None) -> int | None:
        return item.days if item is not None else None

    fen = _medicine("ORAL", ["fenbendazole"])
    assert fen is not None and (fen.days, fen.rule) == (16, "TABLE")
    oxy = _medicine("IM", ["oxytetracycline"], goat=35)
    assert oxy is not None and (oxy.days, oxy.rule) == (35, "LABEL")
    assert [days(_medicine("ORAL", ["closantel"], goat=g)) for g in (10, 28, 70)] == [56, 56, 70]
    longest = [14, 15, 18, 19, 20, 56, 77, None, 0]
    assert [days(_medicine("ORAL", [], longest=value)) for value in longest] == [
        28,
        28,
        28,
        29,
        30,
        84,
        116,
        28,
        28,
    ]
    unknown = _medicine("ORAL", [], longest=None)
    assert unknown is not None and unknown.rule == "DEFAULT"
    assert _medicine("ORAL", [], goat=0) is None
    assert days(_medicine("SC", ["moxidectin"], longest=42)) == 63
    assert days(_medicine("ORAL", ["tylosin"])) == 42
    assert days(_medicine("SC", ["levamisole"])) == 28
    assert days(_medicine("TOPICAL", ["ivermectin"])) == 28
    assert days(_medicine("ORAL", ["fenbendazole", "levamisole"])) == 16
    assert days(_medicine("ORAL", ["fenbendazole", "closantel"])) == 56
    assert days(_medicine("ORAL", ["levamisole", "deltamethrin"])) == 28
    assert days(_medicine("ORAL", ["closantel", "ivermectin"])) == 56
    labelled = _medicine("TOPICAL", ["deltamethrin"], goat=7)
    # medicine-fu-01: deltamethrin's goat floor (Butox Vet, 20 days) raises a
    # shorter goat label; a floor never lowers one.
    assert labelled is not None and (labelled.days, labelled.rule) == (20, "TABLE")
    labelled_longer = _medicine("TOPICAL", ["deltamethrin"], goat=28)
    assert labelled_longer is not None and (labelled_longer.days, labelled_longer.rule) == (
        28,
        "LABEL",
    )
    # The 1.5x is rounded up in integers; closantel is never multiplied.
    assert ref.off_label_days(19) == 29 and ref.off_label_days(15) == 28
    assert days(_medicine("ORAL", ["closantel"], longest=56)) == 56


def test_t05_vaccine_products_hold_only_by_their_label() -> None:
    def vaccine(goat: int | None, longest: int | None) -> ref.Withdrawal | None:
        return ref.product_withdrawal(
            kind="VACCINE",
            route="SC",
            substances=[],
            label_goat_days=goat,
            label_longest_days=longest,
        )

    labelled = vaccine(21, None)
    assert labelled is not None and labelled.days == 21
    assert vaccine(0, None) is None
    assert vaccine(None, 0) is None
    off = vaccine(None, 14)
    assert off is not None and (off.days, off.rule) == (28, "OFF_LABEL")
    assert vaccine(None, None) is None


def test_t06_typed_and_unnamed_withdrawals() -> None:
    def typed(text: str, route: str | None = "ORAL") -> int:
        return ref.unregistered_withdrawal(ref.recognized_substances(text), route).days

    assert typed("Fenbendazole") == 28
    assert typed("Closantel 10%") == 56
    assert typed("Toltrazuril 5%") == 116
    assert typed("Tylosin") == 42
    assert typed("Vitamin AD3E", None) == 28
    assert typed("Cypermethrin dip", "TOPICAL") == 28
    unnamed = ref.unnamed_withdrawal("DEWORMING", no_medicine_given=False)
    assert unnamed is not None and (unnamed.days, unnamed.rule) == (28, "UNNAMED")
    for event_type in ("TREATMENT", "VITAMIN"):
        item = ref.unnamed_withdrawal(event_type, no_medicine_given=False)
        assert item is not None and item.days == 28
    assert ref.unnamed_withdrawal("TREATMENT", no_medicine_given=True) is None
    for event_type in ("VACCINE", "FOOTBATH", "EXAM", "FECAL_EXAM"):
        assert ref.unnamed_withdrawal(event_type, no_medicine_given=False) is None
    floor = ref.anti_coccidial_floor("UNNAMED")
    assert floor.days == 116 and floor.source_substance == "toltrazuril"
    assert ref.needs_manure_heap((), anti_coccidial_unknown=True)
    assert not ref.needs_manure_heap(("amprolium",), anti_coccidial_unknown=False)
    assert ref.default_course_days(("amprolium",)) == 5


def test_t07_recognition() -> None:
    assert ref.recognized_substances("Dectomax pour-on") == ("doramectin",)
    for text in ("Co-trimoxazole", "Septran"):
        assert ref.recognized_substances(text) == ("sulphamethoxazole",), text
    # medicine-fu-01: trimethoprim is read as a sulphonamide (with
    # sulphadimidine and its kin); the refused sulphamethoxazole is still read,
    # so the product is still refused.
    assert ref.recognized_substances("Sulpha-Trimethoprim tabs") == (
        "sulphonamide",
        "sulphamethoxazole",
    )
    assert ref.recognized_substances("Pen-Strep") == ("streptomycin",)
    assert ref.recognized_substances("Dicrysticin-S") == ("streptomycin",)
    assert ref.recognized_substances("Penicillin-Streptomycin") == ("penicillin", "streptomycin")
    assert set(ref.recognized_substances("Dihydrostreptomycin")) == {
        "streptomycin",
        "dihydrostreptomycin",
    }
    assert ref.recognized_substances("Triclabendazole") == ("triclabendazole",)
    assert ref.recognized_substances("Tetramisole") == ("tetramisole",)
    assert ref.classes_of(["tetramisole"]) == {"IMIDAZOTHIAZOLE"}
    assert ref.recognized_substances("Methionine") == ()
    assert ref.recognized_substances("Streptococcus vaccine") == ()
    assert ref.recognized_substances("Clomecvet") == ("ivermectin", "closantel")
    assert ref.recognized_substances("క్లోసాంటెల్") == ()
    assert ref.recognized_substances("FENBEN-dazole") == ref.recognized_substances("fenbendazole")
    assert ref.recognized_substances("metronidazole") == ("nitroimidazole",)
    assert ref.recognized_substances("Ethion dip") == ("ethion",)
    # Round-2 repair: a refused class is read whole, by its name stem inside
    # a word (a glycopeptide stem at its end), and by the members named
    # without a stem.
    for text, code in (
        ("Satranidazole 300 mg", "nitroimidazole"),
        ("Carnidazole 10 mg", "nitroimidazole"),
        ("Nimorazole", "nitroimidazole"),
        ("Nifuroxazide 200 mg", "nitrofuran"),
        ("Nitrofural 0.2% ointment", "nitrofuran"),
        ("Nitrovin", "nitrofuran"),
        ("Telavancin injection", "glycopeptide"),
        ("Ramoplanin", "glycopeptide"),
        ("Colistimethate sodium", "colistin"),
    ):
        assert ref.recognized_substances(text) == (code,), text
    for text in ("Advancing foot rot", "Planing mill", "Nifedipine"):
        assert ref.recognized_substances(text) == (), text
    # medicine-fu-01: nitazoxanide is no nitroimidazole, but India bans it for
    # animal use in its own right (S.O. 4338(E) of 23 September 2025).
    assert ref.recognized_substances("Nitazoxanide") == ("nitazoxanide",)


def test_t08_goat_doses_and_weights() -> None:
    weight = Decimal("22.4")
    fen = ref.goat_dose("fenbendazole", Decimal("25"), weight)
    assert fen is not None and (fen.band_kg, fen.mg, fen.ml) == (
        Decimal(25),
        Decimal(250),
        Decimal("10.0"),
    )
    lev = ref.goat_dose("levamisole", Decimal("30"), weight)
    assert lev is not None and (lev.mg, lev.ml) == (Decimal("268.8"), Decimal("8.9"))
    clo = ref.goat_dose("closantel", Decimal("50"), weight)
    assert clo is not None and (clo.mg, clo.ml) == (Decimal("224.0"), Decimal("4.4"))
    ive = ref.goat_dose("ivermectin", Decimal("0.8"), weight)
    assert ive is not None and (ive.band_kg, ive.mg, ive.ml) == (
        Decimal(25),
        Decimal("10.0"),
        Decimal("12.5"),
    )
    edge = ref.goat_dose("fenbendazole", None, Decimal("25.0"))
    above = ref.goat_dose("fenbendazole", None, Decimal("25.1"))
    assert (
        edge is not None
        and above is not None
        and (edge.band_kg, above.band_kg)
        == (
            Decimal(25),
            Decimal(30),
        )
    )
    heavy = ref.goat_dose("fenbendazole", None, Decimal("31"))
    assert heavy is not None and (heavy.band_kg, heavy.mg) == (Decimal(35), Decimal(350))
    moxi = ref.goat_dose("moxidectin", Decimal("1"), Decimal("22.4"))
    assert moxi is not None and moxi.band_kg is None and moxi.ml == Decimal("9.0")
    plain = ref.goat_dose("fenbendazole", None, weight)
    assert plain is not None and plain.ml is None
    # A weight 20 days old: levamisole and closantel must be weighed first.
    old = D - timedelta(days=20)
    assert not ref.dose_weight_ok("levamisole", old, D, None)
    assert not ref.dose_weight_ok("closantel", old, D, None)
    assert ref.dose_weight_ok("fenbendazole", old, D, None)
    # A quarantined goat weighed on its purchase day, dosed on day 4.
    purchase = D - timedelta(days=3)
    assert ref.dose_weight_ok("levamisole", purchase, D, purchase)
    assert not ref.dose_weight_ok("levamisole", D + timedelta(days=1), D, None)
    kid = Decimal("6.2")
    kid_fen = ref.goat_dose("fenbendazole", Decimal("25"), kid, own_weight_for_all=True)
    kid_lev = ref.goat_dose("levamisole", Decimal("30"), kid, own_weight_for_all=True)
    assert kid_fen is not None and (kid_fen.band_kg, kid_fen.mg, kid_fen.ml) == (
        None,
        Decimal("62.0"),
        Decimal("2.5"),
    )
    assert kid_lev is not None and (kid_lev.mg, kid_lev.ml) == (Decimal("74.4"), Decimal("2.4"))
    assert ref.needs_dilution("levamisole", 4) and not ref.needs_dilution("levamisole", 14)
    assert not ref.needs_dilution("fenbendazole", 1)


def test_t09_courses_manure_and_the_last_dose_day() -> None:
    def hold(substances: tuple[str, ...], course: int | None) -> date:
        days = ref.unregistered_withdrawal(substances, "ORAL")
        last = ref.last_dose_day(D, None, course or ref.default_course_days(substances))
        return last + timedelta(days=days.days)

    assert hold(("amprolium",), None) == D + timedelta(days=4 + 28)
    assert hold(("amprolium",), 3) == D + timedelta(days=2 + 28)
    last = ref.last_dose_day(D, None, 1)
    assert last + timedelta(days=116) == D + timedelta(days=116)
    assert ref.manure_heap_until(last) == D + timedelta(days=42)
    last2 = ref.last_dose_day(D, None, 2)
    assert (last2 + timedelta(days=116), ref.manure_heap_until(last2)) == (
        D + timedelta(days=117),
        D + timedelta(days=43),
    )
    assert ref.last_dose_day(D - timedelta(days=6), D, 1) == D
    assert ref.last_dose_day(D, None, 5) == D + timedelta(days=4)


def test_t34_bakrid_cut_offs_from_the_goat_table() -> None:
    b2027, b2028 = date(2027, 5, 17), date(2028, 5, 5)
    assert withdrawal_cutoff(b2027, 56) == date(2027, 3, 22)
    assert withdrawal_cutoff(b2028, 56) == date(2028, 3, 10)
    assert withdrawal_cutoff(b2027, 16) == date(2027, 5, 1)
    assert withdrawal_cutoff(b2027, 28) == date(2027, 4, 19)
    assert withdrawal_cutoff(b2027, 84) == date(2027, 2, 22)
    assert withdrawal_cutoff(b2027, 116) == date(2027, 1, 21)


def test_t51_ties_to_the_kidding_titles() -> None:
    assert kidding_service.TOLTRAZURIL_MAX_AGE_DAYS == ref.TOLTRAZURIL_KID_MAX_AGE_DAYS
    assert kidding_service.TOLTRAZURIL_MAX_WEIGHT_KG == ref.TOLTRAZURIL_KID_MAX_WEIGHT_KG
    title = kidding_service.coccidiosis_check_title("T1", toltrazuril=True)
    assert f"toltrazuril {ref.COCCIDIOSTAT_DOSE_MG_PER_KG['toltrazuril']} mg/kg" in title


@pytest.mark.parametrize(
    ("text", "groups", "given"),
    [
        (
            "Albendazole/Closantel oral + Ivermectin SC",
            (("albendazole", "closantel"),),
            ("ivermectin",),
        ),
        ("Closantel or ivermectin", (("ivermectin", "closantel"),), ()),
        ("Albendazole (or fenbendazole)", (("fenbendazole", "albendazole"),), ()),
        ("Fenbendazole + Levamisole", (), ("fenbendazole", "levamisole")),
        ("Oxytetracycline/Oxytet LA", (), ("oxytetracycline",)),
        ("Ivermectin 1%/3.15%", (), ("ivermectin",)),
        ("Pen/Strep", (), ()),
    ],
)
def test_t67_alternatives(
    text: str, groups: tuple[tuple[str, ...], ...], given: tuple[str, ...]
) -> None:
    reading = ref.read_alternatives(text)
    assert reading.groups == groups
    assert reading.given == given


def test_t67_resolving_alternatives() -> None:
    reading = ref.read_alternatives("Albendazole/Closantel oral + Ivermectin SC")
    assert ref.resolve_alternatives(reading, ["closantel"]) == ("ivermectin", "closantel")
    assert ref.resolve_alternatives(reading, ["albendazole", "closantel"]) == (
        "albendazole",
        "ivermectin",
        "closantel",
    )
    with pytest.raises(ValueError):
        ref.resolve_alternatives(reading, ["fenbendazole"])
    with pytest.raises(ValueError):
        ref.resolve_alternatives(reading, [])
    # The refused check reads the whole text first.
    assert ref.prohibited_in(ref.recognized_substances("Pen/Strep")) == ("streptomycin",)


def test_t68_routine_pairs() -> None:
    def pair(**kwargs: object) -> str | None:
        values: dict[str, object] = {
            "under_two_months": False,
            "bucket": "FOUNDATION",
            "sex": "F",
            "weaning_check_pending": False,
            "in_bakrid_lot": False,
            "bakrid_days_away": None,
        }
        values.update(kwargs)
        return ref.routine_pair_for(**values)  # type: ignore[arg-type]

    assert pair(under_two_months=True, bucket="RECOVERY") == "SALE_STOCK_OR_KID"
    assert pair(bucket="FEMALE_KIDS", weaning_check_pending=True) == "SALE_STOCK_OR_KID"
    assert pair(bucket="FEMALE_KIDS") == "OTHER"
    assert pair(bucket="MALE_KIDS", sex="M") == "SALE_STOCK_OR_KID"
    assert pair(bucket="RECOVERY", sex="M") == "SALE_STOCK_OR_KID"
    assert pair(bucket="RECOVERY", sex="F") == "OTHER"
    lot = {"bucket": "BREEDING", "sex": "M", "in_bakrid_lot": True}
    assert pair(**lot, bakrid_days_away=50) == "SALE_STOCK_OR_KID"
    assert pair(**lot, bakrid_days_away=70) == "OTHER"
    assert pair(bucket="QUARANTINE") is None
    assert pair(bucket="FOUNDATION") == "OTHER"


def test_t72_single_drench_group_notes() -> None:
    assert ref.single_drench_group("DEWORMING", ("fenbendazole",))
    assert not ref.single_drench_group("DEWORMING", ("fenbendazole", "levamisole"))
    assert not ref.single_drench_group("DEWORMING", ("triclabendazole",))
    assert ref.single_drench_group("DEWORMING", ("ivermectin",))
    assert not ref.single_drench_group("TREATMENT", ("ivermectin",))


def test_spacing_and_the_closantel_window() -> None:
    span = (D, D)
    assert ref.salicylanilide_conflicts(span, [(D - timedelta(days=20),) * 2])
    assert not ref.salicylanilide_conflicts(span, [(D - timedelta(days=21),) * 2])
    assert ref.closantel_window_exceeded(D, [D - timedelta(days=d) for d in (300, 200, 100)]) == 4
    assert (
        ref.closantel_window_exceeded(D, [D - timedelta(days=d) for d in (365, 200, 100)]) is None
    )
    assert (
        ref.closantel_window_exceeded(
            D, [D - timedelta(days=100), D + timedelta(days=50), D + timedelta(days=100)]
        )
        == 4
    )


def test_gives_drench_is_the_spacing_rule() -> None:
    assert ref.gives_drench("DEWORMING", ())
    assert ref.gives_drench("TREATMENT", ("ivermectin",))
    assert not ref.gives_drench("VACCINE", ("ivermectin",))
    assert not ref.gives_drench("EXAM", ("ivermectin",))
    assert not ref.gives_drench("TREATMENT", ("fenbendazole",))
