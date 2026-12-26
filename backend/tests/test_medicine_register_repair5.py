"""medicine-register, round-5 repair: a goat's doses are counted per source.

Verification round 5 found that a goat's row was read as a set of distinct
substances: two registered products that both give closantel (or levamisole)
were one closantel to the cautions, while the dose lines showed a full dose of
each, so the app itself told the crew to give 20 mg/kg closantel or 24 mg/kg
levamisole (register Q18: never two salicylanilides within 21 days, their
overdose blinds; CAL-DEWORMING: levamisole 12 mg/kg is a hard maximum), and
the record saved unmarked. The class: a dose counted per distinct substance.
Its instances, each pinned here:

* the row's own sources: two products (or a product and a combination) of
  one drug, levamisole with tetramisole, two parts of typed text, at one-goat
  and pen scope, in the check and the write; the dose lines show each drug
  once (DOUBLE_DOSE note) and never add up to a double dose;
* a second levamisole dose on a day the goat already had one on another
  record (its dose spans meet), as the organophosphate's same-day rule reads;
* (the round-4 class, strength units) a bolus, tablet or powder registered
  with its mg per unit or per gram as mg per ml: refused, and never an ml;
* (withdrawal for every route) a medicine recorded as given by another route
  than its registered one holds for the longer of the two routes, and a dose
  by mouth is never shown for a record given by injection.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.db import get_engine
from app.models import medicine_reference as ref
from app.services import medicines as medicine_service
from app.utils import today

from .conftest import owner_with_farm
from .medicine_register_helpers import (
    days_ago,
    make_goat,
    record,
    register_product,
    stored,
    weigh,
)

CHECK = "/api/health/events/medicine-check"
MEDICINES = "/api/health/medicines"
REPO = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO / "backend"
FRONTEND_MEDICINES = REPO / "frontend" / "src" / "lib" / "medicines.ts"
MIGRATION_FILE = "c7e9a1b3d5f0_medicine_double_dose_caution.py"
PREVIOUS_FILE = "d2f4a6c8e0b3_medicine_register.py"
WEIGHT_KG = 22.4


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def check(client: httpx.AsyncClient, owner: dict[str, str], **body: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"scope": "animal", **body}
    resp = await client.post(CHECK, json=payload, headers=owner)
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = resp.json()
    return out


def cautions_of(answer: dict[str, Any]) -> list[tuple[str, int | None, dict[str, Any]]]:
    return [
        (caution["kind"], caution["animal_id"], caution.get("params") or {})
        for caution in answer["cautions"]
    ]


def kinds_of(resp: httpx.Response) -> list[str]:
    params: dict[str, Any] = resp.json().get("params") or {}
    found: list[str] = list(params.get("kinds") or [])
    return found


def lines_of(answer: dict[str, Any], animal_id: int) -> list[tuple[int | None, str | None, str]]:
    """(product, substance, note or 'DOSE') of each of the goat's dose lines."""
    return [
        (line["product_id"], line["substance"], line["note"] or "DOSE")
        for line in answer["doses"]
        if line["animal_id"] == animal_id
    ]


def mg_of(answer: dict[str, Any], animal_id: int, substance: str) -> float:
    """The total mg of ``substance`` the goat's dose lines tell the crew to give."""
    return sum(
        float(line["mg"])
        for line in answer["doses"]
        if line["animal_id"] == animal_id
        and line["substance"] == substance
        and line["mg"] is not None
    )


async def weighed_male(client: httpx.AsyncClient, owner: dict[str, str], tag: str) -> int:
    """A 17-month male in MALE_KIDS weighed today."""
    male: int = (await make_goat(client, owner, tag, sex="M", age_days=500))["id"]
    await weigh(client, owner, male, WEIGHT_KG, today())
    return male


def _module(name: str) -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / name
    spec = spec_from_file_location(name.removesuffix(".py"), path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# The pure rules
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("sources", "doubled", "salicylanilides"),
    [
        ([("closantel",), ("closantel",)], ("closantel",), 2),
        ([("closantel", "ivermectin"), ("closantel",)], ("closantel",), 2),
        ([("closantel",), ("oxyclozanide",)], (), 2),
        ([("levamisole",), ("levamisole",)], ("levamisole",), 0),
        ([("levamisole",), ("tetramisole",)], ("levamisole",), 0),
        ([("tetramisole",), ("tetramisole",)], ("levamisole",), 0),
        # One product holding both members of the group is levamisole twice.
        ([("levamisole", "tetramisole")], ("levamisole",), 0),
        ([("levamisole",), ("oxyclozanide", "levamisole")], ("levamisole",), 1),
        ([("fenbendazole",), ("fenbendazole",)], ("fenbendazole",), 0),
        ([("fenbendazole",), ("levamisole",)], (), 0),
        ([("fenbendazole", "levamisole")], (), 0),
        ([], (), 0),
    ],
)
def test_r5_a_rows_doses_are_counted_per_source(
    sources: list[tuple[str, ...]], doubled: tuple[str, ...], salicylanilides: int
) -> None:
    assert ref.doubled_drugs(sources) == doubled
    assert ref.salicylanilide_doses(sources) == salicylanilides


def test_r5_tetramisole_is_levamisole_and_nothing_else_is_grouped() -> None:
    assert ref.SAME_DRUG_GROUPS == (("levamisole", "tetramisole"),)
    assert ref.drug_of("tetramisole") == "levamisole"
    assert ref.drug_of("levamisole") == "levamisole"
    for code in ref.ALL_SUBSTANCES:
        if code not in ("levamisole", "tetramisole"):
            assert ref.drug_of(code) == code


@pytest.mark.parametrize(
    "texts",
    [
        ("Albendazole bolus", "Each bolus contains Albendazole I.P. 600 mg"),
        ("Tab. Levamisole", "Levamisole 150 mg"),
        ("Levamisole tablets", "Levamisole HCl 150 mg"),
        ("Fenzol granules", "Fenbendazole 22% w/w"),
        ("Amprolium 20", "Amprolium 200 mg/g"),
        ("Coxi", "Each gram contains toltrazuril 25 mg"),
        ("Panacur paste", "Fenbendazole 18.75% W/W"),
        ("Coxi-X powder", "Amprolium"),
        ("Levamisole sachet", "Levamisole HCl"),
        ("Ivermectin capsules", "Ivermectin 6 mg"),
    ],
)
def test_r5_a_solid_dose_form_is_read_from_its_name_or_composition(
    texts: tuple[str, str],
) -> None:
    assert ref.solid_dose_form(*texts)


@pytest.mark.parametrize(
    "texts",
    [
        ("Levamisole 3%", "Levamisole HCl 3% w/v"),
        ("Albendazole 2.5%", "Each 5 ml contains Albendazole I.P. 125 mg"),
        ("Solantel", "Closantel 5% w/v; dose 10 mg/kg"),
        ("Levasol", "Each ml contains Levamisole HCl 30 mg. Dose 1 ml per 2.5 kg"),
        ("Tabicure drench", "Fenbendazole 25 mg/ml"),
        ("Capstone oral suspension", "Albendazole 2.5% w/v"),
        ("Amprolium 30", "Amprolium 30 g per litre"),
        (None, None),
    ],
)
def test_r5_a_liquid_is_no_solid_dose_form(texts: tuple[str | None, str | None]) -> None:
    assert not ref.solid_dose_form(*texts)


def test_r5_the_double_dose_caution_is_a_stored_acknowledgeable_kind() -> None:
    assert "DOUBLE_DOSE" in ref.ACKNOWLEDGEABLE_CAUTION_KINDS
    assert "DOUBLE_DOSE" in ref.STORED_CAUTION_KINDS
    assert "DOUBLE_DOSE" not in ref.PRODUCT_CAUTION_KINDS


def test_r5_the_revisions_frozen_literals_and_the_floor() -> None:
    module = _module(MIGRATION_FILE)
    previous = _module(PREVIOUS_FILE)
    assert module.down_revision == "d2f4a6c8e0b3"
    # medicine-fu-01: revision a1c3e5f7b9d2 widens the kinds again; this
    # revision's literals are the reference less those four.
    assert (
        tuple(
            kind
            for kind in ref.STORED_CAUTION_KINDS
            if kind
            not in ("ACARICIDE_FAILED", "IMIDOCARB_SAME_DAY", "TICK_FEVER_PREGNANCY", "GOAT_FATAL")
        )
        == module.STORED_CAUTION_KINDS
    )
    assert module.STORED_CAUTION_KINDS_BEFORE == previous.STORED_CAUTION_KINDS
    assert set(module.STORED_CAUTION_KINDS) - set(module.STORED_CAUTION_KINDS_BEFORE) == {
        "DOUBLE_DOSE"
    }
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text(encoding="utf-8")
    assert floor.index('"d2f4a6c8e0b3"') < floor.index('"c7e9a1b3d5f0"')
    docs = (REPO / "docs" / "migrations.md").read_text(encoding="utf-8")
    assert "(`c7e9a1b3d5f0`)" in docs


def test_r5_the_client_mirrors_the_same_drug_groups() -> None:
    text_ = FRONTEND_MEDICINES.read_text(encoding="utf-8")
    match = re.search(r"export const SAME_DRUG_GROUPS[^=]*=\s*(\[.*?\]);", text_, re.S)
    assert match is not None
    assert tuple(tuple(group) for group in json.loads(match.group(1))) == ref.SAME_DRUG_GROUPS


# ---------------------------------------------------------------------------
# One goat: the same drug from two of the record's products
# ---------------------------------------------------------------------------
async def test_r5_two_closantel_products_are_a_repeat_and_dosed_once(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-CL")
    closicare = await register_product(
        client, owner, "Closicare", composition="Closantel 5% w/v", ingredients=[("closantel", 50)]
    )
    solantel = await register_product(
        client, owner, "Solantel", composition="Closantel 5% w/v", ingredients=[("closantel", 50)]
    )
    body: dict[str, Any] = {
        "type": "DEWORMING",
        "product_ids": [solantel["id"], closicare["id"]],
    }
    answer = await check(client, owner, animal_ids=[male], **body)
    assert [kind for kind, _animal, _params in cautions_of(answer)] == ["SALICYLANILIDE_REPEAT"]
    # Closicare comes first in the record's order and is dosed; Solantel's
    # line says no dose: 10 mg/kg in all, never 20.
    assert lines_of(answer, male) == [
        (closicare["id"], "closantel", "DOSE"),
        (solantel["id"], "closantel", "DOUBLE_DOSE"),
    ]
    assert mg_of(answer, male, "closantel") == pytest.approx(10 * WEIGHT_KG)

    refused = await record(client, owner, expect=409, animal_id=male, **body)
    assert kinds_of(refused) == ["SALICYLANILIDE_REPEAT"]
    assert await stored(male) == []
    saved = await record(
        client,
        owner,
        animal_id=male,
        medicine_cautions_acknowledged=[{"kind": "SALICYLANILIDE_REPEAT", "animal_id": male}],
        **body,
    )
    assert saved.json()[0]["medicine_cautions"] == ["SALICYLANILIDE_REPEAT"]


async def test_r5_closantel_and_its_combination_dose_the_combination_by_label_only(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-CC")
    solantel = await register_product(
        client, owner, "Solantel", composition="Closantel 5% w/v", ingredients=[("closantel", 50)]
    )
    clomecvet = await register_product(
        client,
        owner,
        "Clomecvet",
        composition="Closantel 5% w/v + Ivermectin 0.1% w/v",
        ingredients=[("closantel", 50), ("ivermectin", 1)],
    )
    body: dict[str, Any] = {"type": "DEWORMING", "product_ids": [solantel["id"], clomecvet["id"]]}
    answer = await check(client, owner, animal_ids=[male], **body)
    assert [kind for kind, _animal, _params in cautions_of(answer)] == ["SALICYLANILIDE_REPEAT"]
    # Clomecvet (first by name) is dosed by its label; Solantel, which gives
    # closantel again, shows no dose.
    assert lines_of(answer, male) == [
        (clomecvet["id"], None, "BY_LABEL"),
        (solantel["id"], "closantel", "DOUBLE_DOSE"),
    ]
    refused = await record(client, owner, expect=409, animal_id=male, **body)
    assert "SALICYLANILIDE_REPEAT" in kinds_of(refused)


@pytest.mark.parametrize(
    ("second", "substances"),
    [
        (("Levasol", "Levamisole HCl 3% w/v", [("levamisole", 30.0)]), "levamisole"),
        (("Nilverm", "Tetramisole HCl 3% w/v", [("tetramisole", 30.0)]), "levamisole,tetramisole"),
        (
            (
                "Nilzan",
                "Oxyclozanide 3% w/v + Levamisole HCl 1.5% w/v",
                [("oxyclozanide", 30.0), ("levamisole", 15.0)],
            ),
            "levamisole",
        ),
    ],
    ids=["two-levamisole-products", "levamisole-and-tetramisole", "levamisole-and-its-combination"],
)
async def test_r5_levamisole_twice_in_one_record_is_a_double_dose_never_shown_twice(
    client: httpx.AsyncClient,
    second: tuple[str, str, list[tuple[str, float | None]]],
    substances: str,
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-LV")
    first = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30.0)],
    )
    name, composition, ingredients = second
    other = await register_product(
        client, owner, name, composition=composition, ingredients=ingredients
    )
    body: dict[str, Any] = {"type": "DEWORMING", "product_ids": [first["id"], other["id"]]}
    answer = await check(client, owner, animal_ids=[male], **body)
    assert ("DOUBLE_DOSE", male, {"substances": substances}) in cautions_of(answer)
    assert "SALICYLANILIDE_REPEAT" not in [kind for kind, _a, _p in cautions_of(answer)]
    # Never more than the 12 mg/kg hard maximum on the dose lines.
    assert mg_of(answer, male, "levamisole") <= 12 * WEIGHT_KG + 0.001
    refused = await record(client, owner, expect=409, animal_id=male, **body)
    assert kinds_of(refused) == ["DOUBLE_DOSE"]
    assert await stored(male) == []
    saved = await record(
        client,
        owner,
        animal_id=male,
        medicine_cautions_acknowledged=[{"kind": "DOUBLE_DOSE", "animal_id": male}],
        **body,
    )
    assert saved.json()[0]["medicine_cautions"] == ["DOUBLE_DOSE"]


async def test_r5_two_products_of_any_one_drug_are_a_double_dose(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-FN")
    panacur = await register_product(
        client,
        owner,
        "Panacur 2.5%",
        composition="Fenbendazole 2.5% w/v",
        ingredients=[("fenbendazole", 25)],
    )
    fentas = await register_product(
        client,
        owner,
        "Fentas 2.5%",
        composition="Fenbendazole 2.5% w/v",
        ingredients=[("fenbendazole", 25)],
    )
    levamisole = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    doubled = await check(
        client,
        owner,
        type="DEWORMING",
        animal_ids=[male],
        product_ids=[panacur["id"], fentas["id"], levamisole["id"]],
    )
    assert cautions_of(doubled) == [("DOUBLE_DOSE", male, {"substances": "fenbendazole"})]
    assert lines_of(doubled, male) == [
        (fentas["id"], "fenbendazole", "DOSE"),
        (levamisole["id"], "levamisole", "DOSE"),
        (panacur["id"], "fenbendazole", "DOUBLE_DOSE"),
    ]
    # The control: the farm's pair, one product of each drug, is no caution.
    pair = await check(
        client,
        owner,
        type="DEWORMING",
        animal_ids=[male],
        product_ids=[panacur["id"], levamisole["id"]],
    )
    assert pair["cautions"] == []
    assert [note for _p, _s, note in lines_of(pair, male)] == ["DOSE", "DOSE"]


async def test_r5_an_injection_and_a_wound_spray_of_one_drug_are_cautioned_and_may_be_given(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "R5-OX"))["id"]
    injection = await register_product(
        client,
        owner,
        "Oxy LA",
        route="IM",
        composition="Oxytetracycline 200 mg/ml",
        ingredients=[("oxytetracycline", 200)],
    )
    spray = await register_product(
        client,
        owner,
        "Oxy spray",
        route="TOPICAL",
        composition="Oxytetracycline 3.92% w/w spray",
        ingredients=[("oxytetracycline", None)],
    )
    body: dict[str, Any] = {
        "type": "TREATMENT",
        "product_ids": [injection["id"], spray["id"]],
        # medicine-fu-01: an antibiotic names the vet and the prescription.
        "vet_name": "Dr. Rao",
        "prescription_ref": "RX-1",
    }
    refused = await record(client, owner, expect=409, animal_id=goat, **body)
    assert kinds_of(refused) == ["DOUBLE_DOSE"]
    saved = await record(
        client,
        owner,
        animal_id=goat,
        medicine_cautions_acknowledged=[{"kind": "DOUBLE_DOSE", "animal_id": goat}],
        **body,
    )
    (event,) = saved.json()
    assert event["medicine_cautions"] == ["DOUBLE_DOSE"]
    assert event["withdrawal_until"] == (today() + timedelta(days=28)).isoformat()


# ---------------------------------------------------------------------------
# A pen: each goat's row is judged by the products she got
# ---------------------------------------------------------------------------
async def test_r5_a_pen_cautions_only_the_goat_given_both_products_of_one_drug(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goats = []
    for index in range(3):
        goats.append(await weighed_male(client, owner, f"R5-P{index}"))
    pen = sorted(goats)
    first, second, both = pen
    lev_a = await register_product(
        client,
        owner,
        "Levamisole 3% A",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    lev_b = await register_product(
        client,
        owner,
        "Levamisole 3% B",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    fen = await register_product(
        client,
        owner,
        "Fenbendazole 2.5%",
        composition="Fenbendazole 2.5% w/v",
        ingredients=[("fenbendazole", 25)],
    )
    products = [lev_a["id"], lev_b["id"], fen["id"]]
    omitted = [
        {"animal_id": first, "product_id": lev_b["id"]},
        {"animal_id": second, "product_id": lev_a["id"]},
    ]
    answer = await check(
        client,
        owner,
        type="DEWORMING",
        scope="bucket",
        animal_ids=pen,
        product_ids=products,
        omitted_products=omitted,
    )
    assert cautions_of(answer) == [("DOUBLE_DOSE", both, {"substances": "levamisole"})]
    for goat in pen:
        assert mg_of(answer, goat, "levamisole") == pytest.approx(12 * WEIGHT_KG)
    pen_body: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "expected_animal_ids": pen,
        "type": "DEWORMING",
        "product_ids": products,
    }
    refused = await record(client, owner, expect=409, omitted_products=omitted, **pen_body)
    assert kinds_of(refused) == ["DOUBLE_DOSE"]
    assert refused.json()["params"]["tags"] == ["R5-P2"]
    # 'Gave the rest, left both levamisole products out' for her: no caution.
    left_out = [
        *omitted,
        {"animal_id": both, "product_id": lev_a["id"]},
        {"animal_id": both, "product_id": lev_b["id"]},
    ]
    saved = await record(client, owner, omitted_products=left_out, **pen_body)
    rows = {event["animal_id"]: event for event in saved.json()}
    assert rows[both]["substances"] == ["fenbendazole"]
    assert all(event["medicine_cautions"] == [] for event in rows.values())


# ---------------------------------------------------------------------------
# Typed text: each part is a source
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("product_name", "alternatives", "expected"),
    [
        ("Solantel + Closantel 5%", None, ["SALICYLANILIDE_REPEAT"]),
        ("Levamisole 3% + Levamisole HCl", None, ["DOUBLE_DOSE"]),
        ("Levamisole + Tetramisole", None, ["DOUBLE_DOSE"]),
        ("Fenbendazole + Levamisole", None, []),
        ("Levamisole/Closantel + Levamisole", ["closantel"], []),
        ("Levamisole/Closantel + Levamisole", ["levamisole"], ["DOUBLE_DOSE"]),
    ],
)
async def test_r5_two_parts_of_typed_text_naming_one_drug_are_two_doses(
    client: httpx.AsyncClient,
    product_name: str,
    alternatives: list[str] | None,
    expected: list[str],
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-TX")
    body: dict[str, Any] = {"type": "DEWORMING", "product_name": product_name}
    if alternatives is not None:
        body["alternatives_given"] = alternatives
    answer = await check(client, owner, animal_ids=[male], **body)
    assert [kind for kind, _animal, _params in cautions_of(answer)] == expected
    written = await record(client, owner, expect=None, animal_id=male, **body)
    if expected:
        assert written.status_code == 409, written.text
        assert kinds_of(written) == expected
        assert await stored(male) == []
    else:
        assert written.status_code == 201, written.text


# ---------------------------------------------------------------------------
# Levamisole on a day she already had it, on another record
# ---------------------------------------------------------------------------
async def test_r5_levamisole_on_a_day_she_already_had_it_is_a_double_dose(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-SD")
    morning = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    evening = await register_product(
        client,
        owner,
        "Nilverm",
        composition="Tetramisole HCl 3% w/v",
        ingredients=[("tetramisole", 30)],
    )
    first = await record(
        client, owner, animal_id=male, type="DEWORMING", product_ids=[morning["id"]]
    )
    body: dict[str, Any] = {"type": "DEWORMING", "product_ids": [evening["id"]]}
    answer = await check(client, owner, animal_ids=[male], **body)
    assert cautions_of(answer) == [
        (
            "DOUBLE_DOSE",
            male,
            {"substances": "tetramisole", "date": today().isoformat(), "earlier": "tetramisole"},
        )
    ]
    refused = await record(client, owner, expect=409, animal_id=male, **body)
    assert kinds_of(refused) == ["DOUBLE_DOSE"]
    # Voided, the morning dose was never given: no caution.
    voided = await client.post(
        f"/api/health/events/{first.json()[0]['id']}/void",
        json={"reason": "wrong goat", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert voided.status_code == 200, voided.text
    clear = await check(client, owner, animal_ids=[male], **body)
    assert clear["cautions"] == []


async def test_r5_a_levamisole_course_meeting_today_is_a_double_dose_and_yesterday_is_not(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    course_male = await weighed_male(client, owner, "R5-CO")
    yesterday_male = await weighed_male(client, owner, "R5-YD")
    levamisole = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    # A 3-day course begun two days ago gives its last dose today.
    await record(
        client,
        owner,
        animal_id=course_male,
        type="DEWORMING",
        date=days_ago(2),
        course_days=3,
        product_ids=[levamisole["id"]],
    )
    await record(
        client,
        owner,
        animal_id=yesterday_male,
        type="DEWORMING",
        date=days_ago(1),
        product_ids=[levamisole["id"]],
    )
    body: dict[str, Any] = {"type": "DEWORMING", "product_ids": [levamisole["id"]]}
    course = await check(client, owner, animal_ids=[course_male], **body)
    assert cautions_of(course) == [
        (
            "DOUBLE_DOSE",
            course_male,
            {"substances": "levamisole", "date": days_ago(2).isoformat(), "earlier": "levamisole"},
        )
    ]
    # Her levamisole line shows no second dose that day.
    assert lines_of(course, course_male) == [(levamisole["id"], "levamisole", "GIVEN_EARLIER")]
    day_after = await check(client, owner, animal_ids=[yesterday_male], **body)
    assert day_after["cautions"] == []
    await record(client, owner, animal_id=yesterday_male, **body)


async def test_r5_a_wide_margin_drench_repeated_on_another_record_is_not_a_double_dose(
    client: httpx.AsyncClient,
) -> None:
    """Register Q18's rationale: repeats are safe for benzimidazoles and
    macrocyclic lactones (wide margins); the same-day rule is levamisole's."""
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-WM")
    fen = await register_product(
        client,
        owner,
        "Fenbendazole 2.5%",
        composition="Fenbendazole 2.5% w/v",
        ingredients=[("fenbendazole", 25)],
    )
    await record(client, owner, animal_id=male, type="DEWORMING", product_ids=[fen["id"]])
    again = await check(client, owner, type="DEWORMING", animal_ids=[male], product_ids=[fen["id"]])
    assert again["cautions"] == []


# ---------------------------------------------------------------------------
# Strength units: a solid dose form has no mg per ml
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("name", "composition", "substance", "strength"),
    [
        ("Albomar bolus", "Each bolus contains Albendazole I.P. 600 mg", "albendazole", 600.0),
        ("Tab. Levamisole", "Levamisole HCl 150 mg", "levamisole", 150.0),
        ("Fenzol granules", "Fenbendazole 22% w/w", "fenbendazole", 220.0),
        ("Amprol powder", "Amprolium 20% w/w", "amprolium", 200.0),
    ],
)
async def test_r5_a_solid_dose_forms_strength_is_refused_and_its_doses_show_in_mg(
    client: httpx.AsyncClient, name: str, composition: str, substance: str, strength: float
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-SO")
    body: dict[str, Any] = {
        "name": name,
        "kind": "MEDICINE",
        "route": "ORAL",
        "composition": composition,
        "ingredients": [{"substance": substance, "mg_per_ml": strength}],
    }
    refused = await client.post(MEDICINES, json=body, headers=owner)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == medicine_service.SOLID_STRENGTH_DETAIL
    assert (await client.get(MEDICINES, headers=owner)).json()["products"] == []
    body["ingredients"] = [{"substance": substance}]
    saved = await client.post(MEDICINES, json=body, headers=owner)
    assert saved.status_code == 201, saved.text
    answer = await check(
        client, owner, type="TREATMENT", animal_ids=[male], product_ids=[saved.json()["id"]]
    )
    (line,) = [item for item in answer["doses"] if item["animal_id"] == male]
    assert line["ml"] is None
    assert line["note"] in ("NO_STRENGTH", "NO_ALBENDAZOLE")


async def test_r5_a_liquids_label_strength_still_registers(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    saved = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    assert saved["ingredients"] == [{"substance": "levamisole", "mg_per_ml": 30.0}]


# ---------------------------------------------------------------------------
# Withdrawal for every route: the route recorded never shortens a hold
# ---------------------------------------------------------------------------
async def test_r5_a_medicine_given_by_another_route_holds_for_the_longer_route(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goats = [(await make_goat(client, owner, f"R5-RT{i}"))["id"] for i in range(4)]
    oral_ivermectin = await register_product(
        client,
        owner,
        "Ivermectin oral",
        composition="Ivermectin 0.08% w/v",
        ingredients=[("ivermectin", 0.8)],
    )
    injectable = await register_product(
        client,
        owner,
        "Ivermectin inj",
        route="SC",
        composition="Ivermectin 1% w/v",
        ingredients=[("ivermectin", 10)],
        goat=28,
    )
    oral_levamisole = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )

    async def hold(goat: int, product_id: int, route: str | None) -> tuple[str, str, str | None]:
        body: dict[str, Any] = {"type": "TREATMENT", "product_ids": [product_id]}
        if route is not None:
            body["route"] = route
        answer = await check(client, owner, animal_ids=[goat], **body)
        (event,) = (await record(client, owner, animal_id=goat, **body)).json()
        assert answer["effective_until"] == event["withdrawal_until"]
        return event["withdrawal_until"], event["withdrawal_rule"], answer["withdrawal"]["rule"]

    def day(days: int) -> str:
        return (today() + timedelta(days=days)).isoformat()

    # Oral ivermectin by mouth: the oral table value; injected: the injection's.
    assert (await hold(goats[0], oral_ivermectin["id"], None))[0] == day(14)
    assert (await hold(goats[1], oral_ivermectin["id"], "SC"))[0] == day(28)
    # The injectable's goat label (28) is never shortened by an oral route.
    assert (await hold(goats[2], injectable["id"], "ORAL"))[0] == day(28)
    # Levamisole has no injection value: the off-label floor, 28 days.
    assert (await hold(goats[3], oral_levamisole["id"], "IM"))[0] == day(28)


async def test_r5_no_dose_by_mouth_is_shown_for_a_record_given_by_injection(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-NI")
    oral = await register_product(
        client,
        owner,
        "Ivermectin oral",
        composition="Ivermectin 0.08% w/v",
        ingredients=[("ivermectin", 0.8)],
    )
    by_mouth = await check(
        client, owner, type="TREATMENT", animal_ids=[male], product_ids=[oral["id"]], route="ORAL"
    )
    assert [note for _p, _s, note in lines_of(by_mouth, male)] == ["DOSE"]
    injected = await check(
        client, owner, type="TREATMENT", animal_ids=[male], product_ids=[oral["id"]], route="SC"
    )
    assert injected["doses"] == []


# ---------------------------------------------------------------------------
# The revision, both ways
# ---------------------------------------------------------------------------
def _apply(connection: Connection, direction: str) -> None:
    module = _module(MIGRATION_FILE)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


async def test_r5_the_revision_round_trip_keeps_the_record_and_drops_only_the_mark(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-MG")
    levamisole = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    levasol = await register_product(
        client,
        owner,
        "Levasol",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    (event,) = (
        await record(
            client,
            owner,
            animal_id=male,
            type="DEWORMING",
            product_ids=[levamisole["id"], levasol["id"]],
            medicine_cautions_acknowledged=[{"kind": "DOUBLE_DOSE", "animal_id": male}],
        )
    ).json()
    assert event["medicine_cautions"] == ["DOUBLE_DOSE"]
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_apply, "downgrade")
            row = (
                await connection.execute(
                    text(
                        "SELECT medicine_cautions = '[]'::jsonb AS unmarked, withdrawal_until "
                        "FROM health_events WHERE id = :id"
                    ),
                    {"id": event["id"]},
                )
            ).one()
            assert row.unmarked is True
            assert row.withdrawal_until is not None
            refused = await connection.execute(
                text(
                    "SELECT count(*) FROM pg_constraint WHERE conname = "
                    "'ck_health_events_medicine_cautions' AND "
                    "pg_get_constraintdef(oid) LIKE '%DOUBLE_DOSE%'"
                )
            )
            assert refused.scalar_one() == 0
            await connection.run_sync(_apply, "upgrade")
            widened = await connection.execute(
                text(
                    "SELECT convalidated FROM pg_constraint WHERE conname = "
                    "'ck_health_events_medicine_cautions' AND "
                    "pg_get_constraintdef(oid) LIKE '%DOUBLE_DOSE%'"
                )
            )
            assert widened.scalar_one() is True
        finally:
            await transaction.rollback()


def test_r5_the_solid_form_refusal_is_mapped_by_its_exact_words() -> None:
    """The solid-form refusal is a fixed sentence (no interpolation): the
    client maps it byte for byte (lib/server-error-phrases.ts)."""
    phrases = (REPO / "frontend" / "src" / "lib" / "server-error-phrases.ts").read_text(
        encoding="utf-8"
    )
    assert json.dumps(medicine_service.SOLID_STRENGTH_DETAIL) in phrases


# ---------------------------------------------------------------------------
# The docs state what the code does
# ---------------------------------------------------------------------------
def _squash(text_: str) -> str:
    return " ".join(text_.split())


def test_r5_the_docs_state_the_per_source_count_the_solid_forms_and_the_route() -> None:
    signoff = _squash((REPO / "docs" / "clinical-signoff.md").read_text(encoding="utf-8"))
    assert (
        "A goat's doses are counted per source: two of a record's medicines, or two parts of "
        "its typed text, that give one drug are that drug twice, never one dose"
    ) in signoff
    assert "is cautioned as a double dose (`DOUBLE_DOSE`), and so is levamisole on a day" in (
        signoff
    )
    assert "takes no strength in mg per ml (`solid_dose_form`)" in signoff
    assert (
        "salt and base figures both, but for levamisole and the closantel-type drugs only the "
        "higher, so the ml shown is never above either reading"
    ) in signoff
    assert (
        "A medicine recorded as given by another route than the one it is registered with "
        "holds for the longer of its own hold and that route's"
    ) in signoff
    domain = (REPO / "docs" / "domain.md").read_text(encoding="utf-8")
    paragraph = _squash(domain.split("### Medicines and withdrawals\n", 1)[1].split("\n### ", 1)[0])
    assert "A goat's doses are counted per source" in paragraph
    assert re.search(r"\d", paragraph) is None
    guide = _squash((REPO / "docs" / "field-workflows.md").read_text(encoding="utf-8"))
    assert (
        "For a bolus, tablet, capsule, powder, granules or paste, leave the strength empty: "
        "the app then shows each goat's dose in mg."
    ) in guide


async def test_r5_a_drug_twice_in_the_record_and_levamisole_given_earlier_share_one_caution(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "R5-MX")
    levamisole = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    panacur = await register_product(
        client,
        owner,
        "Panacur 2.5%",
        composition="Fenbendazole 2.5% w/v",
        ingredients=[("fenbendazole", 25)],
    )
    fentas = await register_product(
        client,
        owner,
        "Fentas 2.5%",
        composition="Fenbendazole 2.5% w/v",
        ingredients=[("fenbendazole", 25)],
    )
    await record(client, owner, animal_id=male, type="DEWORMING", product_ids=[levamisole["id"]])
    body: dict[str, Any] = {
        "type": "DEWORMING",
        "product_ids": [panacur["id"], fentas["id"], levamisole["id"]],
    }
    answer = await check(client, owner, animal_ids=[male], **body)
    assert cautions_of(answer) == [
        (
            "DOUBLE_DOSE",
            male,
            {
                "substances": "fenbendazole,levamisole",
                "date": today().isoformat(),
                "earlier": "levamisole",
            },
        )
    ]
    assert lines_of(answer, male) == [
        (fentas["id"], "fenbendazole", "DOSE"),
        (levamisole["id"], "levamisole", "GIVEN_EARLIER"),
        (panacur["id"], "fenbendazole", "DOUBLE_DOSE"),
    ]
    assert mg_of(answer, male, "levamisole") == 0
    refused = await record(client, owner, expect=409, animal_id=male, **body)
    assert kinds_of(refused) == ["DOUBLE_DOSE"]


# The reviewer's matrix at pen scope: each combination of two products of one
# drug, both given to every goat of the pen, in the check and the write.
PEN_PAIRS = [
    (
        ("Solantel", "Closantel 5% w/v", [("closantel", 50.0)]),
        ("Closicare", "Closantel 5% w/v", [("closantel", 50.0)]),
        "SALICYLANILIDE_REPEAT",
    ),
    (
        ("Solantel", "Closantel 5% w/v", [("closantel", 50.0)]),
        (
            "Clomecvet",
            "Closantel 5% w/v + Ivermectin 0.1% w/v",
            [("closantel", 50.0), ("ivermectin", 1.0)],
        ),
        "SALICYLANILIDE_REPEAT",
    ),
    (
        ("Levamisole 3%", "Levamisole HCl 3% w/v", [("levamisole", 30.0)]),
        ("Levasol", "Levamisole HCl 3% w/v", [("levamisole", 30.0)]),
        "DOUBLE_DOSE",
    ),
    (
        ("Levamisole 3%", "Levamisole HCl 3% w/v", [("levamisole", 30.0)]),
        ("Nilverm", "Tetramisole HCl 3% w/v", [("tetramisole", 30.0)]),
        "DOUBLE_DOSE",
    ),
    (
        ("Levamisole 3%", "Levamisole HCl 3% w/v", [("levamisole", 30.0)]),
        (
            "Nilzan",
            "Oxyclozanide 3% w/v + Levamisole HCl 1.5% w/v",
            [("oxyclozanide", 30.0), ("levamisole", 15.0)],
        ),
        "DOUBLE_DOSE",
    ),
]


@pytest.mark.parametrize(
    ("first", "second", "kind"),
    PEN_PAIRS,
    ids=[
        "two-closantel",
        "closantel-and-combination",
        "two-levamisole",
        "levamisole-and-tetramisole",
        "levamisole-and-combination",
    ],
)
async def test_r5_a_pen_given_two_products_of_one_drug_is_cautioned_goat_by_goat(
    client: httpx.AsyncClient,
    first: tuple[str, str, list[tuple[str, float | None]]],
    second: tuple[str, str, list[tuple[str, float | None]]],
    kind: str,
) -> None:
    owner = await owner_with_farm(client)
    pen = sorted([await weighed_male(client, owner, f"R5-PP{index}") for index in range(2)])
    products = []
    for name, composition, ingredients in (first, second):
        products.append(
            (
                await register_product(
                    client, owner, name, composition=composition, ingredients=ingredients
                )
            )["id"]
        )
    answer = await check(
        client, owner, type="DEWORMING", scope="bucket", animal_ids=pen, product_ids=products
    )
    assert sorted((k, a) for k, a, _p in cautions_of(answer)) == [(kind, goat) for goat in pen]
    for goat in pen:
        # Each drug is dosed once per goat on the lines.
        notes = [note for _p, _s, note in lines_of(answer, goat)]
        assert notes.count("DOUBLE_DOSE") == 1
    pen_body: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "expected_animal_ids": pen,
        "type": "DEWORMING",
        "product_ids": products,
    }
    refused = await record(client, owner, expect=409, **pen_body)
    assert kinds_of(refused) == [kind, kind]
    for goat in pen:
        assert await stored(goat) == []
    saved = await record(
        client,
        owner,
        medicine_cautions_acknowledged=[{"kind": kind, "animal_id": goat} for goat in pen],
        **pen_body,
    )
    assert [event["medicine_cautions"] for event in saved.json()] == [[kind], [kind]]


# ---------------------------------------------------------------------------
# The round-4 class (a strength in another unit), its remaining instances:
# a co-ingredient's figure, the percentage written as a word, an
# abbreviation's full stop and the units spelled out
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("line", "substance", "ingredients", "stated"),
    [
        # A figure of an ingredient the reference does not know is nobody's.
        (
            "Albendazole I.P. 2.5% w/v, Cobalt sulphate 0.38% w/v",
            "albendazole",
            ["albendazole"],
            ["25"],
        ),
        (
            "Fenbendazole IP 2.5% w/v; Selenium 0.1% w/v",
            "fenbendazole",
            ["fenbendazole"],
            ["25"],
        ),
        # Label words of the drug's own part carry its figure on.
        ("Levamisole HCl B.P. Vet, 3% w/v", "levamisole", ["levamisole"], ["30"]),
        ("Levamisole Hydrochloride I.P. 3.0% w/v", "levamisole", ["levamisole"], ["30"]),
        ("Fenbendazole micronised, 2.5% w/v", "fenbendazole", ["fenbendazole"], ["25"]),
        # The percentage written out, a full stop, the units spelled out.
        ("Levamisole hydrochloride 3 percent w/v", "levamisole", ["levamisole"], ["30"]),
        ("Levamisole hydrochloride 3 per cent", "levamisole", ["levamisole"], ["30"]),
        ("Levamisole HCl 30 mg./ml", "levamisole", ["levamisole"], ["30"]),
        ("Levamisole HCl 30 mg. per ml.", "levamisole", ["levamisole"], ["30"]),
        ("Levamisole HCl 30 milligrams per millilitre", "levamisole", ["levamisole"], ["30"]),
        ("Fenbendazole 2.5 grams per 100 ml", "fenbendazole", ["fenbendazole"], ["25"]),
        ("Amprolium 30 grams per litre", "amprolium", ["amprolium"], ["30"]),
        # A brand at the line's start still owns a sole ingredient's figure.
        ("Fenzol 2.5%", "fenbendazole", ["fenbendazole"], ["25"]),
        # An excipient's figure written before its name is the excipient's.
        (
            "Closantel 5% w/v with 0.5% w/v benzyl alcohol",
            "closantel",
            ["closantel"],
            ["50"],
        ),
        # An injection's vehicle between the mass and the volume.
        (
            "Levamisole hydrochloride 30 mg in water for injection 1 ml",
            "levamisole",
            ["levamisole"],
            ["30"],
        ),
        (
            "Levamisole HCl 75 mg in water for injections IP q.s. to 1 ml",
            "levamisole",
            ["levamisole"],
            ["75"],
        ),
        # A figure after a row of dot leaders is read; after a lone point not.
        ("Levamisole HCl IP.....3% w/v", "levamisole", ["levamisole"], ["30"]),
        ("Levamisole HCl IP 2.5% w/v", "levamisole", ["levamisole"], ["25"]),
    ],
)
def test_r5_the_strength_a_label_line_states_for_its_drug(
    line: str, substance: str, ingredients: list[str], stated: list[str]
) -> None:
    assert [
        ref.format_strength(item.mg_per_ml)
        for item in ref.stated_strengths([line], substance, ingredients)
    ] == stated


@pytest.mark.parametrize(
    ("composition", "substance", "typed", "label"),
    [
        ("Albendazole I.P. 2.5% w/v, Cobalt sulphate 0.38% w/v", "albendazole", 3.8, 25.0),
        ("Levamisole hydrochloride 3 percent w/v", "levamisole", 3.0, 30.0),
        ("Levamisole HCl 30 mg./ml", "levamisole", 3.0, 30.0),
        ("Levamisole HCl B.P. Vet, 3% w/v", "levamisole", 3.0, 30.0),
        ("Fenbendazole 2.5 grams per 100 ml", "fenbendazole", 2.5, 25.0),
        ("Closantel 5% w/v with 0.5% w/v benzyl alcohol", "closantel", 5.0, 50.0),
        ("Levamisole HCl IP.....3% w/v", "levamisole", 3.0, 30.0),
        # Never above: a base figure taken for the salt's is refused.
        ("Levamisole HCl 3% w/v eq. to levamisole base 2.36% w/v", "levamisole", 23.6, 30.0),
    ],
)
async def test_r5_a_strength_another_unit_gives_is_refused_and_the_labels_registers(
    client: httpx.AsyncClient, composition: str, substance: str, typed: float, label: float
) -> None:
    owner = await owner_with_farm(client)

    def body(strength: float) -> dict[str, Any]:
        return {
            "name": "Label drench",
            "kind": "MEDICINE",
            "route": "ORAL",
            "composition": composition,
            "ingredients": [{"substance": substance, "mg_per_ml": strength}],
        }

    refused = await client.post(MEDICINES, json=body(typed), headers=owner)
    assert refused.status_code == 422, refused.text
    assert refused.json()["reason"] == "STRENGTH_MISMATCH"
    saved = await client.post(MEDICINES, json=body(label), headers=owner)
    assert saved.status_code == 201, saved.text


def test_r5_a_never_above_drugs_strength_is_its_labels_highest_figure() -> None:
    line = "Levamisole HCl 3% w/v eq. to levamisole base 2.5% w/v"
    both = [
        ref.format_strength(item.mg_per_ml)
        for item in ref.stated_strengths([line], "levamisole", ["levamisole"])
    ]
    assert both == ["30", "25"]
    assert ref.strength_contradiction([line], "levamisole", ["levamisole"], Decimal("30")) == ()
    (only,) = ref.strength_contradiction([line], "levamisole", ["levamisole"], Decimal("25"))
    assert only.mg_per_ml == Decimal("30")
    closantel = "Closantel sodium 5.44% w/v eq. to closantel 5% w/v"
    assert (
        ref.strength_contradiction([closantel], "closantel", ["closantel"], Decimal("54.4")) == ()
    )
    assert ref.strength_contradiction([closantel], "closantel", ["closantel"], Decimal("50"))
    # A wide-margin drug keeps either figure.
    oxy = "Oxytetracycline HCl 5% w/v eq. to oxytetracycline 4.6% w/v"
    for typed in ("50", "46"):
        assert (
            ref.strength_contradiction(
                [oxy], "oxytetracycline", ["oxytetracycline"], Decimal(typed)
            )
            == ()
        )
