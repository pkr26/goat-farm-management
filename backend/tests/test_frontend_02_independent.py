"""frontend-02, independent tester: refusal reasons and their parameters.

The implementer's suite pins one example per reason. These cases aim at the
edges it leaves open:

* WITHDRAWAL names the LAST withdrawal day (the latest of several courses),
  that day is still refused and the next day sells.
* A suspected scheduled disease (not only a regulatory hold) says
  MOVEMENT_RESTRICTED, and the remedy the sentence gives (record a health
  clearance) really unblocks the sale.
* IN_QUARANTINE for a kid born in quarantine to a bought doe names its DAM's
  batch release; a batch whose release is no longer pending sends no reason
  at all (never the "move it out by hand" sentence a batch goat cannot obey).
* ILLEGAL_MOVE lists exactly the manual exits the pen's sex guards admit,
  for pens the implementer's API tests never reach (BREEDING, RECOVERY,
  MALE_KIDS, FEMALE_KIDS, a legacy male in FOUNDATION), an empty list is
  still sent, and a sex-guard, terminal-status or override path sends none.
* FEED_SHORTAGE carries fractional kg exactly, leaves stock and the entry
  untouched (a refused correction cancels nothing), is per farm, and the
  dry-roughage and mix shortages keep their old bodies.
* Refusals do not leak past permissions: a role without the permission gets
  its 403, never a reason.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import Animal, FeedFinishedStock, FeedingRecord, FeedInventory, Task
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .test_animals_status_husbandry import change_status, make_animal, move_bucket
from .test_breeding_01_independent import buy_batch, children_of, pregnancy
from .test_breeding_extended import bred_doe, post_kidding
from .test_domain_audit_fixes import _treat
from .test_feeding_extended import STOVER, inv_item, mix_ready, worker_headers
from .test_finance_extended import make_animal as make_finance_animal

MIX = "MAINTENANCE_75_25"
LIFECYCLE = "LIFECYCLE_CONFLICT"


def iso(day: date) -> str:
    return day.isoformat()


async def _set_bucket(animal_id: int, bucket: str) -> None:
    """Put an animal in a pen the API no longer lets it enter (a legacy row)."""
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == animal_id).values(current_bucket=bucket))
        await db.commit()


async def _ready_stock(farm_header: dict[str, str], recipe_code: str) -> float | None:
    async with get_sessionmaker()() as db:
        value = (
            await db.execute(
                select(FeedFinishedStock.qty_on_hand).where(
                    FeedFinishedStock.farm_id == int(farm_header["X-Farm-Id"]),
                    FeedFinishedStock.recipe_code == recipe_code,
                )
            )
        ).scalar_one_or_none()
    return None if value is None else float(value)


# ---------------------------------------------------------------------------
# WITHDRAWAL: the last day, the latest course, the day after
# ---------------------------------------------------------------------------
async def test_withdrawal_names_the_latest_course_and_its_last_day_is_still_refused(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    animal = await make_finance_animal(
        client, owner, tag="WD-EDGE", purchase_date=iso(today() - timedelta(days=40))
    )
    last_day = today() - timedelta(days=3)
    # Two courses: the later-ending one decides the date the owner is told.
    await _treat(
        client, owner, animal["id"], today() - timedelta(days=20), today() - timedelta(days=9)
    )
    await _treat(client, owner, animal["id"], today() - timedelta(days=12), last_day)

    on_last_day = await change_status(
        client, owner, animal["id"], "SOLD", sale_price=5000, date=iso(last_day)
    )
    assert on_last_day.status_code == 409, on_last_day.text
    assert on_last_day.json() == {
        "detail": f"Sale/cull is blocked by medicine withdrawal through {iso(last_day)}",
        "code": LIFECYCLE,
        "reason": "WITHDRAWAL",
        "params": {"until": iso(last_day)},
    }

    # A sale dated inside the earlier course is told the LATEST last day.
    earlier = await change_status(
        client, owner, animal["id"], "CULLED", date=iso(today() - timedelta(days=10))
    )
    assert earlier.status_code == 409, earlier.text
    assert earlier.json()["reason"] == "WITHDRAWAL"
    assert earlier.json()["params"] == {"until": iso(last_day)}

    # The day after the last withdrawal day the sale goes through.
    sold = await change_status(
        client,
        owner,
        animal["id"],
        "SOLD",
        sale_price=5000,
        date=iso(last_day + timedelta(days=1)),
    )
    assert sold.status_code == 200, sold.text


async def test_a_death_inside_withdrawal_is_not_refused_with_a_reason(
    client: httpx.AsyncClient,
) -> None:
    """DEAD is no sale or cull: the withdrawal must not refuse it at all."""
    owner = await owner_with_farm(client)
    animal = await make_animal(client, owner, "WD-DEAD")
    await _treat(client, owner, animal["id"], today(), today() + timedelta(days=7))

    dead = await change_status(
        client,
        owner,
        animal["id"],
        "DEAD",
        mortality_cause="Bloat",
        mortality_reported_at=iso(today()),
    )
    assert dead.status_code == 200, dead.text


# ---------------------------------------------------------------------------
# MOVEMENT_RESTRICTED: a suspected scheduled disease, and the remedy works
# ---------------------------------------------------------------------------
async def test_a_suspected_disease_says_movement_restricted_and_a_clearance_unblocks(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    animal = await make_animal(client, owner, "SSD-1")
    suspected = await client.post(
        "/api/health/events",
        json={
            "animal_id": animal["id"],
            "date": iso(today()),
            "type": "TREATMENT",
            "disease_target": "PPR concern",
            "suspected_scheduled_disease": True,
            "authority_notified_at": iso(today()),
            "isolation_started_at": iso(today()),
            # medicine-register (CAL-BAKRID): a treatment naming no medicine
            # holds 28 days unless it says none was given; this report gave
            # none, so only the movement hold blocks the sale.
            "no_medicine_given": True,
        },
        headers=owner,
    )
    assert suspected.status_code == 201, suspected.text

    sale = await change_status(client, owner, animal["id"], "SOLD", sale_price=5000)
    assert sale.status_code == 409, sale.text
    assert sale.json()["reason"] == "MOVEMENT_RESTRICTED"
    assert "params" not in sale.json()
    move = await move_bucket(client, owner, animal["id"], "BREEDING")
    assert move.status_code == 409, move.text
    assert move.json()["reason"] == "MOVEMENT_RESTRICTED"
    assert "params" not in move.json()

    # The sentence says "record a health clearance first": doing exactly that
    # lets the sale through.
    cleared = await client.post(
        f"/api/health/restrictions/{animal['id']}/clear",
        json={"clearance_reference": "AHD-NZB-1", "expected_restriction_version": 1},
        headers=owner,
    )
    assert cleared.status_code == 204, cleared.text
    sold = await change_status(client, owner, animal["id"], "SOLD", sale_price=5000)
    assert sold.status_code == 200, sold.text


# ---------------------------------------------------------------------------
# IN_QUARANTINE: kids born in quarantine, and a release no longer pending
# ---------------------------------------------------------------------------
async def test_a_kid_born_in_quarantine_names_its_dams_batch_release(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=20)
    _batch_id, (dam,) = await buy_batch(client, owner, bought)
    body = await pregnancy(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client, owner, body["id"], date=iso(bought + timedelta(days=2)), kids=[{"sex": "M"}]
    )
    assert kidded.status_code == 201, kidded.text
    (kid,) = await children_of(dam)
    release = iso(bought + timedelta(days=44))

    kid_move = await move_bucket(client, owner, kid.id, "MALE_KIDS")
    assert kid_move.status_code == 409, kid_move.text
    assert kid_move.json() == {
        "detail": (
            "Kids born in quarantine leave it with their dam's purchase batch, "
            "through the guarded batch task"
        ),
        "code": LIFECYCLE,
        "reason": "IN_QUARANTINE",
        "params": {"release_date": release},
    }

    kid_sale = await change_status(client, owner, kid.id, "SOLD", sale_price=3000)
    assert kid_sale.status_code == 409, kid_sale.text
    assert kid_sale.json()["reason"] == "IN_QUARANTINE"
    assert kid_sale.json()["params"] == {"release_date": release}

    dam_sale = await change_status(client, owner, dam, "SOLD", sale_price=9000)
    assert dam_sale.status_code == 409, dam_sale.text
    assert dam_sale.json()["reason"] == "IN_QUARANTINE"
    assert dam_sale.json()["params"] == {"release_date": release}


async def test_a_batch_goat_whose_release_is_no_longer_pending_gets_no_reason(
    client: httpx.AsyncClient,
) -> None:
    """With no release pending there is no date, and the batch goat still
    cannot be moved out by hand: the body must not carry IN_QUARANTINE
    without a date (which the client reads as "move it out of quarantine
    first", an instruction this goat's move would refuse)."""
    owner = await owner_with_farm(client)
    batch_id, (goat,) = await buy_batch(client, owner, today() - timedelta(days=5))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.purchase_batch_id == batch_id, Task.category == "BUCKET_MOVE")
            .values(status="SKIPPED", skipped_at=utcnow(), skip_reason="Owner skipped")
        )
        await db.commit()

    sale = await change_status(client, owner, goat, "SOLD", sale_price=5000)
    assert sale.status_code == 409, sale.text
    assert set(sale.json()) == {"detail", "code"}
    move = await move_bucket(client, owner, goat, "FOUNDATION")
    assert move.status_code == 409, move.text
    assert set(move.json()) == {"detail", "code"}


async def test_a_quarantine_cull_is_still_allowed(client: httpx.AsyncClient) -> None:
    """Only the sale is fenced: destroying a sick quarantined goat is a
    disease response and gets no refusal."""
    owner = await owner_with_farm(client)
    _batch_id, (goat,) = await buy_batch(client, owner, today() - timedelta(days=5))
    culled = await change_status(client, owner, goat, "CULLED")
    assert culled.status_code == 200, culled.text


# ---------------------------------------------------------------------------
# NOT_PREGNANT on the PREGNANCY_LATE -> DELIVERY edge
# ---------------------------------------------------------------------------
async def test_a_late_pregnancy_doe_without_a_pregnancy_cannot_go_to_delivery(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_animal(client, owner, "NP-LATE")
    parked = await move_bucket(
        client, owner, doe["id"], "PREGNANCY_LATE", history_override=True, reason="Wrong pen"
    )
    assert parked.status_code == 200, parked.text

    refused = await move_bucket(client, owner, doe["id"], "DELIVERY")
    assert refused.status_code == 409, refused.text
    assert refused.json() == {
        "detail": "Pregnancy movement requires a live pregnancy",
        "code": LIFECYCLE,
        "reason": "NOT_PREGNANT",
    }


# ---------------------------------------------------------------------------
# ILLEGAL_MOVE: the allowed list from other pens, and when no reason is sent
# ---------------------------------------------------------------------------
async def test_the_allowed_list_from_breeding_male_kids_and_female_kids(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_finance_animal(client, owner, tag="IM-BR", bucket="BREEDING")
    buckling = await make_animal(client, owner, "IM-MK", sex="M")
    doeling = await make_animal(
        client,
        owner,
        "IM-FK",
        bucket="FEMALE_KIDS",
        date_of_birth=iso(today() - timedelta(days=120)),
    )

    from_breeding = await move_bucket(client, owner, doe["id"], "FOUNDATION")
    assert from_breeding.status_code == 409, from_breeding.text
    assert from_breeding.json()["reason"] == "ILLEGAL_MOVE"
    assert from_breeding.json()["params"] == {
        "from": "BREEDING",
        "to": "FOUNDATION",
        "allowed": ["RESTING"],
    }

    from_male_kids = await move_bucket(client, owner, buckling["id"], "QUARANTINE")
    assert from_male_kids.status_code == 409, from_male_kids.text
    assert from_male_kids.json()["params"] == {
        "from": "MALE_KIDS",
        "to": "QUARANTINE",
        "allowed": ["BREEDING"],
    }

    from_female_kids = await move_bucket(client, owner, doeling["id"], "RESTING")
    assert from_female_kids.status_code == 409, from_female_kids.text
    assert from_female_kids.json()["params"] == {
        "from": "FEMALE_KIDS",
        "to": "RESTING",
        # In the Bucket enum's order.
        "allowed": ["FOUNDATION", "BREEDING"],
    }


async def test_a_legacy_male_in_foundation_is_offered_his_two_exits(
    client: httpx.AsyncClient,
) -> None:
    """animals-01: a male an older release put in FOUNDATION moves on to
    MALE_KIDS or BREEDING by hand; both edges are his, in enum order."""
    owner = await owner_with_farm(client)
    buck = await make_animal(client, owner, "IM-LEG", sex="M")
    await _set_bucket(buck["id"], "FOUNDATION")

    refused = await move_bucket(client, owner, buck["id"], "QUARANTINE")
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "ILLEGAL_MOVE"
    assert refused.json()["params"] == {
        "from": "FOUNDATION",
        "to": "QUARANTINE",
        "allowed": ["BREEDING", "MALE_KIDS"],
    }


async def test_a_pen_with_no_manual_exit_still_sends_the_empty_list(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_animal(client, owner, "IM-REC")
    parked = await move_bucket(
        client, owner, doe["id"], "RECOVERY", history_override=True, reason="Kidded off-app"
    )
    assert parked.status_code == 200, parked.text

    refused = await move_bucket(client, owner, doe["id"], "BREEDING")
    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["reason"] == "ILLEGAL_MOVE"
    # The empty list is the client's cue for "no pen can be chosen by hand".
    assert body["params"] == {"from": "RECOVERY", "to": "BREEDING", "allowed": []}


async def test_sex_guard_terminal_and_override_paths_send_no_move_reason(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    buckling = await make_animal(client, owner, "IM-SEX", sex="M")
    sex_refused = await move_bucket(client, owner, buckling["id"], "FOUNDATION")
    assert sex_refused.status_code == 409, sex_refused.text
    assert sex_refused.json() == {
        "detail": "Only female animals may enter FOUNDATION",
        "code": LIFECYCLE,
    }

    dead = await make_animal(client, owner, "IM-DEAD")
    died = await change_status(
        client,
        owner,
        dead["id"],
        "DEAD",
        mortality_cause="Bloat",
        mortality_reported_at=iso(today()),
    )
    assert died.status_code == 200, died.text
    dead_move = await move_bucket(client, owner, dead["id"], "BREEDING")
    assert dead_move.status_code == 409, dead_move.text
    assert set(dead_move.json()) == {"detail", "code"}

    # The owner's history override bypasses the matrix: no ILLEGAL_MOVE.
    doe = await make_animal(client, owner, "IM-OVR")
    override = await move_bucket(
        client, owner, doe["id"], "RESTING", history_override=True, reason="Entered wrong"
    )
    assert override.status_code == 200, override.text


async def test_a_role_without_the_permission_gets_its_403_and_no_reason(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_animal(client, owner, "IM-PERM")
    feeder = await worker_headers(client, owner, "FEEDER", "feeder-fe02@farm.in")
    mover = await worker_headers(client, owner, "MOVER", "mover-fe02@farm.in")

    denied = await move_bucket(client, feeder, doe["id"], "DELIVERY")
    assert denied.status_code == 403, denied.text
    assert "reason" not in denied.json() and "params" not in denied.json()

    # The Animal Mover, who may move, is told why the move is illegal.
    refused = await move_bucket(client, mover, doe["id"], "DELIVERY")
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "ILLEGAL_MOVE"
    assert refused.json()["params"]["allowed"] == ["BREEDING"]


# ---------------------------------------------------------------------------
# FEED_SHORTAGE: exact kg, nothing written, per farm, other shortages unchanged
# ---------------------------------------------------------------------------
async def test_a_shortage_carries_fractional_kg_exactly_and_writes_nothing(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await make_animal(client, owner, "FS-FRAC")
    await mix_ready(client, owner, MIX, 10.25)
    before = await _ready_stock(owner, MIX)
    assert before == 10.25

    refused = await client.post(
        "/api/feeding/dispense",
        json={"bucket": "FOUNDATION", "shift": "NIGHT", "recipe_code": MIX, "qty_kg": 12.125},
        headers=owner,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json() == {
        "detail": f"{MIX}: need 12.125 kg ready feed, have 10.250 kg",
        "reason": "FEED_SHORTAGE",
        "params": {"recipe_code": MIX, "needed_kg": 12.125, "available_kg": 10.25},
    }
    assert await _ready_stock(owner, MIX) == before
    async with get_sessionmaker()() as db:
        records = (
            await db.execute(
                select(FeedingRecord.id).where(FeedingRecord.farm_id == int(owner["X-Farm-Id"]))
            )
        ).all()
    assert records == []

    # Exactly the stock on hand is no shortage.
    exact = await client.post(
        "/api/feeding/dispense",
        json={"bucket": "FOUNDATION", "shift": "NIGHT", "recipe_code": MIX, "qty_kg": 10.25},
        headers=owner,
    )
    assert exact.status_code == 201, exact.text
    # Now the stock row exists at zero: the next dispense says 0 available.
    empty = await client.post(
        "/api/feeding/dispense",
        json={"bucket": "FOUNDATION", "shift": "NIGHT", "recipe_code": MIX, "qty_kg": 0.5},
        headers=owner,
    )
    assert empty.status_code == 400, empty.text
    assert empty.json()["params"] == {"recipe_code": MIX, "needed_kg": 0.5, "available_kg": 0.0}


async def test_a_refused_correction_cancels_nothing(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    await make_animal(client, owner, "FS-CORR")
    await mix_ready(client, owner, MIX, 50.0)
    fed = await client.post(
        "/api/feeding/dispense",
        json={"bucket": "FOUNDATION", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 20},
        headers=owner,
    )
    assert fed.status_code == 201, fed.text
    assert await _ready_stock(owner, MIX) == 30.0

    refused = await client.post(
        f"/api/feeding/records/{fed.json()['id']}/void",
        json={
            "reason": "Wrong amount",
            "replacement": {
                "bucket": "FOUNDATION",
                "shift": "MORNING",
                "recipe_code": MIX,
                "qty_kg": 75,
            },
        },
        headers=owner,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["reason"] == "FEED_SHORTAGE"
    assert refused.json()["params"] == {"recipe_code": MIX, "needed_kg": 75.0, "available_kg": 50.0}
    # The entry is still live and the ready mix is where it was.
    async with get_sessionmaker()() as db:
        voided_at = (
            await db.execute(
                select(FeedingRecord.voided_at).where(FeedingRecord.id == fed.json()["id"])
            )
        ).scalar_one()
    assert voided_at is None
    assert await _ready_stock(owner, MIX) == 30.0


async def test_another_farms_ready_mix_never_counts(client: httpx.AsyncClient) -> None:
    rich = await owner_with_farm(client, email="rich@farm.in", farm_name="Rich Farm")
    await mix_ready(client, rich, MIX, 100.0)
    poor = await owner_with_farm(client, email="poor@farm.in", farm_name="Poor Farm")
    await make_animal(client, poor, "FS-POOR")

    refused = await client.post(
        "/api/feeding/dispense",
        json={"bucket": "FOUNDATION", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 5},
        headers=poor,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["params"] == {"recipe_code": MIX, "needed_kg": 5.0, "available_kg": 0.0}


async def test_a_retried_keyed_shortage_says_the_same_and_stays_retryable(
    client: httpx.AsyncClient,
) -> None:
    """A refusal is never stored as the key's answer: the same key, sent again
    after mixing, records the dispense."""
    owner = await owner_with_farm(client)
    await make_animal(client, owner, "FS-KEY")
    keyed = owner | {"Idempotency-Key": "fe02-shortage-retry"}
    payload: dict[str, Any] = {
        "bucket": "FOUNDATION",
        "shift": "MORNING",
        "recipe_code": MIX,
        "qty_kg": 4,
    }
    first = await client.post("/api/feeding/dispense", json=payload, headers=keyed)
    second = await client.post("/api/feeding/dispense", json=payload, headers=keyed)
    assert first.status_code == second.status_code == 400
    assert first.json() == second.json()
    assert first.json()["reason"] == "FEED_SHORTAGE"

    await mix_ready(client, owner, MIX, 10.0)
    third = await client.post("/api/feeding/dispense", json=payload, headers=keyed)
    assert third.status_code == 201, third.text


async def test_dry_roughage_and_mixing_shortages_keep_their_old_bodies(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await make_animal(client, owner, "FS-DRY")
    stover = await inv_item(client, owner, STOVER)
    on_hand = float(stover["qty_on_hand"])
    async with get_sessionmaker()() as db:
        assert (
            await db.execute(select(FeedInventory.id).where(FeedInventory.id == stover["id"]))
        ).scalar_one() == stover["id"]

    dry = await client.post(
        "/api/feeding/dispense",
        json={
            "bucket": "FOUNDATION",
            "shift": "MORNING",
            "recipe_code": "DRY_ROUGHAGE_ONLY",
            "qty_kg": on_hand + 5,
        },
        headers=owner,
    )
    assert dry.status_code == 400, dry.text
    assert set(dry.json()) == {"detail"}
    assert dry.json()["detail"].startswith(f"{STOVER}: need ")

    # Mixing with no ingredients on hand: the ingredient lines, no reason.
    mix = await client.post(
        "/api/feeding/mix",
        json={"recipe_code": MIX, "batch_kg": 500.0},
        headers=owner | {"Idempotency-Key": "fe02-mix-short"},
    )
    assert mix.status_code == 400, mix.text
    assert set(mix.json()) == {"detail"}


async def test_following_the_allowed_pen_cannot_strand_a_bred_doe(
    client: httpx.AsyncClient,
) -> None:
    """A served doe in BREEDING pushed by hand to a pregnancy pen is told
    "Allowed: RESTING". The advice is the matrix's, not her facts: following
    it must still be refused while her service is open, so the sentence can
    never move a possibly pregnant doe out of the reproductive pens."""
    owner = await owner_with_farm(client)
    doe, _buck, _service = await bred_doe(client, owner, "IM-BRED")

    refused = await move_bucket(client, owner, doe["id"], "PREGNANCY_EARLY")
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "ILLEGAL_MOVE"
    assert refused.json()["params"]["allowed"] == ["RESTING"]

    followed = await move_bucket(client, owner, doe["id"], "RESTING")
    assert followed.status_code == 409, followed.text
    assert followed.json()["detail"] == (
        "Resolve the doe's open breeding before moving her to RESTING"
    )
    async with get_sessionmaker()() as db:
        bucket = (
            await db.execute(select(Animal.current_bucket).where(Animal.id == doe["id"]))
        ).scalar_one()
    assert bucket == "BREEDING"
