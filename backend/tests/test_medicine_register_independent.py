"""medicine-register: the independent tester's cases (verification round 1).

Each test is built from the register rows the cluster covers (CAL-BAKRID A-D,
CAL-DEWORMING, LITTER-CHECKS, Q18, H07-VALUES, CAL-ECTOPARASITE, Q14) and the
approved plan's requirements and invariants (R1-R33, I1-I17), aimed at what
the implementer's own tests leave out: the Bakrid lot caution on records whose
drug the reference cannot name, an archived vaccine's label hold, a
no-medicine treatment filed under the anti-coccidial programme, the set
tracking of picked products (T23), a review gone stale under the locks (T30),
per-goat holds at the sale fence, seller doses in the closantel count, the
dose day's bounds, tenancy and the products listed on every read (T75).

The Bakrid calendar is patched (simulation/market.BAKRID_DATES_BY_YEAR) so the
festival falls a known number of days from the real today: records cannot be
dated in the future.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select, text
from sqlalchemy.engine import Connection

from app.db import get_engine, get_sessionmaker
from app.models import Animal, BreedingRecord
from app.services.bakrid_guard import qurbani_cohort
from app.utils import add_months, today

from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import deferred_refusal
from .medicine_register_helpers import (
    days_ago,
    make_goat,
    reason,
    record,
    register_product,
    sell,
    set_bucket,
    stored,
    weigh,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def patch_bakrid(monkeypatch: pytest.MonkeyPatch, festival: date) -> None:
    monkeypatch.setattr(
        "app.simulation.market.BAKRID_DATES_BY_YEAR",
        {festival.year: ((festival.month, festival.day),)},
    )


async def bakrid_lot(farm_id: int, festival: date) -> set[int]:
    async with get_sessionmaker()() as db:
        return set(
            (
                await db.execute(
                    select(Animal.id).where(Animal.farm_id == farm_id, qurbani_cohort(festival))
                )
            ).scalars()
        )


async def qurbani_male(
    client: httpx.AsyncClient, owner: dict[str, str], tag: str, festival: date
) -> int:
    """A male of Qurbani age on ``festival`` (about 14 months), in MALE_KIDS."""
    made = await make_goat(
        client,
        owner,
        tag,
        sex="M",
        age_days=None,
        date_of_birth=(festival - timedelta(days=420)).isoformat(),
    )
    animal_id: int = made["id"]
    return animal_id


def kinds(resp: httpx.Response) -> list[str]:
    body: dict[str, Any] = resp.json()
    params: dict[str, Any] = body.get("params") or {}
    found: list[str] = list(params.get("kinds") or [])
    return found


async def schedule_row(
    client: httpx.AsyncClient, owner: dict[str, str], animal_id: int, template: str
) -> dict[str, Any]:
    resp = await client.get(f"/api/health/schedule/{animal_id}", headers=owner)
    assert resp.status_code == 200, resp.text
    rows: list[dict[str, Any]] = resp.json()["rows"]
    (row,) = [row for row in rows if row["template_name"] == template]
    return row


# ---------------------------------------------------------------------------
# CAL-BAKRID A (R11, I7, I8): a record whose withdrawal still runs on Bakrid
# day carries an acknowledgeable BAKRID_WITHDRAWAL caution for a male of the
# lot, whatever the drug is -- not only when the reference can name it. The
# lot clause (withdrawal_clear_on) drops him for any live hold, so a record
# that is not cautioned drops him from the Bakrid lot without a word.
# ---------------------------------------------------------------------------


async def test_bakrid_caution_reaches_a_treatment_naming_no_drug(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=20)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, "IND-BK-U", festival)
    assert male in await bakrid_lot(farm_id, festival)
    # An unnamed treatment holds 28 days (R6 UNNAMED), past Bakrid in 20.
    resp = await record(client, owner, expect=None, animal_id=male, type="TREATMENT")
    if resp.status_code == 201:
        (event,) = resp.json()
        assert event["withdrawal_until"] == (today() + timedelta(days=28)).isoformat()
        # Saved with no caution, and the male silently left the lot.
        assert male not in await bakrid_lot(farm_id, festival)
    assert resp.status_code == 409, resp.text
    assert reason(resp) == "MEDICINE_CAUTION"
    assert kinds(resp) == ["BAKRID_WITHDRAWAL"]


async def test_bakrid_caution_reaches_a_typed_name_the_reference_cannot_read(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=20)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, "IND-BK-T", festival)
    # "Intacef" (ceftriaxone) is not in the reference: UNREGISTERED 28 days.
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=male,
        type="TREATMENT",
        product_name="Intacef 1 g",
        route="IM",
    )
    if resp.status_code == 201:
        assert resp.json()[0]["withdrawal_rule"] == "UNREGISTERED"
        assert male not in await bakrid_lot(farm_id, festival)
    assert resp.status_code == 409, resp.text
    assert kinds(resp) == ["BAKRID_WITHDRAWAL"]


async def test_bakrid_caution_reaches_a_registered_product_of_unlisted_ingredients(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=20)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, "IND-BK-R", festival)
    # Registered from its label: rifampicin is no reference substance, so no
    # ingredient is ticked; the label gives cattle 30 days, none for goats:
    # the off-label term, 45 days. (medicine-fu-01: ceftriaxone is now read
    # as a cephalosporin; rifampicin stays unrecognised.)
    product = await register_product(
        client,
        owner,
        "Rifampicin 300 mg vial",
        route="IM",
        composition="Rifampicin 300 mg",
        longest=30,
    )
    assert product["hold"]["days"] == 45
    resp = await record(
        client, owner, expect=None, animal_id=male, type="TREATMENT", product_ids=[product["id"]]
    )
    assert resp.status_code == 409, resp.text
    assert kinds(resp) == ["BAKRID_WITHDRAWAL"]


async def test_bakrid_caution_reaches_a_label_held_vaccine(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=15)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, "IND-BK-V", festival)
    # A vaccine whose label holds goats 21 days (R9: held by its label).
    vaccine = await register_product(
        client, owner, "Oil HS vaccine", kind="VACCINE", route="SC", goat=21, longest=21
    )
    # herd-round-deferrals-and-spacing re-baseline: the one deferral rule
    # leaves a Bakrid-lot male out of every vaccine in the 28 days before
    # Bakrid (BAKRID_VACCINE); a dose given anyway is named, and the caution
    # still applies to it.
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=male,
        type="VACCINE",
        product_ids=[vaccine["id"]],
        vaccine_deferral_given_ids=[male],
    )
    if resp.status_code == 201:
        assert resp.json()[0]["withdrawal_until"] == (today() + timedelta(days=21)).isoformat()
        assert male not in await bakrid_lot(farm_id, festival)
    assert resp.status_code == 409, resp.text
    assert kinds(resp) == ["BAKRID_WITHDRAWAL"]


async def test_bakrid_caution_check_matches_the_write_for_a_drug_it_cannot_name(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R22: the medicine check returns the cautions the write would apply."""
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=20)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, "IND-BK-C", festival)
    check = await client.post(
        "/api/health/events/medicine-check",
        json={"type": "TREATMENT", "animal_ids": [male], "product_name": "Intacef 1 g"},
        headers=owner,
    )
    assert check.status_code == 200, check.text
    assert check.json()["effective_until"] == (today() + timedelta(days=28)).isoformat()
    assert [c["kind"] for c in check.json()["cautions"]] == ["BAKRID_WITHDRAWAL"]


async def test_bakrid_caution_names_only_the_lot_for_a_drug_it_cannot_name(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The neighbours: a female, a kept sire, a male too young for this Bakrid
    and a short hold that ends before Bakrid raise no caution."""
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=40)
    patch_bakrid(monkeypatch, festival)
    doe = await make_goat(client, owner, "IND-BK-F", age_days=500)
    young = await make_goat(
        client,
        owner,
        "IND-BK-Y",
        sex="M",
        age_days=None,
        date_of_birth=(festival - timedelta(days=300)).isoformat(),
    )
    for animal_id in (doe["id"], young["id"]):
        resp = await record(client, owner, expect=None, animal_id=animal_id, type="TREATMENT")
        assert resp.status_code == 201, resp.text
    male = await qurbani_male(client, owner, "IND-BK-S", festival)
    # 28 days from today end before Bakrid in 40: he stays in the lot.
    short = await record(client, owner, expect=None, animal_id=male, type="TREATMENT")
    assert short.status_code == 201, short.text
    assert male in await bakrid_lot(int(owner["X-Farm-Id"]), festival)


# ---------------------------------------------------------------------------
# R3/R6/R9: a typed name equal only to archived products' names takes their
# hold ("of the type's kind"): an archived label-held vaccine's name keeps its
# label's withdrawal, as an archived medicine's does.
# ---------------------------------------------------------------------------


async def test_an_archived_vaccines_name_keeps_its_label_hold(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "IND-AV", age_days=400)
    vaccine = await register_product(
        client, owner, "Oil HS vaccine", kind="VACCINE", route="SC", goat=21, longest=21
    )
    archived = await client.post(f"/api/health/medicines/{vaccine['id']}/archive", headers=owner)
    assert archived.status_code == 200, archived.text
    d = days_ago(2)
    check = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "VACCINE",
            "date": d.isoformat(),
            "animal_ids": [goat["id"]],
            "product_name": "oil hs vaccine",
        },
        headers=owner,
    )
    assert check.status_code == 200, check.text
    assert [p["id"] for p in check.json()["archived_matches"]] == [vaccine["id"]]
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="VACCINE",
            date=d,
            product_name="oil hs vaccine",
            disease_target="HS",
        )
    ).json()
    assert event["products"] == []
    assert event["withdrawal_until"] == (d + timedelta(days=21)).isoformat()


async def test_an_archived_medicines_name_keeps_its_label_hold(client: httpx.AsyncClient) -> None:
    """The dosing twin of the archived vaccine (T20's rule), for contrast."""
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "IND-AM", age_days=400)
    product = await register_product(
        client, owner, "Oxy LA", route="IM", ingredients=[("oxytetracycline", 200)], goat=35
    )
    await client.post(f"/api/health/medicines/{product['id']}/archive", headers=owner)
    d = days_ago(2)
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="TREATMENT",
            date=d,
            product_name="OXY la",
            # medicine-fu-01: an antibiotic names the vet and the prescription.
            vet_name="Dr. Rao",
            prescription_ref="RX-1",
        )
    ).json()
    assert event["products"] == []
    assert event["withdrawal_until"] == (d + timedelta(days=35)).isoformat()
    assert event["substances"] == ["oxytetracycline"]


# ---------------------------------------------------------------------------
# I17 / R6 / LITTER-CHECKS: a record linked to the anti-coccidial programme is
# a coccidiosis treatment. "No medicine was given" cannot also file it as the
# programme's dose: either the record is refused, or it holds 116 days with
# the T heap and never counts as the drench on the kid's schedule.
# ---------------------------------------------------------------------------


async def test_a_no_medicine_treatment_is_never_the_anti_coccidial_dose(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    kid = await make_goat(client, owner, "IND-CC", bucket="FEMALE_KIDS", age_days=40)
    before = await schedule_row(client, owner, kid["id"], "Anti-coccidial drench")
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=kid["id"],
        type="TREATMENT",
        schedule_template_name="Anti-coccidial drench",
        disease_target="Coccidiosis",
        no_medicine_given=True,
    )
    if resp.status_code == 201:
        (event,) = resp.json()
        after = await schedule_row(client, owner, kid["id"], "Anti-coccidial drench")
        # Filed as the programme's dose with no medicine, it must neither
        # count as the drench nor escape the coccidiostat's hold.
        assert after["last_done"] == before["last_done"], after
        assert event["withdrawal_until"] is not None, event
    else:
        assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# T23 (R3): unlinked pen sets given registered products are tracked by their
# canonical name, whatever order the products were picked in: the hfu-10
# same-day repeat and the health-fu-02 recent-dose refusals both match it.
# ---------------------------------------------------------------------------


async def test_t23_pen_sets_of_picked_products_refuse_repeats_by_canonical_name(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30)])
    goats = sorted([(await make_goat(client, owner, f"IND-23-{n}"))["id"] for n in range(3)])
    d = days_ago(3)
    first = await record(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=goats[:1],
        type="DEWORMING",
        date=d,
        product_ids=[fen["id"], lev["id"]],
    )
    assert first.status_code == 201
    # The review drops the recorded goat, the products picked in another order.
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "repeat_check": {
                "type": "DEWORMING",
                "date": d.isoformat(),
                "product_ids": [lev["id"], fen["id"]],
            },
            "allow_partial": True,
        },
        headers=owner,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["target_animal_ids"] == goats[1:]
    assert preview.json()["already_recorded_count"] == 1
    # The same day again with the recorded goat: the stale review is refused.
    repeat = await record(
        client,
        owner,
        expect=None,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=goats,
        type="DEWORMING",
        date=d,
        product_ids=[lev["id"], fen["id"]],
    )
    assert repeat.status_code == 409, repeat.text
    # A day later the same products are a recent dose (health-fu-02).
    recent = await record(
        client,
        owner,
        expect=None,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=goats,
        type="DEWORMING",
        date=d + timedelta(days=1),
        product_ids=[lev["id"], fen["id"]],
    )
    assert recent.status_code == 409, recent.text
    # The typed canonical name is the same set (a crew typing it by hand).
    typed = await record(
        client,
        owner,
        expect=None,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=goats,
        type="DEWORMING",
        date=d,
        product_name="fenbendazole 2.5% + levamisole 3%",
    )
    assert typed.status_code == 409, typed.text
    assert len(await stored(goats[0])) == 1


# ---------------------------------------------------------------------------
# T30 (R20, I8, I14): the cautions are read under the animal locks. A review
# whose check showed no caution goes stale when another record for one of its
# goats commits first; the pen write is then refused naming that goat.
# ---------------------------------------------------------------------------


async def test_t30_a_stale_review_is_cautioned_under_the_locks(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goats = sorted([(await make_goat(client, owner, f"IND-30-{n}"))["id"] for n in range(3)])
    clos = await register_product(client, owner, "Closantel 5%", ingredients=[("closantel", 50)])
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    body: dict[str, Any] = {
        "type": "DEWORMING",
        "scope": "bucket",
        "animal_ids": goats,
        "product_ids": [fen["id"], clos["id"]],
    }
    clean = await client.post("/api/health/events/medicine-check", json=body, headers=owner)
    assert clean.status_code == 200, clean.text
    assert clean.json()["cautions"] == []
    # Another crew member doses goat X with closantel and saves first.
    x = goats[1]
    await record(
        client, owner, animal_id=x, type="DEWORMING", date=days_ago(5), product_name="Closantel"
    )
    stale = await record(
        client,
        owner,
        expect=None,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=goats,
        type="DEWORMING",
        product_ids=[fen["id"], clos["id"]],
    )
    assert stale.status_code == 409, stale.text
    assert reason(stale) == "MEDICINE_CAUTION"
    assert stale.json()["params"]["tags"] == ["IND-30-1"]
    assert kinds(stale) == ["SALICYLANILIDE_REPEAT"]
    # Nothing was written for any goat of the refused set.
    assert [len(await stored(goat)) for goat in goats] == [0, 1, 0]
    # Left out of closantel for her, the pen saves; her row holds 16 days.
    saved = await record(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=goats,
        type="DEWORMING",
        product_ids=[fen["id"], clos["id"]],
        omitted_products=[{"animal_id": x, "product_id": clos["id"]}],
    )
    rows = {event["animal_id"]: event for event in saved.json()}
    assert rows[x]["substances"] == ["fenbendazole"]
    assert rows[x]["withdrawal_until"] == (today() + timedelta(days=16)).isoformat()
    assert rows[x]["medicine_cautions"] == []
    for other in (goats[0], goats[2]):
        assert rows[other]["withdrawal_until"] == (today() + timedelta(days=56)).isoformat()


# ---------------------------------------------------------------------------
# R29/I15/I6: each goat's hold comes only from what she got, and the sale
# fence reads each row's own date.
# ---------------------------------------------------------------------------


async def test_a_goat_left_out_of_closantel_is_sold_on_her_own_hold(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goats = sorted(
        [(await make_goat(client, owner, f"IND-SF-{n}", age_days=500))["id"] for n in range(2)]
    )
    clos = await register_product(client, owner, "Closantel 5%", ingredients=[("closantel", 50)])
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    d = days_ago(20)
    await record(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=goats,
        type="DEWORMING",
        date=d,
        product_ids=[clos["id"], fen["id"]],
        omitted_products=[{"animal_id": goats[0], "product_id": clos["id"]}],
    )
    # Her fenbendazole's 16 days ended four days ago; the others' closantel
    # holds them to d + 56.
    left_out = await sell(client, owner, goats[0], today())
    assert left_out.status_code == 200, left_out.text
    held = await sell(client, owner, goats[1], today())
    assert held.status_code == 409, held.text
    check = await client.get(f"/api/animals/{goats[1]}/sale-check", headers=owner)
    assert check.json()["withdrawal_until"] == (d + timedelta(days=56)).isoformat()


async def test_a_typed_date_between_the_rows_rules_needs_the_vets_authority(
    client: httpx.AsyncClient,
) -> None:
    """R7: a typed date earlier than ANY written row's rule needs authority;
    the refusal names the latest row's rule."""
    owner = await owner_with_farm(client)
    goats = sorted([(await make_goat(client, owner, f"IND-TB-{n}"))["id"] for n in range(2)])
    clos = await register_product(client, owner, "Closantel 5%", ingredients=[("closantel", 50)])
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    d = days_ago(1)
    body: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "expected_animal_ids": goats,
        "type": "DEWORMING",
        "date": d,
        "product_ids": [clos["id"], fen["id"]],
        "omitted_products": [{"animal_id": goats[0], "product_id": clos["id"]}],
        "withdrawal_until": d + timedelta(days=30),
    }
    low = await record(client, owner, expect=422, **body)
    assert reason(low) == "WITHDRAWAL_BELOW_RULE"
    assert low.json()["params"] == {"until": (d + timedelta(days=56)).isoformat()}
    assert [len(await stored(goat)) for goat in goats] == [0, 0]
    ok = await record(client, owner, **body, withdrawal_authority="Dr Rao, Rx 31")
    for event in ok.json():
        assert event["withdrawal_until"] == (d + timedelta(days=30)).isoformat()
        assert event["withdrawal_authority"] == "Dr Rao, Rx 31"
    by_goat = {event["animal_id"]: event for event in ok.json()}
    assert by_goat[goats[0]]["withdrawal_rule_until"] == (d + timedelta(days=16)).isoformat()
    assert by_goat[goats[1]]["withdrawal_rule_until"] == (d + timedelta(days=56)).isoformat()


# ---------------------------------------------------------------------------
# R15: a seller's closantel counts toward the 3-a-year limit.
# ---------------------------------------------------------------------------


async def test_a_sellers_closantel_counts_toward_the_yearly_limit(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    purchase = days_ago(250)
    goat = await make_goat(client, owner, "IND-CY", purchase_date=purchase.isoformat())
    await record(
        client,
        owner,
        animal_id=goat["id"],
        type="DEWORMING",
        date=purchase - timedelta(days=60),
        product_name="Closantel",
        given_before_purchase=True,
    )
    for offset in (200, 100):
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="DEWORMING",
            date=days_ago(offset),
            product_name="Closantel",
        )
    # A fourth closantel in 365 days: the seller's 310 days ago counts.
    fourth = await record(
        client, owner, expect=409, animal_id=goat["id"], type="DEWORMING", product_name="Closantel"
    )
    assert kinds(fourth) == ["CLOSANTEL_YEARLY_LIMIT"]
    assert fourth.json()["params"]["tags"] == ["IND-CY"]


# ---------------------------------------------------------------------------
# R31: the dose day's bounds, after the record's date resolves.
# ---------------------------------------------------------------------------


async def test_the_dose_day_must_follow_the_records_resolved_date(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "IND-DD")
    # No date sent: the record is today's, so a dose day of today is refused.
    same = await record(
        client,
        owner,
        expect=None,
        animal_id=goat["id"],
        type="DEWORMING",
        product_name="Fenbendazole",
        dosed_on=today(),
    )
    assert same.status_code == 422, same.text
    tomorrow = await record(
        client,
        owner,
        expect=None,
        animal_id=goat["id"],
        type="DEWORMING",
        date=days_ago(1),
        product_name="Fenbendazole",
        dosed_on=today() + timedelta(days=1),
    )
    assert tomorrow.status_code == 422, tomorrow.text
    exam = await record(
        client,
        owner,
        expect=None,
        animal_id=goat["id"],
        type="FECAL_EXAM",
        date=days_ago(2),
        dosed_on=today(),
    )
    assert exam.status_code == 422, exam.text
    assert await stored(goat["id"]) == []
    # A dose day within the bounds is stored and the hold counts from it.
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="DEWORMING",
            date=days_ago(6),
            product_name="Fenbendazole",
            dosed_on=today(),
        )
    ).json()
    assert event["dosed_on"] == today().isoformat()
    assert event["withdrawal_until"] == (today() + timedelta(days=28)).isoformat()


# ---------------------------------------------------------------------------
# Tenancy and permissions (R1, R22).
# ---------------------------------------------------------------------------


async def test_the_medicine_check_reads_nothing_of_another_farm(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Other")
    theirs = await make_goat(client, other, "THEIRS")
    await record(client, other, animal_id=theirs["id"], type="DEWORMING", product_name="Closantel")
    their_product = await register_product(
        client, other, "Closantel 5%", ingredients=[("closantel", 50)]
    )
    # Their goat is not ours: no caution, no dose, no row for it.
    check = await client.post(
        "/api/health/events/medicine-check",
        json={"type": "DEWORMING", "animal_ids": [theirs["id"]], "product_name": "Closantel"},
        headers=owner,
    )
    assert check.status_code == 200, check.text
    assert check.json()["cautions"] == [] and check.json()["doses"] == []
    assert check.json()["rows"] == []
    # Their product cannot be picked, checked or archived from our farm.
    picked = await client.post(
        "/api/health/events/medicine-check",
        json={"type": "DEWORMING", "animal_ids": [], "product_ids": [their_product["id"]]},
        headers=owner,
    )
    assert picked.status_code == 422, picked.text
    archive = await client.post(
        f"/api/health/medicines/{their_product['id']}/archive", headers=owner
    )
    assert archive.status_code == 404, archive.text
    listed = await client.get("/api/health/medicines?include_archived=true", headers=owner)
    assert listed.json()["products"] == []
    sale = await client.get(f"/api/animals/{theirs['id']}/sale-check", headers=owner)
    assert sale.status_code == 404, sale.text


# ---------------------------------------------------------------------------
# T75 (R3, I9): every read of a record lists its products, given or left out.
# ---------------------------------------------------------------------------


async def test_t75_the_products_are_listed_on_the_profile_and_the_void(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goats = sorted([(await make_goat(client, owner, f"IND-75-{n}"))["id"] for n in range(2)])
    clos = await register_product(client, owner, "Closantel 5%", ingredients=[("closantel", 50)])
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    saved = await record(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=goats,
        type="DEWORMING",
        date=days_ago(1),
        product_ids=[fen["id"], clos["id"]],
        omitted_products=[{"animal_id": goats[0], "product_id": clos["id"]}],
    )
    by_goat = {event["animal_id"]: event for event in saved.json()}
    # medicine-fu-01: each link carries its dose basis (none here: the goats
    # have no weight, and the left-out goat got no closantel).
    no_dose = dict.fromkeys(
        (
            "dose_weight_kg",
            "dose_weight_on",
            "dose_band_kg",
            "dose_mg_per_kg",
            "dose_mg",
            "dose_ml",
            "dose_dilute",
        )
    )
    expected = [
        {
            "product_id": clos["id"],
            "name": "Closantel 5%",
            "position": 1,
            "given": False,
            **no_dose,
        },
        {
            "product_id": fen["id"],
            "name": "Fenbendazole 2.5%",
            "position": 2,
            "given": True,
            **no_dose,
        },
    ]
    assert by_goat[goats[0]]["products"] == expected
    profile = await client.get(f"/api/animals/{goats[0]}", headers=owner)
    assert profile.status_code == 200, profile.text
    assert profile.json()["health_events"][0]["products"] == expected
    voided = await client.post(
        f"/api/health/events/{by_goat[goats[0]]['id']}/void",
        json={"reason": "wrong goat", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert voided.status_code == 200, voided.text
    (out,) = [event for event in voided.json()["voided"] if event["animal_id"] == goats[0]]
    assert out["products"] == expected


# ---------------------------------------------------------------------------
# R8 / I2: a banned drug already given, recorded for a pen, holds every goat
# 730 days, and the sale fence refuses each.
# ---------------------------------------------------------------------------


async def test_a_banned_drug_already_given_to_a_pen_holds_every_goat(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goats = sorted(
        [(await make_goat(client, owner, f"IND-PG-{n}", age_days=500))["id"] for n in range(2)]
    )
    d = days_ago(3)
    body: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "expected_animal_ids": goats,
        "type": "TREATMENT",
        "date": d,
        "product_name": "Metrogyl 400",
    }
    refused = await record(client, owner, expect=422, **body)
    assert reason(refused) == "PROHIBITED_MEDICINE"
    assert refused.json()["params"]["substances"] == ["nitroimidazole"]
    assert [len(await stored(goat)) for goat in goats] == [0, 0]
    saved = await record(client, owner, **body, prohibited_already_given=True)
    for event in saved.json():
        assert event["withdrawal_until"] == (d + timedelta(days=730)).isoformat()
        assert event["withdrawal_rule"] == "PROHIBITED_GIVEN"
        assert event["medicine_cautions"] == ["PROHIBITED_GIVEN"]
        assert event["substances"] == ["nitroimidazole"]
    for goat in goats:
        assert (await sell(client, owner, goat, today())).status_code == 409


# ---------------------------------------------------------------------------
# R10 (CAL-FMD): an FMD dose recorded for a pen is cautioned at each goat's
# meat sale, written first in the sale's notes; the cull path too.
# ---------------------------------------------------------------------------


async def test_an_fmd_dose_given_to_a_pen_is_cautioned_at_each_sale(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goats = sorted(
        [(await make_goat(client, owner, f"IND-FM-{n}", age_days=500))["id"] for n in range(2)]
    )
    d = days_ago(10)
    await record(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=goats,
        type="VACCINE",
        date=d,
        disease_target="FMD",
    )
    for goat in goats:
        check = await client.get(f"/api/animals/{goat}/sale-check", headers=owner)
        assert check.json() == {
            "withdrawal_until": None,
            "fmd_dose_date": d.isoformat(),
            "fmd_caution_until": (d + timedelta(days=60)).isoformat(),
        }
    sold = await sell(client, owner, goats[0], today(), notes="Bodhan trader")
    assert sold.status_code == 200, sold.text
    assert sold.json()["status_notes"] == (
        f"FMD vaccine on {d.isoformat()}: the carcass may show an injection blemish until "
        f"{(d + timedelta(days=60)).isoformat()} — Bodhan trader"
    )
    dead = await client.post(
        f"/api/animals/{goats[1]}/status",
        json={"new_status": "DEAD", "date": today().isoformat(), "cause_of_death": "UNKNOWN"},
        headers=owner,
    )
    if dead.status_code == 200:
        assert not (dead.json()["status_notes"] or "").startswith("FMD vaccine")


# ---------------------------------------------------------------------------
# R24: HealthRepeatCheckIn takes exactly one of product_name and product_ids.
# ---------------------------------------------------------------------------


async def test_a_repeat_check_names_its_product_one_way(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    await make_goat(client, owner, "IND-RC")
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    base: dict[str, Any] = {"scope": "bucket", "bucket": "FOUNDATION", "allow_partial": True}
    for repeat in (
        {"type": "DEWORMING", "date": today().isoformat()},
        {
            "type": "DEWORMING",
            "date": today().isoformat(),
            "product_name": "Fenbendazole 2.5%",
            "product_ids": [fen["id"]],
        },
        {"type": "DEWORMING", "date": today().isoformat(), "product_ids": [fen["id"], fen["id"]]},
    ):
        resp = await client.post(
            "/api/health/events/preview", json={**base, "repeat_check": repeat}, headers=owner
        )
        assert resp.status_code == 422, (repeat, resp.text)
    # An older client's typed name still reviews the set.
    old = await client.post(
        "/api/health/events/preview",
        json={
            **base,
            "repeat_check": {
                "type": "DEWORMING",
                "date": today().isoformat(),
                "product_name": "Fenbendazole 2.5%",
            },
        },
        headers=owner,
    )
    assert old.status_code == 200, old.text
    assert len(old.json()["target_animal_ids"]) == 1


# ---------------------------------------------------------------------------
# R1: the register's own refusals.
# ---------------------------------------------------------------------------


async def test_the_register_refuses_a_brand_alias_left_unticked_and_a_name_twice(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    # Butox is deltamethrin by its brand word: the composition must be ticked.
    unticked = await register_product(
        client,
        owner,
        "Butox Vet",
        route="TOPICAL",
        composition="pour-on 12.5 mg/ml",
        expect=422,
    )
    assert unticked["reason"] == "MEDICINE_CONTENTS_MISMATCH"
    assert unticked["params"] == {"substances": ["deltamethrin"]}
    ticked = await register_product(
        client,
        owner,
        "Butox Vet",
        route="TOPICAL",
        composition="Deltamethrin 12.5 mg/ml",
        ingredients=[("deltamethrin", 12.5)],
    )
    assert ticked["classes"] == ["PYRETHROID"]
    # The same name with other case and spacing is the same product.
    again = await register_product(
        client,
        owner,
        "  butox   VET ",
        route="TOPICAL",
        composition="Deltamethrin 12.5 mg/ml",
        ingredients=[("deltamethrin", 12.5)],
        expect=409,
    )
    assert again
    # A vaccine protects only against seeded VACCINE programmes.
    deworming = await register_product(
        client,
        owner,
        "Odd vaccine",
        kind="VACCINE",
        route="SC",
        programmes=["Deworming"],
        expect=422,
    )
    assert deworming
    # A typed name, any case or spacing, links the active product.
    goat = await make_goat(client, owner, "IND-BT")
    (event,) = (
        await record(
            client, owner, animal_id=goat["id"], type="TREATMENT", product_name="BUTOX  vet"
        )
    ).json()
    assert [p["product_id"] for p in event["products"]] == [ticked["id"]]
    assert event["product_name"] == "Butox Vet"
    assert event["substances"] == ["deltamethrin"]


# ---------------------------------------------------------------------------
# R8 / I13: only a banned drug is refused. The recogniser joins the words of
# a text before it looks for a banned drug's name, so a disease target whose
# words run together into one ("open streptococcal" holds "penstrep", "E.
# coli stinking" holds "colistin") must not refuse a legitimate treatment:
# the refusal tells the crew the drug is banned and offers 'It was already
# given', a 730-day hold, for oxytetracycline.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "target", ["Open streptococcal abscess", "E. coli stinking scours"], ids=["strep", "coli"]
)
async def test_a_disease_target_never_reads_as_a_banned_drug_across_its_words(
    client: httpx.AsyncClient, target: str
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "IND-XW")
    d = days_ago(1)
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=goat["id"],
        type="TREATMENT",
        date=d,
        product_name="Oxytetracycline LA",
        route="IM",
        disease_target=target,
        # medicine-fu-01: an antibiotic names the vet and the prescription.
        vet_name="Dr. Rao",
        prescription_ref="RX-1",
    )
    assert resp.status_code == 201, resp.text
    (event,) = resp.json()
    assert event["substances"] == ["oxytetracycline"]
    assert event["withdrawal_until"] == (d + timedelta(days=28)).isoformat()


# ===========================================================================
# Verification round 2 (the round-1 repair and what it left untested)
# ===========================================================================

CHECK = "/api/health/events/medicine-check"
BAKRID = "BAKRID_WITHDRAWAL"


def _jsonable(body: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value.isoformat() if isinstance(value, date) else value for key, value in body.items()
    }


async def medicine_check(
    client: httpx.AsyncClient, owner: dict[str, str], **body: Any
) -> dict[str, Any]:
    resp = await client.post(CHECK, json=_jsonable(body), headers=owner)
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = resp.json()
    return out


def caution_pairs(check: dict[str, Any]) -> list[tuple[str, int | None]]:
    return [(caution["kind"], caution["animal_id"]) for caution in check["cautions"]]


async def pregnant_since(animal_id: int, farm_id: int, served: date) -> None:
    """An open pregnancy served on ``served`` (an estimated service, as a
    bought-pregnant doe's is recorded)."""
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


# ---------------------------------------------------------------------------
# R20 (a) / P2 step 10 / I20: a Bakrid-lot male on a pen record is answered by
# leaving the long-hold drug out for him (the products-given editor), not
# only by an acknowledgement or a leave-out: his row then holds only what he
# got, raises no caution and he stays in the lot. The check agrees.
# ---------------------------------------------------------------------------


async def test_r2_a_lot_male_left_out_of_the_long_hold_drug_stays_in_the_bakrid_lot(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=40)
    patch_bakrid(monkeypatch, festival)
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    clo = await register_product(client, owner, "Closantel 5%", ingredients=[("closantel", 50)])
    males = sorted([await qurbani_male(client, owner, f"IND2-BO-{n}", festival) for n in range(2)])
    assert set(males) <= await bakrid_lot(farm_id, festival)
    body: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "expected_animal_ids": males,
        "type": "DEWORMING",
        "product_ids": [fen["id"], clo["id"]],
    }
    # Closantel's 56 days run past Bakrid in 40 for both.
    refused = await record(client, owner, expect=409, **body)
    assert kinds(refused) == [BAKRID, BAKRID]
    omit = [{"animal_id": males[0], "product_id": clo["id"]}]
    checked = await medicine_check(
        client,
        owner,
        type="DEWORMING",
        scope="bucket",
        animal_ids=males,
        product_ids=[fen["id"], clo["id"]],
        omitted_products=omit,
    )
    assert caution_pairs(checked) == [(BAKRID, males[1])]
    saved = await record(
        client,
        owner,
        **body,
        omitted_products=omit,
        medicine_cautions_acknowledged=[{"kind": BAKRID, "animal_id": males[1]}],
    )
    rows = {event["animal_id"]: event for event in saved.json()}
    assert rows[males[0]]["substances"] == ["fenbendazole"]
    assert rows[males[0]]["withdrawal_until"] == (today() + timedelta(days=16)).isoformat()
    assert rows[males[0]]["medicine_cautions"] == []
    assert rows[males[1]]["medicine_cautions"] == [BAKRID]
    after = await bakrid_lot(farm_id, festival)
    assert males[0] in after
    assert males[1] not in after


# ---------------------------------------------------------------------------
# I5 / R11: the Bakrid caution counts from the LAST dose day: a registered
# product whose hold ends before Bakrid when given once runs into it as a
# course. The check and the write agree.
# ---------------------------------------------------------------------------


async def test_r2_a_course_carries_a_registered_hold_into_bakrid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=30)
    patch_bakrid(monkeypatch, festival)
    oxy = await register_product(
        client, owner, "Oxy LA 20%", route="IM", ingredients=[("oxytetracycline", 200)], goat=28
    )
    male = await qurbani_male(client, owner, "IND2-CO", festival)
    once = await medicine_check(
        client, owner, type="TREATMENT", animal_ids=[male], product_ids=[oxy["id"]]
    )
    assert once["effective_until"] == (today() + timedelta(days=28)).isoformat()
    assert once["cautions"] == []
    course = await medicine_check(
        client, owner, type="TREATMENT", animal_ids=[male], product_ids=[oxy["id"]], course_days=3
    )
    assert course["effective_until"] == (today() + timedelta(days=30)).isoformat()
    assert caution_pairs(course) == [(BAKRID, male)]
    refused = await record(
        client,
        owner,
        expect=409,
        animal_id=male,
        type="TREATMENT",
        product_ids=[oxy["id"]],
        course_days=3,
    )
    assert kinds(refused) == [BAKRID]
    (event,) = (
        await record(
            client,
            owner,
            animal_id=male,
            type="TREATMENT",
            product_ids=[oxy["id"]],
            course_days=3,
            medicine_cautions_acknowledged=[{"kind": BAKRID, "animal_id": male}],
            # medicine-fu-01: an antibiotic names the vet and the prescription.
            vet_name="Dr. Rao",
            prescription_ref="RX-1",
        )
    ).json()
    assert event["withdrawal_until"] == (today() + timedelta(days=30)).isoformat()
    assert event["course_days"] == 3
    assert male not in await bakrid_lot(farm_id, festival)


# ---------------------------------------------------------------------------
# R31 / I24: a backdated vaccination's dose day matters exactly when a
# medicine fact counts from it (the FMD carcass-blemish caution, a label
# hold), and moves the caution's last day; a vaccine with neither has none.
# ---------------------------------------------------------------------------


async def test_r2_a_backdated_vaccinations_dose_day_matters_only_for_a_fact_it_moves(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "IND2-VD", age_days=500))["id"]
    d = days_ago(3)
    fmd = await medicine_check(
        client, owner, type="VACCINE", date=d, animal_ids=[goat], disease_target="FMD"
    )
    assert fmd["dose_day_matters"] is True
    assert fmd["fmd_blemish_caution_until"] == (d + timedelta(days=60)).isoformat()
    today_dose = await medicine_check(
        client,
        owner,
        type="VACCINE",
        date=d,
        dosed_on=today(),
        animal_ids=[goat],
        disease_target="FMD",
    )
    assert today_dose["fmd_blemish_caution_until"] == (today() + timedelta(days=60)).isoformat()
    ppr = await medicine_check(
        client, owner, type="VACCINE", date=d, animal_ids=[goat], disease_target="PPR"
    )
    assert ppr["dose_day_matters"] is False
    held = await register_product(
        client, owner, "Oil HS vaccine", kind="VACCINE", route="SC", goat=21, longest=21
    )
    labelled = await medicine_check(
        client, owner, type="VACCINE", date=d, animal_ids=[goat], product_ids=[held["id"]]
    )
    assert labelled["dose_day_matters"] is True
    assert labelled["effective_until"] == (d + timedelta(days=21)).isoformat()


# ---------------------------------------------------------------------------
# Q14 / R17: no levamisole from gestation day 100. A drench recorded under an
# earlier set's date but given today (dosed_on) is judged on the day it was
# given; so is a course whose later doses fall on day 100 or after.
# ---------------------------------------------------------------------------


async def test_r2_levamisole_is_judged_on_the_day_it_was_given(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = (await make_goat(client, owner, "IND2-LV", age_days=700))["id"]
    await set_bucket(doe, "PREGNANCY_EARLY")
    # Day 102 today: day 96 on the set's date six days ago.
    await pregnant_since(doe, farm_id, today() - timedelta(days=102))
    d = days_ago(6)
    on_record_date = await medicine_check(
        client, owner, type="DEWORMING", date=d, animal_ids=[doe], product_name="Levamisole"
    )
    assert on_record_date["cautions"] == []
    given_today = await medicine_check(
        client,
        owner,
        type="DEWORMING",
        date=d,
        dosed_on=today(),
        animal_ids=[doe],
        product_name="Levamisole",
    )
    assert caution_pairs(given_today) == [("LEVAMISOLE_LATE_PREGNANCY", doe)]
    refused = await record(
        client,
        owner,
        expect=409,
        animal_id=doe,
        type="DEWORMING",
        date=d,
        dosed_on=today(),
        product_name="Levamisole",
    )
    assert kinds(refused) == ["LEVAMISOLE_LATE_PREGNANCY"]


# ---------------------------------------------------------------------------
# R8 / register CAL-BAKRID C: the register refuses ANY product containing a
# nitrofuran, a nitroimidazole or a glycopeptide (FSSAI 2024 bans the three
# classes; the register names members only as examples: "nitroimidazoles
# (e.g. metronidazole, tinidazole)"), and the plan reads it as "class
# members the register does not name are refused". A generic member outside
# the alias list is a banned drug all the same: recorded by its generic name
# (a label's composition line) or registered from that line, it must be
# refused, not saved with a 28-day hold the goat can be sold after.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "banned"),
    [
        # A 5-nitroimidazole marketed in India (Satrogyl).
        ("Satranidazole 300 mg", "nitroimidazole"),
        # A veterinary 5-nitroimidazole (pigeon trichomoniasis tablets).
        ("Carnidazole 10 mg", "nitroimidazole"),
        # A nitrofuran antidiarrhoeal.
        ("Nifuroxazide 200 mg", "nitrofuran"),
        # Nitrofurazone's INN, as some ointment labels print it.
        ("Nitrofural 0.2% ointment", "nitrofuran"),
        # A lipoglycopeptide.
        ("Telavancin injection", "glycopeptide"),
    ],
    ids=["satranidazole", "carnidazole", "nifuroxazide", "nitrofural", "telavancin"],
)
async def test_r2_every_member_of_a_banned_class_is_refused(
    client: httpx.AsyncClient, name: str, banned: str
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "IND2-BC", age_days=500))["id"]
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=goat,
        type="TREATMENT",
        product_name=name,
        route="ORAL",
    )
    # Saved as an ordinary drug, the goat could be sold once its
    # withdrawal_until passes (28 days, UNREGISTERED).
    assert resp.status_code == 422, f"{name} was saved as a permitted drug: {resp.text}"
    assert reason(resp) == "PROHIBITED_MEDICINE"
    assert resp.json()["params"]["substances"] == [banned]
    assert await stored(goat) == []
    # Registered from the same composition line, it is refused too.
    product = await register_product(client, owner, "Pack " + name, composition=name, expect=422)
    assert product["reason"] == "PROHIBITED_MEDICINE"


# ---------------------------------------------------------------------------
# Plan RECORDING PATHS (herd worm-check round, linked pen record) and Q14 /
# Q18: a doe marked on the round's pen (levamisole from gestation day 100)
# is answered by 'Gave the rest, left levamisole out': she stays on the
# round's record, is credited for the round with what she got, and her row
# holds only the fenbendazole she was given.
# ---------------------------------------------------------------------------


async def test_r2_a_round_doe_left_out_of_levamisole_is_credited_for_the_round(
    client: httpx.AsyncClient,
) -> None:
    from .test_health_fu_03_independent import herd_round, round_rows

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    late = (await make_goat(client, owner, "IND2-RD-L", age_days=700))["id"]
    other = (await make_goat(client, owner, "IND2-RD-O", age_days=700))["id"]
    await pregnant_since(late, farm_id, today() - timedelta(days=105))
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30)])
    round_id = await herd_round(farm_id, "Deworming round (test)", "DEWORMING", today())
    reviewed = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "round_component": "Deworming",
            "allow_partial": True,
        },
        headers=owner,
    )
    assert reviewed.status_code == 200, reviewed.text
    pen = sorted(reviewed.json()["target_animal_ids"])
    assert pen == sorted([late, other])
    body: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "expected_animal_ids": pen,
        "type": "DEWORMING",
        "disease_target": "Deworming",
        "schedule_template_name": "Deworming",
        "task_id": round_id,
        "product_ids": [fen["id"], lev["id"]],
    }
    refused = await record(client, owner, expect=409, **body)
    assert kinds(refused) == ["LEVAMISOLE_LATE_PREGNANCY"]
    assert refused.json()["params"]["tags"] == ["IND2-RD-L"]
    saved = await record(
        client,
        owner,
        **body,
        omitted_products=[{"animal_id": late, "product_id": lev["id"]}],
    )
    rows = {event["animal_id"]: event for event in saved.json()}
    assert rows[late]["substances"] == ["fenbendazole"]
    assert rows[late]["medicine_cautions"] == []
    assert rows[late]["withdrawal_until"] == (today() + timedelta(days=16)).isoformat()
    assert {p["product_id"]: p["given"] for p in rows[late]["products"]} == {
        fen["id"]: True,
        lev["id"]: False,
    }
    assert rows[other]["substances"] == ["fenbendazole", "levamisole"]
    targets = await round_rows(client, owner, round_id)
    assert targets[late]["covered_components"] == ["Deworming"]
    assert targets[other]["covered_components"] == ["Deworming"]


# ===========================================================================
# Verification round 3 (the whole change again, and the round-2 repair)
# ===========================================================================


async def course_answer(
    client: httpx.AsyncClient, owner: dict[str, str], **body: Any
) -> tuple[int, list[tuple[str, int | None]]]:
    """The medicine check's answer for a course: its status, and the cautions
    it returns (a 422 refusing the course has none)."""
    resp = await client.post(CHECK, json=_jsonable(body), headers=owner)
    assert resp.status_code in (200, 422), resp.text
    if resp.status_code == 422:
        return 422, []
    return 200, caution_pairs(resp.json())


def stopped(resp: httpx.Response, kind: str) -> bool:
    """A course the register forbids is not saved silently: it is cautioned
    (409 naming ``kind``, answered by leaving the drug out or 'Given
    anyway'), or refused outright (422)."""
    return (resp.status_code == 409 and kind in kinds(resp)) or resp.status_code == 422


# ---------------------------------------------------------------------------
# Q14 / R17 / I5: "no levamisole from day 100" holds for every dose a record
# gives. A course is recorded once, on its first day, with 'Days given' (P2
# step 3; the form offers it on every deworming record): a 3-day levamisole
# course started on gestation day 98 gives its last dose on day 100, inside
# the window the register forbids. Every medicine fact counts from the last
# dose day, "never from a course's first day" (I5), and the record is judged
# as the r2 test above judges a dose given today under an earlier date. The
# same three doses recorded day by day are cautioned on the third (the
# control on a twin doe).
# ---------------------------------------------------------------------------


async def test_r3_a_levamisole_course_given_into_gestation_day_100_is_cautioned(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = (await make_goat(client, owner, "IND3-LC", age_days=700))["id"]
    twin = (await make_goat(client, owner, "IND3-LD", age_days=700))["id"]
    for animal_id in (doe, twin):
        await set_bucket(animal_id, "PREGNANCY_EARLY")
    # Gestation day 98 today for the doe: a 2-day course doses days 98 and
    # 99, a 3-day course days 98, 99 and 100. The twin is on day 100 today.
    await pregnant_since(doe, farm_id, today() - timedelta(days=98))
    await pregnant_since(twin, farm_id, today() - timedelta(days=100))
    daily = await record(
        client, owner, expect=None, animal_id=twin, type="DEWORMING", product_name="Levamisole"
    )
    assert daily.status_code == 409 and kinds(daily) == ["LEVAMISOLE_LATE_PREGNANCY"], daily.text
    two_days = await medicine_check(
        client, owner, type="DEWORMING", animal_ids=[doe], product_name="Levamisole", course_days=2
    )
    assert two_days["cautions"] == []
    status, cautions = await course_answer(
        client, owner, type="DEWORMING", animal_ids=[doe], product_name="Levamisole", course_days=3
    )
    assert status == 422 or ("LEVAMISOLE_LATE_PREGNANCY", doe) in cautions, cautions
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=doe,
        type="DEWORMING",
        product_name="Levamisole",
        course_days=3,
    )
    assert stopped(resp, "LEVAMISOLE_LATE_PREGNANCY"), (
        f"a levamisole dose on gestation day 100 saved: {resp.status_code} {resp.text}"
    )
    assert await stored(doe) == []


# ---------------------------------------------------------------------------
# H07-VALUES / R16: no albendazole for a female who is 6 months or older "on
# the dose day". A course's later doses are dose days too: a 5-day course
# begun four days before her sixth month gives its last dose when she is six
# months old. Under 6 months on every dose day (one dose today) she is not
# cautioned.
# ---------------------------------------------------------------------------


async def test_r3_an_albendazole_course_given_past_her_sixth_month_is_cautioned(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    last = today() + timedelta(days=4)
    # Six months old on the course's last day (whole months, as the rule
    # reads them); four days earlier she is not (month-end clamping moves a
    # date by at most three days).
    born = add_months(last, -6)
    assert born > add_months(today(), -6)
    female = (
        await make_goat(
            client,
            owner,
            "IND3-AC",
            age_days=None,
            bucket="FEMALE_KIDS",
            date_of_birth=born.isoformat(),
        )
    )["id"]
    once = await medicine_check(
        client, owner, type="DEWORMING", animal_ids=[female], product_name="Albendazole"
    )
    assert once["cautions"] == []
    status, cautions = await course_answer(
        client,
        owner,
        type="DEWORMING",
        animal_ids=[female],
        product_name="Albendazole",
        course_days=5,
    )
    assert status == 422 or ("ALBENDAZOLE_FEMALE", female) in cautions, cautions
    resp = await record(
        client,
        owner,
        expect=None,
        animal_id=female,
        type="DEWORMING",
        product_name="Albendazole",
        course_days=5,
    )
    assert stopped(resp, "ALBENDAZOLE_FEMALE"), (
        f"albendazole for a female of six months saved: {resp.status_code} {resp.text}"
    )
    assert await stored(female) == []


# ---------------------------------------------------------------------------
# Q18 / R14 / R15: closantel is never within 21 days of another salicylanilide
# dose and is given at most 3 times a goat in any 365 days. A course recorded
# once (P2 step 3, 'Days given') is that many doses, one a day: the same
# doses recorded as daily records are cautioned (the control), so recorded as
# one course they must be too. A 4-day course is four closantel doses in four
# days.
# ---------------------------------------------------------------------------


async def test_r3_a_closantel_course_is_as_many_doses_as_its_days(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    daily = (await make_goat(client, owner, "IND3-CD", sex="M", age_days=500))["id"]
    course = (await make_goat(client, owner, "IND3-CC", sex="M", age_days=500))["id"]
    # The control: closantel yesterday, then again today, as two records.
    await record(
        client, owner, animal_id=daily, type="DEWORMING", product_name="Closantel", date=days_ago(1)
    )
    again = await record(
        client, owner, expect=409, animal_id=daily, type="DEWORMING", product_name="Closantel"
    )
    assert "SALICYLANILIDE_REPEAT" in kinds(again)
    # The same two doses as one 2-day course.
    status, cautions = await course_answer(
        client,
        owner,
        type="DEWORMING",
        animal_ids=[course],
        product_name="Closantel",
        course_days=2,
    )
    assert status == 422 or ("SALICYLANILIDE_REPEAT", course) in cautions, cautions
    four = await record(
        client,
        owner,
        expect=None,
        animal_id=course,
        type="DEWORMING",
        product_name="Closantel",
        course_days=4,
    )
    assert stopped(four, "SALICYLANILIDE_REPEAT"), (
        f"four closantel doses in four days saved: {four.status_code} {four.text}"
    )
    if four.status_code == 409:
        assert "CLOSANTEL_YEARLY_LIMIT" in kinds(four)
    assert await stored(course) == []


# ===========================================================================
# Verification round 4 (the whole change again, and the round-3 repair: a
# course recorded once with 'Days given' is a dose on each of its days)
# ===========================================================================


def caution_triples(check: dict[str, Any]) -> list[tuple[str, int | None, dict[str, Any]]]:
    return [
        (caution["kind"], caution["animal_id"], caution.get("params") or {})
        for caution in check["cautions"]
    ]


# ---------------------------------------------------------------------------
# I5 / R31 / Q14: every medicine fact counts from the last dose day,
# coalesce(dosed_on, date) + course_days - 1. A 3-day levamisole course
# saved under a set's date five days ago but begun yesterday (dosed_on), on
# gestation day 98, gives its last dose tomorrow, on day 100: cautioned, the
# caution naming that day and the course, and the hold counting from that
# day. A 2-day course ends on day 99: no caution.
# ---------------------------------------------------------------------------


async def test_r4_a_levamisole_course_dosed_later_is_judged_on_its_last_dose_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = (await make_goat(client, owner, "IND4-LD", age_days=700))["id"]
    await set_bucket(doe, "PREGNANCY_EARLY")
    await pregnant_since(doe, farm_id, today() - timedelta(days=99))
    body: dict[str, Any] = {
        "type": "DEWORMING",
        "product_name": "Levamisole",
        "date": days_ago(5),
        "dosed_on": days_ago(1),
    }
    two = await medicine_check(client, owner, animal_ids=[doe], course_days=2, **body)
    assert two["cautions"] == []
    three = await medicine_check(client, owner, animal_ids=[doe], course_days=3, **body)
    assert caution_triples(three) == [
        ("LEVAMISOLE_LATE_PREGNANCY", doe, {"gestation_day": 100, "course_days": 3})
    ]
    refused = await record(client, owner, expect=409, animal_id=doe, course_days=3, **body)
    assert kinds(refused) == ["LEVAMISOLE_LATE_PREGNANCY"]
    assert await stored(doe) == []
    (event,) = (
        await record(
            client,
            owner,
            animal_id=doe,
            course_days=3,
            medicine_cautions_acknowledged=[
                {"kind": "LEVAMISOLE_LATE_PREGNANCY", "animal_id": doe}
            ],
            **body,
        )
    ).json()
    assert event["medicine_cautions"] == ["LEVAMISOLE_LATE_PREGNANCY"]
    assert event["course_days"] == 3
    # A typed levamisole holds the typed name's 28 days (its table value is
    # 4), from the course's last dose day, tomorrow.
    assert event["withdrawal_until"] == (today() + timedelta(days=1 + 28)).isoformat()


# ---------------------------------------------------------------------------
# R17 / I5: no levamisole on the day of an organophosphate, in either order,
# judged on every dose day of a course: a levamisole course that reaches the
# day of an organophosphate record is cautioned, and so is a levamisole dose
# on a day an organophosphate course covers. Courses that end the day before
# are not.
# ---------------------------------------------------------------------------


async def test_r4_a_course_meeting_an_organophosphate_day_is_cautioned_either_way(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    op_ack = [{"kind": "ORGANOPHOSPHATE", "animal_id": None}]
    later = (await make_goat(client, owner, "IND4-OL", sex="M", age_days=500))["id"]
    earlier = (await make_goat(client, owner, "IND4-OE", sex="M", age_days=500))["id"]
    ended = (await make_goat(client, owner, "IND4-ON", sex="M", age_days=500))["id"]
    # (1) An organophosphate today; levamisole courses begun two days ago.
    await record(
        client,
        owner,
        animal_id=later,
        type="TREATMENT",
        product_name="Chlorpyrifos spray",
        medicine_cautions_acknowledged=op_ack,
    )
    lev: dict[str, Any] = {"type": "DEWORMING", "product_name": "Levamisole", "date": days_ago(2)}
    short = await medicine_check(client, owner, animal_ids=[later], course_days=2, **lev)
    assert short["cautions"] == []
    meets = await medicine_check(client, owner, animal_ids=[later], course_days=3, **lev)
    assert caution_pairs(meets) == [("LEVAMISOLE_WITH_ORGANOPHOSPHATE", later)]
    refused = await record(client, owner, expect=409, animal_id=later, course_days=3, **lev)
    assert kinds(refused) == ["LEVAMISOLE_WITH_ORGANOPHOSPHATE"]
    # (2) Organophosphate courses; levamisole today. Days 2, 1 and 0 ago
    # reach today; days 3 and 2 ago do not.
    for goat, first, days in ((earlier, 2, 3), (ended, 3, 2)):
        await record(
            client,
            owner,
            animal_id=goat,
            type="TREATMENT",
            product_name="Malathion dip",
            date=days_ago(first),
            course_days=days,
            medicine_cautions_acknowledged=op_ack,
        )
    today_lev = await medicine_check(
        client, owner, type="DEWORMING", animal_ids=[earlier, ended], product_name="Levamisole"
    )
    assert caution_pairs(today_lev) == [("LEVAMISOLE_WITH_ORGANOPHOSPHATE", earlier)]
    written = await record(
        client,
        owner,
        expect=409,
        animal_id=earlier,
        type="DEWORMING",
        product_name="Levamisole",
    )
    assert kinds(written) == ["LEVAMISOLE_WITH_ORGANOPHOSPHATE"]
    assert len(await stored(earlier)) == 1


# ---------------------------------------------------------------------------
# Q18 / R14: every salicylanilide (closantel, rafoxanide, oxyclozanide,
# niclosamide) is spaced 21 days from another; one given on two days of a
# course repeats itself, whichever it is. 'Days given' 1 is one dose.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["Oxyclozanide", "Rafoxanide", "Niclosamide"])
async def test_r4_any_salicylanilide_given_on_two_days_of_a_course_repeats_itself(
    client: httpx.AsyncClient, name: str
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, f"IND4-S{name[:3]}", sex="M", age_days=500))["id"]
    once = await medicine_check(
        client, owner, type="DEWORMING", animal_ids=[goat], product_name=name, course_days=1
    )
    assert once["cautions"] == []
    course = await medicine_check(
        client, owner, type="DEWORMING", animal_ids=[goat], product_name=name, course_days=2
    )
    assert caution_triples(course) == [("SALICYLANILIDE_REPEAT", goat, {"course_days": 2})]
    refused = await record(
        client,
        owner,
        expect=409,
        animal_id=goat,
        type="DEWORMING",
        product_name=name,
        course_days=2,
    )
    assert kinds(refused) == ["SALICYLANILIDE_REPEAT"]
    assert await stored(goat) == []


# ---------------------------------------------------------------------------
# Q18 / R14 / R15: an earlier course is spaced from its LAST dose day (a
# 3-day closantel course ending 21 days ago is clear of today's dose; one
# ending 20 days ago is not), and each of its days is a closantel dose toward
# the 3 a year: its three days and today's are four.
# ---------------------------------------------------------------------------


async def test_r4_an_earlier_course_is_spaced_from_its_last_dose_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    clear = (await make_goat(client, owner, "IND4-SP1", sex="M", age_days=900))["id"]
    near = (await make_goat(client, owner, "IND4-SP2", sex="M", age_days=900))["id"]
    for goat, first in ((clear, 23), (near, 22)):
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            product_name="Closantel",
            date=days_ago(first),
            course_days=3,
            medicine_cautions_acknowledged=[{"kind": "SALICYLANILIDE_REPEAT", "animal_id": goat}],
        )
    checked = await medicine_check(
        client, owner, type="DEWORMING", animal_ids=[clear, near], product_name="Closantel"
    )
    assert sorted(caution_pairs(checked)) == sorted(
        [
            ("CLOSANTEL_YEARLY_LIMIT", clear),
            ("SALICYLANILIDE_REPEAT", near),
            ("CLOSANTEL_YEARLY_LIMIT", near),
        ]
    )
    counts = {
        animal_id: params["count"]
        for kind, animal_id, params in caution_triples(checked)
        if kind == "CLOSANTEL_YEARLY_LIMIT"
    }
    assert counts == {clear: 4, near: 4}
    refused = await record(
        client, owner, expect=409, animal_id=clear, type="DEWORMING", product_name="Closantel"
    )
    assert kinds(refused) == ["CLOSANTEL_YEARLY_LIMIT"]


# ---------------------------------------------------------------------------
# R15 / I5 (the window's edge): an earlier course counts only its days inside
# a 365-day window holding the dose. A 2-day course 365 and 364 days ago puts
# one day inside the window ending today (with two later doses and today's:
# four, cautioned); one 366 and 365 days ago puts none (three: not). The
# dose history tst-scores reads (closantel_dose_dates) lists the same days.
# ---------------------------------------------------------------------------


async def test_r4_an_earlier_course_counts_only_its_days_inside_the_window(
    client: httpx.AsyncClient,
) -> None:
    from app.services.medicines import closantel_dose_dates

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    inside = (await make_goat(client, owner, "IND4-WI", sex="M", age_days=900))["id"]
    outside = (await make_goat(client, owner, "IND4-WO", sex="M", age_days=900))["id"]
    for goat, first in ((inside, 365), (outside, 366)):
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            product_name="Closantel",
            date=days_ago(first),
            course_days=2,
            medicine_cautions_acknowledged=[{"kind": "SALICYLANILIDE_REPEAT", "animal_id": goat}],
        )
        for ago in (200, 100):
            await record(
                client,
                owner,
                animal_id=goat,
                type="DEWORMING",
                product_name="Closantel",
                date=days_ago(ago),
                medicine_cautions_acknowledged=[
                    {"kind": "CLOSANTEL_YEARLY_LIMIT", "animal_id": goat}
                ],
            )
    checked = await medicine_check(
        client, owner, type="DEWORMING", animal_ids=[inside, outside], product_name="Closantel"
    )
    assert caution_triples(checked) == [("CLOSANTEL_YEARLY_LIMIT", inside, {"count": 4})]
    async with get_sessionmaker()() as db:
        dates = await closantel_dose_dates(db, farm_id, [inside, outside], today())
    assert dates == {
        inside: [days_ago(364), days_ago(200), days_ago(100)],
        outside: [days_ago(200), days_ago(100)],
    }


# ---------------------------------------------------------------------------
# R15 / R31: the closantel dose history counts a course's days from its dose
# day (dosed_on), not the record's date, and only the days up to ``on``.
# ---------------------------------------------------------------------------


async def test_r4_the_closantel_history_counts_a_course_from_its_dose_day(
    client: httpx.AsyncClient,
) -> None:
    from app.services.medicines import closantel_dose_dates

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = (await make_goat(client, owner, "IND4-HD", sex="M", age_days=900))["id"]
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            product_name="Closantel",
            date=days_ago(10),
            dosed_on=days_ago(5),
            course_days=2,
            medicine_cautions_acknowledged=[{"kind": "SALICYLANILIDE_REPEAT", "animal_id": goat}],
        )
    ).json()
    assert event["withdrawal_until"] == (days_ago(4) + timedelta(days=56)).isoformat()
    async with get_sessionmaker()() as db:
        assert await closantel_dose_dates(db, farm_id, [goat], today()) == {
            goat: [days_ago(5), days_ago(4)]
        }
        assert await closantel_dose_dates(db, farm_id, [goat], days_ago(5)) == {goat: [days_ago(5)]}
        assert await closantel_dose_dates(db, farm_id, [goat], days_ago(6)) == {}


# ---------------------------------------------------------------------------
# R15 (a seller's dose counts) with I5: each day of a seller's closantel
# course on the card is a dose toward the 3 a year. With a 2-day course on
# the card and one farm dose since, today's is the fourth; with a single
# dose on the card it is the third (no caution).
# ---------------------------------------------------------------------------


async def test_r4_each_day_of_a_sellers_closantel_course_counts_toward_the_limit(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    purchase = days_ago(100)
    course = (await make_goat(client, owner, "IND4-SC", purchase_date=purchase.isoformat()))["id"]
    single = (await make_goat(client, owner, "IND4-SS", purchase_date=purchase.isoformat()))["id"]
    for goat, days in ((course, 2), (single, 1)):
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            date=purchase - timedelta(days=20),
            product_name="Closantel",
            given_before_purchase=True,
            course_days=days,
        )
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            date=days_ago(50),
            product_name="Closantel",
        )
    checked = await medicine_check(
        client, owner, type="DEWORMING", animal_ids=[course, single], product_name="Closantel"
    )
    assert caution_triples(checked) == [("CLOSANTEL_YEARLY_LIMIT", course, {"count": 4})]
    fourth = await record(
        client, owner, expect=409, animal_id=course, type="DEWORMING", product_name="Closantel"
    )
    assert kinds(fourth) == ["CLOSANTEL_YEARLY_LIMIT"]
    await record(client, owner, animal_id=single, type="DEWORMING", product_name="Closantel")


# ---------------------------------------------------------------------------
# I8 / R20 on a pen course: each written row stores exactly the kinds that
# applied to it. A 5-day fenbendazole + levamisole pen course reaches
# gestation day 100 for the doe served 96 days ago, not for the one served 94
# days ago: only her row is cautioned and marked; both rows hold the course
# from its last dose day.
# ---------------------------------------------------------------------------


async def test_r4_a_pen_course_marks_only_the_doe_its_last_dose_reaches(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    late = (await make_goat(client, owner, "IND4-PL", age_days=700))["id"]
    early = (await make_goat(client, owner, "IND4-PE", age_days=700))["id"]
    for doe in (late, early):
        await set_bucket(doe, "PREGNANCY_EARLY")
    await pregnant_since(late, farm_id, today() - timedelta(days=96))
    await pregnant_since(early, farm_id, today() - timedelta(days=94))
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30)])
    pen = sorted([late, early])
    products = [fen["id"], lev["id"]]
    checked = await medicine_check(
        client,
        owner,
        type="DEWORMING",
        scope="bucket",
        animal_ids=pen,
        product_ids=products,
        course_days=5,
    )
    assert caution_triples(checked) == [
        ("LEVAMISOLE_LATE_PREGNANCY", late, {"gestation_day": 100, "course_days": 5})
    ]
    body: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "PREGNANCY_EARLY",
        "expected_animal_ids": pen,
        "type": "DEWORMING",
        "product_ids": products,
        "course_days": 5,
    }
    refused = await record(client, owner, expect=409, **body)
    assert kinds(refused) == ["LEVAMISOLE_LATE_PREGNANCY"]
    assert refused.json()["params"]["tags"] == ["IND4-PL"]
    saved = await record(
        client,
        owner,
        **body,
        medicine_cautions_acknowledged=[{"kind": "LEVAMISOLE_LATE_PREGNANCY", "animal_id": late}],
    )
    rows = {event["animal_id"]: event for event in saved.json()}
    assert rows[late]["medicine_cautions"] == ["LEVAMISOLE_LATE_PREGNANCY"]
    assert rows[early]["medicine_cautions"] == []
    for event in rows.values():
        assert event["course_days"] == 5
        # Fenbendazole's 16 days (the longer table value) from day 5.
        assert event["withdrawal_until"] == (today() + timedelta(days=4 + 16)).isoformat()


# ===========================================================================
# Verification round 5 (the whole change again, and the round-4 repair: a
# strength is the label's own figure, so a percentage typed as mg per ml is
# refused and every dose line's ml is the label's)
# ===========================================================================

MEDICINES = "/api/health/medicines"
WEIGHT_KG = 22.4


async def check_answer(
    client: httpx.AsyncClient, owner: dict[str, str], **body: Any
) -> tuple[int, dict[str, Any]]:
    """The medicine check's status (200, or a 422 refusing the record) and
    its body."""
    resp = await client.post(CHECK, json=_jsonable(body), headers=owner)
    assert resp.status_code in (200, 422), resp.text
    out: dict[str, Any] = resp.json()
    return resp.status_code, out


def shown_mg(check: dict[str, Any], animal_id: int, substance: str) -> list[float]:
    """The mg of ``substance`` each dose line of the check shows the goat."""
    return [
        float(line["mg"])
        for line in check["doses"]
        if line["animal_id"] == animal_id
        and line["substance"] == substance
        and line["mg"] is not None
    ]


async def weighed_male(client: httpx.AsyncClient, owner: dict[str, str], tag: str) -> int:
    """A 17-month male in MALE_KIDS weighed today (levamisole and closantel
    are dosed only on a weight from the dose day)."""
    male: int = (await make_goat(client, owner, tag, sex="M", age_days=500))["id"]
    await weigh(client, owner, male, WEIGHT_KG, today())
    return male


# ---------------------------------------------------------------------------
# Q18 / R14 / R12 / P2 step 5: closantel is "never within 21 days of another
# salicylanilide" (the register's spacing is "between any two salicylanilide
# doses": their overdose blinds), and the crew gives "the dose the app shows,
# never more than shown". A record that picks two products which both give
# closantel (two closantel brands, or a closantel brand and the closantel +
# ivermectin combination, both register-named) is two closantel doses on one
# day: a double dose. It must be cautioned (SALICYLANILIDE_REPEAT, whose
# "Two closantel-type drugs in one record: give only one" sentence exists) or
# refused, never saved unmarked; the check must say so before anyone doses.
# The control: one closantel product alone is one 10 mg/kg dose, unmarked.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("second_name", "second_composition", "second_ingredients"),
    [
        ("Closicare", "Closantel 5% w/v", [("closantel", 50.0)]),
        (
            "Clomecvet",
            "Closantel 5% w/v + Ivermectin 0.1% w/v",
            [("closantel", 50.0), ("ivermectin", 1.0)],
        ),
    ],
    ids=["two-closantel-products", "closantel-and-its-combination"],
)
async def test_r5_two_products_giving_closantel_on_one_record_are_two_salicylanilide_doses(
    client: httpx.AsyncClient,
    second_name: str,
    second_composition: str,
    second_ingredients: list[tuple[str, float | None]],
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "IND5-CL")
    solantel = await register_product(
        client,
        owner,
        "Solantel",
        composition="Closantel 5% w/v",
        ingredients=[("closantel", 50.0)],
    )
    second = await register_product(
        client,
        owner,
        second_name,
        composition=second_composition,
        ingredients=second_ingredients,
    )
    alone = await medicine_check(
        client,
        owner,
        type="DEWORMING",
        scope="animal",
        animal_ids=[male],
        product_ids=[solantel["id"]],
    )
    assert alone["cautions"] == []
    assert shown_mg(alone, male, "closantel") == [pytest.approx(10 * WEIGHT_KG)]

    body: dict[str, Any] = {"type": "DEWORMING", "product_ids": [solantel["id"], second["id"]]}
    status, checked = await check_answer(client, owner, scope="animal", animal_ids=[male], **body)
    if status == 200:
        assert ("SALICYLANILIDE_REPEAT", male) in caution_pairs(checked), (
            checked["cautions"],
            checked["doses"],
        )
    written = await record(client, owner, expect=None, animal_id=male, **body)
    assert stopped(written, "SALICYLANILIDE_REPEAT"), written.text
    assert await stored(male) == []


# ---------------------------------------------------------------------------
# CAL-DEWORMING / R12 / P2 step 5: "levamisole 12 [mg/kg] as a hard maximum"
# (its safety index is 4-6), given by each goat's own weight "never more than
# shown". Two registered levamisole products on one record each get a full
# 12 mg/kg dose line, 24 mg/kg in all, twice the hard maximum, and the
# record saves unmarked. The check must not show a double levamisole dose
# without a mark (or must refuse the record), and the write must not save it
# silently. The control: one product alone shows one 12 mg/kg dose.
# ---------------------------------------------------------------------------


async def test_r5_two_levamisole_products_on_one_record_never_show_a_double_dose_unmarked(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "IND5-LV")
    first = await register_product(
        client, owner, "Levamisole 3%", ingredients=[("levamisole", 30.0)]
    )
    second = await register_product(
        client,
        owner,
        "Levasol",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30.0)],
    )
    maximum = 12 * WEIGHT_KG
    alone = await medicine_check(
        client,
        owner,
        type="DEWORMING",
        scope="animal",
        animal_ids=[male],
        product_ids=[first["id"]],
    )
    assert alone["cautions"] == []
    assert shown_mg(alone, male, "levamisole") == [pytest.approx(maximum)]

    body: dict[str, Any] = {"type": "DEWORMING", "product_ids": [first["id"], second["id"]]}
    status, checked = await check_answer(client, owner, scope="animal", animal_ids=[male], **body)
    if status == 200:
        marked = [
            caution for caution in checked["cautions"] if caution["animal_id"] in (male, None)
        ]
        shown = sum(shown_mg(checked, male, "levamisole"))
        assert marked or shown <= maximum + 0.001, checked["doses"]
    written = await record(client, owner, expect=None, animal_id=male, **body)
    assert written.status_code in (409, 422), written.text
    assert await stored(male) == []


# ---------------------------------------------------------------------------
# Round-4 repair (R12, design G; P1 step 3): a strength typed from a label's
# percentage, or its figure per 100 ml or per 5 ml, as it stands is refused
# (422 STRENGTH_MISMATCH naming the substance, the typed strength and each
# figure in mg per ml) and nothing is registered; the label's own strength in
# mg per ml registers. The label lines are written as Indian labels write
# them: "I.P." abbreviations, "Each ml contains:-", "eq. to", a figure per
# 100 ml, capitals, and a cobalt supplement's figure after the drug's.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("composition", "substance", "as_written", "mg_per_ml"),
    [
        ("Levamisole Hydrochloride I.P. 3.0% w/v", "levamisole", 3.0, 30.0),
        (
            "Each ml contains:- Closantel Sodium Dihydrate I.P. eq. to Closantel 50 mg",
            "closantel",
            5.0,
            50.0,
        ),
        ("Each 100 ml contains: Fenbendazole I.P. 2.5 g", "fenbendazole", 2.5, 25.0),
        ("Levamisole HCl 3gm/100ml", "levamisole", 3.0, 30.0),
        ("CLOSANTEL 5% W/V", "closantel", 5.0, 50.0),
        ("Each 5 ml contains Albendazole I.P. 125 mg", "albendazole", 125.0, 25.0),
        ("Albendazole I.P. 2.5% w/v, Cobalt sulphate 0.38% w/v", "albendazole", 2.5, 25.0),
        ("Toltrazuril 5% oral suspension", "toltrazuril", 5.0, 50.0),
        ("Amprolium 20% w/v", "amprolium", 20.0, 200.0),
    ],
)
async def test_r5_a_strength_typed_as_the_label_writes_it_is_refused_and_the_labels_mg_per_ml_saved(
    client: httpx.AsyncClient,
    composition: str,
    substance: str,
    as_written: float,
    mg_per_ml: float,
) -> None:
    owner = await owner_with_farm(client)

    def body(strength: float) -> dict[str, Any]:
        return {
            "name": "Label drench",
            "kind": "MEDICINE",
            "route": "ORAL",
            "composition": composition,
            "ingredients": [{"substance": substance, "mg_per_ml": strength}],
        }

    refused = await client.post(MEDICINES, json=body(as_written), headers=owner)
    assert refused.status_code == 422, refused.text
    assert reason(refused) == "STRENGTH_MISMATCH"
    params = refused.json()["params"]
    assert params["substance"] == substance
    assert params["typed"] == f"{as_written:g}"
    assert f"{mg_per_ml:g}" in params["mg_per_ml"]
    assert len(params["stated"]) == len(params["mg_per_ml"])
    listed = await client.get(MEDICINES, headers=owner)
    assert listed.status_code == 200, listed.text
    assert listed.json()["products"] == []

    saved = await client.post(MEDICINES, json=body(mg_per_ml), headers=owner)
    assert saved.status_code == 201, saved.text
    assert saved.json()["ingredients"] == [{"substance": substance, "mg_per_ml": mg_per_ml}]


# ---------------------------------------------------------------------------
# Round-4 repair, end to end (R12, T08): a product registered at its label's
# strength doses each goat as the label's figure says: levamisole 12 mg/kg by
# her own weight, ml rounded down (22.4 kg: 268.8 mg, 8.9 ml of 30 mg/ml),
# closantel 10 mg/kg (224 mg, 4.4 ml of 50 mg/ml). A strength left empty on a
# line that states one is no refusal: the dose line shows the mg only.
# ---------------------------------------------------------------------------


async def test_r5_a_label_strength_registered_doses_each_goat_by_its_own_weight(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    male = await weighed_male(client, owner, "IND5-DS")
    levamisole = await register_product(
        client,
        owner,
        "Levacide",
        composition="Levamisole Hydrochloride I.P. 3.0% w/v",
        ingredients=[("levamisole", 30.0)],
    )
    closantel = await register_product(
        client,
        owner,
        "Closiwin",
        composition="Each ml contains:- Closantel Sodium Dihydrate I.P. eq. to Closantel 50 mg",
        ingredients=[("closantel", 50.0)],
    )
    unstated = await register_product(
        client,
        owner,
        "Levacide no strength",
        composition="Levamisole Hydrochloride I.P. 3.0% w/v",
        ingredients=[("levamisole", None)],
    )
    expected = {
        levamisole["id"]: ("levamisole", 268.8, 8.9),
        closantel["id"]: ("closantel", 224.0, 4.4),
        unstated["id"]: ("levamisole", 268.8, None),
    }
    for product_id, (substance, mg, ml) in expected.items():
        checked = await medicine_check(
            client,
            owner,
            type="DEWORMING",
            scope="animal",
            animal_ids=[male],
            product_ids=[product_id],
        )
        (line,) = [item for item in checked["doses"] if item["product_id"] == product_id]
        assert line["substance"] == substance
        assert line["mg"] == pytest.approx(mg)
        assert line["ml"] == (pytest.approx(ml) if ml is not None else None)
        assert line["note"] == (None if ml is not None else "NO_STRENGTH")


# ---------------------------------------------------------------------------
# R29 / I15 (the guard on the case above): on a pen record each goat's row is
# judged by the products she got. A kids' levamisole and an adults'
# levamisole picked together, each goat left out of the other one, give each
# goat one levamisole dose: no caution, both rows saved with their own
# product given. (A rule against two products of one drug must read each
# goat's given products, never the record's.)
# ---------------------------------------------------------------------------


async def test_r5_a_pen_giving_each_goat_one_of_two_levamisole_products_is_one_dose_each(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    kid = (await make_goat(client, owner, "IND5-PK", sex="M", age_days=120))["id"]
    adult = (await make_goat(client, owner, "IND5-PA", sex="M", age_days=430))["id"]
    for goat in (kid, adult):
        await weigh(client, owner, goat, 14.0 if goat == kid else 30.0, today())
    kids = await register_product(
        client, owner, "Levamisole 1.5% kids", ingredients=[("levamisole", 15.0)]
    )
    adults = await register_product(
        client, owner, "Levamisole 3% adults", ingredients=[("levamisole", 30.0)]
    )
    pen = sorted([kid, adult])
    products = [kids["id"], adults["id"]]
    omitted = [
        {"animal_id": kid, "product_id": adults["id"]},
        {"animal_id": adult, "product_id": kids["id"]},
    ]
    checked = await medicine_check(
        client,
        owner,
        type="DEWORMING",
        scope="bucket",
        animal_ids=pen,
        product_ids=products,
        omitted_products=omitted,
    )
    assert checked["cautions"] == []
    assert shown_mg(checked, kid, "levamisole") == [pytest.approx(12 * 14.0)]
    assert shown_mg(checked, adult, "levamisole") == [pytest.approx(12 * 30.0)]
    saved = await record(
        client,
        owner,
        scope="bucket",
        bucket="MALE_KIDS",
        expected_animal_ids=pen,
        type="DEWORMING",
        product_ids=products,
        omitted_products=omitted,
    )
    rows = {event["animal_id"]: event for event in saved.json()}
    assert {p["product_id"]: p["given"] for p in rows[kid]["products"]} == {
        kids["id"]: True,
        adults["id"]: False,
    }
    assert {p["product_id"]: p["given"] for p in rows[adult]["products"]} == {
        kids["id"]: False,
        adults["id"]: True,
    }
    for event in rows.values():
        assert event["substances"] == ["levamisole"]
        assert event["medicine_cautions"] == []


# ---------------------------------------------------------------------------
# Round-1 finding (a vaccine left out for one goat was still credited to her),
# re-checked end to end: a vaccination's credit is read from the record's
# shared text, so omitted_products is refused on a vaccine record, in the
# write and in the check, and nothing is written: the goat's FMD stays
# not done. Without the omission the pen's record saves and credits both
# goats.
# ---------------------------------------------------------------------------


async def test_r5_a_vaccine_left_out_for_one_goat_is_refused_and_never_credited(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    first = (await make_goat(client, owner, "IND5-V1", age_days=700))["id"]
    second = (await make_goat(client, owner, "IND5-V2", age_days=700))["id"]
    fmd = await register_product(
        client, owner, "Raksha-Ovac", kind="VACCINE", route="IM", programmes=["FMD"]
    )
    et = await register_product(
        client,
        owner,
        "Clostrivax",
        kind="VACCINE",
        route="SC",
        programmes=["Enterotoxaemia (ET)"],
    )
    pen = sorted([first, second])
    body: dict[str, Any] = {
        "type": "VACCINE",
        "product_ids": [fmd["id"], et["id"]],
        "omitted_products": [{"animal_id": second, "product_id": fmd["id"]}],
    }
    checked = await client.post(
        CHECK, json={**body, "scope": "bucket", "animal_ids": pen}, headers=owner
    )
    assert checked.status_code == 422, checked.text
    refused = await record(
        client,
        owner,
        expect=422,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=pen,
        **body,
    )
    assert "vaccine record" in refused.json()["detail"]
    assert await stored(second) == []
    assert (await schedule_row(client, owner, second, "FMD"))["last_done"] is None

    del body["omitted_products"]
    saved = await record(
        client, owner, scope="bucket", bucket="FOUNDATION", expected_animal_ids=pen, **body
    )
    assert len(saved.json()) == 2
    for goat in pen:
        assert (await schedule_row(client, owner, goat, "FMD"))["last_done"] == today().isoformat()


# ===========================================================================
# Verification round 6 (convergence: the whole change, and the round-5
# repair: a goat's doses counted per source, DOUBLE_DOSE, the route rule)
# ===========================================================================


# ---------------------------------------------------------------------------
# R5 / R6 with the round-5 route rule ("a route recorded on the record never
# shortens a hold"): the record form sends no route while 'Route' is left at
# its default, and a record of a registered medicine then holds exactly the
# product's own hold, the one the Medicines page shows (label goat value or
# the goat table for its registered route). Neither the form's default nor
# the medicine's own route may lengthen it: a 3% levamisole drench holds 4
# days, not the off-label 28, so the farm's sale-stock pair is not held back.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "route", "composition", "ingredient", "event_type", "days"),
    [
        (
            "Levacide 3%",
            "ORAL",
            "Levamisole Hydrochloride I.P. 3.0% w/v",
            ("levamisole", 30.0),
            "DEWORMING",
            4,
        ),
        (
            "Panacur 2.5%",
            "ORAL",
            "Fenbendazole I.P. 2.5% w/v",
            ("fenbendazole", 25.0),
            "DEWORMING",
            16,
        ),
        ("Solantel", "ORAL", "Closantel 5% w/v", ("closantel", 50.0), "DEWORMING", 56),
        ("Neomec injection", "SC", "Ivermectin I.P. 1% w/v", ("ivermectin", 10.0), "TREATMENT", 28),
        ("Oxytet LA", "IM", "Oxytetracycline 20% w/v", ("oxytetracycline", 200.0), "TREATMENT", 28),
        ("Cyper pour-on", "TOPICAL", "Cypermethrin 1% w/v", ("cypermethrin", 10.0), "TREATMENT", 3),
    ],
)
async def test_r6_a_registered_medicine_recorded_with_no_route_holds_its_own_hold(
    client: httpx.AsyncClient,
    name: str,
    route: str,
    composition: str,
    ingredient: tuple[str, float],
    event_type: str,
    days: int,
) -> None:
    owner = await owner_with_farm(client)
    product = await register_product(
        client, owner, name, route=route, composition=composition, ingredients=[ingredient]
    )
    assert product["hold"]["days"] == days
    no_route = (await make_goat(client, owner, "IND6-NR", sex="M", age_days=500))["id"]
    own_route = (await make_goat(client, owner, "IND6-OR", sex="M", age_days=500))["id"]
    cases: list[tuple[int, dict[str, Any]]] = [(no_route, {}), (own_route, {"route": route})]
    for goat, extra in cases:
        (event,) = (
            await record(
                client,
                owner,
                animal_id=goat,
                type=event_type,
                product_ids=[product["id"]],
                # medicine-fu-01: an antibiotic names the vet and the
                # prescription (stored only on a row that needs them).
                vet_name="Dr. Rao",
                prescription_ref="RX-1",
                **extra,
            )
        ).json()
        assert event["withdrawal_until"] == (today() + timedelta(days=days)).isoformat(), extra
        assert event["withdrawal_rule"] == product["hold"]["rule"]


# ---------------------------------------------------------------------------
# Round-5 repair (levamisole's 12 mg/kg is a hard maximum: a second dose the
# same day is DOUBLE_DOSE), read as each goat's own record says: a pen record
# that left levamisole out for her gave her none, so her own levamisole later
# that day is her only dose (no mark, saved), while her pen-mate who got the
# pen's levamisole is cautioned. A voided levamisole record gave nothing.
# ---------------------------------------------------------------------------


async def test_r6_levamisole_left_out_for_her_on_the_pen_record_is_no_second_dose(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    left_out = (await make_goat(client, owner, "IND6-LO", sex="M", age_days=500))["id"]
    dosed = (await make_goat(client, owner, "IND6-DO", sex="M", age_days=500))["id"]
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25.0)]
    )
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30.0)])
    pen = sorted([left_out, dosed])
    rows = {
        event["animal_id"]: event
        for event in (
            await record(
                client,
                owner,
                scope="bucket",
                bucket="MALE_KIDS",
                expected_animal_ids=pen,
                type="DEWORMING",
                product_ids=[fen["id"], lev["id"]],
                omitted_products=[{"animal_id": left_out, "product_id": lev["id"]}],
            )
        ).json()
    }
    assert rows[left_out]["substances"] == ["fenbendazole"]
    assert rows[dosed]["substances"] == ["fenbendazole", "levamisole"]

    body: dict[str, Any] = {"type": "DEWORMING", "product_ids": [lev["id"]]}
    for goat, doubled in ((left_out, False), (dosed, True)):
        checked = await medicine_check(client, owner, scope="animal", animal_ids=[goat], **body)
        assert (("DOUBLE_DOSE", goat) in caution_pairs(checked)) is doubled, checked["cautions"]
    (own,) = (await record(client, owner, animal_id=left_out, **body)).json()
    assert own["medicine_cautions"] == []
    refused = await record(client, owner, expect=409, animal_id=dosed, **body)
    assert kinds(refused) == ["DOUBLE_DOSE"]


async def test_r6_a_voided_levamisole_record_is_no_second_dose(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "IND6-VD", sex="M", age_days=500))["id"]
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30.0)])
    body: dict[str, Any] = {"type": "DEWORMING", "product_ids": [lev["id"]]}
    (wrong,) = (await record(client, owner, animal_id=goat, **body)).json()
    voided = await client.post(
        f"/api/health/events/{wrong['id']}/void",
        json={"reason": "recorded on the wrong goat", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert voided.status_code == 200, voided.text
    checked = await medicine_check(client, owner, scope="animal", animal_ids=[goat], **body)
    assert checked["cautions"] == []
    (right,) = (await record(client, owner, animal_id=goat, **body)).json()
    assert right["medicine_cautions"] == []


# ---------------------------------------------------------------------------
# I5 / R31 with the round-5 same-day rule: a second levamisole dose is judged
# on the day it was given. A record saved under a set's date two days ago but
# given today (dosed_on) meets this morning's levamisole: DOUBLE_DOSE naming
# this morning's record, in the check and the write. The same record given on
# its own date (no dosed_on) is two days from it: no mark, saved.
# ---------------------------------------------------------------------------


async def test_r6_a_second_levamisole_dose_is_judged_on_the_day_it_was_given(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, "IND6-DD", sex="M", age_days=500))["id"]
    lev = await register_product(client, owner, "Levamisole 3%", ingredients=[("levamisole", 30.0)])
    await record(client, owner, animal_id=goat, type="DEWORMING", product_ids=[lev["id"]])
    later: dict[str, Any] = {
        "type": "DEWORMING",
        "product_ids": [lev["id"]],
        "date": days_ago(2),
        "dosed_on": today(),
    }
    checked = await medicine_check(client, owner, scope="animal", animal_ids=[goat], **later)
    assert caution_triples(checked) == [
        (
            "DOUBLE_DOSE",
            goat,
            {
                "substances": "levamisole",
                "date": today().isoformat(),
                "earlier": "levamisole",
            },
        )
    ]
    refused = await record(client, owner, expect=409, animal_id=goat, **later)
    assert kinds(refused) == ["DOUBLE_DOSE"]
    del later["dosed_on"]
    checked = await medicine_check(client, owner, scope="animal", animal_ids=[goat], **later)
    assert checked["cautions"] == []
    (saved,) = (await record(client, owner, animal_id=goat, **later)).json()
    assert saved["medicine_cautions"] == []


# ---------------------------------------------------------------------------
# R25 / repo rule 3 for the round-5 revision (c7e9a1b3d5f0), over realistic
# rows: its downgrade removes only the DOUBLE_DOSE mark and touches nothing
# else. A record marked twice keeps its other mark; a record with another
# mark, or none, is untouched (marks, hold, rule date); a voided record keeps
# its void (the void-once trigger allows the mark's removal). Upgraded again,
# the widened CHECK is valid over every row and takes the mark again.
# ---------------------------------------------------------------------------

R6_MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _r6_revision(name: str) -> ModuleType:
    path = R6_MIGRATION / name
    spec = spec_from_file_location(name.removesuffix(".py"), path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _r6_run(connection: Connection, direction: str) -> None:
    module = _r6_revision("c7e9a1b3d5f0_medicine_double_dose_caution.py")
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


async def test_r6_the_double_dose_revisions_downgrade_touches_only_the_mark(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    lev_a = await register_product(
        client, owner, "Levamisole 3%", ingredients=[("levamisole", 30.0)]
    )
    lev_b = await register_product(
        client,
        owner,
        "Levasol",
        composition="Levamisole HCl 3% w/v",
        ingredients=[("levamisole", 30.0)],
    )
    clo = await register_product(
        client, owner, "Solantel", composition="Closantel 5% w/v", ingredients=[("closantel", 50.0)]
    )
    twice = [lev_a["id"], lev_b["id"]]

    async def goat(tag: str, sex: str = "M") -> int:
        made: int = (await make_goat(client, owner, tag, sex=sex, age_days=500))["id"]
        return made

    def ack(*pairs: tuple[str, int]) -> list[dict[str, Any]]:
        return [{"kind": kind, "animal_id": animal} for kind, animal in pairs]

    # Only DOUBLE_DOSE.
    only = await goat("IND6-M1")
    (only_event,) = (
        await record(
            client,
            owner,
            animal_id=only,
            type="DEWORMING",
            product_ids=twice,
            medicine_cautions_acknowledged=ack(("DOUBLE_DOSE", only)),
        )
    ).json()
    # DOUBLE_DOSE and SALICYLANILIDE_REPEAT (closantel ten days ago).
    both = await goat("IND6-M2")
    await record(
        client, owner, animal_id=both, type="DEWORMING", product_ids=[clo["id"]], date=days_ago(10)
    )
    (both_event,) = (
        await record(
            client,
            owner,
            animal_id=both,
            type="DEWORMING",
            product_ids=[*twice, clo["id"]],
            medicine_cautions_acknowledged=ack(
                ("DOUBLE_DOSE", both), ("SALICYLANILIDE_REPEAT", both)
            ),
        )
    ).json()
    assert both_event["medicine_cautions"] == ["SALICYLANILIDE_REPEAT", "DOUBLE_DOSE"]
    # Another mark only, and no mark at all: must not be touched.
    doe = await goat("IND6-M3", sex="F")
    (other_event,) = (
        await record(
            client,
            owner,
            animal_id=doe,
            type="DEWORMING",
            product_name="Albendazole",
            medicine_cautions_acknowledged=ack(("ALBENDAZOLE_FEMALE", doe)),
        )
    ).json()
    plain = await goat("IND6-M4")
    (plain_event,) = (
        await record(client, owner, animal_id=plain, type="DEWORMING", product_ids=[lev_a["id"]])
    ).json()
    # A voided record carrying the mark.
    gone = await goat("IND6-M5")
    (gone_event,) = (
        await record(
            client,
            owner,
            animal_id=gone,
            type="DEWORMING",
            product_ids=twice,
            medicine_cautions_acknowledged=ack(("DOUBLE_DOSE", gone)),
        )
    ).json()
    voided = await client.post(
        f"/api/health/events/{gone_event['id']}/void",
        json={"reason": "wrong goat", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert voided.status_code == 200, voided.text

    ids = {
        "only": only_event["id"],
        "both": both_event["id"],
        "other": other_event["id"],
        "plain": plain_event["id"],
        "gone": gone_event["id"],
    }
    columns = (
        "SELECT id, medicine_cautions, withdrawal_until, withdrawal_rule_until, withdrawal_rule, "
        "substances, voided_at FROM health_events WHERE id = ANY(:ids) ORDER BY id"
    )

    async def snapshot(connection: Any) -> dict[int, tuple[Any, ...]]:
        rows = (await connection.execute(text(columns), {"ids": list(ids.values())})).all()
        return {int(row[0]): tuple(row[1:]) for row in rows}

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            before = await snapshot(connection)
            await connection.run_sync(_r6_run, "downgrade")
            after = await snapshot(connection)
            assert after[ids["only"]][0] == []
            assert after[ids["both"]][0] == ["SALICYLANILIDE_REPEAT"]
            assert after[ids["gone"]][0] == []
            assert after[ids["gone"]][5] is not None
            for key in ("other", "plain"):
                assert after[ids[key]] == before[ids[key]], key
            for key in ids:
                # The hold, its rule and the substances stay on every record.
                assert after[ids[key]][1:] == before[ids[key]][1:], key
            narrowed = await connection.execute(
                text(
                    "SELECT count(*) FROM pg_constraint WHERE conname = "
                    "'ck_health_events_medicine_cautions' AND "
                    "pg_get_constraintdef(oid) LIKE '%DOUBLE_DOSE%'"
                )
            )
            assert narrowed.scalar_one() == 0

            await connection.run_sync(_r6_run, "upgrade")
            widened = await connection.execute(
                text(
                    "SELECT convalidated FROM pg_constraint WHERE conname = "
                    "'ck_health_events_medicine_cautions' AND "
                    "pg_get_constraintdef(oid) LIKE '%DOUBLE_DOSE%'"
                )
            )
            assert widened.scalar_one() is True
            await connection.execute(
                text(
                    "UPDATE health_events SET medicine_cautions = "
                    "'[\"DOUBLE_DOSE\"]'::jsonb WHERE id = :id"
                ),
                {"id": ids["only"]},
            )
            assert (await snapshot(connection))[ids["plain"]] == before[ids["plain"]]
        finally:
            await transaction.rollback()


# ===========================================================================
# Verification round 7 (convergence: the whole change, worked out again
# independently of the code over a matrix of everyday records)
#
# Each test below derives what the register says (the hold, the marks, each
# goat's dose) from the register's own values and the plan's rules, by hand,
# and compares the medicine check (what the crew reads before dosing) and the
# write (what the sale fence and the Bakrid lot read) with it, record shape by
# record shape: registered products, typed names, alternatives, a record
# naming nothing; given by mouth or by injection; one dose or a 3-day course;
# today, on an earlier set's date, or given today under that date; a Bakrid-
# lot male and a doe near gestation day 100; a pen of goats each with her own
# history; and every dose line by weight.
# ===========================================================================

R7_BAKRID_IN_DAYS = 20

# Registered products as Indian labels state them (composition line;
# strength in mg per ml), keyed by this module's own names.
R7_PRODUCTS: dict[str, dict[str, Any]] = {
    "fen": {
        "name": "Fenbendazole 2.5%",
        "composition": "Fenbendazole 2.5% w/v",
        "ingredients": [("fenbendazole", 25)],
    },
    "lev": {
        "name": "Levamisole 3%",
        "composition": "Levamisole HCl 3% w/v",
        "ingredients": [("levamisole", 30)],
    },
    "clo": {
        "name": "Closantel 5%",
        "composition": "Closantel 5% w/v",
        "ingredients": [("closantel", 50)],
    },
    "alb": {
        "name": "Albendazole 2.5%",
        "composition": "Albendazole 2.5% w/v",
        "ingredients": [("albendazole", 25)],
    },
    "oxy": {
        "name": "Oxytet LA",
        "route": "IM",
        "composition": "Oxytetracycline 20% w/v",
        "ingredients": [("oxytetracycline", 200)],
        "goat": 28,
        "longest": 28,
    },
    "ivm": {
        "name": "Ivermectin inj",
        "route": "SC",
        "composition": "Ivermectin 1% w/v",
        "ingredients": [("ivermectin", 10)],
    },
    "amp": {
        "name": "Amprolium 9.6%",
        "composition": "Amprolium 9.6% w/v",
        "ingredients": [("amprolium", 96)],
    },
    "tol": {
        "name": "Toltrazuril 5%",
        "composition": "Toltrazuril 5% w/v",
        "ingredients": [("toltrazuril", 50)],
    },
    # A liver tonic the reference knows no ingredient of, label silent.
    "vit": {"name": "Hepatone", "composition": "Herbal liver tonic"},
    # A kids' levamisole whose label states 3 days for goats.
    "lev15": {
        "name": "Levamisole 1.5% kids",
        "composition": "Levamisole HCl 1.5% w/v",
        "ingredients": [("levamisole", 15)],
        "goat": 3,
        "longest": 3,
    },
}

# What each record names: ("reg", product keys), ("typed", text),
# ("alts", text whose alternatives are answered 'not known'), ("none", "").
R7_SOURCES: tuple[tuple[str, tuple[str, ...] | str], ...] = (
    ("reg", ("fen",)),
    ("reg", ("lev",)),
    ("reg", ("clo",)),
    ("reg", ("fen", "lev")),
    ("reg", ("fen", "clo")),
    ("reg", ("alb",)),
    ("reg", ("oxy",)),
    ("reg", ("ivm",)),
    ("reg", ("amp",)),
    ("reg", ("tol",)),
    ("reg", ("vit",)),
    ("reg", ("lev15",)),
    ("typed", "Closantel"),
    ("typed", "Levamisole"),
    ("typed", "Fenbendazole + Levamisole"),
    ("typed", "Oxytetracycline LA"),
    ("typed", "Toltrazuril"),
    ("typed", "Liver tonic"),
    ("alts", "Albendazole/Closantel oral + Ivermectin SC"),
    ("none", ""),
)


def _r7_key(kind: str, value: tuple[str, ...] | str) -> str:
    return f"{kind}:" + ("+".join(value) if isinstance(value, tuple) else value)


# The hold in days each source gets (register CAL-BAKRID B; plan R4-R6, R9),
# given with no route on the record (the product's own route; typed text's
# route unknown) and recorded as injected (SC). Worked by hand:
#   fen 16, lev 4, alb 14 (goat table, by mouth); recorded SC, a drench is
#   off-label: the table has no injection value, so its longest value is a
#   floor and the label states none for any species: 28.
#   clo 56 any form (never multiplied); oxy: label 28 = table 28; ivm SC 28
#   (injection table); amp 28 (5-day course by default); tol 116 (+ the T
#   heap); vit: no known ingredient and no label: 28 either way.
#   lev15: label 3 < table 4, so 4; recorded SC: the label's goat value is
#   the oral route's, so off-label max(28, ceil(1.5 x 3)) = 28.
#   Typed names: max(28, table): closantel 56, toltrazuril 116, else 28;
#   'Albendazole/Closantel ... + Ivermectin SC' answered both: closantel 56.
#   A record naming nothing: 28 (UNNAMED).
R7_HOLD: dict[str, tuple[int, int]] = {
    "reg:fen": (16, 28),
    "reg:lev": (4, 28),
    "reg:clo": (56, 56),
    "reg:fen+lev": (16, 28),
    "reg:fen+clo": (56, 56),
    "reg:alb": (14, 28),
    "reg:oxy": (28, 28),
    "reg:ivm": (28, 28),
    "reg:amp": (28, 28),
    "reg:tol": (116, 116),
    "reg:vit": (28, 28),
    "reg:lev15": (4, 28),
    "typed:Closantel": (56, 56),
    "typed:Levamisole": (28, 28),
    "typed:Fenbendazole + Levamisole": (28, 28),
    "typed:Oxytetracycline LA": (28, 28),
    "typed:Toltrazuril": (116, 116),
    "typed:Liver tonic": (28, 28),
    "alts:Albendazole/Closantel oral + Ivermectin SC": (56, 56),
    "none:": (28, 28),
}
# A deworming record must give a dewormer (I18): these give none.
R7_NOT_A_DEWORMER = frozenset(
    {"reg:oxy", "reg:amp", "reg:tol", "typed:Oxytetracycline LA", "typed:Toltrazuril"}
)
R7_LEVAMISOLE = frozenset(
    {"reg:lev", "reg:lev15", "reg:fen+lev", "typed:Levamisole", "typed:Fenbendazole + Levamisole"}
)
R7_ALBENDAZOLE = frozenset({"reg:alb", "alts:Albendazole/Closantel oral + Ivermectin SC"})
R7_CLOSANTEL = frozenset(
    {
        "reg:clo",
        "reg:fen+clo",
        "typed:Closantel",
        "alts:Albendazole/Closantel oral + Ivermectin SC",
    }
)
R7_HEAP = frozenset({"reg:tol", "typed:Toltrazuril"})

# (route, course_days, dose day, animal): a covering set of the shapes.
# "today": dated today; "backdated": dated two days ago, given then;
# "dosed_today": dated two days ago, given today (dosed_on). The doe is at
# gestation day 99 today; the male is of the Bakrid lot (Bakrid in 20 days).
R7_SHAPES: tuple[tuple[str | None, int | None, str, str], ...] = (
    (None, None, "today", "male"),
    ("SC", None, "dosed_today", "male"),
    (None, 3, "backdated", "male"),
    (None, None, "today", "doe"),
    (None, 3, "today", "doe"),
    ("SC", 3, "dosed_today", "doe"),
    (None, 3, "backdated", "doe"),
)


def _r7_expected(
    key: str, event_type: str, route: str | None, course: int | None, dosing: str, animal: str
) -> tuple[bool, str, set[str], str | None]:
    """(refused, hold until, caution kinds, manure heap until), by hand."""
    festival = today() + timedelta(days=R7_BAKRID_IN_DAYS)
    first = days_ago(2) if dosing == "backdated" else today()
    days = course or (5 if key == "reg:amp" else 1)
    last = first + timedelta(days=days - 1)
    hold = R7_HOLD[key][1 if route == "SC" else 0]
    until = last + timedelta(days=hold)
    found: set[str] = set()
    if key in R7_CLOSANTEL and days > 1:
        # Q18: a closantel course is a dose on each day, under 21 days apart.
        found.add("SALICYLANILIDE_REPEAT")
    if animal == "male" and until >= festival:
        found.add("BAKRID_WITHDRAWAL")
    if animal == "doe":
        if key in R7_LEVAMISOLE and 99 + (last - today()).days >= 100:
            found.add("LEVAMISOLE_LATE_PREGNANCY")
        if key in R7_ALBENDAZOLE:
            found.add("ALBENDAZOLE_FEMALE")
    heap = (last + timedelta(days=42)).isoformat() if key in R7_HEAP else None
    refused = event_type == "DEWORMING" and key in R7_NOT_A_DEWORMER
    return refused, until.isoformat(), found, heap


@pytest.mark.parametrize("event_type", ["DEWORMING", "TREATMENT", "VITAMIN"])
async def test_r7_every_one_goat_record_holds_and_cautions_as_the_register_says(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, event_type: str
) -> None:
    """R4-R6, R11, R14, R16, R17, R22, I4, I5, I8 over a matrix of one-goat
    records: the check returns the hold and the marks worked out by hand from
    the register, the write refuses exactly the marks the check showed and
    stores, once each is answered, the check's hold, basis, heap, substances
    and marks. A deworming record giving no dewormer is refused by both."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    festival = today() + timedelta(days=R7_BAKRID_IN_DAYS)
    patch_bakrid(monkeypatch, festival)
    ids: dict[str, int] = {}
    for key, spec in R7_PRODUCTS.items():
        fields = dict(spec)
        name = str(fields.pop("name"))
        ids[key] = (await register_product(client, owner, name, **fields))["id"]
    problems: list[str] = []
    serial = 0
    for kind, value in R7_SOURCES:
        key = _r7_key(kind, value)
        for route, course, dosing, animal in R7_SHAPES:
            serial += 1
            label = f"{event_type} {key} route={route} course={course} {dosing} {animal}"
            if animal == "male":
                goat: int = (
                    await make_goat(
                        client,
                        owner,
                        f"R7-{serial}",
                        sex="M",
                        age_days=None,
                        date_of_birth=(festival - timedelta(days=420)).isoformat(),
                    )
                )["id"]
            else:
                goat = (await make_goat(client, owner, f"R7-{serial}", age_days=700))["id"]
                await pregnant_since(goat, farm_id, today() - timedelta(days=99))
            body: dict[str, Any] = {"type": event_type, "scope": "animal"}
            body["date"] = today() if dosing == "today" else days_ago(2)
            if dosing == "dosed_today":
                body["dosed_on"] = today()
            if isinstance(value, tuple):
                body["product_ids"] = [ids[item] for item in value]
            elif value:
                body["product_name"] = value
                if kind == "alts":
                    body["alternatives_given"] = ["albendazole", "closantel"]
            if route is not None:
                body["route"] = route
            if course is not None:
                body["course_days"] = course
            refused, until, expected, heap = _r7_expected(
                key, event_type, route, course, dosing, animal
            )
            check = await client.post(
                CHECK, json=_jsonable({**body, "animal_ids": [goat]}), headers=owner
            )
            # medicine-fu-01: every write names the prescribing vet and the
            # prescription (stored only on a row that needs them).
            write_body = _jsonable(
                {**body, "animal_id": goat, "vet_name": "Dr. Rao", "prescription_ref": "RX-1"}
            )
            first = await client.post("/api/health/events", json=write_body, headers=owner)
            if refused:
                if check.status_code != 422 or first.status_code != 422:
                    problems.append(
                        f"{label}: not refused ({check.status_code}, {first.status_code})"
                    )
                elif first.json().get("detail") != check.json().get("detail"):
                    problems.append(f"{label}: the check and the write refuse differently")
                continue
            if check.status_code != 200:
                problems.append(f"{label}: check {check.status_code} {check.text[:160]}")
                continue
            answer: dict[str, Any] = check.json()
            shown = {caution["kind"] for caution in answer["cautions"]}
            if answer.get("effective_until") != until:
                problems.append(
                    f"{label}: check holds to {answer.get('effective_until')}, not {until}"
                )
            if shown != expected:
                problems.append(f"{label}: check marks {sorted(shown)}, not {sorted(expected)}")
            if answer.get("manure_heap_until") != heap:
                problems.append(
                    f"{label}: check heap {answer.get('manure_heap_until')}, not {heap}"
                )
            if shown:
                if first.status_code != 409 or set(first.json()["params"]["kinds"]) != shown:
                    problems.append(f"{label}: the write's 409 differs: {first.text[:200]}")
                    continue
                acks = [
                    {"kind": caution["kind"], "animal_id": caution["animal_id"]}
                    for caution in answer["cautions"]
                ]
                first = await client.post(
                    "/api/health/events",
                    json={**write_body, "medicine_cautions_acknowledged": acks},
                    headers=owner,
                )
            if first.status_code != 201:
                problems.append(f"{label}: write {first.status_code} {first.text[:200]}")
                continue
            (row,) = await stored(goat)
            saved = (
                row.withdrawal_until.isoformat() if row.withdrawal_until else None,
                row.withdrawal_rule,
                row.manure_heap_until.isoformat() if row.manure_heap_until else None,
                sorted(row.substances or []),
                sorted(row.medicine_cautions or []),
            )
            checked = (
                answer.get("effective_until"),
                (answer.get("withdrawal") or {}).get("rule"),
                answer.get("manure_heap_until"),
                sorted(answer.get("substances") or []),
                sorted(shown),
            )
            if saved != checked:
                problems.append(f"{label}: stored {saved} but the check showed {checked}")
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------------------
# R14, R15, R17, R20, R29, I8, I15 on a pen: each goat's marks and hold come
# from what she got and from her own history (an earlier closantel 10 or 25
# days ago, a 3-day closantel course ending 20 days ago, three closantel
# doses this year, a levamisole or an organophosphate earlier today, or
# none), with a drug left out for every second goat and three does at
# gestation day 100, 99 and open. Worked by hand per goat; the check and the
# stored rows must agree with it.
# ---------------------------------------------------------------------------

R7_HISTORIES: tuple[str, ...] = (
    "none",
    "closantel_10_days_ago",
    "closantel_25_days_ago",
    "closantel_course_ending_20_days_ago",
    "closantel_3_this_year",
    "levamisole_today",
    "organophosphate_today",
)
R7_PEN_HOLD = {"fen": 16, "lev": 4, "clo": 56}
R7_PEN_PICKS: tuple[tuple[str, ...], ...] = (
    ("fen", "lev"),
    ("fen", "clo"),
    ("lev", "clo"),
    ("fen", "lev", "clo"),
)


async def _r7_give_history(
    client: httpx.AsyncClient, owner: dict[str, str], goat: int, history: str
) -> None:
    if history == "closantel_10_days_ago":
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            date=days_ago(10),
            product_name="Closantel",
        )
    elif history == "closantel_25_days_ago":
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            date=days_ago(25),
            product_name="Closantel",
        )
    elif history == "closantel_course_ending_20_days_ago":
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            date=days_ago(22),
            product_name="Closantel",
            course_days=3,
            medicine_cautions_acknowledged=[{"kind": "SALICYLANILIDE_REPEAT", "animal_id": goat}],
        )
    elif history == "closantel_3_this_year":
        for ago in (300, 200, 100):
            await record(
                client,
                owner,
                animal_id=goat,
                type="DEWORMING",
                date=days_ago(ago),
                product_name="Closantel",
            )
    elif history == "levamisole_today":
        await record(client, owner, animal_id=goat, type="DEWORMING", product_name="Levamisole")
    elif history == "organophosphate_today":
        await record(
            client,
            owner,
            animal_id=goat,
            type="TREATMENT",
            product_name="Chlorpyrifos spray",
            route="TOPICAL",
            medicine_cautions_acknowledged=[{"kind": "ORGANOPHOSPHATE", "animal_id": None}],
        )


def _r7_pen_marks(history: str, given: set[str], gestation: int | None) -> set[str]:
    found: set[str] = set()
    if "clo" in given:
        if history in ("closantel_10_days_ago", "closantel_course_ending_20_days_ago"):
            found.add("SALICYLANILIDE_REPEAT")
        if history in ("closantel_3_this_year", "closantel_course_ending_20_days_ago"):
            # Three doses (or a 3-day course) and today's: four in 365 days.
            found.add("CLOSANTEL_YEARLY_LIMIT")
    if "lev" in given:
        if history == "levamisole_today":
            found.add("DOUBLE_DOSE")
        if history == "organophosphate_today":
            found.add("LEVAMISOLE_WITH_ORGANOPHOSPHATE")
        if gestation is not None and gestation >= 100:
            found.add("LEVAMISOLE_LATE_PREGNANCY")
    return found


@pytest.mark.parametrize("picks", R7_PEN_PICKS, ids=["+".join(item) for item in R7_PEN_PICKS])
@pytest.mark.parametrize("rotation", range(len(R7_HISTORIES)))
async def test_r7_a_pen_marks_and_holds_each_goat_by_what_she_got_and_her_history(
    client: httpx.AsyncClient, picks: tuple[str, ...], rotation: int
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = {
        key: (
            await register_product(
                client,
                owner,
                str(R7_PRODUCTS[key]["name"]),
                composition=str(R7_PRODUCTS[key]["composition"]),
                ingredients=list(R7_PRODUCTS[key]["ingredients"]),
            )
        )["id"]
        for key in ("fen", "lev", "clo")
    }
    goats: list[int] = []
    history_of: dict[int, str] = {}
    gestation_of: dict[int, int | None] = {}
    for n in range(len(R7_HISTORIES)):
        goat: int = (await make_goat(client, owner, f"R7P-{n}", age_days=700))["id"]
        history = R7_HISTORIES[(n + rotation) % len(R7_HISTORIES)]
        # The history first, while she is open (a levamisole earlier today is
        # no late-pregnancy dose of its own here).
        await _r7_give_history(client, owner, goat, history)
        gestation = (100, 99, None)[n % 3]
        if gestation is not None:
            await pregnant_since(goat, farm_id, today() - timedelta(days=gestation))
        history_of[goat] = history
        gestation_of[goat] = gestation
        goats.append(goat)
    goats.sort()
    given: dict[int, set[str]] = {}
    omitted: list[dict[str, int]] = []
    for index, goat in enumerate(goats):
        left = {picks[index % len(picks)]} if index % 2 else set()
        given[goat] = set(picks) - left
        omitted += [{"animal_id": goat, "product_id": ids[key]} for key in sorted(left)]
    body: dict[str, Any] = {
        "type": "DEWORMING",
        "scope": "bucket",
        "product_ids": [ids[key] for key in picks],
        "omitted_products": omitted,
    }
    check = await client.post(CHECK, json={**body, "animal_ids": goats}, headers=owner)
    assert check.status_code == 200, check.text
    answer: dict[str, Any] = check.json()
    shown: dict[int, set[str]] = {goat: set() for goat in goats}
    for caution in answer["cautions"]:
        assert caution["animal_id"] in shown, caution
        shown[caution["animal_id"]].add(caution["kind"])
    problems: list[str] = []
    for goat in goats:
        expected = _r7_pen_marks(history_of[goat], given[goat], gestation_of[goat])
        if shown[goat] != expected:
            problems.append(
                f"goat {goat} ({history_of[goat]}, given {sorted(given[goat])}, gestation "
                f"{gestation_of[goat]}): check {sorted(shown[goat])}, register {sorted(expected)}"
            )
    write = await client.post(
        "/api/health/events",
        json={
            **body,
            "bucket": "FOUNDATION",
            "expected_animal_ids": goats,
            "medicine_cautions_acknowledged": [
                {"kind": caution["kind"], "animal_id": caution["animal_id"]}
                for caution in answer["cautions"]
            ],
        },
        headers=owner,
    )
    assert write.status_code == 201, write.text
    for goat in goats:
        row = (await stored(goat))[-1]
        hold = max(R7_PEN_HOLD[key] for key in given[goat])
        until = (today() + timedelta(days=hold)).isoformat()
        if row.withdrawal_until is None or row.withdrawal_until.isoformat() != until:
            problems.append(
                f"goat {goat} given {sorted(given[goat])}: stored {row.withdrawal_until}"
            )
        marks = _r7_pen_marks(history_of[goat], given[goat], gestation_of[goat])
        if sorted(row.medicine_cautions or []) != sorted(marks):
            problems.append(
                f"goat {goat}: stored marks {row.medicine_cautions}, not {sorted(marks)}"
            )
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------------------
# R12 / T08 (CAL-DEWORMING, LITTER-CHECKS doses; P2 step 5 "give each goat
# the dose the app shows ... never more than shown"): every dose line the
# check shows, worked out by hand from the goat's weight and the label's
# strength: fenbendazole and ivermectin by 5-kg band at its top weight, ml
# up; levamisole and the salicylanilides by her own weight from the dose day
# (a quarantined goat's arrival weight), ml down; the rest by own weight to
# the nearest 0.1 ml; a kid under 2 months by her own weight for every drug;
# levamisole diluted under 6 months; no albendazole for a female 6 months or
# older or in quarantine; no weight, or a stale one for levamisole or a
# salicylanilide: weigh first, and no ml.
# ---------------------------------------------------------------------------

R7_DOSE_PRODUCTS: dict[str, tuple[str, str, str, float]] = {
    "fen25": ("Fenbendazole 2.5%", "Fenbendazole 2.5% w/v", "fenbendazole", 25),
    "fen100": ("Fenbendazole 10%", "Fenbendazole 10% w/v", "fenbendazole", 100),
    "lev30": ("Levamisole 3%", "Levamisole HCl 3% w/v", "levamisole", 30),
    "lev15": ("Levamisole 1.5%", "Levamisole HCl 1.5% w/v", "levamisole", 15),
    "clo50": ("Closantel 5%", "Closantel 5% w/v", "closantel", 50),
    "ivm08": ("Ivermectin oral", "Ivermectin 0.08% w/v", "ivermectin", 0.8),
    "alb25": ("Albendazole 2.5%", "Albendazole 2.5% w/v", "albendazole", 25),
    "tol50": ("Toltrazuril 5%", "Toltrazuril 5% w/v", "toltrazuril", 50),
    "amp96": ("Amprolium 9.6%", "Amprolium 9.6% w/v", "amprolium", 96),
    "mox1": ("Moxidectin 0.1%", "Moxidectin 0.1% w/v", "moxidectin", 1),
    "oxc34": ("Oxyclozanide 3.4%", "Oxyclozanide 3.4% w/v", "oxyclozanide", 34),
    "tcb100": ("Triclabendazole 10%", "Triclabendazole 10% w/v", "triclabendazole", 100),
}
# The register's goat doses by mouth, mg per kg.
R7_MG_PER_KG = {
    "fenbendazole": Decimal(10),
    "levamisole": Decimal(12),
    "closantel": Decimal(10),
    "ivermectin": Decimal("0.4"),
    "albendazole": Decimal(20),
    "toltrazuril": Decimal(20),
    "amprolium": Decimal(50),
    "moxidectin": Decimal("0.4"),
    "oxyclozanide": Decimal(15),
    "triclabendazole": Decimal(12),
}
R7_BANDED = frozenset({"fenbendazole", "ivermectin"})
R7_NEVER_ABOVE = frozenset({"levamisole", "closantel", "oxyclozanide"})


def _r7_dose(
    substance: str, strength: Decimal, kg: Decimal, young: bool
) -> tuple[Decimal, Decimal, Decimal | None]:
    """(mg, ml, band) by hand."""
    band: Decimal | None = None
    basis = kg
    if substance in R7_BANDED and not young:
        band = (kg / 5).to_integral_value(rounding=ROUND_CEILING) * 5
        basis = band
    mg = R7_MG_PER_KG[substance] * basis
    rounding = (
        ROUND_CEILING
        if substance in R7_BANDED
        else ROUND_FLOOR
        if substance in R7_NEVER_ABOVE
        else ROUND_HALF_UP
    )
    return mg, (mg / strength).quantize(Decimal("0.1"), rounding=rounding), band


async def test_r7_every_dose_line_is_the_registers_dose_by_weight(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    day = today()
    products: dict[int, tuple[str, Decimal]] = {}
    for name, composition, substance, strength in R7_DOSE_PRODUCTS.values():
        made = await register_product(
            client, owner, name, composition=composition, ingredients=[(substance, strength)]
        )
        products[made["id"]] = (substance, Decimal(str(strength)))
    # (tag, sex, date of birth, weight and its day, bucket, purchase date)
    herd: list[tuple[str, str, date, tuple[float, date] | None, str | None, date | None]] = [
        ("R7D-BUCK", "M", day - timedelta(days=500), (22.4, day), None, None),
        ("R7D-KID7W", "M", day - timedelta(days=49), (6.2, day), None, None),
        ("R7D-KID4M", "M", add_months(day, -4), (12.0, day - timedelta(days=10)), None, None),
        ("R7D-DOELING", "F", add_months(day, -4), (13.3, day), "FEMALE_KIDS", None),
        ("R7D-F9M", "F", add_months(day, -9), (25.1, day), None, None),
        ("R7D-F5M", "F", add_months(day, -6) + timedelta(days=1), (19.9, day), "FEMALE_KIDS", None),
        ("R7D-B25", "M", day - timedelta(days=500), (25.0, day), None, None),
        ("R7D-B251", "M", day - timedelta(days=500), (25.1, day), None, None),
        ("R7D-NONE", "M", day - timedelta(days=500), None, None, None),
        (
            "R7D-ARRIVAL",
            "M",
            day - timedelta(days=400),
            (18.0, day - timedelta(days=3)),
            "QUARANTINE",
            day - timedelta(days=3),
        ),
    ]
    goats: dict[int, tuple[str, str, date, tuple[float, date] | None, str | None]] = {}
    for tag, sex, born, weight, bucket, bought in herd:
        extra: dict[str, Any] = {"date_of_birth": born.isoformat()}
        if bought is not None:
            extra["purchase_date"] = bought.isoformat()
        goat: int = (await make_goat(client, owner, tag, sex=sex, age_days=None, **extra))["id"]
        if weight is not None:
            await weigh(client, owner, goat, weight[0], weight[1])
        if bucket is not None:
            await set_bucket(goat, bucket)
        goats[goat] = (tag, sex, born, weight, bucket)
    problems: list[str] = []
    for product_id, (substance, mg_per_ml) in products.items():
        for goat, (tag, sex, born, weight, bucket) in goats.items():
            answer = await medicine_check(
                client,
                owner,
                type="TREATMENT",
                scope="animal",
                animal_ids=[goat],
                product_ids=[product_id],
            )
            lines = answer["doses"]
            if len(lines) != 1:
                problems.append(f"{substance} {tag}: {lines}")
                continue
            (line,) = lines
            months = (day.year - born.year) * 12 + day.month - born.month - (day.day < born.day)
            if (
                substance == "albendazole"
                and sex == "F"
                and (months >= 6 or bucket == "QUARANTINE")
            ):
                note: str | None = "NO_ALBENDAZOLE"
            elif weight is None or (
                substance in R7_NEVER_ABOVE and weight[1] != day and bucket != "QUARANTINE"
            ):
                note = "WEIGH_FIRST"
            else:
                note = None
            if line["note"] != note or (note is not None and line["ml"] is not None):
                problems.append(f"{substance} {tag}: {line['note']} {line['ml']}, not {note}")
                continue
            if note is not None or weight is None:
                continue
            mg, ml, band = _r7_dose(substance, mg_per_ml, Decimal(str(weight[0])), months < 2)
            shown = (
                Decimal(str(line["mg"])).quantize(Decimal("0.001")),
                Decimal(str(line["ml"])),
                Decimal(str(line["band_kg"])) if line["band_kg"] is not None else None,
                bool(line["dilute"]),
            )
            worked = (
                mg.quantize(Decimal("0.001")),
                ml,
                band,
                substance == "levamisole" and months < 6,
            )
            if shown != worked:
                problems.append(f"{substance} {tag}: shown {shown}, by hand {worked}")
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------------------
# R6 / R14 / R15 / I8 with a registered product: a seller's dose recorded
# with the farm's closantel product holds from the seller's date by the
# product's own rule, raises no caution on its own row, and counts for the
# farm's next closantel: one within 21 days of it is cautioned, naming the
# seller's date, in the check and the write.
# ---------------------------------------------------------------------------


async def test_r7_a_sellers_dose_of_a_registered_closantel_counts_for_the_next_dose(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = days_ago(5)
    goat: int = (
        await make_goat(
            client, owner, "R7-SELLER", sex="M", age_days=500, purchase_date=bought.isoformat()
        )
    )["id"]
    clo = await register_product(
        client,
        owner,
        "Closantel 5%",
        composition="Closantel 5% w/v",
        ingredients=[("closantel", 50)],
    )
    seller_day = bought - timedelta(days=10)
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            date=seller_day,
            product_ids=[clo["id"]],
            given_before_purchase=True,
        )
    ).json()
    assert event["withdrawal_until"] == (seller_day + timedelta(days=56)).isoformat()
    assert event["medicine_cautions"] == []
    assert [item["given"] for item in event["products"]] == [True]
    answer = await medicine_check(
        client, owner, type="DEWORMING", scope="animal", animal_ids=[goat], product_ids=[clo["id"]]
    )
    assert [(c["kind"], c["params"].get("date")) for c in answer["cautions"]] == [
        ("SALICYLANILIDE_REPEAT", seller_day.isoformat())
    ]
    refused = await record(
        client, owner, expect=409, animal_id=goat, type="DEWORMING", product_ids=[clo["id"]]
    )
    assert kinds(refused) == ["SALICYLANILIDE_REPEAT"]


# ---------------------------------------------------------------------------
# R9 / R18 / R11 (CAL-BAKRID B, D; CAL-ECTOPARASITE): a vaccination holds only
# by a registered vaccine's label (21 days; a nil label none; a cattle-only 14
# days the off-label max(28, 21) = 28), never by its text, whatever drug the
# text names; a footbath holds only for a drug it names (a pyrethroid dip
# typed by name: the typed-name floor of 28), never for zinc or formalin. A
# Bakrid-lot male is cautioned exactly when that hold reaches Bakrid, given
# today or under an earlier date and given today (dosed_on), and the write
# stores the check's hold and the mark.
# ---------------------------------------------------------------------------


async def test_r7_vaccination_and_footbath_records_hold_and_caution_as_the_register_says(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=R7_BAKRID_IN_DAYS)
    patch_bakrid(monkeypatch, festival)
    labelled = await register_product(
        client,
        owner,
        "HS oil vaccine",
        kind="VACCINE",
        route="SC",
        goat=21,
        programmes=["Haemorrhagic Septicaemia (HS)"],
    )
    nil = await register_product(
        client,
        owner,
        "Clostri ET",
        kind="VACCINE",
        route="SC",
        goat=0,
        nil=True,
        programmes=["Enterotoxaemia (ET)"],
    )
    cattle = await register_product(
        client,
        owner,
        "FMD cattle label",
        kind="VACCINE",
        route="IM",
        longest=14,
        programmes=["FMD"],
    )
    cases: tuple[tuple[str, dict[str, Any], int | None], ...] = (
        ("labelled", {"type": "VACCINE", "product_ids": [labelled["id"]]}, 21),
        ("nil", {"type": "VACCINE", "product_ids": [nil["id"]]}, None),
        ("cattle only", {"type": "VACCINE", "product_ids": [cattle["id"]]}, 28),
        ("typed", {"type": "VACCINE", "product_name": "Raksha PPR", "disease_target": "PPR"}, None),
        (
            "typed, a drug's name",
            {"type": "VACCINE", "product_name": "Oxytetracycline", "disease_target": "PPR"},
            None,
        ),
        ("dip", {"type": "FOOTBATH", "product_name": "Cypermethrin dip", "route": "TOPICAL"}, 28),
        ("zinc", {"type": "FOOTBATH", "product_name": "Zinc sulphate"}, None),
        ("formalin", {"type": "FOOTBATH", "product_name": "Formalin 5%"}, None),
    )
    problems: list[str] = []
    serial = 0
    for label, fields, hold in cases:
        for dosed_later in (False, True):
            for sex in ("M", "F"):
                serial += 1
                goat: int = (
                    await make_goat(
                        client,
                        owner,
                        f"R7V-{serial}",
                        sex=sex,
                        age_days=None,
                        date_of_birth=(festival - timedelta(days=420)).isoformat(),
                    )
                )["id"]
                body: dict[str, Any] = {"scope": "animal", **fields}
                body["date"] = days_ago(3) if dosed_later else today()
                if dosed_later:
                    body["dosed_on"] = today()
                until = (today() + timedelta(days=hold)).isoformat() if hold else None
                marks = (
                    ["BAKRID_WITHDRAWAL"]
                    if sex == "M" and until is not None and until >= festival.isoformat()
                    else []
                )
                case = f"{label}, dosed later {dosed_later}, {sex}"
                answer = await medicine_check(client, owner, **body, animal_ids=[goat])
                shown = sorted(caution["kind"] for caution in answer["cautions"])
                if (answer.get("effective_until"), shown) != (until, marks):
                    problems.append(
                        f"{case}: check {answer.get('effective_until')} {shown}, "
                        f"register {until} {marks}"
                    )
                # herd-round-deferrals-and-spacing repair 1 (RI9): a male of
                # the Bakrid lot is left out of every vaccine in the 28 days
                # before Bakrid (BAKRID_VACCINE; FMD and an unnamed vaccine in
                # the 60, BAKRID_FMD). Only that documented refusal is
                # answered: the dose given anyway is named.
                acknowledged = [
                    {"kind": caution["kind"], "animal_id": caution["animal_id"]}
                    for caution in answer["cautions"]
                ]
                payload = _jsonable(
                    {**body, "animal_id": goat, "medicine_cautions_acknowledged": acknowledged}
                )
                written = await client.post("/api/health/events", json=payload, headers=owner)
                if fields["type"] == "VACCINE" and sex == "M":
                    refused_for = deferred_refusal(written)
                    assert set(refused_for) == {goat}, (case, written.text)
                    assert refused_for[goat] in {"BAKRID_VACCINE", "BAKRID_FMD"}, case
                    written = await client.post(
                        "/api/health/events",
                        json={**payload, "vaccine_deferral_given_ids": [goat]},
                        headers=owner,
                    )
                if written.status_code != 201:
                    problems.append(f"{case}: write {written.status_code} {written.text[:200]}")
                    continue
                (row,) = await stored(goat)
                saved = row.withdrawal_until.isoformat() if row.withdrawal_until else None
                if (saved, sorted(row.medicine_cautions or [])) != (until, marks):
                    problems.append(f"{case}: stored {saved} {row.medicine_cautions}")
    assert not problems, "\n".join(problems)
