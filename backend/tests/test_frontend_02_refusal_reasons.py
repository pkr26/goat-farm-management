"""frontend-02 (UI-025, UI-017): herd and feed refusals carry a reason code with parameters.

Every herd refusal arrives as 409 LIFECYCLE_CONFLICT, and the client maps
that family code to its generic "refresh and try again" sentence. A sale
blocked by a medicine withdrawal, a movement restriction, a batch quarantine,
a pregnancy-pen move without a pregnancy and an illegal pen move can never
succeed on a retry, and the refusal hid the date and the remedy. A dispense
refused for short ready-mixed stock came back as raw English with the recipe
code.

The error body now carries RFC 9457 extension members next to ``detail`` and
``code``: ``reason`` (a stable code) and ``params`` (the values the client's
sentence needs). The English ``detail`` stays byte-identical for old clients,
and a refusal without a reason sends neither member.

WCAG 2.2 SC 3.3.1 (Error Identification) and SC 3.3.3 (Error Suggestion):
when the system knows the error and the fix, it must say so.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select

from app.db import get_sessionmaker
from app.main import create_app
from app.models import Animal, MovementRestrictionAction
from app.models.lifecycle import LEGAL_BUCKET_TRANSITIONS
from app.utils import today

from .conftest import OWNER_PW, owner_with_farm
from .test_animals_status_husbandry import change_status, make_animal, move_bucket
from .test_domain_audit_fixes import _sell, _source_transaction, _treat
from .test_feeding_extended import mix_ready
from .test_finance_extended import correction_payload
from .test_finance_extended import make_animal as make_finance_animal

WITHDRAWAL_DETAIL = "Sale/cull is blocked by medicine withdrawal through {until}"
RESTRICTION_DETAIL = (
    "Sale/cull is blocked by an active movement restriction; "
    "record an authorised health clearance first"
)
BATCH_QUARANTINE_DETAIL = (
    "Purchased quarantine animals must leave quarantine through the guarded batch task"
)
MIX = "MAINTENANCE_75_25"


async def _restrict(animal_id: int) -> None:
    """Place a general regulatory movement hold, in the shape migration
    d3f4a5b6c7d8 keeps (test_mutation38_livestock_terminal_status_restrictions)."""
    async with get_sessionmaker()() as db:
        row = (
            await db.execute(select(Animal).where(Animal.id == animal_id).with_for_update())
        ).scalar_one()
        row.movement_restricted = True
        row.restriction_reason = "Regulatory movement hold"
        row.restriction_version = 1
        db.add(
            MovementRestrictionAction(
                farm_id=row.farm_id,
                animal_id=row.id,
                restriction_version=1,
                action="PLACED",
                acted_at=row.created_at,
                acted_by_id=None,
                action_reference="Legacy restriction placement backfill",
                disease_target="Regulatory movement hold",
                health_event_id=None,
            )
        )
        await db.commit()


async def _batch_animal(client: httpx.AsyncClient, owner: dict[str, str]) -> dict[str, Any]:
    batch = await client.post(
        "/api/purchases/new",
        json={"date": today().isoformat(), "count": 1},
        headers=owner,
    )
    assert batch.status_code == 201, batch.text
    detail = await client.get(f"/api/purchases/{batch.json()['id']}", headers=owner)
    assert detail.status_code == 200, detail.text
    animals = detail.json()["animals"]
    assert len(animals) == 1
    animal: dict[str, Any] = animals[0]
    return animal


def _release_date() -> str:
    # The day-45 release duty is due on day 45 counting the purchase day as
    # day 1 (models.helpers.quarantine_schedule: batch.date + 44 days).
    return (today() + timedelta(days=44)).isoformat()


# ---------------------------------------------------------------------------
# WITHDRAWAL {until}
# ---------------------------------------------------------------------------
async def test_a_sale_inside_withdrawal_names_the_last_withdrawal_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    animal = await make_animal(client, owner, "WD-1")
    until = today() + timedelta(days=9)
    await _treat(client, owner, animal["id"], today(), until)

    refused = await change_status(client, owner, animal["id"], "SOLD", sale_price=5000)

    assert refused.status_code == 409, refused.text
    assert refused.json() == {
        "detail": WITHDRAWAL_DETAIL.format(until=until.isoformat()),
        "code": "LIFECYCLE_CONFLICT",
        "reason": "WITHDRAWAL",
        "params": {"until": until.isoformat()},
    }
    # A cull is held by the same withdrawal.
    culled = await change_status(client, owner, animal["id"], "CULLED")
    assert culled.status_code == 409, culled.text
    assert culled.json()["reason"] == "WITHDRAWAL"


async def test_a_sale_date_correction_inside_withdrawal_names_the_last_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    animal = await make_finance_animal(
        client,
        owner,
        tag="WD-CORRECT",
        purchase_date=(today() - timedelta(days=30)).isoformat(),
    )
    last_day = today() - timedelta(days=5)
    await _treat(client, owner, animal["id"], today() - timedelta(days=20), last_day)
    await _sell(client, owner, animal["id"], today())
    booked = await _source_transaction(client, owner, "ANIMAL_SALE")

    blocked = await client.post(
        f"/api/finance/transactions/{booked['id']}/correct",
        json=correction_payload(
            date=last_day.isoformat(), type="INCOME", category="ANIMAL_SALE", amount=4500.0
        ),
        headers=owner,
    )

    assert blocked.status_code == 409, blocked.text
    body = blocked.json()
    assert body["detail"] == WITHDRAWAL_DETAIL.format(until=last_day.isoformat())
    assert body["reason"] == "WITHDRAWAL"
    assert body["params"] == {"until": last_day.isoformat()}


# ---------------------------------------------------------------------------
# MOVEMENT_RESTRICTED
# ---------------------------------------------------------------------------
async def test_a_restricted_sale_and_a_restricted_move_say_movement_restricted(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    animal = await make_animal(client, owner, "MR-1")
    await _restrict(animal["id"])

    sale = await change_status(client, owner, animal["id"], "SOLD", sale_price=5000)
    assert sale.status_code == 409, sale.text
    assert sale.json() == {
        "detail": RESTRICTION_DETAIL,
        "code": "LIFECYCLE_CONFLICT",
        "reason": "MOVEMENT_RESTRICTED",
    }

    move = await move_bucket(client, owner, animal["id"], "BREEDING")
    assert move.status_code == 409, move.text
    assert move.json() == {
        "detail": "MR-1 has a recorded movement restriction or disease hold",
        "code": "LIFECYCLE_CONFLICT",
        "reason": "MOVEMENT_RESTRICTED",
    }


# ---------------------------------------------------------------------------
# IN_QUARANTINE {release_date}
# ---------------------------------------------------------------------------
async def test_a_manual_move_of_a_batch_quarantine_goat_names_the_release_date(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await _batch_animal(client, owner)

    refused = await move_bucket(client, owner, goat["id"], "FOUNDATION")

    assert refused.status_code == 409, refused.text
    assert refused.json() == {
        "detail": BATCH_QUARANTINE_DETAIL,
        "code": "LIFECYCLE_CONFLICT",
        "reason": "IN_QUARANTINE",
        "params": {"release_date": _release_date()},
    }


async def test_a_sale_of_a_batch_quarantine_goat_names_the_release_date(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await _batch_animal(client, owner)

    refused = await change_status(client, owner, goat["id"], "SOLD", sale_price=5000)

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["detail"].endswith(
        "is still in the 45-day quarantine protocol — complete or skip the protocol before selling"
    )
    assert body["reason"] == "IN_QUARANTINE"
    assert body["params"] == {"release_date": _release_date()}


async def test_a_sale_of_a_batchless_quarantine_goat_has_no_release_date(
    client: httpx.AsyncClient,
) -> None:
    """A historical import entered straight into QUARANTINE owns no batch and
    no release duty: it is moved out by hand, so the refusal names no date."""
    owner = await owner_with_farm(client)
    goat = await make_animal(client, owner, "Q-OLD", bucket="QUARANTINE")

    refused = await change_status(client, owner, goat["id"], "SOLD", sale_price=5000)

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["reason"] == "IN_QUARANTINE"
    assert "params" not in body


# ---------------------------------------------------------------------------
# NOT_PREGNANT
# ---------------------------------------------------------------------------
async def test_a_pregnancy_pen_move_without_a_pregnancy_says_not_pregnant(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_animal(client, owner, "NP-1")
    # The owner's history correction parks a doe with no pregnancy in
    # PREGNANCY_EARLY; the manual PREGNANCY_EARLY -> PREGNANCY_LATE edge is
    # legal, so the live-pregnancy guard is what refuses the move.
    parked = await move_bucket(
        client,
        owner,
        doe["id"],
        "PREGNANCY_EARLY",
        history_override=True,
        reason="Entered in the wrong pen",
    )
    assert parked.status_code == 200, parked.text

    refused = await move_bucket(client, owner, doe["id"], "PREGNANCY_LATE")

    assert refused.status_code == 409, refused.text
    assert refused.json() == {
        "detail": "Pregnancy movement requires a live pregnancy",
        "code": "LIFECYCLE_CONFLICT",
        "reason": "NOT_PREGNANT",
    }


# ---------------------------------------------------------------------------
# ILLEGAL_MOVE {from, to, allowed}
# ---------------------------------------------------------------------------
async def test_foundation_to_delivery_is_illegal_and_lists_the_allowed_pens(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_animal(client, owner, "IM-1")

    refused = await move_bucket(client, owner, doe["id"], "DELIVERY")

    assert refused.status_code == 409, refused.text
    assert refused.json() == {
        "detail": (
            "Illegal lifecycle transition FOUNDATION → DELIVERY; "
            "use the required breeding, health, kidding or quarantine workflow"
        ),
        "code": "LIFECYCLE_CONFLICT",
        "reason": "ILLEGAL_MOVE",
        # FOUNDATION -> MALE_KIDS is a manual edge too (animals-01), but only
        # for a male: a doe is never offered it.
        "params": {"from": "FOUNDATION", "to": "DELIVERY", "allowed": ["BREEDING"]},
    }


async def test_the_allowed_pens_follow_animals_01_edges_and_the_sex_guards(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_animal(client, owner, "IM-Q-F", bucket="QUARANTINE")
    buck = await make_animal(client, owner, "IM-Q-M", sex="M", bucket="QUARANTINE")

    doe_refused = await move_bucket(client, owner, doe["id"], "DELIVERY")
    buck_refused = await move_bucket(client, owner, buck["id"], "BREEDING")

    assert doe_refused.status_code == 409, doe_refused.text
    assert doe_refused.json()["params"] == {
        "from": "QUARANTINE",
        "to": "DELIVERY",
        # QUARANTINE -> DELIVERY is release-only (breeding-01); a batchless
        # doe leaves by hand to FOUNDATION or her kid pen.
        "allowed": ["FOUNDATION", "FEMALE_KIDS"],
    }
    assert buck_refused.status_code == 409, buck_refused.text
    assert buck_refused.json()["reason"] == "ILLEGAL_MOVE"
    # FOUNDATION is closed to new males (animals-01): his one manual exit
    # from QUARANTINE is the fattening pen.
    assert buck_refused.json()["params"] == {
        "from": "QUARANTINE",
        "to": "BREEDING",
        "allowed": ["MALE_KIDS"],
    }


def test_the_allowed_list_is_every_manual_edge_the_sex_guards_admit() -> None:
    """The service helper reads LEGAL_BUCKET_TRANSITIONS: a new manual edge
    shows up in the allowed list without a second table to keep in step."""
    from app.services.animals import manual_move_targets

    for sex in ("F", "M"):
        for (source, target), contexts in LEGAL_BUCKET_TRANSITIONS.items():
            if "manual" not in contexts:
                continue
            animal = Animal(sex=sex, current_bucket=source, status="ACTIVE")
            female_only = {
                "FOUNDATION",
                "FEMALE_KIDS",
                "RESTING",
                "PREGNANCY_EARLY",
                "PREGNANCY_LATE",
                "DELIVERY",
            }
            admitted = not (
                (target == "MALE_KIDS" and sex != "M") or (target in female_only and sex != "F")
            )
            assert (target in manual_move_targets(animal)) is admitted, (sex, source, target)
    # Pens with no manual exit list nothing.
    assert manual_move_targets(Animal(sex="F", current_bucket="DELIVERY", status="ACTIVE")) == []


# ---------------------------------------------------------------------------
# FEED_SHORTAGE {recipe_code, needed_kg, available_kg}
# ---------------------------------------------------------------------------
async def test_a_dispense_beyond_ready_stock_says_feed_shortage_with_the_kg(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await make_animal(client, owner, "FS-1")
    await mix_ready(client, owner, MIX, 100.0)

    refused = await client.post(
        "/api/feeding/dispense",
        json={"bucket": "FOUNDATION", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 140.5},
        headers=owner,
    )

    # Still a 400 (the request is invalid against the stock), with no family code.
    assert refused.status_code == 400, refused.text
    assert refused.json() == {
        "detail": f"{MIX}: need 140.500 kg ready feed, have 100.000 kg",
        "reason": "FEED_SHORTAGE",
        "params": {"recipe_code": MIX, "needed_kg": 140.5, "available_kg": 100.0},
    }


async def test_a_dispense_with_no_ready_mix_says_feed_shortage_with_zero_available(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await make_animal(client, owner, "FS-0")

    refused = await client.post(
        "/api/feeding/dispense",
        json={"bucket": "FOUNDATION", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 3},
        headers=owner,
    )

    assert refused.status_code == 400, refused.text
    body = refused.json()
    assert body["reason"] == "FEED_SHORTAGE"
    assert body["params"] == {"recipe_code": MIX, "needed_kg": 3.0, "available_kg": 0.0}


async def test_a_correction_beyond_ready_stock_says_feed_shortage(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await make_animal(client, owner, "FS-2")
    await mix_ready(client, owner, MIX, 100.0)
    fed = await client.post(
        "/api/feeding/dispense",
        json={"bucket": "FOUNDATION", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 90},
        headers=owner,
    )
    assert fed.status_code == 201, fed.text

    refused = await client.post(
        f"/api/feeding/records/{fed.json()['id']}/void",
        json={
            "reason": "Typed the wrong amount",
            "replacement": {
                "bucket": "FOUNDATION",
                "shift": "MORNING",
                "recipe_code": MIX,
                "qty_kg": 200,
            },
        },
        headers=owner,
    )

    assert refused.status_code == 400, refused.text
    body = refused.json()
    assert body["reason"] == "FEED_SHORTAGE"
    # The cancelled entry's 90 kg is back in the ready mix before the
    # replacement is checked against it.
    assert body["params"] == {"recipe_code": MIX, "needed_kg": 200.0, "available_kg": 100.0}


# ---------------------------------------------------------------------------
# OWNER_DELETE_BLOCKED
# ---------------------------------------------------------------------------
async def test_an_owner_account_deletion_says_owner_delete_blocked(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)

    refused = await client.request(
        "DELETE", "/api/auth/account", json={"current_password": OWNER_PW}, headers=owner
    )

    assert refused.status_code == 409, refused.text
    assert refused.json() == {
        "detail": (
            "Account deletion is unavailable while this account owns a farm; "
            "transfer ownership to a password-enabled active team member first."
        ),
        "code": "LIFECYCLE_CONFLICT",
        "reason": "OWNER_DELETE_BLOCKED",
    }


# ---------------------------------------------------------------------------
# The contract
# ---------------------------------------------------------------------------
async def test_a_refusal_without_a_reason_keeps_its_old_body(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    missing = await client.get("/api/animals/999999", headers=owner)
    assert missing.status_code == 404
    assert set(missing.json()) == {"detail"}


def test_error_out_documents_reason_and_params_as_optional() -> None:
    schema = create_app().openapi()["components"]["schemas"]["ErrorOut"]
    assert schema["required"] == ["detail"]
    assert {"detail", "code", "reason", "params"} <= set(schema["properties"])
    params = schema["properties"]["params"]
    # Nullable object of string / number / string-list values.
    object_branch = next(branch for branch in params["anyOf"] if branch.get("type") == "object")
    value_types = {branch.get("type") for branch in object_branch["additionalProperties"]["anyOf"]}
    assert value_types == {"string", "integer", "number", "array"}
