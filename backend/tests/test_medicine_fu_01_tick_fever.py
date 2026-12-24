"""medicine-fu-01: the tick fever medicines' cautions (test matrix T22, T23).

Principles audit pa-27 part 8 and research P12: imidocarb is a cholinesterase
inhibitor (DAHD's 2025 guidelines), so it is never given on a dose day that
meets levamisole, tetramisole or an organophosphate, in either order
(IMIDOCARB_SAME_DAY, per goat, every course day counted); buparvaquone and
imidocarb are cautioned for a doe in an open pregnancy (TICK_FEVER_PREGNANCY;
Butalex: not recommended during pregnancy). A course given every 48-72 hours
is recorded dose by dose, and the sale fence reads the latest hold.
"""

from datetime import timedelta

import httpx

from app.utils import today

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import RX, medicine_check, post_record, pregnant
from .medicine_register_helpers import days_ago, make_goat, reason, record, sell

IMIDOCARB = {"type": "TREATMENT", "product_name": "Imidocarb", "route": "SC", **RX}


def _kinds(resp: httpx.Response) -> list[str]:
    kinds: list[str] = resp.json()["params"]["kinds"]
    return kinds


async def test_t22_imidocarb_on_a_levamisole_day_in_either_order(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    first = (await make_goat(client, owner, "TF-22A"))["id"]
    await record(client, owner, animal_id=first, type="DEWORMING", product_name="Levamisole")
    refused = await post_record(client, owner, {"animal_id": first, **IMIDOCARB}, 409)
    assert reason(refused) == "MEDICINE_CAUTION"
    assert _kinds(refused) == ["IMIDOCARB_SAME_DAY"]
    check = await medicine_check(
        client, owner, animal_ids=[first], **{k: v for k, v in IMIDOCARB.items() if k not in RX}
    )
    (caution,) = [item for item in check["cautions"] if item["kind"] == "IMIDOCARB_SAME_DAY"]
    assert caution["animal_id"] == first
    assert caution["params"]["with"] == "levamisole"
    assert caution["params"].get("leave", "") == ""
    second = (await make_goat(client, owner, "TF-22B"))["id"]
    await post_record(client, owner, {"animal_id": second, **IMIDOCARB})
    reverse = await record(
        client, owner, expect=409, animal_id=second, type="DEWORMING", product_name="Levamisole"
    )
    assert _kinds(reverse) == ["IMIDOCARB_SAME_DAY"]


async def test_t22_imidocarb_with_an_organophosphate_in_one_row(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "TF-22C"))["id"]
    check = await medicine_check(
        client,
        owner,
        type="TREATMENT",
        animal_ids=[goat],
        product_name="Imidocarb + Chlorpyrifos",
        route="SC",
    )
    (caution,) = [item for item in check["cautions"] if item["kind"] == "IMIDOCARB_SAME_DAY"]
    assert caution["params"]["with"] == "chlorpyrifos"
    assert caution["params"]["leave"] == "chlorpyrifos"


async def test_t22_two_days_apart_is_no_caution_but_a_course_day_is(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "TF-22D"))["id"]
    await post_record(client, owner, {"animal_id": goat, "date": days_ago(2), **IMIDOCARB})
    (saved,) = (
        await record(client, owner, animal_id=goat, type="DEWORMING", product_name="Levamisole")
    ).json()
    assert "IMIDOCARB_SAME_DAY" not in saved["medicine_cautions"]
    course = (await make_goat(client, owner, "TF-22E"))["id"]
    await post_record(
        client, owner, {"animal_id": course, "date": days_ago(2), "course_days": 3, **IMIDOCARB}
    )
    refused = await record(
        client,
        owner,
        expect=409,
        animal_id=course,
        type="DEWORMING",
        product_name="Levamisole",
        date=days_ago(1),
    )
    assert _kinds(refused) == ["IMIDOCARB_SAME_DAY"]


async def test_t22_a_two_dose_buparvaquone_course_holds_from_the_later_record(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "TF-22F"))["id"]
    body = {"type": "TREATMENT", "product_name": "Butalex", "route": "IM", **RX}
    (first,) = (
        await post_record(client, owner, {"animal_id": goat, "date": days_ago(2), **body})
    ).json()
    (second,) = (await post_record(client, owner, {"animal_id": goat, **body})).json()
    assert first["withdrawal_until"] == (days_ago(2) + timedelta(days=63)).isoformat()
    assert second["withdrawal_until"] == (today() + timedelta(days=63)).isoformat()
    refused = await sell(client, owner, goat, today())
    assert refused.status_code == 409
    assert refused.json()["params"]["until"] == second["withdrawal_until"]


async def test_t23_buparvaquone_and_imidocarb_for_a_pregnant_doe(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    early = (await make_goat(client, owner, "TF-23A"))["id"]
    await pregnant(early, farm_id, today() - timedelta(days=60))
    late = (await make_goat(client, owner, "TF-23B"))["id"]
    await pregnant(late, farm_id, today() - timedelta(days=120))
    other = (await make_goat(client, owner, "TF-23C"))["id"]
    await pregnant(other, farm_id, today() - timedelta(days=90))
    male = (await make_goat(client, owner, "TF-23M", sex="M"))["id"]

    async def cautions(animal_id: int, product: str) -> list[dict[str, object]]:
        check = await medicine_check(
            client,
            owner,
            type="TREATMENT",
            animal_ids=[animal_id],
            product_name=product,
            route="IM",
        )
        return [item for item in check["cautions"] if item["kind"] == "TICK_FEVER_PREGNANCY"]

    (bup,) = await cautions(early, "Buparvaquone")
    assert bup["params"] == {"substance": "buparvaquone", "gestation_day": 60}
    (imi,) = await cautions(late, "Imidocarb")
    assert imi["params"] == {"substance": "imidocarb", "gestation_day": 120}
    assert await cautions(other, "Diminazene") == []
    assert await cautions(male, "Buparvaquone") == []
