"""medicine-fu-01: the Bakrid caution is worded by the medicine (test matrix
T10).

Principles audit pa-22 part 1 and owner decision OD-16 ("keep that line for
drenches only"): a drench may be swapped for one with a shorter hold; an
antibiotic is never swapped to shorten the hold (Batey et al. 2024); anything
else gets neither piece of advice. The caution's kind, its {kind, animal_id}
acknowledgement, the lot clause and the typed-hold variant are unchanged.
"""

from datetime import timedelta

import httpx
import pytest

from app.utils import today

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import RX, medicine_check, patch_bakrid, post_record, qurbani_male
from .medicine_register_helpers import reason, register_product

CASES: list[tuple[str, dict[str, object], str, str | None]] = [
    (
        "oxytetracycline",
        {"type": "TREATMENT", "product_name": "Oxytetracycline LA", **RX},
        "ANTIBIOTIC",
        None,
    ),
    ("closantel", {"type": "DEWORMING", "product_name": "Closantel"}, "DRENCH", None),
    ("meloxicam", {"type": "TREATMENT", "product_name": "Meloxicam", **RX}, "OTHER", None),
    (
        "ivermectin-sc",
        {"type": "TREATMENT", "product_name": "Ivermectin injection", "route": "SC"},
        "OTHER",
        None,
    ),
    (
        "imidocarb",
        {"type": "TREATMENT", "product_name": "Imidocarb", "route": "SC", **RX},
        "OTHER",
        None,
    ),
    (
        "cypermethrin-typed",
        {
            # A registered cypermethrin pour-on holds 3 days (the goat table);
            # the typed date reaches Bakrid.
            "type": "TREATMENT",
            "product": "cypermethrin",
            "route": "TOPICAL",
            "withdrawal_until": (today() + timedelta(days=25)).isoformat(),
        },
        "OTHER",
        "typed",
    ),
]


@pytest.mark.parametrize(("name", "body", "medicine", "hold"), CASES)
async def test_t10_the_bakrid_caution_names_the_medicine_kind(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    body: dict[str, object],
    medicine: str,
    hold: str | None,
) -> None:
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=20)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, f"BK-{name}", festival)
    if body.get("product") == "cypermethrin":
        product = await register_product(
            client,
            owner,
            "Cypermethrin 10% pour-on",
            route="TOPICAL",
            composition="Cypermethrin 10% w/v",
            ingredients=[("cypermethrin", 100)],
        )
        body = {key: value for key, value in body.items() if key != "product"}
        body["product_ids"] = [product["id"]]
    check_body = {key: value for key, value in body.items() if key not in RX}
    check = await medicine_check(client, owner, animal_ids=[male], **check_body)
    (caution,) = [item for item in check["cautions"] if item["kind"] == "BAKRID_WITHDRAWAL"]
    assert caution["params"]["medicine"] == medicine
    assert caution["params"]["festival"] == festival.isoformat()
    assert caution["params"].get("hold") == hold
    refused = await post_record(client, owner, {"animal_id": male, **body}, 409)
    assert reason(refused) == "MEDICINE_CAUTION"
    assert "BAKRID_WITHDRAWAL" in refused.json()["params"]["kinds"]
    acks = [{"kind": "BAKRID_WITHDRAWAL", "animal_id": male}]
    (saved,) = (
        await post_record(
            client, owner, {"animal_id": male, "medicine_cautions_acknowledged": acks, **body}
        )
    ).json()
    assert "BAKRID_WITHDRAWAL" in saved["medicine_cautions"]
