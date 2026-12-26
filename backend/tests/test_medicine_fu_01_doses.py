"""medicine-fu-01: each given registered product stores the dose basis the
medicine check showed, recomputed by the server at save time (test matrix
T19).

Principles audit pa-22 part 4 ("a levamisole record stores the weight and
mg/kg used"). The basis comes from services/medicines.dose_lines over the
latest weight on the dose day; a line with no dose (WEIGH_FIRST, BY_LABEL,
FROM_LIST, DOUBLE_DOSE, GIVEN_EARLIER, NO_ALBENDAZOLE) stores nothing, and
NO_STRENGTH stores the mg without the ml. A seller's dose and a banned drug
already given store nothing.
"""

from datetime import timedelta
from typing import Any

import httpx

from app.utils import today

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import goats, pen_record
from .medicine_register_helpers import days_ago, make_goat, record, register_product, weigh

DOSE_FIELDS = (
    "dose_weight_kg",
    "dose_weight_on",
    "dose_band_kg",
    "dose_mg_per_kg",
    "dose_mg",
    "dose_ml",
    "dose_dilute",
)


def _dose(link: dict[str, Any]) -> dict[str, Any]:
    return {field: link[field] for field in DOSE_FIELDS}


NOTHING = dict.fromkeys(DOSE_FIELDS)


async def _listed(
    client: httpx.AsyncClient, owner: dict[str, str], event_id: int
) -> dict[str, Any]:
    events = (await client.get("/api/health/events", headers=owner)).json()["events"]
    (event,) = [item for item in events if item["id"] == event_id]
    found: dict[str, Any] = event
    return found


async def test_t19_a_levamisole_record_stores_the_weight_and_mg_per_kg_used(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "DS-19"))["id"]
    await weigh(client, owner, goat, 22.5, today())
    lev = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    check = (
        await client.post(
            "/api/health/events/medicine-check",
            json={
                "type": "DEWORMING",
                "animal_ids": [goat],
                "product_ids": [lev["id"]],
                "route": "ORAL",
            },
            headers=owner,
        )
    ).json()
    (line,) = check["doses"]
    assert (line["weight_kg"], line["mg"], line["ml"]) == (22.5, 270.0, 9.0)
    (saved,) = (
        await record(
            client, owner, animal_id=goat, type="DEWORMING", product_ids=[lev["id"]], route="ORAL"
        )
    ).json()
    expected = {
        "dose_weight_kg": 22.5,
        "dose_weight_on": today().isoformat(),
        "dose_band_kg": None,
        "dose_mg_per_kg": 12.0,
        "dose_mg": 270.0,
        "dose_ml": 9.0,
        "dose_dilute": False,
    }
    assert _dose(saved["products"][0]) == expected
    listed = await _listed(client, owner, saved["id"])
    assert _dose(listed["products"][0]) == expected
    profile = (await client.get(f"/api/animals/{goat}", headers=owner)).json()
    (event,) = [item for item in profile["health_events"] if item["id"] == saved["id"]]
    assert _dose(event["products"][0]) == expected


async def test_t19_band_dilution_and_no_strength(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    adult = (await make_goat(client, owner, "DS-19F"))["id"]
    await weigh(client, owner, adult, 22, days_ago(3))
    fen = await register_product(
        client,
        owner,
        "Fenbendazole 2.5%",
        composition="Fenbendazole 2.5% w/v",
        ingredients=[("fenbendazole", 25)],
    )
    (banded,) = (
        await record(client, owner, animal_id=adult, type="DEWORMING", product_ids=[fen["id"]])
    ).json()
    assert _dose(banded["products"][0]) == {
        "dose_weight_kg": 22.0,
        "dose_weight_on": days_ago(3).isoformat(),
        "dose_band_kg": 25.0,
        "dose_mg_per_kg": 10.0,
        "dose_mg": 250.0,
        "dose_ml": 10.0,
        "dose_dilute": False,
    }
    kid = (await make_goat(client, owner, "DS-19K", age_days=120))["id"]
    await weigh(client, owner, kid, 12, today())
    lev = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    (diluted,) = (
        await record(client, owner, animal_id=kid, type="DEWORMING", product_ids=[lev["id"]])
    ).json()
    assert diluted["products"][0]["dose_dilute"] is True
    assert diluted["products"][0]["dose_mg"] == 144.0
    bolus = await register_product(
        client,
        owner,
        "Fenbendazole 1.5 g bolus",
        composition="Fenbendazole 1.5 g bolus",
        ingredients=[("fenbendazole", None)],
    )
    other = (await make_goat(client, owner, "DS-19B"))["id"]
    await weigh(client, owner, other, 40, today())
    (solid,) = (
        await record(client, owner, animal_id=other, type="DEWORMING", product_ids=[bolus["id"]])
    ).json()
    assert solid["products"][0]["dose_mg"] == 400.0
    assert solid["products"][0]["dose_band_kg"] == 40.0
    assert solid["products"][0]["dose_ml"] is None


async def test_t19_lines_without_a_dose_store_nothing(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    lev = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    combo = await register_product(
        client,
        owner,
        "Fenbendazole + Levamisole",
        composition="Fenbendazole 2.5% + Levamisole 1.5%",
        ingredients=[("fenbendazole", 25), ("levamisole", 15)],
    )
    yesterday_weighed = (await make_goat(client, owner, "DS-19Y"))["id"]
    await weigh(client, owner, yesterday_weighed, 30, days_ago(1))
    (weigh_first,) = (
        await record(
            client, owner, animal_id=yesterday_weighed, type="DEWORMING", product_ids=[lev["id"]]
        )
    ).json()
    assert _dose(weigh_first["products"][0]) == NOTHING
    weighed = (await make_goat(client, owner, "DS-19C"))["id"]
    await weigh(client, owner, weighed, 30, today())
    (by_label,) = (
        await record(client, owner, animal_id=weighed, type="DEWORMING", product_ids=[combo["id"]])
    ).json()
    assert _dose(by_label["products"][0]) == NOTHING
    (typed,) = (
        await record(
            client,
            owner,
            animal_id=weighed,
            type="TREATMENT",
            product_name="Meloxicam",
            vet_name="Dr. Rao",
            prescription_ref="RX-1",
        )
    ).json()
    assert typed["products"] == []
    # Levamisole already given today on another record: no second dose shown
    # (GIVEN_EARLIER), so none stored, once the double dose is acknowledged.
    (again,) = (
        await record(
            client,
            owner,
            animal_id=weighed,
            type="DEWORMING",
            product_ids=[lev["id"]],
            medicine_cautions_acknowledged=[{"kind": "DOUBLE_DOSE", "animal_id": weighed}],
        )
    ).json()
    assert _dose(again["products"][0]) == NOTHING


async def test_t19_a_goat_left_out_of_a_medicine_stores_nothing_for_it(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    lev = await register_product(
        client,
        owner,
        "Levamisole 3%",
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
    ids = await goats(client, owner, "DS-19P", 3)
    for animal_id in ids:
        await weigh(client, owner, animal_id, 20, today())
    rows = (
        await pen_record(
            client,
            owner,
            ids,
            type="DEWORMING",
            product_ids=[fen["id"], lev["id"]],
            omitted_products=[{"animal_id": ids[0], "product_id": lev["id"]}],
        )
    ).json()
    left_out = next(row for row in rows if row["animal_id"] == ids[0])
    link = next(item for item in left_out["products"] if item["product_id"] == lev["id"])
    assert link["given"] is False and _dose(link) == NOTHING
    kept = next(item for item in left_out["products"] if item["product_id"] == fen["id"])
    assert kept["dose_mg"] == 200.0


async def test_t19_a_sellers_dose_and_a_banned_drug_store_nothing(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = await make_goat(client, owner, "DS-19S", purchase_date=days_ago(1).isoformat())
    lev = await register_product(
        client,
        owner,
        "Levamisole 3%",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30)],
    )
    await weigh(client, owner, bought["id"], 25, days_ago(1))
    (seller,) = (
        await record(
            client,
            owner,
            animal_id=bought["id"],
            type="DEWORMING",
            product_ids=[lev["id"]],
            given_before_purchase=True,
            date=days_ago(5),
        )
    ).json()
    assert _dose(seller["products"][0]) == NOTHING
    goat = (await make_goat(client, owner, "DS-19N"))["id"]
    (banned,) = (
        await record(
            client,
            owner,
            animal_id=goat,
            type="TREATMENT",
            product_name="Metronidazole",
            prohibited_already_given=True,
        )
    ).json()
    assert banned["products"] == []
    assert banned["withdrawal_until"] == (today() + timedelta(days=730)).isoformat()
