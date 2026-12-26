"""medicine-register, verification round 2 repair: every member of a refused
class is refused (register CAL-BAKRID C).

The register refuses "any product containing nitrofurans (e.g. furazolidone),
nitroimidazoles (e.g. metronidazole, tinidazole), glycopeptides, ..." and
FSSAI's 2024 amendment bans the three classes, naming members only as
examples. The recogniser reads each class by its name stems as well as by the
names it lists, inside one written word: "nidazol" (the INN stem -nidazole),
"nifur" (the INN stem nifur-) and "nitrofur" anywhere in it, since no
ordinary word holds them, and the glycopeptide stems -vancin and -planin only
where they end it, since "advancing" and "planing" hold them. So:

* a generic member the list does not hold ("Satranidazole 300 mg",
  "Nifuroxazide", "Telavancin") is refused on every record and when a product
  is added, and one already given holds the banned-drug hold;
* the words of a disease target ("Advancing foot rot") and the farm's legal
  drugs (nitazoxanide, nitroxynil, nifedipine, the benzimidazoles) read as
  before.

The tester's oracle is test_medicine_register_independent.py::
test_r2_every_member_of_a_banned_class_is_refused.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from app.models import medicine_reference as ref

from .conftest import owner_with_farm
from .medicine_register_helpers import (
    days_ago,
    make_goat,
    reason,
    record,
    register_product,
    stored,
)

REPO = Path(__file__).resolve().parents[2]
CHECK = "/api/health/events/medicine-check"

# Members of the refused classes by generic name, none of them in the alias
# lists before this repair: read by the class stem, or listed because their
# names carry no stem. Colistimethate is colistin's injectable form.
CLASS_MEMBERS: dict[str, tuple[str, ...]] = {
    "nitroimidazole": (
        "satranidazole",
        "carnidazole",
        "benznidazole",
        "fexinidazole",
        "azanidazole",
        "misonidazole",
        "pimonidazole",
        "propenidazole",
        "nimorazole",
        "delamanid",
        "pretomanid",
        # The INN written without its final e.
        "metronidazol",
    ),
    "nitrofuran": (
        "nifuroxazide",
        "nifuratel",
        "nifurtimox",
        "nifurzide",
        "nifurpirinol",
        "nifurstyrenate",
        "nitrofural",
        "nitrovin",
        "nihydrazone",
        "furazolium",
        "furazidin",
        "nidroxyzone",
    ),
    "glycopeptide": (
        "telavancin",
        "dalbavancin",
        "oritavancin",
        "ramoplanin",
        "actaplanin",
        "decaplanin",
        "ristocetin",
    ),
    "colistin": ("colistimethate",),
}

# How a label, a pack or the crew writes a name: glued strengths and
# formulation suffixes, dose-form prefixes, marks and combinations.
SPELLINGS: tuple[str, ...] = (
    "{name}",
    "{Name}",
    "{NAME}",
    "{Name} 300 mg",
    "{Name}300",
    "{Name}DS",
    "{Name}-Forte",
    "Tab. {Name}",
    "Tab.{Name}",
    "Tab{Name}",
    "Inj {Name}",
    "Susp {Name} 5%",
    "Oxytetracycline + {Name}",
    "{Name}/Ofloxacin",
)
# A name glued to another word: read for every member but those read only by
# a glycopeptide suffix stem (hospital-only injections, never a tablet).
GLUED_SPELLINGS: tuple[str, ...] = ("{Name}Tab", "Ofloxacin{Name}")
SUFFIX_STEM_ONLY = frozenset(
    {"telavancin", "dalbavancin", "oritavancin", "ramoplanin", "actaplanin", "decaplanin"}
)
# The refused classes' stems read anywhere inside one written word (chunk
# aliases): no ordinary word holds them.
CLASS_STEMS = frozenset({"nidazol", "nifur", "nitrofur"})

# The farm's legal drugs and the names nearest the stems: none is banned.
LEGAL_NAMES: tuple[str, ...] = (
    # Dewormers and flukicides (the benzimidazoles end "-dazole", never
    # "-nidazole").
    "Albendazole",
    "Fenbendazole",
    "Oxfendazole",
    "Mebendazole",
    "Flubendazole",
    "Oxibendazole",
    "Thiabendazole",
    "Triclabendazole",
    "Febantel",
    "Netobimin",
    "Levamisole",
    "Tetramisole",
    "Morantel",
    "Pyrantel",
    "Ivermectin",
    "Doramectin",
    "Moxidectin",
    "Eprinomectin",
    "Closantel",
    "Rafoxanide",
    "Oxyclozanide",
    "Niclosamide",
    "Nitroxynil",
    "Clorsulon",
    "Praziquantel",
    "Piperazine",
    # Coccidiostats and antiprotozoals.
    "Toltrazuril",
    "Diclazuril",
    "Amprolium",
    "Decoquinate",
    "Sulfadimidine",
    "Monensin",
    "Imidocarb",
    "Imizol",
    "Diminazene aceturate",
    "Buparvaquone",
    # medicine-fu-01: nitazoxanide (S.O. 4338(E), 2025) and ketoprofen
    # (S.O. 3448(E), 2023) are banned for animal use in India: refused now.
    # Antibiotics.
    "Oxytetracycline",
    "Doxycycline",
    "Penicillin",
    "Ampicillin",
    "Amoxicillin + Clavulanate",
    "Cloxacillin",
    "Ceftiofur",
    "Ceftriaxone",
    "Cefquinome",
    "Gentamicin",
    "Amikacin",
    "Neomycin",
    "Tylosin",
    "Tilmicosin",
    "Erythromycin",
    "Azithromycin",
    "Lincomycin",
    "Enrofloxacin",
    "Ciprofloxacin",
    "Ofloxacin",
    "Levofloxacin",
    "Florfenicol",
    "Trimethoprim",
    "Sulfadiazine",
    "Bacitracin",
    "Polymyxin B",
    "Tiamulin",
    # Pain, fever, allergy, hormones.
    "Meloxicam",
    "Flunixin",
    "Paracetamol",
    "Metamizole",
    "Dexamethasone",
    "Prednisolone",
    "Chlorpheniramine",
    "Pheniramine",
    "Oxytocin",
    "Cloprostenol",
    # Fluids, vitamins and minerals.
    "Calcium borogluconate",
    "Vitamin AD3E",
    "B-complex",
    "Liver tonic",
    "Methionine",
    "Propylene glycol",
    "Zinc sulphate",
    "Ringer lactate",
    # Sedation, antifungals, acaricides, antiseptics and the nearest names.
    "Xylazine",
    "Ketamine",
    "Lignocaine",
    "Midazolam",
    "Diazepam",
    "Ketoconazole",
    "Clotrimazole",
    "Enilconazole",
    "Griseofulvin",
    "Cypermethrin",
    "Deltamethrin",
    "Flumethrin",
    "Fluazuron",
    "Povidone iodine",
    "Chlorhexidine",
    "Furosemide",
    "Nifedipine",
    "Nitroglycerin",
    "Nicotinamide",
)


def _spellings(name: str) -> list[str]:
    spellings = (*SPELLINGS, *(() if name in SUFFIX_STEM_ONLY else GLUED_SPELLINGS))
    return [
        spelling.format(name=name, Name=name.capitalize(), NAME=name.upper())
        for spelling in spellings
    ]


def _members() -> list[tuple[str, str]]:
    return [(code, name) for code, names in CLASS_MEMBERS.items() for name in names]


def _reads(stem: str, text: str) -> bool:
    runs, spaced = ref.text_runs(text)
    return ref.suffix_stem_in_runs(stem, runs, spaced)


# ---------------------------------------------------------------------------
# The recogniser (pure)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("code", "name"), _members(), ids=[name for _c, name in _members()])
def test_r2_every_class_member_is_read_as_its_banned_class(code: str, name: str) -> None:
    for text in _spellings(name):
        assert ref.prohibited_in(ref.recognized_substances(text)) == (code,), text


def test_r2_the_class_stems() -> None:
    stems = {
        item.code: (
            tuple(alias for alias in item.chunk_aliases if alias in CLASS_STEMS),
            item.suffix_stems,
        )
        for item in ref.SUBSTANCES
        if item.suffix_stems or set(item.chunk_aliases) & CLASS_STEMS
    }
    assert stems == {
        "nitrofuran": (("nifur", "nitrofur"), ()),
        "nitroimidazole": (("nidazol",), ()),
        "glycopeptide": ((), ("vancin", "planin")),
        # medicine-fu-01: India's animal-use bans (S.O. 4338(E)) refuse the
        # carbapenems and penems ("-penem") and the oxazolidinones ("-zolid")
        # whole, each read only where its stem ends a word.
        "carbapenem": ((), ("penem",)),
        "oxazolidinone": ((), ("zolid",)),
    }
    # Only refused classes carry stems: a stem never adds a legal substance.
    for code in stems:
        assert code in ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES


@pytest.mark.parametrize(
    "text",
    [
        # A glycopeptide stem followed by more of the word ("-vancin" + g).
        "Advancing foot rot",
        "unadvancing lameness",
        "swift-advancing",
        "Planing mill",
        "wood-planing",
        "planineter",
        # Residual: a glycopeptide name glued to a word that is no
        # formulation suffix (the owner's alias review).
        "TelavancinTab",
        # A stem split by a space (residual misses, on the owner's alias
        # review, like "XPen Strep").
        "Ni furoxazide",
        "Satrani dazole",
        "Telava ncin",
    ],
)
def test_r2_a_stem_reads_inside_one_word_and_a_glycopeptide_stem_at_its_end(text: str) -> None:
    assert ref.recognized_substances(text) == (), text


def test_r2_suffix_stem_in_runs_reads_a_stem_only_where_it_ends_a_word() -> None:
    # The stem ends its run, or comes right before a formulation suffix.
    assert _reads("vancin", "Telavancin")
    assert _reads("vancin", "Telavancin500")
    assert _reads("vancin", "TelavancinDS")
    assert _reads("vancin", "Dalba-vancin")
    assert _reads("planin", "Ramo-pla-nin")
    assert _reads("planin", "Inj.Ramoplanin")
    # Never with more of the word after it, nor across a space.
    assert not _reads("vancin", "advancing")
    assert not _reads("vancin", "TelavancinTab")
    assert not _reads("planin", "planineter")
    assert not _reads("vancin", "Telava ncin")
    # The start is free: a suffix stem may begin anywhere in the word.
    assert _reads("vancin", "Xyzvancin")


@pytest.mark.parametrize("name", LEGAL_NAMES)
def test_r2_no_legal_drug_reads_as_a_banned_class(name: str) -> None:
    reading = ref.recognized_substances(name)
    assert not ref.prohibited_in(reading), (name, reading)
    runs, spaced = ref.text_runs(name)
    for stem in CLASS_STEMS:
        assert not ref.alias_in_runs(stem, runs, spaced, chunk_only=True), (name, stem)
    for item in ref.SUBSTANCES:
        for stem in item.suffix_stems:
            assert not ref.suffix_stem_in_runs(stem, runs, spaced), (name, stem)


# ---------------------------------------------------------------------------
# The record route, the medicine check and the product register
# ---------------------------------------------------------------------------
async def test_r2_a_class_member_is_refused_on_a_pen_and_at_registration(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goats = sorted(
        [(await make_goat(client, owner, f"R2C-{n}", age_days=500))["id"] for n in range(2)]
    )
    for name, banned in (
        ("Nifuratel vaginal tablets", ["nitrofuran"]),
        ("Dalbavancin", ["glycopeptide"]),
        ("Ofloxacin + Satranidazole", ["nitroimidazole"]),
    ):
        pen = await record(
            client,
            owner,
            expect=422,
            scope="bucket",
            bucket="FOUNDATION",
            expected_animal_ids=goats,
            type="TREATMENT",
            product_name=name,
        )
        assert reason(pen) == "PROHIBITED_MEDICINE", name
        assert pen.json()["params"]["substances"] == banned, name
    # A label's composition line naming a member is refused for every kind.
    combo = await register_product(
        client,
        owner,
        "Ofloxa-S",
        composition="Ofloxacin 200 mg + Satranidazole 300 mg",
        expect=422,
    )
    assert combo["reason"] == "PROHIBITED_MEDICINE"
    assert combo["params"]["substances"] == ["nitroimidazole"]
    vial = await register_product(
        client,
        owner,
        "Coly-Mx",
        route="IM",
        composition="Colistimethate sodium 1 MIU",
        expect=422,
    )
    assert vial["params"]["substances"] == ["colistin"]
    for goat in goats:
        assert await stored(goat) == []


async def test_r2_a_class_member_already_given_is_held_as_a_banned_drug(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "R2G", age_days=500))["id"]
    d = days_ago(2)
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat,
            type="TREATMENT",
            date=d,
            product_name="Satranidazole 300 mg",
            route="ORAL",
            prohibited_already_given=True,
        )
    ).json()
    assert event["substances"] == ["nitroimidazole"]
    assert (
        event["withdrawal_until"]
        == (d + timedelta(days=ref.PROHIBITED_GIVEN_HOLD_DAYS)).isoformat()
    )
    assert event["withdrawal_rule"] == "PROHIBITED_GIVEN"
    assert event["medicine_cautions"] == ["PROHIBITED_GIVEN"]


async def test_r2_the_medicine_check_names_a_class_member_as_banned(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "R2K", age_days=500))["id"]
    resp = await client.post(
        CHECK,
        json={
            "type": "TREATMENT",
            "scope": "animal",
            "animal_ids": [goat],
            "product_name": "Nifuroxazide 200 mg",
            "route": "ORAL",
        },
        headers=owner,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["prohibited"] == ["nitrofuran"]


async def test_r2_words_that_carry_no_stem_never_refuse_a_legal_record(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "R2L", age_days=500))["id"]
    d = days_ago(1)
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat,
            type="TREATMENT",
            date=d,
            product_name="Oxytetracycline LA",
            route="IM",
            disease_target="Advancing foot rot",
            # medicine-fu-01: an antibiotic names the vet and the prescription.
            vet_name="Dr. Rao",
            prescription_ref="RX-1",
        )
    ).json()
    assert event["substances"] == ["oxytetracycline"]
    assert event["withdrawal_until"] == (d + timedelta(days=28)).isoformat()
    # medicine-fu-01: nitazoxanide, the antiprotozoal nearest a stem, is now
    # banned for animal use in India in its own right (S.O. 4338(E)).
    await register_product(
        client, owner, "Nitazox 500", composition="Nitazoxanide 500 mg", expect=422
    )
    # A legal coccidiostat registers.
    product = await register_product(
        client, owner, "Diclazuril 2.5%", composition="Diclazuril 2.5% w/v"
    )
    assert product["name"] == "Diclazuril 2.5%"


# ---------------------------------------------------------------------------
# The docs state the class refusal
# ---------------------------------------------------------------------------
def test_r2_the_signoff_page_states_the_class_refusal() -> None:
    signoff = " ".join((REPO / "docs" / "clinical-signoff.md").read_text(encoding="utf-8").split())
    assert (
        "Each banned class is refused whole: a nitrofuran, nitroimidazole or glycopeptide "
        "the reference does not list by name is read by its class's name stem (nidazol, nifur "
        "or nitrofur anywhere in a written word, or a word ending vancin or planin)."
    ) in signoff
