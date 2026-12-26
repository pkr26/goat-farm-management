"""medicine-register, verification round 4 repair: a strength is the label's own
figure (register CAL-DEWORMING's doses by weight; plan design G, R12).

A dose line's ml is the goat's mg divided by the product's strength, typed in
mg per ml when the product is registered, and the crew gives "the dose the app
shows, never more than shown" (P2 step 5). Indian drench labels state the
strength as a percentage ("Levamisole HCl 3% w/v", "Closantel 5% w/v"), the
very line the owner copies into the composition box. 1% w/v is 10 mg per ml,
so a 3 typed for "3%" showed ten times the levamisole dose (a hard maximum of
12 mg/kg) and a 5 for "5%" ten times closantel's (an overdose blinds).

* The register refuses a typed strength that agrees with none of the figures
  the composition or the name states for that ingredient (422
  STRENGTH_MISMATCH, naming each figure and its mg per ml); salt and base
  figures both count, an excipient's figure never does, a combination's
  figures are read for each ingredient, and a line stating no figure is
  unaffected (its strength still shows beside its % w/v in the dialog, the
  list and the dose lines).
* A dose line never works an ml out from a strength its own product's text
  contradicts (mg only), and each line with an ml names the strength it was
  worked out from, so the crew can check it against the bottle's label.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.db import get_sessionmaker
from app.models import medicine_reference as ref
from app.utils import today

from .conftest import owner_with_farm
from .medicine_register_helpers import make_goat, register_product, weigh

CHECK = "/api/health/events/medicine-check"
MEDICINES = "/api/health/medicines"
REPO = Path(__file__).resolve().parents[2]
FRONTEND_MEDICINES = REPO / "frontend" / "src" / "lib" / "medicines.ts"
EN_TS = REPO / "frontend" / "src" / "lib" / "i18n" / "en.ts"
GUIDE = REPO / "docs" / "field-workflows.md"


def figures(text_: str) -> list[tuple[str, str]]:
    return [
        (item.written, ref.format_strength(item.mg_per_ml))
        for _at, item in ref.strength_figures(text_)
    ]


def stated(texts: list[str], substance: str, ingredients: list[str]) -> list[str]:
    return [
        ref.format_strength(item.mg_per_ml)
        for item in ref.stated_strengths(texts, substance, ingredients)
    ]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        # Percentages: 1% w/v is 10 mg per ml, whatever the label's spacing.
        ("Levamisole HCl 3% w/v", [("3% w/v", "30")]),
        ("Levamisole 3 % W/V", [("3% w/v", "30")]),
        ("Closantel sodium 5% w/v", [("5% w/v", "50")]),
        ("Ivermectin 0.08% w/v", [("0.08% w/v", "0.8")]),
        ("Nilverm (Levamisole HCl 3.2% w/v)", [("3.2% w/v", "32")]),
        ("Bay cox5%", [("5%", "50")]),
        ("Fenbendazole 22% w/w granules", [("22% w/w", "220")]),
        # Salt and base.
        (
            "Levamisole HCl 3.0% w/v eq. to levamisole base 2.5% w/v",
            [("3.0% w/v", "30"), ("2.5% w/v", "25")],
        ),
        # A mass per volume.
        ("Fenbendazole 25 mg/ml", [("25 mg/ml", "25")]),
        ("Fenbendazole 25mg/mL", [("25 mg/ml", "25")]),
        ("Fenbendazole 25 mg per ml", [("25 mg/ml", "25")]),
        ("Fenbendazole 2.5 g/100 ml", [("2.5 g/100 ml", "25")]),
        ("Toltrazuril 50 mg in each ml", [("50 mg/ml", "50")]),
        ("Amprolium 30 g per litre", [("30 g/litre", "30")]),
        ("1,000 mg per 100 ml", [("1,000 mg/100 ml", "10")]),
        # A mass under a per-volume heading.
        (
            "Each ml contains: Closantel sodium IP eq. to Closantel 50 mg",
            [("50 mg/ml", "50")],
        ),
        ("Each 5 ml contains Albendazole IP 125 mg", [("125 mg/5 ml", "25")]),
        ("Composition per 100 ml: Fenbendazole 2.5 g", [("2.5 g/100 ml", "25")]),
        ("Each 3 ml contains 100 mg", [("100 mg/3 ml", "33.333")]),
        # No strength in mg per ml: a dose per body weight, a pack size, a
        # bolus's mass, a mass per gram, a bare brand number, a decimal comma.
        ("Closantel 5% w/v; dose 10 mg/kg", [("5% w/v", "50")]),
        ("Closantel 5% w/v, dose 10 mg per kg body weight", [("5% w/v", "50")]),
        ("Closantel 5% w/v, 250 ml pack", [("5% w/v", "50")]),
        ("Each ml contains Levamisole HCl 30 mg. Dose 1 ml per 2.5 kg", [("30 mg/ml", "30")]),
        ("Albendazole 600 mg bolus", []),
        ("Amprolium 200 mg/g", []),
        ("Neomec10", []),
        ("Levamisole HCl", []),
        ("Levamisole 2,5% w/v", []),
        ("0% w/v", []),
    ],
)
def test_r4_the_figures_a_label_line_states_in_mg_per_ml(
    line: str, expected: list[tuple[str, str]]
) -> None:
    assert figures(line) == expected


def test_r4_a_combination_reads_each_ingredients_own_figure() -> None:
    both = ["oxyclozanide", "levamisole"]
    for line in (
        "Oxyclozanide 3% w/v + Levamisole HCl 1.5% w/v",
        "Each ml contains: Oxyclozanide 30 mg, Levamisole HCl 15 mg",
        "Levamisole HCl, 1.5% w/v; Oxyclozanide, 3% w/v",
        "Each ml contains 30 mg of oxyclozanide and 15 mg of levamisole hcl",
    ):
        assert stated([line], "oxyclozanide", both) == ["30"], line
        assert stated([line], "levamisole", both) == ["15"], line
    # A sole ingredient owns its composition's figures (the name is read only
    # when the composition states none), one figure per strength.
    sole = ref.stated_strengths(
        ["Levamisole HCl 3% w/v", "Levamisole 3% drench"], "levamisole", ["levamisole"]
    )
    assert [(item.written, item.mg_per_ml) for item in sole] == [("3% w/v", Decimal("30"))]


@pytest.mark.parametrize(
    "line",
    [
        "Levamisole HCl IP 1.5% w/v, Methyl Paraben IP 0.15% w/v",
        "Levamisole HCl IP 1.5% w/v Methylparaben IP 0.15% w/v",
        "Levamisole HCl IP 1.5% w/v (Preservative: benzyl alcohol 0.15% w/v)",
        "Levamisole HCl IP 1.5% w/v; Sorbitol solution 70% q.s.",
        "Water for injection q.s. Levamisole HCl 1.5% w/v",
    ],
)
def test_r4_an_excipients_figure_is_never_the_drugs(line: str) -> None:
    """A 1.5 typed for levamisole's "1.5% w/v" must not pass as an
    excipient's 0.15%: an excipient's figures are its own."""
    assert stated([line], "levamisole", ["levamisole"]) == ["15"], line
    assert ref.strength_contradiction([line], "levamisole", ["levamisole"], Decimal("1.5"))
    assert ref.strength_contradiction([line], "levamisole", ["levamisole"], Decimal("15")) == ()


def test_r4_a_lines_opening_figure_and_an_unknown_brand_belong_to_a_sole_ingredient() -> None:
    assert stated(["Fenzol 2.5%"], "fenbendazole", ["fenbendazole"]) == ["25"]
    assert stated(["3% w/v"], "levamisole", ["levamisole"]) == ["30"]
    # Read for a combination only where a part names the ingredient.
    assert stated(["3% w/v"], "levamisole", ["levamisole", "oxyclozanide"]) == []
    assert stated(
        ["Clomecvet (Ivermectin 0.1% w/v + Closantel 5% w/v)"],
        "closantel",
        ["ivermectin", "closantel"],
    ) == ["50"]
    # A recognised ingredient's name wins over an excipient's word in its part.
    assert stated(["Benzyl penicillin 30%"], "penicillin", ["penicillin"]) == ["300"]


def test_r4_the_composition_states_the_strength_and_the_name_only_when_it_states_none() -> None:
    """A name typed with another figure never widens what a strength may be:
    the label's composition line wins (a 15 typed after a name saying 1.5%
    would be twice the dose of a 3% w/v drench)."""
    texts = ["Levamisole HCl 3% w/v", "Levamisole 1.5% drench"]
    assert stated(texts, "levamisole", ["levamisole"]) == ["30"]
    (wrong,) = ref.strength_contradiction(texts, "levamisole", ["levamisole"], Decimal("15"))
    assert wrong.written == "3% w/v"
    assert ref.strength_contradiction(texts, "levamisole", ["levamisole"], Decimal("30")) == ()
    # The name counts when the composition states no figure for the drug.
    assert stated(
        ["Levamisole hydrochloride IP", "Levamisole 3%"], "levamisole", ["levamisole"]
    ) == ["30"]
    # A combination: per ingredient, the composition first.
    both = ["oxyclozanide", "levamisole"]
    texts = ["Oxyclozanide 3% w/v + Levamisole HCl", "Nilzan: levamisole 1.5%"]
    assert stated(texts, "oxyclozanide", both) == ["30"]
    assert stated(texts, "levamisole", both) == ["15"]


def test_r4_a_strength_agrees_with_a_figure_to_its_stored_precision() -> None:
    third = Decimal(100) / Decimal(3)
    assert ref.strength_agrees(Decimal("30"), Decimal("30"))
    assert ref.strength_agrees(Decimal("30.0004"), Decimal("30"))
    assert not ref.strength_agrees(Decimal("3"), Decimal("30"))
    assert ref.strength_agrees(Decimal("33.333"), third)
    assert ref.strength_agrees(Decimal("33.33"), third)
    assert not ref.strength_agrees(Decimal("33.3"), third)
    assert not ref.strength_agrees(Decimal("29.99"), Decimal("30"))
    texts = ["Levamisole HCl 3% w/v", "Levamisole 3% drench"]
    assert ref.strength_contradiction(texts, "levamisole", ["levamisole"], Decimal("30")) == ()
    (wrong,) = ref.strength_contradiction(texts, "levamisole", ["levamisole"], Decimal("3"))
    assert (wrong.written, wrong.mg_per_ml) == ("3% w/v", Decimal("30"))
    # Nothing stated: nothing to contradict.
    assert (
        ref.strength_contradiction(
            ["Levamisole HCl", "Levamisole drench"], "levamisole", ["levamisole"], Decimal("3")
        )
        == ()
    )
    assert Decimal("10") == ref.PERCENT_W_V_MG_PER_ML


async def _register(
    client: httpx.AsyncClient, owner: dict[str, str], body: dict[str, Any]
) -> httpx.Response:
    payload = {"kind": "MEDICINE", "route": "ORAL", **body}
    return await client.post(MEDICINES, json=payload, headers=owner)


async def _products(client: httpx.AsyncClient, owner: dict[str, str]) -> list[str]:
    resp = await client.get(MEDICINES, headers=owner)
    assert resp.status_code == 200, resp.text
    return [product["name"] for product in resp.json()["products"]]


async def test_r4_a_percentage_typed_as_mg_per_ml_is_refused(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    levamisole = {
        "name": "Levamisole 3% drench",
        "composition": "Levamisole HCl 3% w/v",
        "ingredients": [{"substance": "levamisole", "mg_per_ml": 3}],
    }
    refused = await _register(client, owner, levamisole)
    assert refused.status_code == 422, refused.text
    body = refused.json()
    assert body["reason"] == "STRENGTH_MISMATCH"
    assert body["params"] == {
        "substance": "levamisole",
        "typed": "3",
        "stated": ["3% w/v"],
        "mg_per_ml": ["30"],
    }
    assert body["detail"] == (
        "The strength entered for levamisole (3 mg per ml) is not the label's "
        "(3% w/v = 30 mg per ml): enter the strength in mg per ml (1% w/v is 10 mg per ml)"
    )
    # Refused before any write.
    assert await _products(client, owner) == []
    closantel = {
        "name": "Closantel 5% suspension",
        "composition": "Closantel sodium 5% w/v",
        "ingredients": [{"substance": "closantel", "mg_per_ml": 5}],
    }
    wrong = await _register(client, owner, closantel)
    assert wrong.status_code == 422, wrong.text
    assert wrong.json()["params"]["mg_per_ml"] == ["50"]
    # The label's figure in mg per ml is accepted.
    levamisole["ingredients"] = [{"substance": "levamisole", "mg_per_ml": 30}]
    closantel["ingredients"] = [{"substance": "closantel", "mg_per_ml": 50}]
    assert (await _register(client, owner, levamisole)).status_code == 201
    assert (await _register(client, owner, closantel)).status_code == 201
    assert sorted(await _products(client, owner)) == [
        "Closantel 5% suspension",
        "Levamisole 3% drench",
    ]


async def test_r4_the_names_figure_salt_and_base_and_per_volume_lines(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    # The name states the percentage, the composition none.
    named = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole hydrochloride IP",
        ingredients=[("levamisole", 3.0)],
        expect=422,
    )
    assert named["params"]["stated"] == ["3%"]
    # Salt and base: either figure, except for a drug dosed never above the
    # dose shown (levamisole, the salicylanilides), which takes only the
    # highest (round-5 audit: a base figure taken for levamisole
    # hydrochloride's would show about a fifth more than its 12 mg/kg hard
    # maximum).
    await register_product(
        client,
        owner,
        "Lev 30",
        composition="Levamisole HCl 3% w/v eq. to levamisole base 2.5% w/v",
        ingredients=[("levamisole", 30.0)],
    )
    base = await register_product(
        client,
        owner,
        "Lev 25",
        composition="Levamisole HCl 3% w/v eq. to levamisole base 2.5% w/v",
        ingredients=[("levamisole", 25.0)],
        expect=422,
    )
    assert base["params"]["mg_per_ml"] == ["30"]
    for strength in (50.0, 46.0):
        await register_product(
            client,
            owner,
            f"Oxy {strength:g}",
            composition="Oxytetracycline HCl 5% w/v eq. to oxytetracycline 4.6% w/v",
            ingredients=[("oxytetracycline", strength)],
        )
    salt = await register_product(
        client,
        owner,
        "Lev salt",
        composition="Levamisole HCl 3% w/v eq. to levamisole base 2.5% w/v",
        ingredients=[("levamisole", 2.5)],
        expect=422,
    )
    assert salt["params"]["mg_per_ml"] == ["30"]
    # Per volume: "Each 5 ml contains albendazole 125 mg" is 25 mg per ml.
    per_five = await register_product(
        client,
        owner,
        "Albomar",
        composition="Each 5 ml contains Albendazole IP 125 mg",
        ingredients=[("albendazole", 125.0)],
        expect=422,
    )
    assert (per_five["params"]["stated"], per_five["params"]["mg_per_ml"]) == (
        ["125 mg/5 ml"],
        ["25"],
    )
    await register_product(
        client,
        owner,
        "Albomar",
        composition="Each 5 ml contains Albendazole IP 125 mg",
        ingredients=[("albendazole", 25.0)],
    )
    await register_product(
        client,
        owner,
        "Fenzol",
        composition="Fenbendazole 25 mg/ml",
        ingredients=[("fenbendazole", 2.5)],
        expect=422,
    )
    # An excipient's figure is never the drug's: 1.5 for "1.5% w/v" is refused
    # although the paraben's 0.15% w/v is 1.5 mg per ml.
    paraben = await register_product(
        client,
        owner,
        "Levisol drench",
        composition="Levamisole HCl IP 1.5% w/v, Methyl Paraben IP 0.15% w/v",
        ingredients=[("levamisole", 1.5)],
        expect=422,
    )
    assert (paraben["params"]["stated"], paraben["params"]["mg_per_ml"]) == (["1.5% w/v"], ["15"])
    await register_product(
        client,
        owner,
        "Levisol drench",
        composition="Levamisole HCl IP 1.5% w/v, Methyl Paraben IP 0.15% w/v",
        ingredients=[("levamisole", 15.0)],
    )


async def test_r4_a_combinations_strengths_are_each_checked(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    composition = "Oxyclozanide 3% w/v + Levamisole HCl 1.5% w/v"
    for oxy, lev, refused in ((3.0, 15.0, "oxyclozanide"), (15.0, 30.0, "oxyclozanide")):
        body = await register_product(
            client,
            owner,
            "Nilzan",
            composition=composition,
            ingredients=[("oxyclozanide", oxy), ("levamisole", lev)],
            expect=422,
        )
        assert body["params"]["substance"] == refused
    only_lev = await register_product(
        client,
        owner,
        "Nilzan",
        composition=composition,
        ingredients=[("oxyclozanide", 30.0), ("levamisole", 1.5)],
        expect=422,
    )
    assert (only_lev["params"]["substance"], only_lev["params"]["mg_per_ml"]) == (
        "levamisole",
        ["15"],
    )
    await register_product(
        client,
        owner,
        "Nilzan",
        composition=composition,
        ingredients=[("oxyclozanide", 30.0), ("levamisole", 15.0)],
    )


async def test_r4_a_line_stating_no_figure_is_unaffected(client: httpx.AsyncClient) -> None:
    """Nothing to check the strength against: it is stored and doses by it (the
    Medicines page shows it beside its % w/v, and the record form names it
    above the dose lines, for the owner and the crew to check)."""
    owner = await owner_with_farm(client)
    product = await register_product(
        client,
        owner,
        "Levamisole drench",
        composition="Levamisole HCl",
        ingredients=[("levamisole", 30.0)],
    )
    assert product["ingredients"] == [{"substance": "levamisole", "mg_per_ml": 30.0}]
    goat = await make_goat(client, owner, "R4-1", age_days=500)
    await weigh(client, owner, goat["id"], 22.4, today())
    resp = await client.post(
        CHECK,
        json={
            "type": "DEWORMING",
            "animal_ids": [goat["id"]],
            "product_ids": [product["id"]],
        },
        headers=owner,
    )
    assert resp.status_code == 200, resp.text
    (line,) = resp.json()["doses"]
    assert (line["mg"], line["ml"], line["note"]) == (268.8, 8.9, None)


async def test_r4_the_reviewers_probe_now_doses_by_the_labels_strength(
    client: httpx.AsyncClient,
) -> None:
    """Round 4's probe: a goat weighed 22.4 kg today; 'Levamisole HCl 3% w/v'
    typed as 3 showed 89.6 ml (120 mg/kg) and 'Closantel sodium 5% w/v' typed
    as 5 showed 44.8 ml (100 mg/kg). Both are refused; at the label's mg per ml
    the doses are 8.9 ml (12 mg/kg, never above) and 4.4 ml (10 mg/kg)."""
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "STR-1", sex="F", bucket="FOUNDATION", age_days=500)
    await weigh(client, owner, goat["id"], 22.4, today())
    for name, composition, substance, typed in (
        ("Levamisole 3% drench", "Levamisole HCl 3% w/v", "levamisole", 3.0),
        ("Closantel 5% suspension", "Closantel sodium 5% w/v", "closantel", 5.0),
    ):
        await register_product(
            client,
            owner,
            name,
            composition=composition,
            ingredients=[(substance, typed)],
            expect=422,
        )
    lev = await register_product(
        client,
        owner,
        "Levamisole 3% drench",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30.0)],
    )
    clo = await register_product(
        client,
        owner,
        "Closantel 5% suspension",
        composition="Closantel sodium 5% w/v",
        ingredients=[("closantel", 50.0)],
    )
    assert [lev["ingredients"], clo["ingredients"]] == [
        [{"substance": "levamisole", "mg_per_ml": 30.0}],
        [{"substance": "closantel", "mg_per_ml": 50.0}],
    ]
    doses: dict[str, tuple[float, float, float]] = {}
    for product in (lev, clo):
        resp = await client.post(
            CHECK,
            json={
                "type": "DEWORMING",
                "animal_ids": [goat["id"]],
                "product_ids": [product["id"]],
            },
            headers=owner,
        )
        assert resp.status_code == 200, resp.text
        (line,) = resp.json()["doses"]
        (ingredient,) = product["ingredients"]
        doses[line["substance"]] = (line["mg"], line["ml"], ingredient["mg_per_ml"])
    assert doses == {"levamisole": (268.8, 8.9, 30.0), "closantel": (224.0, 4.4, 50.0)}
    # Never above the register's dose: ml x strength / weight.
    for mg_per_kg, (_mg, ml, strength) in zip(
        (Decimal("12"), Decimal("10")), (doses["levamisole"], doses["closantel"]), strict=True
    ):
        assert Decimal(str(ml)) * Decimal(str(strength)) / Decimal("22.4") <= mg_per_kg


async def test_r4_a_dose_line_never_works_an_ml_out_from_a_contradicted_strength(
    client: httpx.AsyncClient,
) -> None:
    """A stored strength its own product's composition contradicts (a row the
    register now refuses, made here by hand) gives the mg only."""
    owner = await owner_with_farm(client)
    product = await register_product(
        client,
        owner,
        "Levamisole 3% drench",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30.0)],
    )
    async with get_sessionmaker()() as db:
        await db.execute(
            text(
                "UPDATE medicine_product_substances SET mg_per_ml = 3 "
                "WHERE product_id = :id AND substance = 'levamisole'"
            ),
            {"id": product["id"]},
        )
        await db.commit()
    goat = await make_goat(client, owner, "R4-2", age_days=500)
    await weigh(client, owner, goat["id"], 22.4, today())
    resp = await client.post(
        CHECK,
        json={"type": "DEWORMING", "animal_ids": [goat["id"]], "product_ids": [product["id"]]},
        headers=owner,
    )
    assert resp.status_code == 200, resp.text
    (line,) = resp.json()["doses"]
    assert (line["mg"], line["ml"], line["note"]) == (268.8, None, "NO_STRENGTH")
    # The check's contract is unchanged: a dose line carries no strength of
    # its own (the record form reads it from the product).
    assert "mg_per_ml" not in line


def test_r4_the_strength_rule_is_unit_arithmetic_only() -> None:
    """No clinical value: 1% w/v is 1 g in 100 ml; the dose rates the ml is
    worked out from are still the register's."""
    assert Decimal(1000) / Decimal(100) == ref.PERCENT_W_V_MG_PER_ML
    assert ref.GOAT_DRENCH_DOSE_MG_PER_KG["levamisole"] == Decimal("12")
    assert ref.GOAT_DRENCH_DOSE_MG_PER_KG["closantel"] == Decimal("10")


def _en(key: str) -> str:
    match = re.search(
        rf'^\s*{re.escape(json.dumps(key))}:\s*\n?\s*(".*?"),\s*$',
        EN_TS.read_text(encoding="utf-8"),
        re.M,
    )
    assert match is not None, key
    value: str = json.loads(match.group(1))
    return value


def test_r4_the_client_and_the_procedure_say_the_same_unit_rule() -> None:
    """The Medicines page's % w/v beside a strength divides by the server's
    factor, and P1 step 3 (the page and the field guide, word for word)
    tells the owner to multiply a label's % w/v by 10."""
    client = re.search(
        r"^export const PERCENT_W_V_MG_PER_ML = (\d+);$",
        FRONTEND_MEDICINES.read_text(encoding="utf-8"),
        re.M,
    )
    assert client is not None
    assert Decimal(client.group(1)) == ref.PERCENT_W_V_MG_PER_ML
    step = _en("medicines.procedure.step3")
    assert "enter its strength in mg per ml" in step
    assert "a label's % w/v times 10 (3% w/v is 30 mg per ml)" in step
    assert (
        "The app refuses a strength that is not the composition line's figure for the "
        "ingredient, or the name's when the composition gives none."
    ) in step
    assert step in " ".join(GUIDE.read_text(encoding="utf-8").split())
    assert "3% w/v is 30 mg per ml" in _en("medicines.dialog.strengthHint")
