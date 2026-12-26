"""medicine-register: the medicine cautions on the record route (test matrix
T24-T33, T72 and the T31/T32 omissions).

Register Q18: closantel never within 21 days of another salicylanilide, a
seller's dose included; CAL-DEWORMING: closantel at most 3 times a goat a year,
no levamisole on an organophosphate's day; H07-VALUES and Q14: no albendazole
for a female 6 months or older (or of unknown age, pregnant, in quarantine);
Q14: no levamisole from gestation day 100; CAL-ECTOPARASITE: pyrethroids
only. Each caution is resolved by leaving the drug out for that goat, leaving
the goat out, or an exact acknowledgement: treatment is never withheld.
"""

from datetime import date, timedelta
from typing import Any

import httpx

from app.db import get_sessionmaker
from app.models import BreedingRecord
from app.services.medicines import closantel_dose_dates
from app.utils import add_months, today

from .conftest import owner_with_farm
from .medicine_register_helpers import (
    days_ago,
    make_goat,
    reason,
    record,
    register_product,
    set_bucket,
)


def kinds(resp: httpx.Response) -> list[str]:
    params: dict[str, Any] = resp.json()["params"]
    out: list[str] = params["kinds"]
    return out


async def closantel(
    client: httpx.AsyncClient, owner: dict[str, str], animal_id: int, on: date, **extra: object
) -> httpx.Response:
    return await record(
        client,
        owner,
        expect=None,
        animal_id=animal_id,
        type="DEWORMING",
        date=on,
        product_name="Closantel",
        **extra,
    )


async def test_t24_salicylanilides_less_than_21_days_apart(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    d = days_ago(40)

    async def goat(tag: str) -> int:
        made = await make_goat(client, owner, tag, sex="M", age_days=300)
        animal_id: int = made["id"]
        return animal_id

    one = await goat("CA-24A")
    assert (await closantel(client, owner, one, d - timedelta(days=20))).status_code == 201
    near = await closantel(client, owner, one, d)
    assert near.status_code == 409 and reason(near) == "MEDICINE_CAUTION"
    assert kinds(near) == ["SALICYLANILIDE_REPEAT"]
    two = await goat("CA-24B")
    assert (await closantel(client, owner, two, d - timedelta(days=21))).status_code == 201
    assert (await closantel(client, owner, two, d)).status_code == 201
    three = await goat("CA-24C")
    await record(
        client,
        owner,
        animal_id=three,
        type="DEWORMING",
        date=d - timedelta(days=10),
        product_name="Oxyclozanide",
    )
    assert (await closantel(client, owner, three, d)).status_code == 409
    four = await goat("CA-24D")
    assert (await closantel(client, owner, four, d + timedelta(days=10))).status_code == 201
    assert (await closantel(client, owner, four, d - timedelta(days=5))).status_code == 409
    five = await goat("CA-24E")
    (first,) = (await closantel(client, owner, five, d - timedelta(days=5))).json()
    voided = await client.post(
        f"/api/health/events/{first['id']}/void",
        json={"reason": "wrong goat", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert voided.status_code == 200, voided.text
    assert (await closantel(client, owner, five, d)).status_code == 201
    purchase = days_ago(30)
    six = await make_goat(
        client, owner, "CA-24F", sex="M", age_days=300, purchase_date=purchase.isoformat()
    )
    (seller,) = (
        await closantel(
            client, owner, six["id"], purchase - timedelta(days=10), given_before_purchase=True
        )
    ).json()
    assert seller["medicine_cautions"] == []
    assert (await closantel(client, owner, six["id"], purchase)).status_code == 409
    seven = await goat("CA-24G")
    both = await record(
        client,
        owner,
        expect=409,
        animal_id=seven,
        type="DEWORMING",
        date=d,
        product_name="Closantel + Oxyclozanide",
    )
    assert "SALICYLANILIDE_REPEAT" in kinds(both)
    eight = await goat("CA-24H")
    await closantel(client, owner, eight, d - timedelta(days=3))
    acked = await closantel(
        client,
        owner,
        eight,
        d,
        medicine_cautions_acknowledged=[{"kind": "SALICYLANILIDE_REPEAT", "animal_id": eight}],
    )
    assert acked.status_code == 201
    assert acked.json()[0]["medicine_cautions"] == ["SALICYLANILIDE_REPEAT"]


async def test_t24_an_earlier_row_that_left_closantel_out(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    clo = await register_product(client, owner, "Closantel 5%", ingredients=[("closantel", 50)])
    goats = sorted([(await make_goat(client, owner, f"CA-24O{n}"))["id"] for n in range(2)])
    d = days_ago(20)
    await record(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=goats,
        type="DEWORMING",
        date=d,
        product_ids=[fen["id"], clo["id"]],
        omitted_products=[{"animal_id": goats[0], "product_id": clo["id"]}],
    )
    later = await record(
        client,
        owner,
        expect=None,
        animal_id=goats[0],
        type="DEWORMING",
        date=d + timedelta(days=10),
        product_ids=[clo["id"]],
    )
    assert later.status_code == 201, later.text
    other = await record(
        client,
        owner,
        expect=None,
        animal_id=goats[1],
        type="DEWORMING",
        date=d + timedelta(days=10),
        product_ids=[clo["id"]],
    )
    assert other.status_code == 409


async def test_t25_closantel_at_most_three_times_a_year(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    d = days_ago(100)
    ack: dict[str, Any] = {"medicine_cautions_acknowledged": []}

    async def history(tag: str, offsets: tuple[int, ...]) -> int:
        made = await make_goat(client, owner, tag, sex="M", age_days=900)
        for offset in offsets:
            resp = await closantel(client, owner, made["id"], d + timedelta(days=offset), **ack)
            assert resp.status_code == 201, resp.text
        animal_id: int = made["id"]
        return animal_id

    four = await history("CA-25A", (-300, -200, -100))
    over = await closantel(client, owner, four, d)
    assert over.status_code == 409 and kinds(over) == ["CLOSANTEL_YEARLY_LIMIT"]
    edge = await history("CA-25B", (-365, -200, -100))
    assert (await closantel(client, owner, edge, d)).status_code == 201
    later = await history("CA-25C", (-100, 50, 100))
    assert (await closantel(client, owner, later, d)).status_code == 409
    marked = await closantel(
        client,
        owner,
        four,
        d,
        medicine_cautions_acknowledged=[{"kind": "CLOSANTEL_YEARLY_LIMIT", "animal_id": four}],
    )
    assert marked.json()[0]["medicine_cautions"] == ["CLOSANTEL_YEARLY_LIMIT"]
    async with get_sessionmaker()() as db:
        farm_id = int(owner["X-Farm-Id"])
        dates = await closantel_dose_dates(db, farm_id, [four, later], today())
    # The 365 days up to today: the dose of d - 300 is older.
    assert dates[four] == sorted(d + timedelta(days=o) for o in (-200, -100, 0))
    assert dates[later] == sorted(d + timedelta(days=o) for o in (-100, 50, 100))


async def test_t26_no_albendazole_for_females(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    on = today()

    async def albendazole(**goat: Any) -> httpx.Response:
        made = await make_goat(
            client, owner, f"CA-26-{len(str(goat))}-{goat.get('tag', '')}", **goat
        )
        return await record(
            client,
            owner,
            expect=None,
            animal_id=made["id"],
            type="DEWORMING",
            product_name="Albendazole",
        )

    six = await make_goat(
        client, owner, "CA-26A", age_days=None, date_of_birth=add_months(on, -6).isoformat()
    )
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=six["id"],
        type="DEWORMING",
        product_name="Albendazole",
    )
    assert resp.status_code == 409 and kinds(resp) == ["ALBENDAZOLE_FEMALE"]
    young = await make_goat(
        client,
        owner,
        "CA-26B",
        age_days=None,
        date_of_birth=(add_months(on, -6) + timedelta(days=1)).isoformat(),
        current_bucket="FEMALE_KIDS",
    )
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=young["id"],
        type="DEWORMING",
        product_name="Albendazole",
    )
    assert resp.status_code == 201, resp.text
    unknown = await make_goat(client, owner, "CA-26C", age_days=None)
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=unknown["id"],
        type="DEWORMING",
        product_name="Albendazole",
    )
    assert resp.status_code == 409
    male = await make_goat(client, owner, "CA-26E", sex="M", age_days=300)
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=male["id"],
        type="DEWORMING",
        product_name="Albendazole",
    )
    assert resp.status_code == 201
    breeding = await make_goat(
        client, owner, "CA-26F", current_bucket="BREEDING", age_days=500, weight_kg=30
    )
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=breeding["id"],
        type="DEWORMING",
        product_name="Albendazole",
    )
    assert resp.status_code == 409


async def test_t26_a_young_female_in_quarantine(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "CA-26Q", age_days=90)
    await set_bucket(goat["id"], "QUARANTINE")
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=goat["id"],
        type="DEWORMING",
        product_name="Albendazole",
    )
    assert resp.status_code == 409 and kinds(resp) == ["ALBENDAZOLE_FEMALE"]


async def _pregnant(animal_id: int, farm_id: int, served: date) -> None:
    async with get_sessionmaker()() as db:
        db.add(
            BreedingRecord(
                farm_id=farm_id,
                doe_id=animal_id,
                service_origin="EXTERNAL",
                service_date_estimated=True,
                method="NATURAL",
                breeding_date=served,
                outcome="CONFIRMED_PREGNANT",
                pregnant=True,
                ultrasound_done=True,
                ultrasound_result_date=today(),
                expected_kidding_date=served + timedelta(days=150),
            )
        )
        await db.commit()


async def test_t27_no_levamisole_from_gestation_day_100(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    on = today()

    async def levamisole(
        tag: str,
        gestation: int | None,
        bucket: str = "PREGNANCY_EARLY",
        product: str = "Levamisole",
    ) -> httpx.Response:
        doe = await make_goat(client, owner, tag, age_days=700)
        await set_bucket(doe["id"], bucket)
        if gestation is not None:
            await _pregnant(doe["id"], farm_id, on - timedelta(days=gestation))
        return await record(
            client, owner, expect=None, animal_id=doe["id"], type="DEWORMING", product_name=product
        )

    assert (await levamisole("CA-27A", 99)).status_code == 201
    late = await levamisole("CA-27B", 100)
    assert late.status_code == 409 and kinds(late) == ["LEVAMISOLE_LATE_PREGNANCY"]
    assert (await levamisole("CA-27C", None, "DELIVERY")).status_code == 409
    assert (await levamisole("CA-27D", None, "RECOVERY")).status_code == 201
    assert (await levamisole("CA-27E", 105, "QUARANTINE")).status_code == 409
    assert (await levamisole("CA-27F", 110, product="Tetramisole")).status_code == 409


async def test_t28_acaricides_and_organophosphates(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    d = days_ago(3)
    goat = await make_goat(client, owner, "CA-28")
    op = await record(
        client,
        owner,
        expect=None,
        animal_id=goat["id"],
        type="TREATMENT",
        date=d,
        product_name="Diazinon dip",
    )
    assert op.status_code == 409 and kinds(op) == ["ORGANOPHOSPHATE"]
    assert op.json()["params"]["tags"] == [""]
    amitraz = await record(
        client,
        owner,
        expect=None,
        animal_id=goat["id"],
        type="TREATMENT",
        date=d,
        product_name="Amitraz",
    )
    assert amitraz.status_code == 409 and kinds(amitraz) == ["NON_PYRETHROID_ACARICIDE"]
    delta = await record(
        client,
        owner,
        expect=None,
        animal_id=goat["id"],
        type="TREATMENT",
        date=d,
        product_name="Deltamethrin",
    )
    assert delta.status_code == 201
    assert delta.json()[0]["withdrawal_until"] == (d + timedelta(days=28)).isoformat()
    cyper = await register_product(
        client, owner, "Cypermethrin pour-on", route="TOPICAL", ingredients=[("cypermethrin", 10)]
    )
    one = await make_goat(client, owner, "CA-28C")
    (held,) = (
        await record(
            client, owner, animal_id=one["id"], type="TREATMENT", date=d, product_ids=[cyper["id"]]
        )
    ).json()
    assert held["withdrawal_until"] == (d + timedelta(days=3)).isoformat()
    check = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "TREATMENT",
            "scope": "bucket",
            "animal_ids": [one["id"]],
            "product_ids": [cyper["id"]],
        },
        headers=owner,
    )
    assert check.json()["acaricide"] is True and check.json()["test_dip"] is True
    single = await client.post(
        "/api/health/events/medicine-check",
        json={"type": "TREATMENT", "animal_ids": [one["id"]], "product_ids": [cyper["id"]]},
        headers=owner,
    )
    assert single.json()["test_dip"] is False
    # Levamisole on an organophosphate's day, in either order.
    lev_goat = await make_goat(client, owner, "CA-28L")
    await record(
        client,
        owner,
        animal_id=lev_goat["id"],
        type="TREATMENT",
        date=d,
        product_name="Chlorpyrifos spray",
        medicine_cautions_acknowledged=[{"kind": "ORGANOPHOSPHATE"}],
    )
    same_day = await record(
        client,
        owner,
        expect=None,
        animal_id=lev_goat["id"],
        type="DEWORMING",
        date=d,
        product_name="Levamisole",
    )
    assert same_day.status_code == 409 and "LEVAMISOLE_WITH_ORGANOPHOSPHATE" in kinds(same_day)
    next_day = await record(
        client,
        owner,
        expect=None,
        animal_id=lev_goat["id"],
        type="DEWORMING",
        date=d + timedelta(days=1),
        product_name="Levamisole",
    )
    assert next_day.status_code == 201
    other = await make_goat(client, owner, "CA-28M")
    await record(
        client, owner, animal_id=other["id"], type="DEWORMING", date=d, product_name="Levamisole"
    )
    reverse = await record(
        client,
        owner,
        expect=None,
        animal_id=other["id"],
        type="TREATMENT",
        date=d,
        product_name="Chlorpyrifos spray",
        medicine_cautions_acknowledged=[{"kind": "ORGANOPHOSPHATE"}],
    )
    assert reverse.status_code == 409 and kinds(reverse) == ["LEVAMISOLE_WITH_ORGANOPHOSPHATE"]
    # Registering an organophosphate product is allowed; it is cautioned at
    # record time.
    await register_product(
        client, owner, "Diazinon 60%", route="TOPICAL", ingredients=[("diazinon", 600)]
    )


async def test_t29_acknowledgements_are_exact(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    d = days_ago(30)
    a = await make_goat(
        client, owner, "CA-29A", sex="M", age_days=500, weight_kg=30, current_bucket="BREEDING"
    )
    b = await make_goat(
        client, owner, "CA-29B", sex="M", age_days=500, weight_kg=30, current_bucket="BREEDING"
    )
    ids = sorted([a["id"], b["id"]])
    pen: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "BREEDING",
        "expected_animal_ids": ids,
        "type": "DEWORMING",
        "product_name": "Closantel",
    }
    await record(client, owner, **pen, date=d - timedelta(days=5))
    only_a = await record(
        client,
        owner,
        expect=409,
        **pen,
        date=d,
        medicine_cautions_acknowledged=[{"kind": "SALICYLANILIDE_REPEAT", "animal_id": ids[0]}],
        recent_dose_acknowledged=True,
    )
    assert only_a.json()["params"]["tags"] == [
        b["tag_number"] if b["id"] == ids[1] else a["tag_number"]
    ]
    wrong = await record(
        client,
        owner,
        expect=409,
        **pen,
        date=d,
        medicine_cautions_acknowledged=[
            {"kind": "CLOSANTEL_YEARLY_LIMIT", "animal_id": i} for i in ids
        ],
        recent_dose_acknowledged=True,
    )
    assert wrong.status_code == 409
    extra = await record(
        client,
        owner,
        **pen,
        date=d,
        medicine_cautions_acknowledged=[
            *({"kind": "SALICYLANILIDE_REPEAT", "animal_id": i} for i in ids),
            {"kind": "ALBENDAZOLE_FEMALE", "animal_id": ids[0]},
        ],
        recent_dose_acknowledged=True,
    )
    assert {tuple(e["medicine_cautions"]) for e in extra.json()} == {("SALICYLANILIDE_REPEAT",)}


async def test_t31_a_pen_record_leaves_a_late_pregnant_doe_out(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30)])
    goats = [await make_goat(client, owner, f"CA-31-{n}", age_days=700) for n in range(5)]
    for goat in goats:
        await set_bucket(goat["id"], "PREGNANCY_EARLY")
    ids = sorted(goat["id"] for goat in goats)
    doe = ids[0]
    await _pregnant(doe, farm_id, today() - timedelta(days=105))
    pen: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "PREGNANCY_EARLY",
        "type": "DEWORMING",
        "product_ids": [fen["id"], lev["id"]],
    }
    refused = await record(client, owner, expect=409, **pen, expected_animal_ids=ids)
    assert kinds(refused) == ["LEVAMISOLE_LATE_PREGNANCY"]
    without = await record(client, owner, **pen, expected_animal_ids=ids[1:])
    assert len(without.json()) == 4
    others = await make_goat(client, owner, "CA-31-X", age_days=700)
    await set_bucket(others["id"], "PREGNANCY_EARLY")
    left_out = await record(
        client,
        owner,
        **pen,
        expected_animal_ids=[doe, others["id"]],
        omitted_products=[{"animal_id": doe, "product_id": lev["id"]}],
        recent_dose_acknowledged=True,
        same_day_repeat_acknowledged=True,
    )
    row = next(event for event in left_out.json() if event["animal_id"] == doe)
    assert row["substances"] == ["fenbendazole"]
    assert row["withdrawal_until"] == (today() + timedelta(days=16)).isoformat()
    assert row["medicine_cautions"] == []
    check = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "DEWORMING",
            "scope": "bucket",
            "animal_ids": [doe],
            "product_ids": [fen["id"], lev["id"]],
            "omitted_products": [{"animal_id": doe, "product_id": lev["id"]}],
        },
        headers=owner,
    )
    assert {"kind": "SINGLE_DRENCH_GROUP", "animal_id": doe, "params": {}} in check.json()["notes"]


async def test_t32_the_v1_day_4_text_and_registered_omissions_on_a_batch(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    created = await client.post(
        "/api/purchases/new",
        json={
            "date": days_ago(4).isoformat(),
            "supplier": "Bodhan market",
            "count": 2,
            "sex": "M",
            "avg_age_months": 10,
            "create_animals": True,
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    batch_id = created.json()["id"]
    batch = (await client.get("/api/health/purchase-batches", headers=owner)).json()
    assert batch
    preview = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id},
        headers=owner,
    )
    ids = preview.json()["target_animal_ids"]
    body = {
        "scope": "batch",
        "purchase_batch_id": batch_id,
        "expected_animal_ids": ids,
        "type": "DEWORMING",
        "product_name": "Albendazole/Closantel oral + Ivermectin SC",
    }
    unanswered = await record(client, owner, expect=422, **body)
    assert reason(unanswered) == "MEDICINE_ALTERNATIVES"
    assert unanswered.json()["params"] == {"groups": ["albendazole,closantel"]}
    answered = await record(client, owner, **body, alternatives_given=["closantel"])
    for event in answered.json():
        assert event["substances"] == ["ivermectin", "closantel"]
        assert event["withdrawal_until"] == (days_ago(0) + timedelta(days=56)).isoformat()
    outside = await record(
        client,
        owner,
        expect=422,
        **body,
        alternatives_given=["fenbendazole"],
        same_day_repeat_acknowledged=True,
    )
    assert outside.status_code == 422


async def test_t33_an_idempotent_replay_returns_the_first_result(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "CA-33", sex="M", age_days=300)
    d = days_ago(10)
    await closantel(client, owner, goat["id"], d - timedelta(days=3))
    body = {
        "scope": "animal",
        "animal_id": goat["id"],
        "type": "DEWORMING",
        "date": d.isoformat(),
        "product_name": "Closantel",
        "medicine_cautions_acknowledged": [
            {"kind": "SALICYLANILIDE_REPEAT", "animal_id": goat["id"]}
        ],
    }
    keyed = {**owner, "Idempotency-Key": "mr-replay-1"}
    first = await client.post("/api/health/events", json=body, headers=keyed)
    again = await client.post("/api/health/events", json=body, headers=keyed)
    assert first.status_code == again.status_code == 201
    assert again.json() == first.json()
    changed = await client.post(
        "/api/health/events", json={**body, "medicine_cautions_acknowledged": []}, headers=keyed
    )
    assert changed.status_code in (409, 422)
