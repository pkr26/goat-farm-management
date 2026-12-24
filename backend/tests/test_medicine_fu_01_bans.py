"""medicine-fu-01: India's animal-use bans are refused like the FSSAI list, and
tilmicosin is cautioned as fatal to goats (test matrix T20, T21).

S.O. 4338(E) of 23 September 2025 (antimicrobials and antivirals of human
medicine's last resort), the 2023 and 2024/25 NSAID bans and diclofenac (2006).
Tilmicosin is legal in India, so it is an acknowledgeable GOAT_FATAL caution
(its label forbids goats; injected, it has killed goats) with a 105-day floor.
"""

from datetime import timedelta

import httpx
import pytest

from app.utils import today

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import RX, farm_tasks, post_record
from .medicine_register_helpers import make_goat, reason, record, register_product


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Diclofenac", "diclofenac"),
        ("Ketoprofen", "ketoprofen"),
        ("Meropenem", "carbapenem"),
        ("Linezolid", "oxazolidinone"),
        ("Oseltamivir", "antiviral"),
    ],
)
async def test_t20_indias_banned_drugs_are_refused(
    client: httpx.AsyncClient, text: str, code: str
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "BN-20"))["id"]
    refused = await record(
        client, owner, expect=422, animal_id=goat, type="TREATMENT", product_name=text, **RX
    )
    assert reason(refused) == "PROHIBITED_MEDICINE"
    assert refused.json()["params"]["substances"] == [code]


async def test_t20_a_banned_ingredient_cannot_be_registered(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    resp = await client.post(
        "/api/health/medicines",
        json={
            "name": "Ketofen 10%",
            "kind": "MEDICINE",
            "route": "IM",
            "composition": "Ketoprofen 10% w/v",
            "ingredients": [{"substance": "ketoprofen"}],
        },
        headers=owner,
    )
    # A refused code is no recordable ingredient: the schema refuses it.
    assert resp.status_code == 422
    named = await client.post(
        "/api/health/medicines",
        json={
            "name": "Ketofen 10%",
            "kind": "MEDICINE",
            "route": "IM",
            "composition": "Ketoprofen 10% w/v",
        },
        headers=owner,
    )
    assert named.status_code == 422 and reason(named) == "PROHIBITED_MEDICINE"


async def test_t20_diclofenac_already_given_holds_730_days_and_goes_to_the_vet(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = (await make_goat(client, owner, "BN-20D"))["id"]
    (saved,) = (
        await record(
            client,
            owner,
            animal_id=goat,
            type="TREATMENT",
            product_name="Diclofenac",
            prohibited_already_given=True,
        )
    ).json()
    assert saved["withdrawal_until"] == (today() + timedelta(days=730)).isoformat()
    assert saved["medicine_cautions"] == ["PROHIBITED_GIVEN"]
    assert saved["prescription_state"] == "MISSING"
    assert len(await farm_tasks(farm_id, "prescription_review")) == 1


async def test_t21_tilmicosin_is_cautioned_fatal_and_held_105_days(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "BN-21"))["id"]
    base = {
        "animal_id": goat,
        "type": "TREATMENT",
        "product_name": "Tilmicosin",
        "route": "SC",
        **RX,
    }
    refused = await record(client, owner, expect=409, **base)
    assert reason(refused) == "MEDICINE_CAUTION"
    assert refused.json()["params"]["kinds"] == ["GOAT_FATAL"]
    (saved,) = (
        await record(
            client,
            owner,
            **base,
            medicine_cautions_acknowledged=[{"kind": "GOAT_FATAL", "animal_id": None}],
        )
    ).json()
    assert saved["medicine_cautions"] == ["GOAT_FATAL"]
    assert saved["prescription_state"] == "PRESCRIBED"
    assert (saved["withdrawal_rule"], saved["withdrawal_until"]) == (
        "UNREGISTERED",
        (today() + timedelta(days=105)).isoformat(),
    )
    micotil = await register_product(
        client,
        owner,
        "Micotil 300",
        route="SC",
        composition="Tilmicosin 300 mg/ml",
        ingredients=[("tilmicosin", 300)],
        longest=70,
    )
    other = (await make_goat(client, owner, "BN-21M"))["id"]
    (registered,) = (
        await post_record(
            client,
            owner,
            {
                "animal_id": other,
                "type": "TREATMENT",
                "product_ids": [micotil["id"]],
                "medicine_cautions_acknowledged": [{"kind": "GOAT_FATAL", "animal_id": None}],
                **RX,
            },
        )
    ).json()
    assert (registered["withdrawal_rule"], registered["withdrawal_until"]) == (
        "TABLE",
        (today() + timedelta(days=105)).isoformat(),
    )
