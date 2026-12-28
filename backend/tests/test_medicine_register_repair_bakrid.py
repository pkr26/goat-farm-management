"""medicine-register, verification round 1 repair: the Bakrid lot's caution
(test matrix M-B07 to M-B13 and M-B31; register CAL-BAKRID A, invariant I20).

The caution is keyed on the hold, not on what names it: every written row of
a treatment, deworming, vitamin, footbath or vaccination whose effective
withdrawal reaches a Bakrid is cautioned for a male of that Bakrid's lot,
judged from the row's first dose day (the lot clause's own day,
dashboard.withdrawal_clear_on with the catch-up) against every Bakrid the
hold reaches. It is raised exactly when the write would take him out of the
lot (qurbani_cohort read before and after), so no male leaves the Bakrid lot
without the crew seeing why. Seller's doses, a banned drug already given and
exams are exempt (owner decision).

The calendar is patched (app.simulation.market.BAKRID_DATES_BY_YEAR) relative
to the real today: records cannot be dated in the future.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import event, select

from app.db import get_engine, get_sessionmaker
from app.models import Animal, Farm
from app.services import medicines as medicine_service
from app.services.bakrid_guard import bakrid_catch_up_day, qurbani_cohort
from app.services.dashboard import bakrid_hold_advisory
from app.utils import today

from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import deferred_refusal
from .medicine_register_helpers import (
    days_ago,
    make_goat,
    reason,
    record,
    register_product,
    set_bucket,
    stored,
)
from .quarantine_v2_legacy import seed_quarantine_drench

CHECK = "/api/health/events/medicine-check"
BAKRID = "BAKRID_WITHDRAWAL"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def patch_calendar(monkeypatch: pytest.MonkeyPatch, *festivals: date) -> None:
    calendar: dict[int, tuple[tuple[int, int], ...]] = {}
    for festival in sorted(festivals):
        calendar[festival.year] = (*calendar.get(festival.year, ()), (festival.month, festival.day))
    monkeypatch.setattr("app.simulation.market.BAKRID_DATES_BY_YEAR", calendar)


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


async def male(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    tag: str,
    festival: date,
    *,
    age_days: int = 420,
    **extra: Any,
) -> int:
    """A male aged ``age_days`` on ``festival`` (Qurbani age by default)."""
    made = await make_goat(
        client,
        owner,
        tag,
        sex="M",
        age_days=None,
        date_of_birth=(festival - timedelta(days=age_days)).isoformat(),
        **extra,
    )
    animal_id: int = made["id"]
    return animal_id


def _jsonable(body: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value.isoformat() if isinstance(value, date) else value for key, value in body.items()
    }


async def check(client: httpx.AsyncClient, owner: dict[str, str], **body: Any) -> httpx.Response:
    return await client.post(CHECK, json=_jsonable(body), headers=owner)


def kinds(resp: httpx.Response) -> list[str]:
    params: dict[str, Any] = resp.json().get("params") or {}
    found: list[str] = list(params.get("kinds") or [])
    return found


def ack(*animal_ids: int) -> list[dict[str, Any]]:
    return [{"kind": BAKRID, "animal_id": animal_id} for animal_id in animal_ids]


def bakrid_cautions(resp: httpx.Response) -> list[dict[str, Any]]:
    return [caution for caution in resp.json()["cautions"] if caution["kind"] == BAKRID]


# ---------------------------------------------------------------------------
# M-B07, M-B08: every hold source, in the write and in the check
# ---------------------------------------------------------------------------
async def test_m_b07_b08_every_hold_that_reaches_bakrid_is_cautioned(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=20)
    patch_calendar(monkeypatch, festival)
    # medicine-fu-01: ceftriaxone is now read as a cephalosporin; an unlisted
    # ingredient is rifampicin's.
    vial = await register_product(
        client,
        owner,
        "Rifampicin 300 mg vial",
        route="IM",
        composition="Rifampicin 300 mg",
        longest=30,
    )
    assert vial["hold"]["days"] == 45
    label_vaccine = await register_product(
        client, owner, "Label vaccine", kind="VACCINE", route="SC", goat=21, longest=21
    )
    archived = await register_product(
        client, owner, "Oil HS vaccine", kind="VACCINE", route="SC", goat=21, longest=21
    )
    resp = await client.post(f"/api/health/medicines/{archived['id']}/archive", headers=owner)
    assert resp.status_code == 200, resp.text
    typed = today() + timedelta(days=30)
    cases: list[tuple[str, dict[str, Any], bool]] = [
        ("unnamed treatment", {"type": "TREATMENT"}, False),
        ("unnamed deworming", {"type": "DEWORMING"}, False),
        ("unnamed vitamin", {"type": "VITAMIN"}, False),
        ("typed brand", {"type": "TREATMENT", "product_name": "Intacef 1 g", "route": "IM"}, False),
        ("unlisted ingredients", {"type": "TREATMENT", "product_ids": [vial["id"]]}, False),
        ("coccidiosis", {"type": "TREATMENT", "disease_target": "Coccidiosis"}, False),
        ("label vaccine", {"type": "VACCINE", "product_ids": [label_vaccine["id"]]}, False),
        (
            "typed vaccine date",
            {"type": "VACCINE", "product_name": "Raksha PPR", "withdrawal_until": typed},
            True,
        ),
        (
            "archived vaccine",
            {"type": "VACCINE", "product_name": "oil hs vaccine", "disease_target": "HS"},
            False,
        ),
        ("footbath drug", {"type": "FOOTBATH", "product_name": "Cypermethrin dip"}, False),
        (
            "footbath typed date",
            {"type": "FOOTBATH", "product_name": "Zinc sulphate", "withdrawal_until": typed},
            True,
        ),
    ]
    males = [await male(client, owner, f"BK-R{n}", festival) for n in range(len(cases))]
    assert set(males) <= await lot(farm_id, festival)
    count = await advised(farm_id)
    assert count == len(males)
    for (label, body, is_typed), animal_id in zip(cases, males, strict=True):
        checked = await check(client, owner, animal_ids=[animal_id], **body)
        assert checked.status_code == 200, (label, checked.text)
        (caution,) = bakrid_cautions(checked)
        expected: dict[str, Any] = {"festival": festival.isoformat()}
        if is_typed:
            expected["hold"] = "typed"
        # medicine-fu-01 (OD-16): the caution names the medicine's kind; none
        # of these gives an antibiotic, and only a deworming is a drench.
        expected["medicine"] = "DRENCH" if body["type"] == "DEWORMING" else "OTHER"
        assert caution["params"] == expected, label
        assert caution["animal_id"] == animal_id, label
        assert [item["kind"] for item in checked.json()["cautions"]] == [BAKRID], label
        # herd-round-deferrals-and-spacing repair 1 (RI9): the one deferral
        # rule leaves a Bakrid-lot male out of every vaccine in the 28 days
        # before Bakrid (BAKRID_VACCINE; FMD and an unnamed vaccine from
        # Bakrid - 60, BAKRID_FMD). Only that documented refusal is answered:
        # the vaccine given anyway is named, and the caution still holds.
        given: dict[str, Any] = {}
        if body["type"] == "VACCINE":
            probe = await record(
                client,
                owner,
                expect=None,
                animal_id=animal_id,
                medicine_cautions_acknowledged=ack(animal_id),
                **_jsonable(body),
            )
            refused_for = deferred_refusal(probe)
            assert set(refused_for) == {animal_id}, (label, probe.text)
            assert refused_for[animal_id] in {"BAKRID_VACCINE", "BAKRID_FMD"}, (label, probe.text)
            given = {"vaccine_deferral_given_ids": [animal_id]}
        refused = await record(
            client, owner, expect=None, animal_id=animal_id, **given, **_jsonable(body)
        )
        assert refused.status_code == 409, (label, refused.text)
        assert reason(refused) == "MEDICINE_CAUTION" and kinds(refused) == [BAKRID], label
        assert await stored(animal_id) == [], label
        assert animal_id in await lot(farm_id, festival), label
        saved = await record(
            client,
            owner,
            animal_id=animal_id,
            medicine_cautions_acknowledged=ack(animal_id),
            **given,
            **_jsonable(body),
        )
        (written,) = saved.json()
        assert written["medicine_cautions"] == [BAKRID], label
        assert written["withdrawal_until"] == checked.json()["effective_until"], label
        assert animal_id not in await lot(farm_id, festival), label
        count -= 1
        assert await advised(farm_id) == count, label


# ---------------------------------------------------------------------------
# M-B09, M-B10: the exemptions and the neighbours
# ---------------------------------------------------------------------------
async def test_m_b09_a_sellers_dose_a_banned_drug_already_given_and_exams_are_not_cautioned(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=20)
    patch_calendar(monkeypatch, festival)
    typed = (today() + timedelta(days=30)).isoformat()
    purchase = days_ago(2)
    seller = await male(client, owner, "BK-X1", festival, purchase_date=purchase.isoformat())
    banned = await male(client, owner, "BK-X2", festival)
    exam = await male(client, owner, "BK-X3", festival)
    fecal = await male(client, owner, "BK-X4", festival)
    cases: list[tuple[int, dict[str, Any]]] = [
        (
            seller,
            {
                "type": "DEWORMING",
                "date": (purchase - timedelta(days=3)).isoformat(),
                "product_name": "Closantel",
                "given_before_purchase": True,
            },
        ),
        (
            banned,
            {
                "type": "TREATMENT",
                "product_name": "Metronidazole",
                "prohibited_already_given": True,
            },
        ),
        (exam, {"type": "EXAM", "product_name": "Lameness check", "withdrawal_until": typed}),
        (fecal, {"type": "FECAL_EXAM", "product_name": "Dung count", "withdrawal_until": typed}),
    ]
    for animal_id, body in cases:
        assert animal_id in await lot(farm_id, festival)
        if body["type"] in ("TREATMENT", "DEWORMING"):
            checked = await check(client, owner, animal_ids=[animal_id], **body)
            assert checked.status_code == 200, checked.text
            assert checked.json()["cautions"] == [], body
        (written,) = (await record(client, owner, animal_id=animal_id, **body)).json()
        assert BAKRID not in written["medicine_cautions"], body
        # The owner's decision: such a record still holds him past Bakrid.
        assert animal_id not in await lot(farm_id, festival), body


async def test_m_b10_the_neighbours_of_the_lot_raise_no_caution(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=20)
    patch_calendar(monkeypatch, festival)
    doe = (await make_goat(client, owner, "BK-N1", age_days=500))["id"]
    sire = await male(client, owner, "BK-N2", festival)
    breeding = await male(client, owner, "BK-N3", festival)
    young = await male(client, owner, "BK-N4", festival, age_days=335)
    async with get_sessionmaker()() as db:
        kept = await db.get(Animal, sire)
        assert kept is not None
        kept.retain_as_sire = True
        await db.commit()
    await set_bucket(breeding, "BREEDING")
    for animal_id in (doe, sire, breeding, young):
        (written,) = (await record(client, owner, animal_id=animal_id, type="TREATMENT")).json()
        assert written["medicine_cautions"] == [], animal_id
    # A typed hold ending the day before Bakrid, on the vet's authority.
    authority = await male(client, owner, "BK-N5", festival)
    (lowered,) = (
        await record(
            client,
            owner,
            animal_id=authority,
            type="TREATMENT",
            product_name="Oxytetracycline",
            withdrawal_until=(festival - timedelta(days=1)).isoformat(),
            withdrawal_authority="Dr Rao, Rx 7",
            # medicine-fu-01: an antibiotic names the vet and the prescription.
            vet_name="Dr Rao",
            prescription_ref="Rx 7",
        )
    ).json()
    assert lowered["medicine_cautions"] == []
    assert authority in await lot(farm_id, festival)
    # Already withdrawing: out of the lot before the write.
    withdrawing = await male(client, owner, "BK-N6", festival)
    await record(
        client,
        owner,
        animal_id=withdrawing,
        type="DEWORMING",
        product_name="Closantel",
        medicine_cautions_acknowledged=ack(withdrawing),
    )
    assert withdrawing not in await lot(farm_id, festival)
    (again,) = (
        await record(
            client,
            owner,
            animal_id=withdrawing,
            type="TREATMENT",
            product_name="Meloxicam",
            # medicine-fu-01: an NSAID names the vet and the prescription.
            vet_name="Dr Rao",
            prescription_ref="Rx 8",
        )
    ).json()
    assert again["medicine_cautions"] == []
    # A voided record holds nothing: he is back in the lot, and a hold that
    # ends the day before Bakrid keeps him there without a caution.
    voided = await male(client, owner, "BK-N7", festival)
    (first,) = (
        await record(
            client,
            owner,
            animal_id=voided,
            type="DEWORMING",
            product_name="Closantel",
            medicine_cautions_acknowledged=ack(voided),
        )
    ).json()
    resp = await client.post(
        f"/api/health/events/{first['id']}/void",
        json={"reason": "wrong goat", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert resp.status_code == 200, resp.text
    assert voided in await lot(farm_id, festival)
    (short,) = (
        await record(client, owner, animal_id=voided, type="TREATMENT", date=days_ago(9))
    ).json()
    assert short["withdrawal_until"] == (festival - timedelta(days=1)).isoformat()
    assert short["medicine_cautions"] == []
    assert voided in await lot(farm_id, festival)


# ---------------------------------------------------------------------------
# M-B11: pen records, a herd round and a linked batch duty
# ---------------------------------------------------------------------------
async def test_m_b11_pen_records_name_each_male_of_the_lot(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_health_fu_03_independent import herd_round

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=15)
    patch_calendar(monkeypatch, festival)
    ppr = await register_product(
        client, owner, "PPR oil vaccine", kind="VACCINE", route="SC", goat=21, programmes=["PPR"]
    )
    # A mixed pen (FOUNDATION takes no new male through the form; the
    # fixture moves them there).
    males = sorted([await male(client, owner, f"BK-P{n}", festival) for n in range(2)])
    for animal_id in males:
        await set_bucket(animal_id, "FOUNDATION")
    female = (await make_goat(client, owner, "BK-PF", age_days=500))["id"]
    pen = sorted([*males, female])
    body: dict[str, Any] = {"scope": "bucket", "bucket": "FOUNDATION", "type": "VACCINE"}
    body["product_ids"] = [ppr["id"]]
    # herd-round-deferrals-and-spacing re-baseline: the one deferral rule
    # leaves the Bakrid-lot males out of every vaccine in the 28 days before
    # Bakrid; each record names the males it doses as given anyway, and the
    # caution still holds for them.
    # 1. Both males named.
    refused = await record(
        client, owner, expect=409, expected_animal_ids=pen, vaccine_deferral_given_ids=males, **body
    )
    assert sorted(refused.json()["params"]["tags"]) == sorted([f"BK-P{n}" for n in range(2)])
    assert kinds(refused) == [BAKRID, BAKRID]
    # 2. One male left out of the record, the other acknowledged.
    rows = {
        event_["animal_id"]: event_
        for event_ in (
            await record(
                client,
                owner,
                expected_animal_ids=sorted([males[1], female]),
                medicine_cautions_acknowledged=ack(males[1]),
                vaccine_deferral_given_ids=[males[1]],
                **body,
            )
        ).json()
    }
    assert rows[males[1]]["medicine_cautions"] == [BAKRID]
    assert rows[female]["medicine_cautions"] == []
    assert males[0] in await lot(farm_id, festival)
    # 3. A herd round's set: refused until each male is acknowledged.
    other = sorted([await male(client, owner, f"BK-H{n}", festival) for n in range(2)])
    for animal_id in other:
        await set_bucket(animal_id, "FOUNDATION")
    round_id = await herd_round(farm_id, "PPR vaccination round (test)", "VACCINE", today())
    round_body: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "type": "VACCINE",
        "task_id": round_id,
        "schedule_template_name": "PPR",
        "disease_target": "PPR",
        "product_ids": [ppr["id"]],
        "vaccine_deferral_given_ids": other,
    }
    refused = await record(client, owner, expect=409, expected_animal_ids=other, **round_body)
    assert kinds(refused) == [BAKRID, BAKRID]
    refused = await record(
        client,
        owner,
        expect=409,
        expected_animal_ids=other,
        medicine_cautions_acknowledged=ack(other[0]),
        **round_body,
    )
    assert kinds(refused) == [BAKRID]
    marked = (
        await record(
            client,
            owner,
            expected_animal_ids=other,
            medicine_cautions_acknowledged=ack(*other),
            **round_body,
        )
    ).json()
    assert all(item["medicine_cautions"] == [BAKRID] for item in marked)


async def test_m_b11_a_linked_quarantine_batch_duty_names_its_lot_male(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_breeding_unrecorded_service import buy_batch
    from .test_health_fu_03_independent import batch_review, protocol_duty

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=15)
    patch_calendar(monkeypatch, festival)
    ppr = await register_product(
        client, owner, "PPR oil vaccine", kind="VACCINE", route="SC", goat=21, programmes=["PPR"]
    )

    async def batch(male_count: int) -> tuple[int, list[int], int]:
        # quarantine-v2 re-baseline: bought 30 days ago, so the batch's day 45
        # is before Bakrid + 6 and the Bakrid hold reads its lists (a batch
        # still in quarantine at Bakrid sells no goat), and drenched on day 4
        # (the PPR comes after the drench, R11).
        batch_id, animals = await buy_batch(
            client, owner, today() - timedelta(days=30), count=2, sex="M"
        )
        await seed_quarantine_drench(batch_id)
        async with get_sessionmaker()() as db:
            first = await db.get(Animal, animals[0])
            second = await db.get(Animal, animals[1])
            assert first is not None and second is not None
            first.date_of_birth = festival - timedelta(days=420)
            first.estimated_dob = None
            if male_count == 1:
                second.sex = "F"
            await db.commit()
        return batch_id, animals, animals[0]

    batch_id, animals, lot_male = await batch(1)
    assert lot_male in await lot(farm_id, festival)
    duty = await protocol_duty(owner, batch_id, "quarantine_ppr_vaccine")
    reviewed = await batch_review(client, owner, batch_id, duty)
    duty_body: dict[str, Any] = {
        "scope": "batch",
        "purchase_batch_id": batch_id,
        "type": "VACCINE",
        "task_id": duty.id,
        "disease_target": "PPR",
        "product_ids": [ppr["id"]],
    }
    # herd-round-deferrals-and-spacing re-baseline: the one deferral rule
    # leaves the lot male out of every vaccine in the 28 days before Bakrid, so
    # the review lists him under its left-out goats; the record names him as
    # given anyway, and the caution still holds for him.
    assert [item["animal_id"] for item in reviewed["deferred"]] == [lot_male]
    given: dict[str, Any] = {
        "expected_animal_ids": sorted([*reviewed["target_animal_ids"], lot_male]),
        "vaccine_deferral_given_ids": [lot_male],
    }
    refused = await record(client, owner, expect=409, **given, **duty_body)
    assert kinds(refused) == [BAKRID]
    rows = {
        item["animal_id"]: item
        for item in (
            await record(
                client,
                owner,
                medicine_cautions_acknowledged=ack(lot_male),
                **given,
                **duty_body,
            )
        ).json()
    }
    assert rows[lot_male]["medicine_cautions"] == [BAKRID]
    assert rows[animals[1]]["medicine_cautions"] == []
    # The other answer: he is recorded on his own first (acknowledged), and the
    # duty then saves for the rest, whom the review still lists.
    batch_id, animals, lot_male = await batch(1)
    duty = await protocol_duty(owner, batch_id, "quarantine_ppr_vaccine")
    await record(
        client,
        owner,
        animal_id=lot_male,
        type="VACCINE",
        disease_target="PPR",
        product_ids=[ppr["id"]],
        medicine_cautions_acknowledged=ack(lot_male),
        vaccine_deferral_given_ids=[lot_male],
    )
    reviewed = await batch_review(client, owner, batch_id, duty)
    assert reviewed["target_animal_ids"] == [animals[1]]
    rest = (
        await record(
            client,
            owner,
            expected_animal_ids=reviewed["target_animal_ids"],
            **{**duty_body, "purchase_batch_id": batch_id, "task_id": duty.id},
        )
    ).json()
    assert [item["animal_id"] for item in rest] == [animals[1]]


# ---------------------------------------------------------------------------
# M-B12: the caution matches the lot (the festivals a hold reaches)
# ---------------------------------------------------------------------------
def test_m_b12_festivals_reached_is_the_lot_clauses_own_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = today()
    calendar = [base - timedelta(days=200), base + timedelta(days=40), base + timedelta(days=394)]
    patch_calendar(monkeypatch, *calendar)
    for first_offset in range(-240, 60, 7):
        first = base + timedelta(days=first_offset)
        for hold in (0, 16, 28, 56, 116, 400, 548):
            until = first + timedelta(days=hold)
            expected = [
                festival
                for festival in calendar
                if first < bakrid_catch_up_day(festival) and until >= festival
            ]
            assert medicine_service.festivals_reached(first, until) == expected, (first, hold)


async def _hold_product(client: httpx.AsyncClient, owner: dict[str, str], days: int) -> int:
    product = await register_product(
        client,
        owner,
        f"Hold {days} tonic",
        route="IM",
        composition=f"Tonic of {days} days",
        goat=days,
        nil=days == 0,
    )
    product_id: int = product["id"]
    return product_id


async def _lot_parity(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    animal_id: int,
    festival: date,
    body: dict[str, Any],
    *,
    expect_caution: bool,
    typed_hold: bool = False,
) -> None:
    farm_id = int(owner["X-Farm-Id"])
    before = animal_id in await lot(farm_id, festival)
    # The check takes no vet's authority (the write's own answer).
    asked = {key: value for key, value in body.items() if key != "withdrawal_authority"}
    checked = await check(client, owner, animal_ids=[animal_id], **asked)
    assert checked.status_code == 200, (body, checked.text)
    cautions = bakrid_cautions(checked)
    acknowledged = ack(animal_id) if cautions else []
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=animal_id,
        medicine_cautions_acknowledged=acknowledged,
        **_jsonable(body),
    )
    assert resp.status_code == 201, (body, resp.text)
    after = animal_id in await lot(farm_id, festival)
    # Parity: cautioned exactly when the write takes him out of the lot.
    assert bool(cautions) is (before and not after), (body, cautions, before, after)
    assert bool(cautions) is expect_caution, (body, cautions)
    if cautions:
        expected: dict[str, Any] = {"festival": festival.isoformat()}
        if typed_hold:
            expected["hold"] = "typed"
        # medicine-fu-01 (OD-16): the tonics give no antibiotic and no drench.
        expected["medicine"] = "OTHER"
        assert cautions[0]["params"] == expected, body


async def test_m_b12_dose_days_around_the_cut_off_and_the_catch_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    festival = today() - timedelta(days=12)
    patch_calendar(monkeypatch, festival)
    n = 0
    for hold in (0, 16, 28, 56, 116):
        product_id = await _hold_product(client, owner, hold)
        cut_off = festival - timedelta(days=hold)
        days = sorted(
            {
                cut_off - timedelta(days=1),
                cut_off,
                festival - timedelta(days=1),
                festival,
                festival + timedelta(days=6),
                bakrid_catch_up_day(festival),
            }
        )
        for day in days:
            n += 1
            animal_id = await male(client, owner, f"BK-G{n}", festival)
            reaches = hold > 0 and day >= cut_off and day < bakrid_catch_up_day(festival)
            await _lot_parity(
                client,
                owner,
                animal_id,
                festival,
                {"type": "TREATMENT", "date": day, "product_ids": [product_id]},
                expect_caution=reaches,
            )


async def test_m_b12_a_course_across_the_catch_up_is_judged_from_its_first_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    festival = today() - timedelta(days=12)
    patch_calendar(monkeypatch, festival)
    product_id = await _hold_product(client, owner, 16)
    animal_id = await male(client, owner, "BK-C1", festival)
    first = bakrid_catch_up_day(festival) - timedelta(days=1)
    await _lot_parity(
        client,
        owner,
        animal_id,
        festival,
        {"type": "TREATMENT", "date": first, "course_days": 5, "product_ids": [product_id]},
        expect_caution=True,
    )


async def test_m_b12_a_long_hold_is_cautioned_for_the_next_years_lot(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    first = today() + timedelta(days=10)
    second = first + timedelta(days=354)
    patch_calendar(monkeypatch, first, second)
    long_acting = await register_product(
        client, owner, "Long-acting test", route="IM", composition="Long-acting test", longest=365
    )
    assert long_acting["hold"]["days"] == 548
    kid = await male(client, owner, "BK-Y1", first, age_days=190)
    assert kid not in await lot(farm_id, first)
    assert kid in await lot(farm_id, second)
    await _lot_parity(
        client,
        owner,
        kid,
        second,
        {"type": "TREATMENT", "product_ids": [long_acting["id"]]},
        expect_caution=True,
    )


async def test_m_b12_typed_dates_above_and_below_the_rule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    festival = today() - timedelta(days=12)
    patch_calendar(monkeypatch, festival)
    short = await _hold_product(client, owner, 16)
    long = await _hold_product(client, owner, 56)
    # The rule alone ends before Bakrid; the typed date reaches it.
    raised = await male(client, owner, "BK-T1", festival)
    day = festival - timedelta(days=30)
    await _lot_parity(
        client,
        owner,
        raised,
        festival,
        {
            "type": "TREATMENT",
            "date": day,
            "product_ids": [short],
            "withdrawal_until": festival + timedelta(days=5),
        },
        expect_caution=True,
        typed_hold=True,
    )
    # The rule reaches Bakrid, a typed date raises it further: no 'typed'.
    higher = await male(client, owner, "BK-T2", festival)
    day = festival - timedelta(days=40)
    await _lot_parity(
        client,
        owner,
        higher,
        festival,
        {
            "type": "TREATMENT",
            "date": day,
            "product_ids": [long],
            "withdrawal_until": festival + timedelta(days=30),
        },
        expect_caution=True,
    )
    # Lowered below Bakrid on the vet's authority: no caution, he stays.
    lowered = await male(client, owner, "BK-T3", festival)
    await _lot_parity(
        client,
        owner,
        lowered,
        festival,
        {
            "type": "TREATMENT",
            "date": day,
            "product_ids": [long],
            "withdrawal_until": festival - timedelta(days=1),
            "withdrawal_authority": "Dr Rao, Rx 9",
        },
        expect_caution=False,
    )


# ---------------------------------------------------------------------------
# M-B13, M-B31: the statements the caution reads
# ---------------------------------------------------------------------------
def _reads(statements: Sequence[str]) -> int:
    return sum(1 for statement in statements if statement.lstrip().upper().startswith("SELECT"))


async def _counted(
    client: httpx.AsyncClient, path: str, body: dict[str, Any], owner: dict[str, str]
) -> tuple[httpx.Response, int]:
    statements: list[str] = []

    def count(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        statements.append(statement)

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", count)
    try:
        resp = await client.post(path, json=_jsonable(body), headers=owner)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    return resp, _reads(statements)


async def test_m_b13_a_vaccine_without_a_hold_reads_no_lot(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=20)
    patch_calendar(monkeypatch, festival)
    nil = await register_product(
        client, owner, "Nil PPR vaccine", kind="VACCINE", route="SC", goat=0, nil=True
    )
    buck = await male(client, owner, "BK-Z1", festival)
    # herd-round-deferrals-and-spacing re-baseline: the goat outside the lot is
    # a young male (under Qurbani age on Bakrid), not a doe: the one deferral
    # rule reads a doe's pregnancy facts, which a male has none of, so only the
    # lot differs between the two records.
    young = await male(client, owner, "BK-Z2", festival, age_days=200)
    counts: list[int] = []
    for animal_id in (buck, young):
        # herd-round-deferrals-and-spacing re-baseline: the one deferral rule
        # leaves the Bakrid-lot buck out of every vaccine in the 28 days before
        # Bakrid; both records name their goat as given anyway, so they read
        # the same.
        body = {
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "disease_target": "PPR",
            "product_ids": [nil["id"]],
            "vaccine_deferral_given_ids": [animal_id],
        }
        resp, reads = await _counted(client, "/api/health/events", body, owner)
        assert resp.status_code == 201, resp.text
        assert resp.json()[0]["medicine_cautions"] == []
        counts.append(reads)
    assert counts[0] == counts[1]


async def test_m_b31_the_checks_reads_do_not_grow_with_the_pen_near_bakrid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=20)
    patch_calendar(monkeypatch, festival)
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    clo = await register_product(client, owner, "Closantel 5%", ingredients=[("closantel", 50)])
    ids = [await male(client, owner, f"BK-Q{n}", festival) for n in range(12)]
    counts: list[int] = []
    for pen in (ids[:2], ids):
        resp, reads = await _counted(
            client,
            CHECK,
            {
                "type": "DEWORMING",
                "scope": "bucket",
                "animal_ids": pen,
                "product_ids": [fen["id"], clo["id"]],
            },
            owner,
        )
        assert resp.status_code == 200, resp.text
        assert {caution["animal_id"] for caution in bakrid_cautions(resp)} == set(pen)
        counts.append(reads)
    assert counts[0] == counts[1]
