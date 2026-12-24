"""medicine-register: the farm's product register and the medicine check
(test matrix T40-T44).

A farm registers each medicine or vaccine it buys from the label (owner
action 'Each product purchase'); a banned ingredient is refused, a recognised
one left unticked is refused, a nil goat label must be confirmed, a product is
never edited (archived and entered again). The medicine check returns what
the record route would apply, before anyone doses.
"""

from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from app.db import get_engine, get_sessionmaker
from app.models import medicine_reference as ref
from app.utils import today

from .conftest import login_and_rotate, owner_with_farm
from .medicine_register_helpers import (
    days_ago,
    make_goat,
    reason,
    record,
    register_product,
    set_bucket,
    weigh,
)


async def _worker(
    client: httpx.AsyncClient, owner: dict[str, str], email: str, permissions: list[str]
) -> dict[str, str]:
    role = await client.post(
        "/api/team/roles", json={"name": email, "permissions": permissions}, headers=owner
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={
            "name": email,
            "email": email,
            "password": "worker-pass-123",
            "role_id": role.json()["id"],
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    headers = await login_and_rotate(client, email, "worker-pass-123")
    return {**headers, "X-Farm-Id": owner["X-Farm-Id"]}


async def test_t40_the_register(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)], longest=21
    )
    assert fen["hold"] == {"days": 16, "rule": "TABLE", "source_substance": "fenbendazole"}
    assert fen["label_longest_exceeds_hold"] is True
    manager = await _worker(client, owner, "vet@farm.in", ["health.view", "health.manage"])
    await register_product(client, manager, "Levamisole 3%", ingredients=[("levamisole", 30)])
    viewer = await _worker(client, owner, "viewer@farm.in", ["health.view"])
    listed = await client.get("/api/health/medicines", headers=viewer)
    assert listed.status_code == 200
    assert [p["name"] for p in listed.json()["products"]] == ["Fenbendazole 2.5%", "Levamisole 3%"]
    refused = await client.post(
        "/api/health/medicines", json={"name": "X", "kind": "VACCINE"}, headers=viewer
    )
    assert refused.status_code == 403
    feeder = await _worker(client, owner, "feeder@farm.in", ["feeding.view"])
    assert (await client.get("/api/health/medicines", headers=feeder)).status_code == 403
    duplicate = await register_product(
        client, owner, " fenbendazole   2.5% ", ingredients=[("fenbendazole", 25)], expect=409
    )
    assert duplicate
    archived = await client.post(f"/api/health/medicines/{fen['id']}/archive", headers=owner)
    assert archived.status_code == 200 and archived.json()["archived"] is True
    assert (
        await client.post(f"/api/health/medicines/{fen['id']}/archive", headers=owner)
    ).status_code == 409
    again = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    assert again["id"] != fen["id"]
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Other")
    assert (
        await client.post(f"/api/health/medicines/{again['id']}/archive", headers=other)
    ).status_code == 404
    with_archived = await client.get(
        "/api/health/medicines", params={"include_archived": True}, headers=owner
    )
    assert len(with_archived.json()["products"]) == 3
    keyed = {**owner, "Idempotency-Key": "mr-product-1"}
    body = {
        "name": "Toltrazuril 5%",
        "kind": "MEDICINE",
        "route": "ORAL",
        "composition": "Toltrazuril 50 mg/ml",
        "ingredients": [{"substance": "toltrazuril", "mg_per_ml": 50}],
    }
    first = await client.post("/api/health/medicines", json=body, headers=keyed)
    replay = await client.post("/api/health/medicines", json=body, headers=keyed)
    assert first.status_code == replay.status_code == 201 and first.json() == replay.json()
    nil = await client.post(
        "/api/health/medicines",
        json={"name": "Glanvac 6", "kind": "VACCINE", "route": "SC", "label_goat_meat_days": 0},
        headers=owner,
    )
    assert nil.status_code == 422
    confirmed = await register_product(
        client, owner, "Glanvac 6", kind="VACCINE", route="SC", goat=0, nil=True
    )
    assert confirmed["hold"] is None
    reference = listed.json()
    assert {item["code"] for item in reference["substances"] if item["prohibited"]} == {
        "nitrofuran",
        "nitroimidazole",
        "glycopeptide",
        "chloramphenicol",
        "colistin",
        "streptomycin",
        "dihydrostreptomycin",
        "sulphamethoxazole",
        "carbadox",
        # medicine-fu-01: India's animal-use bans, refused like the FSSAI list.
        *ref.INDIA_ANIMAL_USE_BANS,
    }
    assert reference["rules"]["default_withdrawal_days"] == 28


async def test_t40_the_list_is_capped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.models.medicine_reference.MAX_PRODUCTS_PER_FARM", 2)
    owner = await owner_with_farm(client)
    await register_product(client, owner, "A drench", ingredients=[("fenbendazole", 25)])
    await register_product(client, owner, "B drench", ingredients=[("fenbendazole", 25)])
    full = await register_product(
        client, owner, "C drench", ingredients=[("fenbendazole", 25)], expect=409
    )
    assert full["code"] == "STANDING_QUOTA_CONFLICT"


async def test_t41_product_validation(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    for body in (
        {
            "name": "Strepto",
            "kind": "MEDICINE",
            "route": "IM",
            "composition": "x",
            "ingredients": [{"substance": "streptomycin"}],
        },
        {
            "name": "Metrogyl",
            "kind": "MEDICINE",
            "route": "ORAL",
            "composition": "Metronidazole 200 mg",
        },
        {
            "name": "Dual",
            "kind": "MEDICINE",
            "route": "IM",
            "composition": "Procaine penicillin + Streptomycin",
            "ingredients": [{"substance": "penicillin"}],
        },
        {
            "name": "Vax",
            "kind": "VACCINE",
            "route": "SC",
            "composition": "streptomycin (preservative)",
        },
    ):
        resp = await client.post("/api/health/medicines", json=body, headers=owner)
        assert resp.status_code == 422, body
        if body["name"] != "Strepto":
            assert reason(resp) == "PROHIBITED_MEDICINE", resp.text
    mismatch = await client.post(
        "/api/health/medicines",
        json={
            "name": "Closantel 5%",
            "kind": "MEDICINE",
            "route": "ORAL",
            "composition": "Closantel 50 mg/ml",
        },
        headers=owner,
    )
    assert mismatch.status_code == 422 and reason(mismatch) == "MEDICINE_CONTENTS_MISMATCH"
    refused: tuple[dict[str, Any], ...] = (
        {"name": "V", "kind": "VACCINE", "ingredients": [{"substance": "ivermectin"}]},
        {
            "name": "M",
            "kind": "MEDICINE",
            "route": "ORAL",
            "composition": "x",
            "programmes": ["FMD"],
        },
        {"name": "V2", "kind": "VACCINE", "programmes": ["Rabies"]},
        {"name": "M2", "kind": "MEDICINE", "composition": "x"},
        {
            "name": "M3",
            "kind": "MEDICINE",
            "route": "ORAL",
            "composition": "x",
            "label_goat_meat_days": 30,
            "label_longest_meat_days": 10,
        },
        {
            "name": "M4",
            "kind": "MEDICINE",
            "route": "ORAL",
            "composition": "x",
            "label_goat_meat_days": 366,
        },
        {
            "name": "M5",
            "kind": "MEDICINE",
            "route": "ORAL",
            "composition": "Fenbendazole",
            "ingredients": [{"substance": "fenbendazole", "mg_per_ml": 0}],
        },
    )
    for body in refused:
        resp = await client.post("/api/health/medicines", json=body, headers=owner)
        assert resp.status_code == 422, body
    product = await register_product(client, owner, "Panacur", ingredients=[("fenbendazole", 25)])
    async with get_sessionmaker()() as db:
        with pytest.raises(IntegrityError):
            await db.execute(
                text(
                    "INSERT INTO medicine_product_substances (product_id, substance, farm_id) "
                    "VALUES (:p, 'colistin', :f)"
                ),
                {"p": product["id"], "f": int(owner["X-Farm-Id"])},
            )
            await db.commit()


async def test_t42_the_one_goat_check(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30)])
    clo = await register_product(client, owner, "Closantel 5%", ingredients=[("closantel", 50)])
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    goat = await make_goat(
        client, owner, "CHK-1", age_days=500, weight_kg=22.4, weight_date=days_ago(20)
    )
    check = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "DEWORMING",
            "animal_ids": [goat["id"]],
            "product_ids": [fen["id"], lev["id"], clo["id"]],
        },
        headers=owner,
    )
    assert check.status_code == 200, check.text
    body = check.json()
    assert body["applies"] is True and body["registered"] is True
    assert body["withdrawal"]["days"] == 56
    assert body["effective_until"] == (today() + timedelta(days=56)).isoformat()
    notes = {line["substance"]: line["note"] for line in body["doses"]}
    assert notes == {"fenbendazole": None, "levamisole": "WEIGH_FIRST", "closantel": "WEIGH_FIRST"}
    fen_line = next(line for line in body["doses"] if line["substance"] == "fenbendazole")
    assert (fen_line["band_kg"], fen_line["ml"]) == (25.0, 10.0)
    await weigh(client, owner, goat["id"], 22.4, today())
    weighed = await client.post(
        "/api/health/events/medicine-check",
        json={"type": "DEWORMING", "animal_ids": [goat["id"]], "product_ids": [lev["id"]]},
        headers=owner,
    )
    (line,) = weighed.json()["doses"]
    assert (line["mg"], line["ml"], line["note"]) == (268.8, 8.9, None)
    future = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "DEWORMING",
            "date": (today() + timedelta(days=1)).isoformat(),
            "animal_ids": [goat["id"]],
        },
        headers=owner,
    )
    assert future.json()["applies"] is False
    backdated = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "DEWORMING",
            "date": days_ago(3).isoformat(),
            "animal_ids": [goat["id"]],
            "product_name": "Fenbendazole",
        },
        headers=owner,
    )
    assert backdated.json()["dose_day_matters"] is True
    alternatives = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "DEWORMING",
            "animal_ids": [goat["id"]],
            "product_name": "Albendazole/Closantel oral",
        },
        headers=owner,
    )
    assert alternatives.json()["alternatives"] == [["albendazole", "closantel"]]
    banned = await client.post(
        "/api/health/events/medicine-check",
        json={"type": "TREATMENT", "animal_ids": [goat["id"]], "product_name": "Metronidazole"},
        headers=owner,
    )
    assert banned.json()["prohibited"] == ["nitroimidazole"]
    wrong_kind = await client.post(
        "/api/health/events/medicine-check",
        json={"type": "VACCINE", "animal_ids": [goat["id"]], "product_ids": [fen["id"]]},
        headers=owner,
    )
    assert wrong_kind.status_code == 422
    viewer = await _worker(client, owner, "viewer@farm.in", ["health.view"])
    denied = await client.post(
        "/api/health/events/medicine-check",
        json={"type": "DEWORMING", "animal_ids": [goat["id"]]},
        headers=viewer,
    )
    assert denied.status_code == 403
    # The check's hold and cautions are the write's.
    (written,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="DEWORMING",
            product_ids=[fen["id"], lev["id"], clo["id"]],
        )
    ).json()
    assert written["withdrawal_until"] == body["effective_until"]
    seller = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "DEWORMING",
            "animal_ids": [goat["id"]],
            "product_name": "Closantel",
            "given_before_purchase": True,
        },
        headers=owner,
    )
    assert seller.json()["cautions"] == []
    later = await client.post(
        "/api/health/events/medicine-check",
        json={"type": "DEWORMING", "animal_ids": [goat["id"]], "product_ids": [clo["id"]]},
        headers=owner,
    )
    assert [c["kind"] for c in later.json()["cautions"]] == ["SALICYLANILIDE_REPEAT"]


async def test_t43_a_reviewed_pen_in_a_bounded_number_of_statements(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    clo = await register_product(client, owner, "Closantel 5%", ingredients=[("closantel", 50)])
    ids: list[int] = []
    for n in range(12):
        goat = await make_goat(client, owner, f"PEN-{n}", age_days=500 if n else 45, weight_kg=20.0)
        await set_bucket(goat["id"], "FOUNDATION")
        ids.append(goat["id"])
    statements: list[str] = []

    def count(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        statements.append(statement)

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", count)
    try:
        resp = await client.post(
            "/api/health/events/medicine-check",
            json={
                "type": "DEWORMING",
                "scope": "bucket",
                "animal_ids": ids,
                "product_ids": [fen["id"], clo["id"]],
                "omitted_products": [{"animal_id": ids[1], "product_id": clo["id"]}],
            },
            headers=owner,
        )
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    reads = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    # Auth, the farm and the medicine reads: none per animal (T43: at most 12).
    assert len(reads) <= 12, len(reads)
    pairs = {item["pair"]: set(item["animal_ids"]) for item in body["pairs"]}
    assert ids[0] in pairs["SALE_STOCK_OR_KID"]
    assert set(ids[1:]) <= pairs["OTHER"]
    assert {row["animal_id"] for row in body["rows"]} == {ids[1]}
    notes = {(note["kind"], note["animal_id"]) for note in body["notes"]}
    assert ("SINGLE_DRENCH_GROUP", ids[1]) in notes
    assert ("SALE_STOCK_PAIR", ids[0]) in notes


async def test_t44_drench_spacing_reads_stored_substances(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    neomec = await register_product(
        client, owner, "Neomec inj", route="SC", ingredients=[("ivermectin", 10)]
    )
    goat = await make_goat(client, owner, "GAP-1", age_days=500)
    await record(
        client, owner, animal_id=goat["id"], type="VACCINE", date=days_ago(3), disease_target="PPR"
    )
    check = await client.get(
        "/api/health/events/drench-gap-check",
        params={"animal_id": goat["id"], "type": "TREATMENT", "product_ids": str(neomec["id"])},
        headers=owner,
    )
    assert check.status_code == 200, check.text
    assert check.json()["applies"] is True
    assert [gap["kind"] for gap in check.json()["drench_vaccine_gaps"]] == ["VACCINE"]
    exam = await make_goat(client, owner, "GAP-2", age_days=500)
    await record(
        client,
        owner,
        animal_id=exam["id"],
        type="EXAM",
        date=days_ago(2),
        product_name="ivermectin given",
    )
    vaccine_check = await client.get(
        "/api/health/events/drench-gap-check",
        params={"animal_id": exam["id"], "type": "VACCINE", "disease_target": "PPR"},
        headers=owner,
    )
    assert vaccine_check.json()["drench_vaccine_gaps"] == []
