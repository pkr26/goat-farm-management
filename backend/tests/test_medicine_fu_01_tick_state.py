"""medicine-fu-01: the farm's tick drug and the acaricide cautions follow the
recorded failures (test matrix T05, T36-T38, T43).

Owner decision OD-7 and principles audit pa-27 part 2: "a recorded failure
stops cautioning amitraz and starts cautioning the failed pyrethroid;
organophosphates stay cautioned". A failure is class-wide (a pyrethroid that
failed fails every pyrethroid), sticky (a later check that worked does not
undo it), and fails every class its treatment gave. The farm's tick drug is
PYRETHROID, then AMITRAZ, then VET (the drug the vet names).
"""

from datetime import date
from typing import Any

import httpx
import pytest

from app.models import medicine_reference as ref
from app.services.medicines import MedicineCaution, acaricide_cautions
from app.services.tick_checks import TickFailure
from app.utils import today

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import (
    counted,
    farm_checks,
    goats,
    medicine_check,
    post_pen,
    recheck,
)
from .medicine_register_helpers import days_ago, make_goat, record, register_product

ON = date(2027, 2, 6)


def _failures(*classes: str) -> dict[str, TickFailure]:
    first = {
        ref.PYRETHROID: "cypermethrin",
        ref.FORMAMIDINE: "amitraz",
        ref.ORGANOPHOSPHATE: "chlorpyrifos",
        ref.PHENYLPYRAZOLE: "fipronil",
    }
    return {cls: TickFailure(cls, first[cls], ON, 1) for cls in classes}


def _by_kind(cautions: list[MedicineCaution]) -> dict[str, dict[str, Any]]:
    return {caution.kind: dict(caution.params) for caution in cautions}


@pytest.mark.parametrize(
    ("failed", "drug"),
    [
        ((), "PYRETHROID"),
        ((ref.PYRETHROID,), "AMITRAZ"),
        ((ref.PYRETHROID, ref.FORMAMIDINE), "VET"),
        ((ref.FORMAMIDINE,), "PYRETHROID"),
        ((ref.PYRETHROID, ref.ORGANOPHOSPHATE), "AMITRAZ"),
        ((ref.PHENYLPYRAZOLE,), "PYRETHROID"),
    ],
)
def test_t05_organophosphates_are_cautioned_in_every_state(
    failed: tuple[str, ...], drug: str
) -> None:
    cautions = _by_kind(acaricide_cautions({"chlorpyrifos"}, _failures(*failed)))
    assert cautions["ORGANOPHOSPHATE"]["substance"] == "chlorpyrifos"
    if ref.ORGANOPHOSPHATE in failed:
        assert cautions["ACARICIDE_FAILED"]["next"] == drug
    assert "NON_PYRETHROID_ACARICIDE" not in cautions


def test_t05_amitraz_by_state() -> None:
    before = _by_kind(acaricide_cautions({"amitraz"}, {}))
    assert before == {"NON_PYRETHROID_ACARICIDE": {"substance": "amitraz"}}
    after_pyrethroid = _by_kind(acaricide_cautions({"amitraz"}, _failures(ref.PYRETHROID)))
    assert after_pyrethroid == {}
    own_failure = _by_kind(acaricide_cautions({"amitraz"}, _failures(ref.FORMAMIDINE)))
    assert own_failure == {
        "ACARICIDE_FAILED": {
            "substances": "amitraz",
            "failures": f"amitraz:{ON.isoformat()}",
            "next": "PYRETHROID",
        }
    }
    assert acaricide_cautions({"deltamethrin"}, _failures(ref.FORMAMIDINE)) == []


def test_t05_one_failed_caution_for_every_failed_drug() -> None:
    both = _by_kind(
        acaricide_cautions({"amitraz", "deltamethrin"}, _failures(ref.PYRETHROID, ref.FORMAMIDINE))
    )
    assert both == {
        "ACARICIDE_FAILED": {
            "substances": "deltamethrin,amitraz",
            "failures": f"cypermethrin:{ON.isoformat()},amitraz:{ON.isoformat()}",
            "next": "VET",
        }
    }


def test_t05_fipronil_by_state() -> None:
    assert _by_kind(acaricide_cautions({"fipronil"}, {})) == {
        "NON_PYRETHROID_ACARICIDE": {"substance": "fipronil"}
    }
    assert _by_kind(acaricide_cautions({"fipronil"}, _failures(ref.PYRETHROID))) == {
        "NON_PYRETHROID_ACARICIDE": {"substance": "fipronil", "farm_drug": "AMITRAZ"}
    }
    assert acaricide_cautions({"fipronil"}, _failures(ref.PYRETHROID, ref.FORMAMIDINE)) == []
    failed = _by_kind(acaricide_cautions({"fipronil"}, _failures(ref.PHENYLPYRAZOLE)))
    assert set(failed) == {"ACARICIDE_FAILED"}
    assert failed["ACARICIDE_FAILED"]["next"] == "PYRETHROID"


# ---------------------------------------------------------------------------
# The API: a recorded failure moves the farm's drug and its cautions
# ---------------------------------------------------------------------------
TREATED = 6


async def _fail(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    prefix: str,
    bucket: str,
    product_name: str,
    *,
    acks: list[dict[str, object]] | None = None,
    after: int = 6,
) -> int:
    """A counted pen treated TREATED days ago with ``product_name``, rechecked
    today with 4 x 10 ticks before and ``after`` in all (confirmed)."""
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(
        client, owner, prefix, 4, bucket=bucket, sex="M" if bucket == "MALE_KIDS" else "F"
    )
    body: dict[str, object] = {
        "type": "TREATMENT",
        "product_name": product_name,
        "route": "TOPICAL",
        "date": days_ago(TREATED),
        "tick_check": counted(ids, [10, 10, 10, 10]),
    }
    if acks:
        body["medicine_cautions_acknowledged"] = acks
    await post_pen(client, owner, ids, body, bucket=bucket)
    check_id = (await farm_checks(farm_id))[-1].id
    spread = [after // 4 + (1 if n < after % 4 else 0) for n in range(4)]
    resp = await recheck(
        client,
        owner,
        check_id,
        list(zip(ids, spread, strict=True)),
        failure_confirmed=True,
        application_ok=True,
    )
    assert resp.json()["result"] == ("FAILED" if after * 10 > 40 else "WORKED"), resp.text
    return check_id


def _kinds(resp: httpx.Response) -> list[str]:
    body = resp.json()
    kinds: list[str] = body["params"]["kinds"] if body.get("reason") == "MEDICINE_CAUTION" else []
    return kinds


async def _cautions(
    client: httpx.AsyncClient, owner: dict[str, str], animal_id: int, product: str
) -> dict[str, dict[str, Any]]:
    check = await medicine_check(
        client,
        owner,
        type="TREATMENT",
        animal_ids=[animal_id],
        product_name=product,
        route="TOPICAL",
    )
    return {item["kind"]: item["params"] for item in check["cautions"]}


async def test_t36_a_pyrethroid_failure_moves_the_farm_to_amitraz(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "ST-36"))["id"]
    assert set(await _cautions(client, owner, goat, "Amitraz 12.5%")) == {
        "NON_PYRETHROID_ACARICIDE"
    }
    assert set(await _cautions(client, owner, goat, "Chlorpyrifos spray")) == {"ORGANOPHOSPHATE"}
    await _fail(client, owner, "ST-36P", "FOUNDATION", "Cypermethrin pour-on")
    assert await _cautions(client, owner, goat, "Amitraz 12.5%") == {}
    for product in ("Deltamethrin", "Flumethrin", "Fenvalerate"):
        cautions = await _cautions(client, owner, goat, product)
        assert set(cautions) == {"ACARICIDE_FAILED"}, product
        assert cautions["ACARICIDE_FAILED"]["next"] == "AMITRAZ"
        assert cautions["ACARICIDE_FAILED"]["failures"] == f"cypermethrin:{today().isoformat()}"
    refused = await record(
        client,
        owner,
        expect=409,
        animal_id=goat,
        type="TREATMENT",
        product_name="Deltamethrin",
        route="TOPICAL",
    )
    assert _kinds(refused) == ["ACARICIDE_FAILED"]
    fipronil = await _cautions(client, owner, goat, "Fipronil")
    assert fipronil == {
        "NON_PYRETHROID_ACARICIDE": {"substance": "fipronil", "farm_drug": "AMITRAZ"}
    }
    assert set(await _cautions(client, owner, goat, "Chlorpyrifos spray")) == {"ORGANOPHOSPHATE"}
    check = await medicine_check(
        client,
        owner,
        type="TREATMENT",
        animal_ids=[goat],
        product_name="Deltamethrin",
        route="TOPICAL",
    )
    assert check["tick_drug"]["drug"] == "AMITRAZ"
    assert [item["cls"] for item in check["tick_drug"]["failures"]] == ["PYRETHROID"]


async def test_t36_a_split_pen_carries_one_caution_and_every_row_its_mark(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await _fail(client, owner, "ST-36S", "FOUNDATION", "Cypermethrin pour-on")
    delta = await register_product(
        client,
        owner,
        "Deltamethrin 1.25%",
        route="TOPICAL",
        composition="Deltamethrin 1.25% w/v",
        ingredients=[("deltamethrin", 12.5)],
        goat=20,
    )
    flu = await register_product(
        client,
        owner,
        "Flumethrin 1%",
        route="TOPICAL",
        composition="Flumethrin 1% w/v",
        ingredients=[("flumethrin", 10)],
    )
    ids = await goats(client, owner, "ST-36T", 4, bucket="RESTING")
    body: dict[str, object] = {
        "type": "TREATMENT",
        "product_ids": [delta["id"], flu["id"]],
        "omitted_products": [
            *({"animal_id": a, "product_id": flu["id"]} for a in ids[:2]),
            *({"animal_id": a, "product_id": delta["id"]} for a in ids[2:]),
        ],
        "tick_check": {"answer": "NO_TICKS"},
    }
    check = await medicine_check(
        client,
        owner,
        type="TREATMENT",
        scope="bucket",
        bucket="RESTING",
        animal_ids=ids,
        product_ids=[delta["id"], flu["id"]],
        omitted_products=body["omitted_products"],
    )
    (failed,) = [item for item in check["cautions"] if item["kind"] == "ACARICIDE_FAILED"]
    assert failed["params"]["substances"] == "deltamethrin,flumethrin"
    rows = (
        await post_pen(
            client,
            owner,
            ids,
            {
                **body,
                "medicine_cautions_acknowledged": [{"kind": "ACARICIDE_FAILED", "animal_id": None}],
            },
            bucket="RESTING",
        )
    ).json()
    assert all("ACARICIDE_FAILED" in row["medicine_cautions"] for row in rows)


async def test_t37_both_tick_drugs_failed_and_amitraz_alone_failed(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "ST-37"))["id"]
    await _fail(client, owner, "ST-37P", "FOUNDATION", "Cypermethrin pour-on")
    await _fail(client, owner, "ST-37A", "RESTING", "Amitraz 12.5%")
    for product in ("Amitraz 12.5%", "Cypermethrin pour-on"):
        cautions = await _cautions(client, owner, goat, product)
        assert set(cautions) == {"ACARICIDE_FAILED"}, product
        assert cautions["ACARICIDE_FAILED"]["next"] == "VET"
    assert set(await _cautions(client, owner, goat, "Chlorpyrifos spray")) == {"ORGANOPHOSPHATE"}
    other = await owner_with_farm(client, email="st37-other@farm.in", farm_name="Other")
    doe = (await make_goat(client, other, "ST-37O"))["id"]
    await _fail(
        client,
        other,
        "ST-37B",
        "FOUNDATION",
        "Amitraz 12.5%",
        acks=[{"kind": "NON_PYRETHROID_ACARICIDE", "animal_id": None}],
    )
    amitraz = await _cautions(client, other, doe, "Amitraz 12.5%")
    assert (
        set(amitraz) == {"ACARICIDE_FAILED"} and amitraz["ACARICIDE_FAILED"]["next"] == "PYRETHROID"
    )
    assert await _cautions(client, other, doe, "Deltamethrin") == {}


async def test_t38_a_failure_is_sticky_and_class_wide(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "ST-38"))["id"]
    await _fail(client, owner, "ST-38P", "FOUNDATION", "Cypermethrin pour-on")
    await _fail(
        client,
        owner,
        "ST-38W",
        "RESTING",
        "Deltamethrin",
        after=2,
        acks=[{"kind": "ACARICIDE_FAILED", "animal_id": None}],
    )
    assert (await _cautions(client, owner, goat, "Fipronil"))["NON_PYRETHROID_ACARICIDE"][
        "farm_drug"
    ] == "AMITRAZ"
    other = await owner_with_farm(client, email="st38-b@farm.in", farm_name="B")
    await _fail(
        client,
        other,
        "ST-38C",
        "FOUNDATION",
        "Cypermethrin + Chlorpyrifos",
        acks=[{"kind": "ORGANOPHOSPHATE", "animal_id": None}],
    )
    register = (await client.get("/api/health/medicines", headers=other)).json()
    assert register["tick_drug"]["drug"] == "AMITRAZ"
    assert sorted(item["cls"] for item in register["tick_drug"]["failures"]) == [
        "ORGANOPHOSPHATE",
        "PYRETHROID",
    ]
    third = await owner_with_farm(client, email="st38-c@farm.in", farm_name="C")
    await _fail(
        client,
        third,
        "ST-38D",
        "FOUNDATION",
        "Amitraz + Deltamethrin",
        acks=[{"kind": "NON_PYRETHROID_ACARICIDE", "animal_id": None}],
    )
    assert (await client.get("/api/health/medicines", headers=third)).json()["tick_drug"][
        "drug"
    ] == "VET"


async def test_t43_the_medicines_page_states_categories_floors_and_the_tick_drug(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    register = (await client.get("/api/health/medicines", headers=owner)).json()
    by_code = {item["code"]: item for item in register["substances"]}
    assert set(by_code) == set(ref.ALL_SUBSTANCES)
    assert by_code["enrofloxacin"]["importance"] == "B"
    assert by_code["oxytetracycline"]["importance"] == "D"
    assert by_code["meloxicam"]["importance"] is None
    assert by_code["meloxicam"]["prescription"] is True
    assert by_code["fenbendazole"]["prescription"] is False
    assert by_code["imidocarb"]["floor_days"] == {"INJECTION": 320}
    assert by_code["aminoglycoside"]["floor_days"] == {"ANY": 548}
    for code in ref.INDIA_ANIMAL_USE_BANS:
        assert by_code[code]["prohibited"] is True
        assert by_code[code]["prescription"] is False
    assert register["tick_drug"] == {"drug": "PYRETHROID", "failures": []}
    await _fail(client, owner, "ST-43P", "FOUNDATION", "Cypermethrin pour-on")
    after = (await client.get("/api/health/medicines", headers=owner)).json()
    assert after["tick_drug"]["drug"] == "AMITRAZ"
    assert after["tick_drug"]["failures"][0]["substance"] == "cypermethrin"
    assert after["tick_drug"]["failures"][0]["on"] == today().isoformat()
