"""Every AnimalOut field is classified for field-level authorization (security-06).

``app.api._shared.animal_out`` is the one place an AnimalOut is built, and the
one place its fields are withheld from a caller who lacks a permission. The
exit narrative (``status_notes``) joined AnimalOut after those masking blocks
were written, and nobody added it to them. So the Animal Mover, the
Accountant and the vet read the free text typed with a death or a sale
("Vet suspects PPR; carcass buried", "Sold to Ramesh for 15000 cash") that
the same serializer hides from them in every structured field.

This module stops a new field from slipping through the same way. Every
AnimalOut field is listed here exactly once: in OPERATIONAL (every
animals.view holder sees it) or in MASKED (who is shown it, and what anyone
else receives instead). A field added to AnimalOut fails
test_every_animal_out_field_is_classified until someone decides which.
test_animal_out_masks_each_field_as_classified then calls animal_out for
every combination of the permissions that gate a field, for the role presets
that can read animals and for the owner, in every herd status, so a
classification the serializer does not honour fails as well.
"""

from collections.abc import Callable, Iterator, Set
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import combinations
from typing import get_args

import pytest
from pydantic import BaseModel

from app.api._shared import AnimalComputedFacts, animal_out
from app.models import Animal, AnimalStatus
from app.permissions import ALL_PERMISSIONS, ROLE_PRESETS
from app.schemas.animals import AnimalOut, AnimalStatusStr

REFERENCE_DATE = date(2026, 12, 1)
HERD_STATUSES: tuple[str, ...] = get_args(AnimalStatusStr)

# (caller's permissions, the animal's herd status) -> is the caller shown it?
Shown = Callable[[Set[str], str], bool]


def needs(*codes: str) -> Shown:
    """Shown to a caller who holds every one of ``codes``."""
    required = frozenset(codes)

    def shown(permissions: Set[str], _status: str) -> bool:
        return required <= permissions

    return shown


def needs_one_of(*codes: str) -> Shown:
    """Shown to a caller who holds at least one of ``codes``."""
    options = frozenset(codes)

    def shown(permissions: Set[str], _status: str) -> bool:
        return bool(options & permissions)

    return shown


# The exit narrative is read with the exit it describes (security-06): a
# death's story is clinical, a sale's is commercial (price, buyer, cash) and a
# cull's mixes the clinical reason with the price. Any other status needs
# health.view, like the animal's own notes. Spelled out here rather than
# imported, so a change to the rule in animal_out has to be made here too.
EXIT_NARRATIVE_AUDIENCE: dict[str, frozenset[str]] = {
    "ACTIVE": frozenset({"health.view"}),
    "DEAD": frozenset({"health.view"}),
    "SOLD": frozenset({"finance.view"}),
    "CULLED": frozenset({"health.view", "finance.view"}),
}


def exit_narrative(permissions: Set[str], status: str) -> bool:
    return EXIT_NARRATIVE_AUDIENCE[status] <= permissions


# Without health.view, movement_restricted reads as the effective hold (the
# stored restriction OR a scheduled-disease suspicion): the caller learns the
# animal may not move, as every move guard says anyway, but not why.
EFFECTIVE_HOLD = object()


@dataclass(frozen=True)
class Masked:
    """A field animal_out withholds from a caller it is not shown to."""

    shown: Shown
    # What that caller receives instead (EFFECTIVE_HOLD: see above).
    hidden: object


# Visible to every animals.view holder: identity, lineage, phenotype, where
# the animal is and whether it is still in the herd, and the measurements the
# crew records and acts on.
OPERATIONAL: frozenset[str] = frozenset(
    {
        "id",
        "tag_number",
        "name",
        "breed",
        "sex",
        "date_of_birth",
        "estimated_dob",
        "birth_type",
        "source",
        "dam_id",
        "sire_id",
        "birth_weight",
        "coat_color",
        "horned",
        "current_bucket",
        "status",
        "status_date",
        "days_in_current_bucket",
        "age_months",
        "latest_weight_kg",
        # The weight at sale is an operational fact like the latest weight;
        # the price it fetched is masked below.
        "sale_weight_kg",
        # A male kept as a sire stays out of the sale draft (decision-7-extras).
        "retain_as_sire",
        "created_at",
    }
)

MASKED: dict[str, Masked] = {
    # Money: what was paid for the animal and what it fetched, and from whom.
    "purchase_price": Masked(needs_one_of("finance.view", "purchases.view"), None),
    "sale_price": Masked(needs("finance.view"), None),
    "buyer_name": Masked(needs("finance.view"), None),
    # Procurement: who the stock came from, and when.
    "purchase_date": Masked(needs("purchases.view"), None),
    "seller_name": Masked(needs("purchases.view"), None),
    # Breeding-programme verdicts.
    "cull_candidate": Masked(needs("breeding.view"), False),
    "is_breeding_ready": Masked(needs("breeding.view"), False),
    "is_currently_pregnant": Masked(needs("breeding.view"), False),
    # Clinical: holds and suspicions, deaths, and the animal's own free text.
    "movement_restricted": Masked(needs("health.view"), EFFECTIVE_HOLD),
    "restriction_reason": Masked(needs("health.view"), None),
    "suspected_scheduled_disease": Masked(needs("health.view"), False),
    "suspected_disease": Masked(needs("health.view"), None),
    "authority_notified_at": Masked(needs("health.view"), None),
    "restriction_cleared_at": Masked(needs("health.view"), None),
    "restriction_cleared_by_id": Masked(needs("health.view"), None),
    "restriction_clearance_reference": Masked(needs("health.view"), None),
    "restriction_version": Masked(needs("health.view"), 0),
    "mortality_cause": Masked(needs("health.view"), None),
    "mortality_cause_code": Masked(needs("health.view"), None),
    "disposal_method": Masked(needs("health.view"), None),
    "necropsy_done": Masked(needs("health.view"), False),
    "necropsy_findings": Masked(needs("health.view"), None),
    "mortality_reported_at": Masked(needs("health.view"), None),
    "notes": Masked(needs("health.view"), None),
    # The exit narrative typed with a sale, death or cull, plus the server's
    # advisories (security-06).
    "status_notes": Masked(exit_narrative, None),
}

# The permissions any mask above depends on.
GATING_PERMISSIONS = ("finance.view", "purchases.view", "breeding.view", "health.view")


def unclassified(model: type[BaseModel]) -> set[str]:
    return set(model.model_fields) - OPERATIONAL - MASKED.keys()


def hidden_value(rule: Masked, animal: Animal) -> object:
    if rule.hidden is EFFECTIVE_HOLD:
        return bool(animal.movement_restricted or animal.suspected_scheduled_disease)
    return rule.hidden


def held_doe(status: str) -> tuple[Animal, AnimalComputedFacts]:
    """A bought, pregnant doe carrying every sensitive fact AnimalOut can show.

    Not a row the database would accept: its check constraints keep sale
    facts to SOLD and CULLED, death facts to DEAD, and pair a suspicion with
    a stored restriction. animal_out masks field by field whatever the
    status, so one animal with everything set proves each mask in every
    status. The suspicion with no stored restriction is the one state in
    which the masked movement_restricted differs from the stored flag.
    """
    exited = status != AnimalStatus.ACTIVE.value
    animal = Animal(
        id=101,
        farm_id=1,
        tag_number="OSM-101",
        name="Lakshmi",
        breed="Osmanabadi",
        sex="F",
        date_of_birth=date(2024, 6, 15),
        estimated_dob=None,
        birth_type=None,
        source="PURCHASED",
        purchase_date=date(2025, 1, 10),
        purchase_price=Decimal("4321.00"),
        seller_name="Armoor shandy trader",
        purchase_batch_id=None,
        dam_id=None,
        sire_id=None,
        birth_weight=None,
        current_bucket="PREGNANCY_EARLY",
        status=status,
        status_date=date(2026, 11, 30) if exited else None,
        status_notes="Vet suspects PPR; sold to Ramesh for 15000 cash",
        sale_price=Decimal("15000.00"),
        buyer_name="Ramesh",
        sale_weight_kg=Decimal("31.50"),
        cull_candidate=True,
        retain_as_sire=False,
        movement_restricted=False,
        restriction_reason="Suspected PPR in the pen",
        suspected_scheduled_disease=True,
        suspected_disease="PPR",
        authority_notified_at=date(2026, 11, 29),
        restriction_cleared_at=datetime(2026, 6, 1, 9, 30, tzinfo=UTC),
        restriction_cleared_by_id=7,
        restriction_clearance_reference="AHD-2026-17",
        restriction_version=2,
        mortality_cause="Frothing and diarrhoea",
        mortality_cause_code="PPR_SUSPECTED",
        disposal_method="DEEP_BURIAL",
        necropsy_done=True,
        necropsy_findings="Erosions in the mouth",
        mortality_reported_at=date(2026, 11, 30),
        coat_color="black",
        horned=True,
        notes="Owner's private note",
        created_at=datetime(2025, 1, 10, 6, 0, tzinfo=UTC),
    )
    computed = AnimalComputedFacts(
        latest_weight_kg=31.5, days_in_current_bucket=40, is_currently_pregnant=True
    )
    return animal, computed


def breeding_ready_doe() -> tuple[Animal, AnimalComputedFacts]:
    """An open, unheld doe of breeding age and weight in FOUNDATION: the one
    kind of animal whose is_breeding_ready reads True when shown."""
    animal = Animal(
        id=102,
        farm_id=1,
        tag_number="OSM-102",
        name=None,
        breed="Osmanabadi",
        sex="F",
        date_of_birth=date(2024, 9, 1),
        estimated_dob=None,
        birth_type="TWIN",
        source="BORN",
        purchase_date=None,
        purchase_price=None,
        seller_name=None,
        purchase_batch_id=None,
        dam_id=101,
        sire_id=None,
        birth_weight=2.4,
        current_bucket="FOUNDATION",
        status="ACTIVE",
        status_date=None,
        status_notes=None,
        sale_price=None,
        buyer_name=None,
        sale_weight_kg=None,
        cull_candidate=False,
        retain_as_sire=False,
        movement_restricted=False,
        restriction_reason=None,
        suspected_scheduled_disease=False,
        suspected_disease=None,
        authority_notified_at=None,
        restriction_cleared_at=None,
        restriction_cleared_by_id=None,
        restriction_clearance_reference=None,
        restriction_version=0,
        mortality_cause=None,
        mortality_cause_code=None,
        disposal_method=None,
        necropsy_done=False,
        necropsy_findings=None,
        mortality_reported_at=None,
        coat_color="black_patched",
        horned=False,
        notes=None,
        created_at=datetime(2024, 9, 1, 7, 0, tzinfo=UTC),
    )
    computed = AnimalComputedFacts(
        latest_weight_kg=30.0, days_in_current_bucket=12, is_currently_pregnant=False
    )
    return animal, computed


def cases() -> Iterator[tuple[str, Animal, AnimalComputedFacts]]:
    for status in HERD_STATUSES:
        animal, computed = held_doe(status)
        yield f"held doe, {status}", animal, computed
    animal, computed = breeding_ready_doe()
    yield "breeding-ready doe", animal, computed


def callers() -> Iterator[tuple[str, frozenset[str]]]:
    """Every combination of the gating permissions on top of animals.view,
    each role preset that can read animals, and the owner's full catalog."""
    for size in range(len(GATING_PERMISSIONS) + 1):
        for combo in combinations(GATING_PERMISSIONS, size):
            yield "+".join(("animals.view", *combo)), frozenset({"animals.view", *combo})
    for preset in ROLE_PRESETS:
        if "animals.view" in preset["permissions"]:
            yield f"preset {preset['code']}", frozenset(preset["permissions"])
    yield "owner", frozenset(ALL_PERMISSIONS)


def test_every_animal_out_field_is_classified() -> None:
    both = OPERATIONAL & MASKED.keys()
    assert not both, f"Classified as both operational and masked: {sorted(both)}"
    missing = unclassified(AnimalOut)
    assert not missing, (
        f"New AnimalOut field(s) {sorted(missing)}: decide who may read each one. Add it "
        "to OPERATIONAL if every animals.view holder may, or mask it in "
        "app.api._shared.animal_out and add it to MASKED with the permissions that "
        "reveal it."
    )
    stale = (OPERATIONAL | MASKED.keys()) - set(AnimalOut.model_fields)
    assert not stale, f"Classified fields AnimalOut no longer has: {sorted(stale)}"


def test_a_new_animal_out_field_fails_until_it_is_classified() -> None:
    class AnimalOutWithANewField(AnimalOut):
        vet_phone: str | None = None

    assert unclassified(AnimalOutWithANewField) == {"vet_phone"}


def test_every_herd_status_has_an_exit_narrative_audience() -> None:
    """A new herd status fails here until someone decides who may read the
    narrative typed with it."""
    assert set(EXIT_NARRATIVE_AUDIENCE) == set(HERD_STATUSES)
    assert set(HERD_STATUSES) == {status.value for status in AnimalStatus}


def test_each_mask_is_proved_by_a_case() -> None:
    """Every masked field holds something other than its hidden value in at
    least one case, so the truth table below really shows it being hidden."""
    unproved = {
        field
        for field, rule in MASKED.items()
        if all(
            getattr(
                animal_out(animal, REFERENCE_DATE, permissions=ALL_PERMISSIONS, computed=computed),
                field,
            )
            == hidden_value(rule, animal)
            for _label, animal, computed in cases()
        )
    }
    assert not unproved, f"No case shows these masks doing anything: {sorted(unproved)}"


@pytest.mark.parametrize(
    ("caller", "permissions"), list(callers()), ids=[name for name, _ in callers()]
)
def test_animal_out_masks_each_field_as_classified(
    caller: str, permissions: frozenset[str]
) -> None:
    for label, animal, computed in cases():
        full = animal_out(animal, REFERENCE_DATE, permissions=ALL_PERMISSIONS, computed=computed)
        seen = animal_out(animal, REFERENCE_DATE, permissions=permissions, computed=computed)
        for field in sorted(OPERATIONAL):
            assert getattr(seen, field) == getattr(full, field), (caller, label, field)
        for field, rule in MASKED.items():
            expected = (
                getattr(full, field)
                if rule.shown(permissions, animal.status)
                else hidden_value(rule, animal)
            )
            assert getattr(seen, field) == expected, (caller, label, field)
