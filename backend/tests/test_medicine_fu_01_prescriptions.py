"""medicine-fu-01: antibiotic, NSAID and tick fever records need the vet's
prescription; reserve antibiotics need a justification; a dose already given
is never unrecordable (test matrix T11-T18, T24).

Principles audit pa-22 parts 2-3 (EMA AMEG: category B "only when there are no
antibiotics in Categories C or D that could be clinically effective ... based
on antimicrobial susceptibility testing, wherever possible"; Batey et al.
2024; Indian labels: "on the prescription of a Registered Veterinary
Practitioner only"). The prescribing vet is the form's existing 'Vet'
(vet_name); prescription_ref is the prescription's number or date.
"""

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.db import get_sessionmaker
from app.models import HealthEvent, Role, Task
from app.models.constants import MAX_TASK_TITLE_LENGTH
from app.utils import today

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import (
    CULTURE,
    RX,
    VET_REASON,
    farm_tasks,
    goats,
    medicine_check,
    patch_bakrid,
    pen_record,
    post_record,
    qurbani_male,
)
from .medicine_register_helpers import days_ago, make_goat, reason, record, register_product, stored


async def _enrofloxacin(client: httpx.AsyncClient, owner: dict[str, str]) -> int:
    product = await register_product(
        client,
        owner,
        "Enrofloxacin 10% injection",
        route="IM",
        ingredients=[("enrofloxacin", 100)],
    )
    product_id: int = product["id"]
    return product_id


# ---------------------------------------------------------------------------
# T11: a reserve antibiotic needs a culture result or the vet's written reason
# ---------------------------------------------------------------------------
async def test_t11_enrofloxacin_needs_a_justification(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "PR-11"))["id"]
    enro = await _enrofloxacin(client, owner)
    base = {"animal_id": goat, "type": "TREATMENT", "product_ids": [enro], **RX}
    refused = await post_record(client, owner, {**base}, 409)
    assert reason(refused) == "PRESCRIPTION_REQUIRED"
    assert refused.json()["params"] == {
        "prescription_for": [],
        "justification_for": ["enrofloxacin"],
        "culture_for": [],
    }
    assert await stored(goat) == []
    (cultured,) = (await post_record(client, owner, {**base, **CULTURE})).json()
    assert cultured["prescription_state"] == "PRESCRIBED"
    assert cultured["reserve_justification_kind"] == "CULTURE"
    assert cultured["reserve_justification"] == "ADDL Nizamabad 1234"
    assert cultured["vet_name"] == RX["vet_name"]
    assert cultured["prescription_ref"] == RX["prescription_ref"]
    (reasoned,) = (await post_record(client, owner, {**base, **VET_REASON})).json()
    assert reasoned["prescription_state"] == "PRESCRIBED"
    assert reasoned["reserve_justification_kind"] == "VET_REASON"
    check = await medicine_check(
        client, owner, type="TREATMENT", animal_ids=[goat], product_ids=[enro]
    )
    assert check["prescription"] == {
        "substances": ["enrofloxacin"],
        "reserve": ["enrofloxacin"],
        "category": "B",
        "culture_only": False,
        "culture_reason": None,
    }


async def test_t11_a_category_a_combination_needs_a_culture_result(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "PR-11A"))["id"]
    base = {
        "animal_id": goat,
        "type": "TREATMENT",
        "product_name": "Ceftriaxone + Tazobactam",
        "route": "IM",
        **RX,
    }
    refused = await record(client, owner, expect=409, **base, **VET_REASON)
    assert reason(refused) == "PRESCRIPTION_REQUIRED"
    assert refused.json()["params"]["culture_for"] == ["cephalosporin"]
    (saved,) = (await post_record(client, owner, {**base, **CULTURE})).json()
    assert saved["prescription_state"] == "PRESCRIBED"
    assert saved["substances"] == ["cephalosporin", "tazobactam"]
    check = await medicine_check(
        client,
        owner,
        type="TREATMENT",
        animal_ids=[goat],
        product_name="Ceftriaxone + Tazobactam",
        route="IM",
    )
    assert check["prescription"]["category"] == "A"
    assert check["prescription"]["culture_only"] is True
    assert check["prescription"]["culture_reason"] == "CATEGORY_A"
    assert check["prescription"]["reserve"] == ["cephalosporin"]


# ---------------------------------------------------------------------------
# T12: a reserve drug for a Bakrid-lot male within 42 days needs a culture
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("days_ahead", "culture_only"), [(30, True), (43, False)])
async def test_t12_a_bakrid_lot_male_within_six_weeks_needs_a_culture_result(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    days_ahead: int,
    culture_only: bool,
) -> None:
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=days_ahead)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, f"PR-12-{days_ahead}", festival)
    enro = await _enrofloxacin(client, owner)
    base = {"animal_id": male, "type": "TREATMENT", "product_ids": [enro], **RX, **VET_REASON}
    check = await medicine_check(
        client, owner, type="TREATMENT", animal_ids=[male], product_ids=[enro]
    )
    assert check["prescription"]["culture_only"] is culture_only
    if culture_only:
        assert check["prescription"]["culture_reason"] == "BAKRID_LOT"
        refused = await post_record(client, owner, {**base}, 409)
        assert refused.json()["params"]["culture_for"] == ["enrofloxacin"]
        assert refused.json()["params"]["justification_for"] == []
        base.update(CULTURE)
    (saved,) = (await post_record(client, owner, {**base})).json()
    assert saved["prescription_state"] == "PRESCRIBED"


async def test_t12_a_male_out_of_the_lot_and_a_female_need_only_the_vets_reason(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=30)
    patch_bakrid(monkeypatch, festival)
    sire = await qurbani_male(client, owner, "PR-12S", festival)
    async with get_sessionmaker()() as db:
        from app.models import Animal

        kept = await db.get(Animal, sire)
        assert kept is not None
        kept.retain_as_sire = True
        await db.commit()
    doe = (await make_goat(client, owner, "PR-12F"))["id"]
    enro = await _enrofloxacin(client, owner)
    for animal_id in (sire, doe):
        (saved,) = (
            await post_record(
                client,
                owner,
                {
                    "animal_id": animal_id,
                    "type": "TREATMENT",
                    "product_ids": [enro],
                    **RX,
                    **VET_REASON,
                },
            )
        ).json()
        assert saved["prescription_state"] == "PRESCRIBED"


# ---------------------------------------------------------------------------
# T13: the prescribing vet and the prescription's reference
# ---------------------------------------------------------------------------
async def test_t13_an_antibiotic_record_needs_the_vet_and_the_prescription(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "PR-13"))["id"]
    oxy = await register_product(
        client, owner, "Oxytetracycline LA 20%", route="IM", ingredients=[("oxytetracycline", 200)]
    )
    base = {"animal_id": goat, "type": "TREATMENT", "product_ids": [oxy["id"]]}
    for extra in ({}, {"vet_name": "Dr. Rao"}, {"prescription_ref": "RX-1"}):
        refused = await record(client, owner, expect=409, **base, **extra)
        assert reason(refused) == "PRESCRIPTION_REQUIRED", extra
        assert refused.json()["params"]["prescription_for"] == ["oxytetracycline"]
    (saved,) = (await post_record(client, owner, {**base, **RX})).json()
    assert saved["prescription_state"] == "PRESCRIBED"
    assert (saved["withdrawal_rule"], saved["withdrawal_until"]) == (
        "TABLE",
        (today() + timedelta(days=28)).isoformat(),
    )
    typed = {"animal_id": goat, "type": "TREATMENT", "product_name": "Oxytetracycline LA"}
    assert reason(await post_record(client, owner, {**typed}, 409)) == "PRESCRIPTION_REQUIRED"
    (typed_saved,) = (await post_record(client, owner, {**typed, **RX})).json()
    assert typed_saved["withdrawal_rule"] == "UNREGISTERED"


@pytest.mark.parametrize(
    ("event_type", "product_name"),
    [
        ("TREATMENT", "Meloxicam"),
        ("TREATMENT", "Buparvaquone"),
        ("FOOTBATH", "Oxytetracycline footbath"),
    ],
)
async def test_t13_nsaids_tick_fever_medicines_and_an_antibiotic_footbath_too(
    client: httpx.AsyncClient, event_type: str, product_name: str
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "PR-13X"))["id"]
    base = {"animal_id": goat, "type": event_type, "product_name": product_name}
    assert reason(await post_record(client, owner, {**base}, 409)) == "PRESCRIPTION_REQUIRED"
    (saved,) = (await post_record(client, owner, {**base, **RX})).json()
    assert saved["prescription_state"] == "PRESCRIBED"


async def test_t13_facts_typed_for_a_medicine_no_longer_on_the_record_are_never_stored(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "PR-13F"))["id"]
    (saved,) = (
        await post_record(
            client,
            owner,
            {
                "animal_id": goat,
                "type": "DEWORMING",
                "product_name": "Fenbendazole",
                "prescription_ref": "RX-stale",
                **VET_REASON,
            },
        )
    ).json()
    assert saved["prescription_ref"] is None
    assert saved["prescription_state"] is None
    assert saved["reserve_justification_kind"] is None


# ---------------------------------------------------------------------------
# T14: already given without the paperwork: saved, and the vet reviews it
# ---------------------------------------------------------------------------
async def _vet_role_id(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        role_id = (
            await db.execute(select(Role.id).where(Role.farm_id == farm_id, Role.code == "VET"))
        ).scalar_one()
    return int(role_id)


async def test_t14_the_escape_saves_the_dose_and_gives_the_vet_one_review_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = (await make_goat(client, owner, "PR-14"))["id"]
    (single,) = (
        await record(
            client,
            owner,
            animal_id=goat,
            type="TREATMENT",
            product_name="Oxytetracycline LA",
            prescription_missing=True,
        )
    ).json()
    assert single["prescription_state"] == "MISSING"
    assert single["withdrawal_until"] == (today() + timedelta(days=28)).isoformat()
    ids = await goats(client, owner, "PR-14P", 3)
    rows = (
        await pen_record(
            client,
            owner,
            ids,
            type="TREATMENT",
            date=days_ago(1),
            product_name="Oxytetracycline LA",
            prescription_missing=True,
        )
    ).json()
    assert {row["prescription_state"] for row in rows} == {"MISSING"}
    duties = await farm_tasks(farm_id, "prescription_review")
    assert len(duties) == 2
    vet = await _vet_role_id(farm_id)
    pen_duty = duties[1]
    assert pen_duty.category == "HEALTH_CHECK"
    assert pen_duty.animal_id is None
    assert pen_duty.assigned_role_id == vet
    assert pen_duty.title_args["drugs"] == ["oxytetracycline"]
    assert pen_duty.title_args["dose_date"] == days_ago(1).isoformat()
    assert pen_duty.title_args["entry_id"] == rows[0]["entry_id"]
    assert pen_duty.title_args["more"] == 0
    assert sorted(pen_duty.title_args["tags"]) == sorted(row["animal_tag"] for row in rows)
    assert len(pen_duty.title) <= MAX_TASK_TITLE_LENGTH


async def test_t14_the_escape_is_refused_when_nothing_lacks_paperwork(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "PR-14N"))["id"]
    for extra in (
        {"product_name": "Fenbendazole", "type": "DEWORMING"},
        {"product_name": "Oxytetracycline LA", "type": "TREATMENT", **RX},
    ):
        refused = await record(
            client, owner, expect=422, animal_id=goat, prescription_missing=True, **extra
        )
        assert "prescription_missing" in refused.text


async def test_t14_a_replay_creates_no_second_duty_and_long_tags_fit(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = sorted([(await make_goat(client, owner, f"{n}{'T' * 49}"))["id"] for n in range(10)])
    body = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "expected_animal_ids": ids,
        "type": "TREATMENT",
        "product_name": "Oxytetracycline LA",
        "prescription_missing": True,
    }
    headers = {**owner, "Idempotency-Key": "pr-14-replay"}
    first = await client.post("/api/health/events", json=body, headers=headers)
    again = await client.post("/api/health/events", json=body, headers=headers)
    assert first.status_code == again.status_code == 201
    assert first.json() == again.json()
    (duty,) = await farm_tasks(farm_id, "prescription_review")
    assert len(duty.title) <= MAX_TASK_TITLE_LENGTH
    assert duty.title.endswith("with no vet's prescription recorded")
    assert len(duty.title_args["tags"]) + duty.title_args["more"] == 10


# ---------------------------------------------------------------------------
# T15: a banned drug already given
# ---------------------------------------------------------------------------
async def test_t15_a_banned_drug_already_given_is_missing_unless_prescribed(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = (await make_goat(client, owner, "PR-15"))["id"]
    base = {
        "animal_id": goat,
        "type": "TREATMENT",
        "product_name": "Procaine penicillin + Streptomycin",
        "prohibited_already_given": True,
    }
    (missing,) = (await post_record(client, owner, {**base})).json()
    assert missing["prescription_state"] == "MISSING"
    assert missing["medicine_cautions"] == ["PROHIBITED_GIVEN"]
    assert missing["withdrawal_until"] == (today() + timedelta(days=730)).isoformat()
    assert len(await farm_tasks(farm_id, "prescription_review")) == 1
    (prescribed,) = (await post_record(client, owner, {**base, **RX})).json()
    assert prescribed["prescription_state"] == "PRESCRIBED"
    assert len(await farm_tasks(farm_id, "prescription_review")) == 1
    other = (await make_goat(client, owner, "PR-15S"))["id"]
    (strep,) = (
        await record(
            client,
            owner,
            animal_id=other,
            type="TREATMENT",
            product_name="Pen-Strep",
            prohibited_already_given=True,
            prescription_missing=True,
        )
    ).json()
    assert strep["substances"] == ["streptomycin"]
    assert strep["prescription_state"] == "MISSING"


# ---------------------------------------------------------------------------
# T16: a seller's dose
# ---------------------------------------------------------------------------
async def test_t16_a_sellers_dose_is_seller_with_no_ask_or_duty(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = await make_goat(client, owner, "PR-16", purchase_date=days_ago(2).isoformat())
    body = {
        "type": "DEWORMING",
        "product_name": "Fenbendazole + Oxytetracycline",
        "given_before_purchase": True,
        "date": days_ago(10),
    }
    check = await medicine_check(client, owner, animal_ids=[bought["id"]], **body)
    assert check["prescription"] is None
    (saved,) = (await post_record(client, owner, {"animal_id": bought["id"], **body})).json()
    assert saved["prescription_state"] == "SELLER"
    assert await farm_tasks(farm_id, "prescription_review") == []


# ---------------------------------------------------------------------------
# T17: the database refuses what the rule refuses
# ---------------------------------------------------------------------------
INSERT = (
    "INSERT INTO health_events (farm_id, animal_id, date, type, suspected_scheduled_disease, "
    "substances, prescription_state, vet_name, prescription_ref, reserve_justification_kind, "
    "reserve_justification) VALUES (:farm, :animal, current_date, 'TREATMENT', false, "
    "CAST(:substances AS jsonb), :state, :vet, :ref, :kind, :why)"
)


@pytest.mark.parametrize(
    ("substances", "state", "vet", "ref", "kind", "why", "constraint"),
    [
        ('["enrofloxacin"]', None, None, None, None, None, "ck_health_events_prescription_needed"),
        (
            '["oxytetracycline"]',
            "PRESCRIBED",
            "Dr",
            None,
            None,
            None,
            "ck_health_events_prescribed",
        ),
        ('["oxytetracycline"]', "PRESCRIBED", " ", "RX", None, None, "ck_health_events_prescribed"),
        (
            '["enrofloxacin"]',
            "PRESCRIBED",
            "Dr",
            "RX",
            None,
            None,
            "ck_health_events_reserve_justified",
        ),
        (
            '["cephalosporin", "tazobactam"]',
            "PRESCRIBED",
            "Dr",
            "RX",
            "VET_REASON",
            "why",
            "ck_health_events_category_a_culture",
        ),
        (
            '["oxytetracycline"]',
            "PRESCRIBED",
            "Dr",
            "RX",
            "VET_REASON",
            "why",
            "ck_health_events_justification_scope",
        ),
        (
            '["enrofloxacin"]',
            "MISSING",
            None,
            None,
            "VET_REASON",
            None,
            "ck_health_events_reserve_justification_pair",
        ),
        (
            '["fenbendazole"]',
            "MISSING",
            None,
            None,
            None,
            None,
            "ck_health_events_prescription_needed",
        ),
        (
            '["fenbendazole"]',
            None,
            None,
            "RX",
            None,
            None,
            "ck_health_events_prescription_facts_scope",
        ),
    ],
)
async def test_t17_the_database_refuses_a_wrong_prescription_row(
    client: httpx.AsyncClient,
    substances: str,
    state: str | None,
    vet: str | None,
    ref: str | None,
    kind: str | None,
    why: str | None,
    constraint: str,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "PR-17"))["id"]
    async with get_sessionmaker()() as db:
        with pytest.raises(IntegrityError) as raised:
            await db.execute(
                text(INSERT),
                {
                    "farm": int(owner["X-Farm-Id"]),
                    "animal": goat,
                    "substances": substances,
                    "state": state,
                    "vet": vet,
                    "ref": ref,
                    "kind": kind,
                    "why": why,
                },
            )
        assert constraint in str(raised.value)


async def test_t17_a_missing_meloxicam_row_without_facts_is_valid(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "PR-17M"))["id"]
    async with get_sessionmaker()() as db:
        await db.execute(
            text(INSERT),
            {
                "farm": int(owner["X-Farm-Id"]),
                "animal": goat,
                "substances": '["meloxicam"]',
                "state": "MISSING",
                "vet": None,
                "ref": None,
                "kind": None,
                "why": None,
            },
        )
        await db.commit()


# ---------------------------------------------------------------------------
# T18: the ORM default keeps fixtures valid
# ---------------------------------------------------------------------------
async def test_t18_orm_inserts_default_their_prescription_state(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = (await make_goat(client, owner, "PR-18"))["id"]
    async with get_sessionmaker()() as db:
        rows = [
            HealthEvent(
                farm_id=farm_id, animal_id=goat, type="TREATMENT", product_name="Oxytetracycline LA"
            ),
            HealthEvent(
                farm_id=farm_id, animal_id=goat, type="TREATMENT", substances=["meloxicam"]
            ),
            HealthEvent(
                farm_id=farm_id, animal_id=goat, type="DEWORMING", product_name="Fenbendazole"
            ),
            HealthEvent(
                farm_id=farm_id,
                animal_id=goat,
                type="TREATMENT",
                product_name="Diclofenac",
                withdrawal_until=today() + timedelta(days=730),
                medicine_cautions=["PROHIBITED_GIVEN"],
            ),
        ]
        db.add_all(rows)
        await db.commit()
        states = [row.prescription_state for row in rows]
    assert states == ["MISSING", "MISSING", None, "MISSING"]


# ---------------------------------------------------------------------------
# T24: aminoglycosides hold 548 days
# ---------------------------------------------------------------------------
async def test_t24_typed_gentamicin_is_prescribed_and_held_548_days(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "PR-24"))["id"]
    (saved,) = (
        await post_record(
            client,
            owner,
            {
                "animal_id": goat,
                "type": "TREATMENT",
                "product_name": "Gentamicin 40 mg/ml",
                "route": "IM",
                **RX,
            },
        )
    ).json()
    assert saved["prescription_state"] == "PRESCRIBED"
    assert saved["substances"] == ["aminoglycoside"]
    assert saved["withdrawal_rule"] == "UNREGISTERED"
    assert saved["withdrawal_until"] == (today() + timedelta(days=548)).isoformat()
    async with get_sessionmaker()() as db:
        duties = await db.execute(select(Task).where(Task.title_key == "prescription_review"))
        assert list(duties.scalars()) == []
