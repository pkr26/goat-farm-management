"""medicine-register: server-filled withdrawals on the record route (test
matrix T10-T23, T38, T39, T63, T65, T66, T70, T75).

Register CAL-BAKRID B: every product-named TREATMENT, DEWORMING, VITAMIN or
acaricide record gets withdrawal_until = last dose day + W, W the longest of
the label's goat value, the goat table, or max(28, ceil(1.5 x the label's
longest)); it may be raised freely and lowered only on a vet's authority. A
dosing record naming no product holds 28 days unless a treatment gave no
medicine; a coccidiosis treatment naming no coccidiostat holds 116 days and
starts the toltrazuril manure heap.
"""

from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import get_sessionmaker
from app.utils import today

from .conftest import owner_with_farm
from .medicine_register_helpers import (
    days_ago,
    make_goat,
    reason,
    record,
    register_product,
    sell,
    stored,
)


async def test_t10_a_registered_label_fills_the_hold_and_links_the_product(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "MR-10")
    oxy = await register_product(
        client,
        owner,
        "Oxytetracycline LA 20%",
        route="IM",
        ingredients=[("oxytetracycline", 200)],
        goat=28,
    )
    d = days_ago(3)
    resp = await record(
        client,
        owner,
        animal_id=goat["id"],
        type="TREATMENT",
        date=d,
        product_ids=[oxy["id"]],
        # medicine-fu-01: an antibiotic names the vet and the prescription.
        vet_name="Dr. Rao",
        prescription_ref="RX-1",
    )
    (event,) = resp.json()
    assert event["withdrawal_until"] == (d + timedelta(days=28)).isoformat()
    assert event["withdrawal_rule_until"] == event["withdrawal_until"]
    assert event["withdrawal_rule"] == "LABEL"
    assert event["product_name"] == "Oxytetracycline LA 20%"
    assert event["substances"] == ["oxytetracycline"]
    # medicine-fu-01: a link carries its dose basis (none for an injection).
    assert event["products"] == [
        {
            "product_id": oxy["id"],
            "name": "Oxytetracycline LA 20%",
            "position": 1,
            "given": True,
            "dose_weight_kg": None,
            "dose_weight_on": None,
            "dose_band_kg": None,
            "dose_mg_per_kg": None,
            "dose_mg": None,
            "dose_ml": None,
            "dose_dilute": None,
        }
    ]
    listed = (await client.get("/api/health/events", headers=owner)).json()["events"][0]
    assert listed["products"] == event["products"]
    assert listed["substances"] == ["oxytetracycline"]
    assert listed["withdrawal_rule"] == "LABEL"


async def test_t11_free_text_holds_by_the_table_with_the_28_day_floor(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "MR-11", sex="M", age_days=300)
    d = days_ago(2)
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="DEWORMING",
            date=d,
            product_name="Closantel",
            route="ORAL",
        )
    ).json()
    assert event["withdrawal_until"] == (d + timedelta(days=56)).isoformat()
    assert event["withdrawal_rule"] == "UNREGISTERED"
    assert event["substances"] == ["closantel"]
    profile = (await client.get(f"/api/animals/{goat['id']}", headers=owner)).json()
    assert profile["health_events"][0]["substances"] == ["closantel"]


async def test_t12_a_hold_is_raised_freely_and_lowered_only_on_authority(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "MR-12")
    d = days_ago(1)
    base = {"animal_id": goat["id"], "type": "DEWORMING", "date": d, "product_name": "Closantel"}
    raised = await record(client, owner, **base, withdrawal_until=d + timedelta(days=70))
    assert raised.json()[0]["withdrawal_until"] == (d + timedelta(days=70)).isoformat()
    low = await record(client, owner, expect=422, **base, withdrawal_until=d + timedelta(days=40))
    assert reason(low) == "WITHDRAWAL_BELOW_RULE"
    assert low.json()["params"] == {"until": (d + timedelta(days=56)).isoformat()}
    blank = await record(
        client,
        owner,
        expect=422,
        **base,
        withdrawal_until=d + timedelta(days=40),
        withdrawal_authority="   ",
    )
    assert blank.status_code == 422
    authorised = await record(
        client,
        owner,
        **base,
        withdrawal_until=d + timedelta(days=40),
        withdrawal_authority="Dr Rao, Rx 12",
        # The second closantel within 21 days is cautioned (Q18).
        medicine_cautions_acknowledged=[{"kind": "SALICYLANILIDE_REPEAT", "animal_id": goat["id"]}],
    )
    (event,) = authorised.json()
    assert event["withdrawal_until"] == (d + timedelta(days=40)).isoformat()
    assert event["withdrawal_authority"] == "Dr Rao, Rx 12"
    # No date sent: the same rule against the farm's today.
    undated = await record(
        client,
        owner,
        expect=422,
        animal_id=goat["id"],
        type="DEWORMING",
        product_name="Closantel",
        withdrawal_until=today() + timedelta(days=10),
    )
    assert reason(undated) == "WITHDRAWAL_BELOW_RULE"
    # Every write path: the CHECK refuses a lowered hold without authority.
    async with get_sessionmaker()() as db:
        with pytest.raises(IntegrityError, match="ck_health_events_withdrawal_lowered"):
            await db.execute(
                text(
                    "UPDATE health_events SET withdrawal_until = date + 1, "
                    "withdrawal_authority = NULL WHERE id = :id"
                ),
                {"id": raised.json()[0]["id"]},
            )
            await db.commit()


@pytest.mark.parametrize(
    "name",
    [
        "Chloramphenicol",
        "Metronidazole",
        "Tinidazole",
        "Furazolidone",
        "Penicillin + Streptomycin",
        "Colistin sulphate",
        "Co-trimoxazole",
        "Vancomycin",
        "Carbadox",
        "Dicrysticin-S",
        # repair (rule D, I22): glued strengths and formulation suffixes, and
        # the reversed and spaced pen-strep spellings.
        "Co-trimoxazole480",
        "Pen strep2.5g",
        "Metro gyl400",
        "Strepto penicillin",
        "Pen StrepLA",
        "Co trimoxazoleDS",
        "Strep-Pen",
        # round-2 repair: every member of a refused class, read by its name
        # stem or named without one, and colistin's injectable form.
        "Satranidazole",
        "Nifuroxazide",
        "Telavancin",
        "Nimorazole",
        "Colistimethate sodium",
    ],
)
async def test_t13_refused_drugs_are_refused_before_any_write(
    client: httpx.AsyncClient, name: str
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "MR-13")
    for event_type in ("TREATMENT", "DEWORMING", "VITAMIN", "FOOTBATH", "VACCINE"):
        resp = await record(
            client, owner, expect=422, animal_id=goat["id"], type=event_type, product_name=name
        )
        assert reason(resp) == "PROHIBITED_MEDICINE", (event_type, resp.text)
        assert resp.json()["params"]["substances"]
    pen = await record(
        client,
        owner,
        expect=422,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=[goat["id"]],
        type="TREATMENT",
        product_name=name,
    )
    assert reason(pen) == "PROHIBITED_MEDICINE"
    target = await record(
        client,
        owner,
        expect=422,
        animal_id=goat["id"],
        type="TREATMENT",
        disease_target="metronidazole course",
    )
    assert reason(target) == "PROHIBITED_MEDICINE"
    assert await stored(goat["id"]) == []


async def test_t14_a_banned_drug_already_given_is_held_730_days(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "MR-14")
    d = days_ago(2)
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="TREATMENT",
            date=d,
            product_name="Metronidazole",
            prohibited_already_given=True,
        )
    ).json()
    assert event["withdrawal_until"] == (d + timedelta(days=730)).isoformat()
    assert event["withdrawal_rule"] == "PROHIBITED_GIVEN"
    assert event["medicine_cautions"] == ["PROHIBITED_GIVEN"]
    blocked = await sell(client, owner, goat["id"], today())
    assert blocked.status_code == 409 and reason(blocked) == "WITHDRAWAL"
    other = await make_goat(client, owner, "MR-14B")
    flag = await record(
        client,
        owner,
        expect=422,
        animal_id=other["id"],
        type="TREATMENT",
        product_name="Oxytetracycline",
        prohibited_already_given=True,
    )
    assert flag.status_code == 422
    typed = await record(
        client,
        owner,
        expect=422,
        animal_id=other["id"],
        type="TREATMENT",
        date=d,
        product_name="Metronidazole",
        prohibited_already_given=True,
        withdrawal_until=d + timedelta(days=100),
    )
    assert typed.status_code == 422
    dosed = await record(
        client,
        owner,
        expect=422,
        animal_id=other["id"],
        type="TREATMENT",
        date=d,
        dosed_on=today(),
        product_name="Metronidazole",
        prohibited_already_given=True,
    )
    assert dosed.status_code == 422
    async with get_sessionmaker()() as db:
        with pytest.raises(IntegrityError, match="ck_health_events_prohibited_hold"):
            await db.execute(
                text("UPDATE health_events SET withdrawal_until = date + 10 WHERE id = :id"),
                {"id": event["id"]},
            )
            await db.commit()


async def test_t15_vaccines_hold_only_by_a_registered_label(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "MR-15")
    d = days_ago(1)
    free = await record(
        client, owner, animal_id=goat["id"], type="VACCINE", date=d, product_name="Raksha-Ovac"
    )
    assert free.json()[0]["withdrawal_until"] is None
    labelled = await register_product(client, owner, "Vax21", kind="VACCINE", route="SC", goat=21)
    nil = await register_product(
        client, owner, "VaxNil", kind="VACCINE", route="SC", goat=0, nil=True
    )
    cattle = await register_product(
        client, owner, "VaxCattle", kind="VACCINE", route="SC", longest=14
    )
    holds = []
    for product in (labelled, nil, cattle):
        other = await make_goat(client, owner, f"MR-15-{product['id']}")
        holds.append(
            (
                await record(
                    client,
                    owner,
                    animal_id=other["id"],
                    type="VACCINE",
                    date=d,
                    product_ids=[product["id"]],
                )
            ).json()[0]["withdrawal_until"]
        )
    assert holds == [
        (d + timedelta(days=21)).isoformat(),
        None,
        (d + timedelta(days=28)).isoformat(),
    ]
    typed = await make_goat(client, owner, "MR-15T")
    hand = await record(
        client,
        owner,
        animal_id=typed["id"],
        type="VACCINE",
        date=d,
        product_name="Raksha-Ovac",
        withdrawal_until=d + timedelta(days=5),
    )
    assert hand.json()[0]["withdrawal_until"] == (d + timedelta(days=5)).isoformat()
    oxy = await make_goat(client, owner, "MR-15O")
    text_named = await record(
        client, owner, animal_id=oxy["id"], type="VACCINE", date=d, product_name="Oxytetracycline"
    )
    assert text_named.json()[0]["withdrawal_until"] is None
    assert text_named.json()[0]["substances"] == []


async def test_t16_records_naming_no_product(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    d = days_ago(1)

    async def one(tag: str, **body: object) -> httpx.Response:
        goat = await make_goat(client, owner, tag)
        return await record(client, owner, expect=None, animal_id=goat["id"], date=d, **body)

    worm = await one("MR-16A", type="DEWORMING")
    assert worm.json()[0]["withdrawal_until"] == (d + timedelta(days=28)).isoformat()
    assert worm.json()[0]["withdrawal_rule"] == "UNNAMED"
    typed_low = await one("MR-16B", type="TREATMENT", withdrawal_until=d)
    assert typed_low.status_code == 422 and reason(typed_low) == "WITHDRAWAL_BELOW_RULE"
    authorised = await one(
        "MR-16C", type="TREATMENT", withdrawal_until=d, withdrawal_authority="Dr Rao, Rx 3"
    )
    assert authorised.json()[0]["withdrawal_until"] == d.isoformat()
    injection = await one("MR-16D", type="TREATMENT", route="IM")
    assert injection.json()[0]["withdrawal_until"] == (d + timedelta(days=28)).isoformat()
    cocci = await one("MR-16E", type="TREATMENT", disease_target="Coccidiosis")
    assert cocci.json()[0]["withdrawal_until"] == (d + timedelta(days=116)).isoformat()
    assert cocci.json()[0]["manure_heap_until"] == (d + timedelta(days=42)).isoformat()
    nothing = await one("MR-16F", type="TREATMENT", no_medicine_given=True)
    assert nothing.status_code == 201
    assert nothing.json()[0]["withdrawal_until"] is None
    assert nothing.json()[0]["no_medicine_given"] is True
    for index, misuse in enumerate(
        (
            {"type": "TREATMENT", "no_medicine_given": True, "withdrawal_until": d.isoformat()},
            {"type": "TREATMENT", "no_medicine_given": True, "product_name": "Betadine"},
            {"type": "VITAMIN", "no_medicine_given": True},
            {"type": "TREATMENT", "no_medicine_given": True, "disease_target": "Oxytetracycline"},
        )
    ):
        resp = await one(f"MR-16M{index}", **misuse)
        assert resp.status_code == 422, misuse
    vitamin = await one("MR-16G", type="VITAMIN")
    assert vitamin.json()[0]["withdrawal_until"] == (d + timedelta(days=28)).isoformat()
    footbath = await one("MR-16H", type="FOOTBATH", product_name="Zinc sulphate")
    assert footbath.json()[0]["withdrawal_until"] is None


async def test_t17_courses_count_from_the_last_dose(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    amprolium = await register_product(
        client, owner, "Amprolium 20%", ingredients=[("amprolium", 200)]
    )
    d = days_ago(1)
    results = []
    for tag, course in (("MR-17A", None), ("MR-17B", 3), ("MR-17C", 1)):
        goat = await make_goat(client, owner, tag, age_days=60)
        body: dict[str, Any] = {"product_ids": [amprolium["id"]]}
        if course is not None:
            body["course_days"] = course
        results.append(
            (
                await record(client, owner, animal_id=goat["id"], type="TREATMENT", date=d, **body)
            ).json()[0]
        )
    assert [item["withdrawal_until"] for item in results] == [
        (d + timedelta(days=4 + 28)).isoformat(),
        (d + timedelta(days=2 + 28)).isoformat(),
        (d + timedelta(days=28)).isoformat(),
    ]
    assert [item["course_days"] for item in results] == [5, 3, None]
    goat = await make_goat(client, owner, "MR-17D")
    for bad in (31, 0):
        resp = await record(
            client,
            owner,
            expect=422,
            animal_id=goat["id"],
            type="TREATMENT",
            product_name="Amprolium",
            course_days=bad,
        )
        assert resp.status_code == 422
    for event_type in ("VACCINE", "FOOTBATH"):
        resp = await record(
            client,
            owner,
            expect=422,
            animal_id=goat["id"],
            type=event_type,
            product_name="X",
            course_days=2,
        )
        assert resp.status_code == 422


async def test_t18_toltrazuril_and_the_manure_heap(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    d = days_ago(1)
    kid = await make_goat(client, owner, "MR-18A", age_days=40)
    (one,) = (
        await record(
            client, owner, animal_id=kid["id"], type="TREATMENT", date=d, product_name="Toltrazuril"
        )
    ).json()
    assert one["manure_heap_until"] == (d + timedelta(days=42)).isoformat()
    assert one["withdrawal_until"] == (d + timedelta(days=116)).isoformat()
    kid2 = await make_goat(client, owner, "MR-18B", age_days=40)
    (two,) = (
        await record(
            client,
            owner,
            animal_id=kid2["id"],
            type="TREATMENT",
            date=d,
            product_name="Toltrazuril",
            course_days=2,
        )
    ).json()
    assert two["manure_heap_until"] == (d + timedelta(days=43)).isoformat()
    assert two["withdrawal_until"] == (d + timedelta(days=117)).isoformat()
    kid3 = await make_goat(client, owner, "MR-18C", age_days=60)
    (three,) = (
        await record(
            client, owner, animal_id=kid3["id"], type="TREATMENT", date=d, product_name="Amprolium"
        )
    ).json()
    assert three["manure_heap_until"] is None
    kid4 = await make_goat(client, owner, "MR-18D", age_days=40)
    (four,) = (
        await record(
            client,
            owner,
            animal_id=kid4["id"],
            type="TREATMENT",
            date=d,
            schedule_template_name="Anti-coccidial drench",
        )
    ).json()
    assert four["manure_heap_until"] == (d + timedelta(days=42)).isoformat()
    assert four["withdrawal_until"] == (d + timedelta(days=116)).isoformat()


async def test_t19_a_pen_record_with_registered_products(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30)])
    goats = [await make_goat(client, owner, f"MR-19-{n}") for n in range(3)]
    ids = sorted(goat["id"] for goat in goats)
    d = days_ago(1)
    resp = await record(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=ids,
        type="DEWORMING",
        date=d,
        product_ids=[lev["id"], fen["id"]],
    )
    names = {event["product_name"] for event in resp.json()}
    assert names == {"Fenbendazole 2.5% + Levamisole 3%"}
    for event in resp.json():
        assert event["withdrawal_until"] == (d + timedelta(days=16)).isoformat()
        assert event["substances"] == ["fenbendazole", "levamisole"]
        assert [(p["product_id"], p["position"], p["given"]) for p in event["products"]] == [
            (fen["id"], 1, True),
            (lev["id"], 2, True),
        ]
    vaccine = await register_product(client, owner, "Vax", kind="VACCINE", route="SC")
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Other")
    foreign = await register_product(
        client, other, "Fenbendazole 10%", ingredients=[("fenbendazole", 100)]
    )
    archived = await register_product(
        client, owner, "Old drench", ingredients=[("fenbendazole", 25)]
    )
    assert (
        await client.post(f"/api/health/medicines/{archived['id']}/archive", headers=owner)
    ).status_code == 200
    goat = goats[0]
    for body in (
        {"type": "VACCINE", "product_ids": [fen["id"]]},
        {"type": "DEWORMING", "product_ids": [vaccine["id"]]},
        {"type": "FOOTBATH", "product_ids": [fen["id"]]},
        {"type": "DEWORMING", "product_ids": [fen["id"]], "product_name": "x"},
        {"type": "DEWORMING", "product_ids": [archived["id"]]},
        {"type": "DEWORMING", "product_ids": [foreign["id"]]},
        {"type": "DEWORMING", "product_ids": [1, 2, 3, 4, 5]},
        {"type": "DEWORMING", "product_ids": [fen["id"], fen["id"]]},
    ):
        resp = await record(client, owner, expect=None, animal_id=goat["id"], **body)
        assert resp.status_code == 422, (body, resp.text)


async def test_t20_typed_names_of_active_and_archived_products(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    closicare = await register_product(
        client, owner, "Closicare", ingredients=[("closantel", 50)], goat=60
    )
    d = days_ago(1)
    goat = await make_goat(client, owner, "MR-20A")
    (linked,) = (
        await record(
            client, owner, animal_id=goat["id"], type="DEWORMING", date=d, product_name="closicare"
        )
    ).json()
    assert linked["product_name"] == "Closicare"
    assert linked["withdrawal_until"] == (d + timedelta(days=60)).isoformat()
    assert [p["product_id"] for p in linked["products"]] == [closicare["id"]]
    await client.post(f"/api/health/medicines/{closicare['id']}/archive", headers=owner)
    goat2 = await make_goat(client, owner, "MR-20B")
    (archived,) = (
        await record(
            client, owner, animal_id=goat2["id"], type="DEWORMING", date=d, product_name="closicare"
        )
    ).json()
    assert archived["products"] == []
    assert archived["substances"] == ["closantel"]
    assert archived["withdrawal_until"] == (d + timedelta(days=60)).isoformat()
    assert archived["withdrawal_rule"] == "UNREGISTERED"
    check = await client.post(
        "/api/health/events/medicine-check",
        json={"type": "DEWORMING", "animal_ids": [goat2["id"]], "product_name": "Closicare"},
        headers=owner,
    )
    assert [item["id"] for item in check.json()["archived_matches"]] == [closicare["id"]]


async def test_t21_a_sellers_dose_holds_from_its_own_date(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    purchase = days_ago(20)
    goat = await make_goat(client, owner, "MR-21", purchase_date=purchase.isoformat())
    seller_day = purchase - timedelta(days=40)
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="DEWORMING",
            date=seller_day,
            product_name="Closantel",
            given_before_purchase=True,
        )
    ).json()
    assert event["withdrawal_rule_until"] == (seller_day + timedelta(days=56)).isoformat()
    assert event["medicine_cautions"] == []
    early = await record(
        client,
        owner,
        expect=422,
        animal_id=goat["id"],
        type="DEWORMING",
        date=seller_day,
        product_name="Closantel",
        given_before_purchase=True,
        withdrawal_until=seller_day + timedelta(days=10),
    )
    assert reason(early) == "WITHDRAWAL_BELOW_RULE"


async def test_t38_the_sale_fence_reads_the_server_filled_date(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    d = days_ago(40)
    goat = await make_goat(client, owner, "MR-38A", age_days=500)
    await record(
        client, owner, animal_id=goat["id"], type="DEWORMING", date=d, product_name="Fenbendazole"
    )
    assert (await sell(client, owner, goat["id"], d + timedelta(days=28))).status_code == 409
    assert (await sell(client, owner, goat["id"], d + timedelta(days=29))).status_code == 200
    fen = await register_product(client, owner, "Panacur 2.5%", ingredients=[("fenbendazole", 25)])
    goat2 = await make_goat(client, owner, "MR-38B", age_days=500)
    await record(
        client, owner, animal_id=goat2["id"], type="DEWORMING", date=d, product_ids=[fen["id"]]
    )
    assert (await sell(client, owner, goat2["id"], d + timedelta(days=16))).status_code == 409
    assert (await sell(client, owner, goat2["id"], d + timedelta(days=17))).status_code == 200


async def test_t39_voids_of_held_records_need_the_owner(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "MR-39")
    (held,) = (
        await record(
            client, owner, animal_id=goat["id"], type="TREATMENT", product_name="Wound spray"
        )
    ).json()
    no_ack = await client.post(
        f"/api/health/events/{held['id']}/void", json={"reason": "wrong goat"}, headers=owner
    )
    assert no_ack.status_code == 409
    acked = await client.post(
        f"/api/health/events/{held['id']}/void",
        json={"reason": "wrong goat", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert acked.status_code == 200, acked.text
    assert acked.json()["voided"][0]["withdrawal_until"] is not None


async def test_t63_the_dose_day_counts_every_medicine_fact(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    clo = await register_product(client, owner, "Closantel 5%", ingredients=[("closantel", 50)])
    goats = [await make_goat(client, owner, f"MR-63-{n}") for n in range(2)]
    ids = sorted(goat["id"] for goat in goats)
    dose = days_ago(20)
    record_date = dose - timedelta(days=6)
    resp = await record(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=ids,
        type="DEWORMING",
        date=record_date,
        dosed_on=dose,
        product_ids=[fen["id"], clo["id"]],
    )
    for event in resp.json():
        assert event["dosed_on"] == dose.isoformat()
        assert event["withdrawal_until"] == (dose + timedelta(days=56)).isoformat()
    later = await record(
        client,
        owner,
        expect=409,
        animal_id=ids[0],
        type="DEWORMING",
        date=dose + timedelta(days=18),
        product_ids=[clo["id"]],
    )
    assert reason(later) == "MEDICINE_CAUTION"
    assert "SALICYLANILIDE_REPEAT" in later.json()["params"]["kinds"]
    goat = await make_goat(client, owner, "MR-63X")
    for bad in (
        {"date": dose.isoformat(), "dosed_on": dose.isoformat()},
        {"date": (dose - timedelta(days=31)).isoformat(), "dosed_on": dose.isoformat()},
        {"date": days_ago(1).isoformat(), "dosed_on": (today() + timedelta(days=1)).isoformat()},
        {"type": "EXAM", "date": days_ago(3).isoformat(), "dosed_on": days_ago(1).isoformat()},
    ):
        body: dict[str, Any] = {"type": "DEWORMING", "product_name": "Fenbendazole"} | bad
        resp = await record(client, owner, expect=None, animal_id=goat["id"], **body)
        assert resp.status_code == 422, bad
    kid = await make_goat(client, owner, "MR-63K", age_days=40)
    (toltra,) = (
        await record(
            client,
            owner,
            animal_id=kid["id"],
            type="TREATMENT",
            date=days_ago(3),
            dosed_on=today(),
            product_name="Toltrazuril",
        )
    ).json()
    assert toltra["manure_heap_until"] == (today() + timedelta(days=42)).isoformat()
    assert toltra["withdrawal_until"] == (today() + timedelta(days=116)).isoformat()


async def test_t65_exams_and_vaccine_text_never_dose(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "MR-65")
    await record(
        client,
        owner,
        animal_id=goat["id"],
        type="DEWORMING",
        date=days_ago(9),
        product_name="Closantel",
    )
    cases: tuple[dict[str, Any], ...] = (
        {"type": "EXAM", "product_name": "after Albendazole/Closantel + Ivermectin"},
        {"type": "FECAL_EXAM", "product_name": "closantel follow-up"},
        {"type": "EXAM", "product_name": "metronidazole given by seller"},
        {"type": "VACCINE", "product_name": "Oxytetracycline"},
    )
    for body in cases:
        (event,) = (await record(client, owner, animal_id=goat["id"], **body)).json()
        assert event["substances"] == [] and event["withdrawal_until"] is None, body
        assert event["medicine_cautions"] == []


async def test_t66_omissions_are_validated_and_stored(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30)])
    goats = [await make_goat(client, owner, f"MR-66-{n}") for n in range(2)]
    ids = sorted(goat["id"] for goat in goats)
    pen: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "expected_animal_ids": ids,
        "type": "DEWORMING",
        "product_ids": [fen["id"], lev["id"]],
    }
    for omitted in (
        [{"animal_id": ids[0], "product_id": 999999}],
        [{"animal_id": 999999, "product_id": fen["id"]}],
        [
            {"animal_id": ids[0], "product_id": fen["id"]},
            {"animal_id": ids[0], "product_id": lev["id"]},
        ],
        [
            {"animal_id": ids[0], "product_id": fen["id"]},
            {"animal_id": ids[0], "product_id": fen["id"]},
        ],
    ):
        resp = await record(client, owner, expect=None, **pen, omitted_products=omitted)
        assert resp.status_code == 422, omitted
    one = await record(
        client,
        owner,
        expect=422,
        animal_id=ids[0],
        type="DEWORMING",
        product_ids=[fen["id"], lev["id"]],
        omitted_products=[{"animal_id": ids[0], "product_id": lev["id"]}],
    )
    assert one.status_code == 422
    resp = await record(
        client, owner, **pen, omitted_products=[{"animal_id": ids[0], "product_id": lev["id"]}]
    )
    by_animal = {event["animal_id"]: event for event in resp.json()}
    left = by_animal[ids[0]]
    assert left["substances"] == ["fenbendazole"]
    assert [(p["product_id"], p["given"]) for p in left["products"]] == [
        (fen["id"], True),
        (lev["id"], False),
    ]
    assert left["product_name"] == by_animal[ids[1]]["product_name"]
    listed = (await client.get("/api/health/events", headers=owner)).json()["events"]
    assert {e["animal_id"]: [p["given"] for p in e["products"]] for e in listed} == {
        ids[0]: [True, False],
        ids[1]: [True, True],
    }
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "repeat_check": {
                "type": "DEWORMING",
                "date": today().isoformat(),
                "product_ids": [lev["id"], fen["id"]],
            },
            "allow_partial": True,
        },
        headers=owner,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["target_animal_ids"] == []
    assert preview.json()["already_recorded_count"] == 2


async def test_t70_amprolium_given_daily(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "MR-70", age_days=60)
    start = days_ago(6)
    for offset in range(5):
        day = start + timedelta(days=offset)
        resp = await record(
            client,
            owner,
            expect=None,
            scope="bucket",
            bucket="FOUNDATION",
            expected_animal_ids=[goat["id"]],
            type="TREATMENT",
            date=day,
            product_name="Amprolium",
            course_days=1,
            recent_dose_acknowledged=offset > 0,
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()[0]["withdrawal_until"] == (day + timedelta(days=28)).isoformat()
    refused = await record(
        client,
        owner,
        expect=409,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=[goat["id"]],
        type="TREATMENT",
        date=start + timedelta(days=5),
        product_name="Amprolium",
        course_days=1,
    )
    assert refused.status_code == 409


async def test_t22_herd_worm_check_pen_records_hold(client: httpx.AsyncClient) -> None:
    """A pen record naming no product holds 28 days (UNNAMED); one naming the
    registered pair holds by its table (the round's coverage is the herd-round
    suites')."""
    owner = await owner_with_farm(client)
    goats = [await make_goat(client, owner, f"MR-22-{n}") for n in range(2)]
    ids = sorted(goat["id"] for goat in goats)
    d = days_ago(1)
    resp = await record(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=ids,
        type="DEWORMING",
        date=d,
    )
    for event in resp.json():
        assert event["withdrawal_until"] == (d + timedelta(days=28)).isoformat()
        assert event["withdrawal_rule"] == "UNNAMED"
