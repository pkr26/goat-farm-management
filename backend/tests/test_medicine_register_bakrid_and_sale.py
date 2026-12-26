"""medicine-register: the Bakrid lot's withdrawal caution and the FMD
carcass-blemish caution at a sale (test matrix T35-T37).

Register CAL-BAKRID A: no product whose withdrawal still runs on Bakrid day is
given to the Qurbani lot without a caution; treatment is never withheld, and
a male still withdrawing on Bakrid day leaves the lot (the guard's
qurbani_cohort and the dashboard's count share the clause). CAL-BAKRID D and
CAL-FMD: for 60 days after a live FMD dose a meat sale shows a carcass-blemish
caution, written first in the sale's notes; a warning, never a fence.

The calendar is patched (simulation/market.BAKRID_DATES_BY_YEAR) so Bakrid
falls a known number of days from the real today: records cannot be dated in
the future.
"""

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import Animal, Farm
from app.services.bakrid_guard import qurbani_cohort
from app.services.dashboard import bakrid_hold_advisory
from app.utils import today

from .conftest import owner_with_farm
from .medicine_register_helpers import days_ago, make_goat, reason, record, sell


def patch_bakrid(monkeypatch: pytest.MonkeyPatch, festival: date) -> None:
    monkeypatch.setattr(
        "app.simulation.market.BAKRID_DATES_BY_YEAR",
        {festival.year: ((festival.month, festival.day),)},
    )


async def lot(farm_id: int, festival: date) -> set[int]:
    async with get_sessionmaker()() as db:
        return set(
            (
                await db.execute(
                    select(Animal.id).where(Animal.farm_id == farm_id, qurbani_cohort(festival))
                )
            ).scalars()
        )


async def advised(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        advice = await bakrid_hold_advisory(db, farm)
    return int(advice["args"]["count"]) if advice and advice["key"] == "bakrid_hold" else 0


async def qurbani_male(
    client: httpx.AsyncClient, owner: dict[str, str], tag: str, festival: date, **extra: Any
) -> int:
    made = await make_goat(
        client,
        owner,
        tag,
        sex="M",
        age_days=None,
        date_of_birth=(festival - timedelta(days=420)).isoformat(),
        **extra,
    )
    animal_id: int = made["id"]
    return animal_id


async def test_t35_the_bakrid_lot_withdrawal_caution(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=56)
    patch_bakrid(monkeypatch, festival)
    today_male = await qurbani_male(client, owner, "BK-1", festival)
    yesterday_male = await qurbani_male(client, owner, "BK-2", festival)
    assert {today_male, yesterday_male} <= await lot(farm_id, festival)
    before = await advised(farm_id)
    refused = await record(
        client, owner, expect=409, animal_id=today_male, type="DEWORMING", product_name="Closantel"
    )
    assert refused.json()["params"]["kinds"] == ["BAKRID_WITHDRAWAL"]
    await record(
        client,
        owner,
        animal_id=yesterday_male,
        type="DEWORMING",
        date=days_ago(1),
        product_name="Closantel",
    )
    assert yesterday_male in await lot(farm_id, festival)
    (acked,) = (
        await record(
            client,
            owner,
            animal_id=today_male,
            type="DEWORMING",
            product_name="Closantel",
            medicine_cautions_acknowledged=[{"kind": "BAKRID_WITHDRAWAL", "animal_id": today_male}],
        )
    ).json()
    assert acked["medicine_cautions"] == ["BAKRID_WITHDRAWAL"]
    assert today_male not in await lot(farm_id, festival)
    assert await advised(farm_id) == before - 1
    sire = await qurbani_male(client, owner, "BK-3", festival)
    async with get_sessionmaker()() as db:
        kept = await db.get(Animal, sire)
        assert kept is not None
        kept.retain_as_sire = True
        await db.commit()
    young = await make_goat(
        client,
        owner,
        "BK-4",
        sex="M",
        age_days=None,
        date_of_birth=(festival - timedelta(days=340)).isoformat(),
    )
    doe = await make_goat(client, owner, "BK-5", age_days=500)
    for animal_id in (sire, young["id"], doe["id"]):
        resp = await record(
            client,
            owner,
            expect=None,
            animal_id=animal_id,
            type="DEWORMING",
            product_name="Closantel",
        )
        assert resp.status_code == 201, resp.text
    # Already withdrawing: out of the lot, no caution.
    again = await record(
        client,
        owner,
        expect=None,
        animal_id=today_male,
        type="TREATMENT",
        product_name="Oxytetracycline",
        # medicine-fu-01: an antibiotic names the vet and the prescription.
        vet_name="Dr. Rao",
        prescription_ref="RX-1",
    )
    assert again.status_code == 201, again.text
    voided = await client.post(
        f"/api/health/events/{acked['id']}/void",
        json={"reason": "wrong goat", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert voided.status_code == 200
    # The oxytetracycline's 28 days end before Bakrid: he rejoins the lot.
    assert today_male in await lot(farm_id, festival)
    late = await qurbani_male(client, owner, "BK-6", festival)
    dosed_today = await record(
        client,
        owner,
        expect=409,
        animal_id=late,
        type="DEWORMING",
        date=days_ago(2),
        dosed_on=today(),
        product_name="Closantel",
    )
    assert reason(dosed_today) == "MEDICINE_CAUTION"


async def test_t35_a_voided_record_returns_the_male_to_the_lot(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=56)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, "BK-V", festival)
    (event,) = (
        await record(
            client,
            owner,
            animal_id=male,
            type="DEWORMING",
            product_name="Closantel",
            medicine_cautions_acknowledged=[{"kind": "BAKRID_WITHDRAWAL", "animal_id": male}],
        )
    ).json()
    assert male not in await lot(farm_id, festival)
    voided = await client.post(
        f"/api/health/events/{event['id']}/void",
        json={"reason": "wrong goat", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert voided.status_code == 200, voided.text
    assert male in await lot(farm_id, festival)


async def test_t35_on_and_after_bakrid_to_the_catch_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    festival = today() - timedelta(days=3)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, "BK-7", festival)
    held = await record(
        client, owner, expect=None, animal_id=male, type="DEWORMING", product_name="Fenbendazole"
    )
    assert held.status_code == 409 and held.json()["params"]["kinds"] == ["BAKRID_WITHDRAWAL"]
    caught_up = today() - timedelta(days=7)
    patch_bakrid(monkeypatch, caught_up)
    other = await qurbani_male(client, owner, "BK-8", caught_up)
    after = await record(
        client, owner, expect=None, animal_id=other, type="DEWORMING", product_name="Fenbendazole"
    )
    assert after.status_code == 201, after.text


async def test_t36_the_lot_and_the_dashboard_agree(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=50)
    patch_bakrid(monkeypatch, festival)
    males = [await qurbani_male(client, owner, f"BK-L{n}", festival) for n in range(4)]
    await record(
        client,
        owner,
        animal_id=males[0],
        type="DEWORMING",
        product_name="Closantel",
        medicine_cautions_acknowledged=[{"kind": "BAKRID_WITHDRAWAL", "animal_id": males[0]}],
    )
    (voided,) = (
        await record(
            client,
            owner,
            animal_id=males[1],
            type="DEWORMING",
            product_name="Closantel",
            medicine_cautions_acknowledged=[{"kind": "BAKRID_WITHDRAWAL", "animal_id": males[1]}],
        )
    ).json()
    await client.post(
        f"/api/health/events/{voided['id']}/void",
        json={"reason": "wrong goat", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    members = await lot(farm_id, festival)
    assert members == set(males[1:])
    assert await advised(farm_id) == len(members)
    async with get_sessionmaker()() as db:
        total = (
            await db.execute(
                select(func.count(Animal.id)).where(
                    Animal.farm_id == farm_id, qurbani_cohort(festival)
                )
            )
        ).scalar_one()
    assert total == 3


async def test_t37_the_fmd_blemish_caution_at_a_sale(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    d = days_ago(30)
    goat = await make_goat(client, owner, "FMD-1", sex="M", age_days=400)
    await record(client, owner, animal_id=goat["id"], type="VACCINE", date=d, disease_target="FMD")
    at = await client.get(
        f"/api/animals/{goat['id']}/sale-check",
        params={"on": (d + timedelta(days=60)).isoformat()},
        headers=owner,
    )
    assert at.status_code == 200, at.text
    assert at.json() == {
        "withdrawal_until": None,
        "fmd_dose_date": d.isoformat(),
        "fmd_caution_until": (d + timedelta(days=60)).isoformat(),
    }
    past = await client.get(
        f"/api/animals/{goat['id']}/sale-check",
        params={"on": (d + timedelta(days=61)).isoformat()},
        headers=owner,
    )
    assert past.json()["fmd_dose_date"] is None
    sold = await sell(
        client, owner, goat["id"], today(), notes="Sold to Bodhan trader " + "x" * 225
    )
    assert sold.status_code == 200, sold.text
    notes = sold.json()["status_notes"]
    assert notes.startswith(
        f"FMD vaccine on {d.isoformat()}: the carcass may show an injection blemish until "
        f"{(d + timedelta(days=60)).isoformat()} — Sold to Bodhan trader"
    )
    assert len(notes) == 255
    culled = await make_goat(client, owner, "FMD-2", age_days=400)
    await record(
        client, owner, animal_id=culled["id"], type="VACCINE", date=d, disease_target="FMD"
    )
    cull = await client.post(
        f"/api/animals/{culled['id']}/status",
        json={"new_status": "CULLED", "date": today().isoformat(), "sale_price": 3000},
        headers=owner,
    )
    assert cull.status_code == 200, cull.text
    assert cull.json()["status_notes"].startswith("FMD vaccine on")
    voided_goat = await make_goat(client, owner, "FMD-3", age_days=400)
    (vax,) = (
        await record(
            client, owner, animal_id=voided_goat["id"], type="VACCINE", date=d, disease_target="FMD"
        )
    ).json()
    await client.post(
        f"/api/health/events/{vax['id']}/void", json={"reason": "wrong goat"}, headers=owner
    )
    gone = await client.get(f"/api/animals/{voided_goat['id']}/sale-check", headers=owner)
    assert gone.json()["fmd_dose_date"] is None
    treated = await make_goat(client, owner, "FMD-4", age_days=400)
    await record(
        client,
        owner,
        animal_id=treated["id"],
        type="TREATMENT",
        date=d,
        disease_target="FMD lesions",
        no_medicine_given=True,
    )
    assert (await client.get(f"/api/animals/{treated['id']}/sale-check", headers=owner)).json()[
        "fmd_dose_date"
    ] is None
    dosed = await make_goat(client, owner, "FMD-5", age_days=400)
    await record(
        client,
        owner,
        animal_id=dosed["id"],
        type="VACCINE",
        date=d - timedelta(days=5),
        dosed_on=d,
        disease_target="FMD",
    )
    late = await client.get(
        f"/api/animals/{dosed['id']}/sale-check",
        params={"on": (d + timedelta(days=60)).isoformat()},
        headers=owner,
    )
    assert late.json()["fmd_caution_until"] == (d + timedelta(days=60)).isoformat()


async def test_t37_sale_check_permission(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "FMD-P", age_days=400)
    role = await client.post(
        "/api/team/roles",
        json={"name": "Seller", "permissions": ["animals.view", "animals.status"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    worker = await client.post(
        "/api/team/workers",
        json={
            "name": "Seller",
            "email": "seller@farm.in",
            "password": "seller-pass-123",
            "role_id": role.json()["id"],
        },
        headers=owner,
    )
    assert worker.status_code == 201, worker.text
    from .conftest import login_and_rotate

    seller = await login_and_rotate(client, "seller@farm.in", "seller-pass-123")
    seller = {**seller, "X-Farm-Id": owner["X-Farm-Id"]}
    allowed = await client.get(f"/api/animals/{goat['id']}/sale-check", headers=seller)
    assert allowed.status_code == 200, allowed.text
    viewer_role = await client.post(
        "/api/team/roles", json={"name": "Viewer2", "permissions": ["animals.view"]}, headers=owner
    )
    await client.post(
        "/api/team/workers",
        json={
            "name": "Viewer",
            "email": "viewer2@farm.in",
            "password": "viewer-pass-123",
            "role_id": viewer_role.json()["id"],
        },
        headers=owner,
    )
    viewer = await login_and_rotate(client, "viewer2@farm.in", "viewer-pass-123")
    viewer = {**viewer, "X-Farm-Id": owner["X-Farm-Id"]}
    assert (
        await client.get(f"/api/animals/{goat['id']}/sale-check", headers=viewer)
    ).status_code == 403


async def test_t64_a_registered_vaccines_programmes_fill_the_target(
    client: httpx.AsyncClient,
) -> None:
    from .medicine_register_helpers import register_product

    owner = await owner_with_farm(client)
    clovax = await register_product(
        client, owner, "Clovax", kind="VACCINE", route="IM", programmes=["FMD"]
    )
    goat = await make_goat(client, owner, "FMD-C", sex="M", age_days=400)
    (event,) = (
        await record(
            client, owner, animal_id=goat["id"], type="VACCINE", product_ids=[clovax["id"]]
        )
    ).json()
    assert event["disease_target"] == "FMD"
    check = (await client.get(f"/api/animals/{goat['id']}/sale-check", headers=owner)).json()
    assert check["fmd_dose_date"] == today().isoformat()
    et = await register_product(
        client,
        owner,
        "Raksha ET + TT",
        kind="VACCINE",
        route="SC",
        programmes=["Enterotoxaemia (ET)", "Tetanus (TT)"],
    )
    other = await make_goat(client, owner, "ET-C", age_days=400)
    (et_event,) = (
        await record(client, owner, animal_id=other["id"], type="VACCINE", product_ids=[et["id"]])
    ).json()
    assert et_event["disease_target"] == "Enterotoxaemia (ET) + Tetanus (TT)"
    bad = await register_product(
        client, owner, "Bad", kind="VACCINE", route="SC", programmes=["Rabies"], expect=422
    )
    assert bad
