"""medicine-fu-01: goat withdrawal floors from the labels (test matrix T03).

Principles audit pa-27 part 8 ('goat withdrawals for amitraz, deltamethrin and
flumethrin from their labels'; buparvaquone, diminazene and imidocarb) and the
research floors for aminoglycosides and tilmicosin. A floor is a separate
mapping, never part of the goat table: it joins the product rule and the
typed-name rule as one more candidate, so it can only raise a hold. A product
whose label gives goats no value keeps the off-label term, so a cattle-only
deltamethrin pour-on still holds 53 days, not the floor's 20.
"""

import pytest

from app.models import medicine_reference as ref


def _product(
    route: str | None, substances: list[str], goat: int | None, longest: int | None
) -> ref.Withdrawal | None:
    return ref.product_withdrawal(
        kind="MEDICINE",
        route=route,
        substances=substances,
        label_goat_days=goat,
        label_longest_days=longest,
    )


def test_t03_the_floors_are_their_own_mapping() -> None:
    assert ref.GOAT_WITHDRAWAL_FLOOR_DAYS == {
        ("deltamethrin", "TOPICAL"): 20,
        ("amitraz", "TOPICAL"): 7,
        ("buparvaquone", "INJECTION"): 63,
        ("diminazene", "INJECTION"): 21,
        ("imidocarb", "INJECTION"): 320,
        ("aminoglycoside", None): 548,
        ("tilmicosin", "INJECTION"): 105,
    }
    assert set(ref.FLOOR_BASIS) == set(ref.GOAT_WITHDRAWAL_FLOOR_DAYS)
    for basis in ref.FLOOR_BASIS.values():
        assert basis.strip() and "http" not in basis
    # The goat table is unchanged (cypermethrin's register value included).
    assert ref.MEDICINE_MEAT_WITHDRAWAL_DAYS[("cypermethrin", "TOPICAL")] == 3
    for code, _route in ref.GOAT_WITHDRAWAL_FLOOR_DAYS:
        assert ref.longest_table_days(code) is None, code
    # Flumethrin has no goat label: the off-label rule, no floor.
    assert ref.floor_days("flumethrin", "TOPICAL") is None
    assert ref.floor_days("imidocarb", "INJECTION") == 320
    # Off its route a floor holds at its (only, so longest) value.
    assert ref.floor_days("imidocarb", "ORAL") == 320
    assert ref.floor_days("imidocarb", None) == 320
    assert ref.floor_days("aminoglycoside", "ORAL") == 548


@pytest.mark.parametrize(
    ("name", "route", "substances", "goat", "longest", "days", "rule"),
    [
        ("Butox", "TOPICAL", ["deltamethrin"], 20, 20, 20, "LABEL"),
        ("Deltanil-type pour-on", "TOPICAL", ["deltamethrin"], None, 35, 53, "OFF_LABEL"),
        ("Ashitraz", "TOPICAL", ["amitraz"], 7, 7, 7, "LABEL"),
        ("Extick", "TOPICAL", ["amitraz"], 1, 1, 7, "TABLE"),
        ("cattle-only amitraz", "TOPICAL", ["amitraz"], None, 1, 28, "OFF_LABEL"),
        ("Berenil", "IM", ["diminazene"], 20, 20, 21, "TABLE"),
        ("cattle-only diminazene", "IM", ["diminazene"], None, 20, 30, "OFF_LABEL"),
        ("Butalex", "IM", ["buparvaquone"], None, 42, 63, "TABLE"),
        ("buparvaquone cattle 60", "IM", ["buparvaquone"], None, 60, 90, "OFF_LABEL"),
        ("Imizol", "SC", ["imidocarb"], None, 213, 320, "TABLE"),
        ("imidocarb goat 28", "SC", ["imidocarb"], 28, 213, 320, "TABLE"),
        ("imidocarb 224", "SC", ["imidocarb"], None, 224, 336, "OFF_LABEL"),
        ("Micotil", "SC", ["tilmicosin"], None, 70, 105, "TABLE"),
        ("gentamicin", "IM", ["aminoglycoside"], None, 30, 548, "TABLE"),
        ("Bayticol", "TOPICAL", ["flumethrin"], None, 5, 28, "OFF_LABEL"),
        ("cypermethrin pour-on", "TOPICAL", ["cypermethrin"], None, 8, 3, "TABLE"),
    ],
)
def test_t03_registered_products(
    name: str,
    route: str,
    substances: list[str],
    goat: int | None,
    longest: int | None,
    days: int,
    rule: str,
) -> None:
    hold = _product(route, substances, goat, longest)
    assert hold is not None, name
    assert (hold.days, hold.rule) == (days, rule), name


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("Imizol", 320),
        ("Berenil", 28),
        ("Butox", 28),
        ("Amitraz 12.5%", 28),
        ("Gentamicin", 548),
        ("Tilmicosin", 105),
    ],
)
def test_t03_typed_names(text: str, days: int) -> None:
    hold = ref.unregistered_withdrawal(ref.recognized_substances(text), None)
    assert (hold.days, hold.rule) == (days, "UNREGISTERED"), text
    # With an injection or a topical route the same holds.
    for route in ("IM", "TOPICAL"):
        assert ref.unregistered_withdrawal(ref.recognized_substances(text), route).days == days


def test_t03_off_label_helper_values() -> None:
    assert ref.off_label_days(42) == 63
    assert ref.off_label_days(213) == 320
    assert ref.off_label_days(70) == 105
    assert ref.off_label_days(35) == 53
    assert ref.off_label_days(20) == 30


def test_t03_a_route_mismatched_amitraz_holds_at_least_28() -> None:
    # Registered TOPICAL with a goat value of 7, recorded as given by mouth:
    # the off-label term for the route given (services/medicines
    # ProductFacts.withdrawal_given_by passes the label's stated values).
    hold = _product("ORAL", ["amitraz"], None, 7)
    assert hold is not None and hold.days >= 28


def test_t03_no_hold_is_lower_than_before_this_cluster() -> None:
    """Every registered and typed input of the floored substances holds at
    least what it held without the floors (the floors are only candidates)."""
    labels: list[tuple[int | None, int | None]] = [
        (None, None),
        (0, 0),
        (1, 1),
        (7, 7),
        (20, 20),
        (28, 42),
        (None, 5),
        (None, 70),
        (None, 213),
        (60, 365),
    ]
    for code, _route in ref.GOAT_WITHDRAWAL_FLOOR_DAYS:
        for route in ("ORAL", "SC", "IM", "TOPICAL", None):
            for goat, longest in labels:
                with_floor = _product(route, [code], goat, longest)
                saved = dict(ref.GOAT_WITHDRAWAL_FLOOR_DAYS)
                try:
                    ref.GOAT_WITHDRAWAL_FLOOR_DAYS.clear()  # type: ignore[attr-defined]
                    without = _product(route, [code], goat, longest)
                    typed_without = ref.unregistered_withdrawal([code], route)
                finally:
                    ref.GOAT_WITHDRAWAL_FLOOR_DAYS.update(saved)  # type: ignore[attr-defined]
                assert (with_floor.days if with_floor else 0) >= (without.days if without else 0), (
                    code,
                    route,
                    goat,
                    longest,
                )
                assert ref.unregistered_withdrawal([code], route).days >= typed_without.days
