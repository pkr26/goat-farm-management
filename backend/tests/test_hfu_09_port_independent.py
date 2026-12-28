"""hfu-09-port, independent verification (round 1).

Written by an independent tester against the approved plan and the spec, not
the implementer's reasoning. Each test drives the real API on the test
database and aims at what the implementer's own matrix leaves implicit:

* the withdrawal boundary (a hold ending TODAY is current), for the creator
  and the owner, and two holds on one goat (only the voided one is lifted);
* the authorization matrix with the real role presets (a VET creator, a
  MANAGER with health.manage, a BUYER with health.view only) and tenancy,
  for both the void and its preview;
* the ledger over an uneven paise split voided in two steps and then as a
  whole entry, with the animals' lifetime P&L following the books;
* entry_id and created_by_id on new records, and the history read keeping
  voided rows with who voided them;
* a departed goat's costed record;
* the preview leaving no trace however often it runs, and the void after it
  issuing exactly one catch-up that the cadence sweep neither duplicates nor
  closes;
* the schedule page counting each brand-named linked dose for its own
  programme only (the shared predicate now reads linked rows' text too).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text

from app.db import get_sessionmaker
from app.models import HealthRound, HealthRoundCoverage, Task

from . import test_health_event_void
from .business_day import pin_business_day
from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import purchase_batch, run_ensure
from .test_feeding_extended import worker_headers
from .test_health_event_void import (
    ALREADY_VOIDED,
    CATCH_UP_KEY,
    FMD_ROUND_TITLE,
    FMD_TITLE_ARGS,
    OWNER_ONLY,
    WITHDRAWAL_ACK,
    adult,
    ago,
    batch_duty,
    catch_up_rounds,
    event_column,
    farm_today,
    health_transactions,
    preview,
    progress,
    record,
    record_batch_duty,
    record_pen,
    round_targets,
    schedule_row,
    vaccine,
    void,
    voided_ok,
)
from .test_hfu_02_release_rounds import (
    PPR_TITLE,
    batch_animals,
    coverage,
    dose,
    dose_through_round,
    herd_round,
    ist_morning,
    task_row,
)
from .test_young_stock_course import seed_dose
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects


async def treatment(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    *,
    until: date,
    on: date | None = None,
    product: str = "Oxytetracycline LA",
) -> int:
    """One goat's TREATMENT record holding her from sale until ``until``."""
    (event,) = await record(
        client,
        headers,
        {
            "scope": "animal",
            "animal_id": animal_id,
            "type": "TREATMENT",
            "product_name": product,
            "date": (on or farm_today()).isoformat(),
            "withdrawal_until": until.isoformat(),
            # medicine-register (CAL-BAKRID): these holds are typed shorter
            # than the goat table's 28 days, so they carry the vet's authority.
            "withdrawal_authority": "Dr. Rao, Rx 12",
            # medicine-fu-01 (pa-22): the antibiotic's or NSAID's prescription.
            "vet_name": "Dr. Rao",
            "prescription_ref": "Rx 12",
        },
    )
    return json_int(event["id"])


async def sell(client: httpx.AsyncClient, headers: Headers, animal_id: int) -> httpx.Response:
    return await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": "SOLD", "sale_price": 9000},
        headers=headers,
    )


async def log_rows(client: httpx.AsyncClient, headers: Headers) -> dict[int, JsonObject]:
    listed = await client.get("/api/health/events?limit=200", headers=headers)
    assert listed.status_code == 200, listed.text
    return {json_int(row["id"]): row for row in json_objects(listed.json()["events"])}


async def health_cost(client: httpx.AsyncClient, headers: Headers, animal_id: int) -> float:
    read = await client.get(f"/api/finance/animals/{animal_id}/lifetime-pnl", headers=headers)
    assert read.status_code == 200, read.text
    return float(read.json()["health_cost"])


async def table_counts(farm_id: int) -> tuple[int, int, int]:
    """Tasks, health rounds and round coverage rows of the farm."""
    async with get_sessionmaker()() as db:
        tasks = (
            await db.execute(select(func.count()).select_from(Task).where(Task.farm_id == farm_id))
        ).scalar_one()
        rounds = (
            await db.execute(
                select(func.count()).select_from(HealthRound).where(HealthRound.farm_id == farm_id)
            )
        ).scalar_one()
        coverage = (
            await db.execute(
                select(func.count())
                .select_from(HealthRoundCoverage)
                .where(HealthRoundCoverage.farm_id == farm_id)
            )
        ).scalar_one()
    return int(tasks), int(rounds), int(coverage)


# ---------------------------------------------------------------------------
# Withdrawal: a hold ending today is current; only the voided hold lifts
# ---------------------------------------------------------------------------
async def test_a_withdrawal_ending_today_is_current_for_the_creator_and_the_owner(
    client: httpx.AsyncClient,
) -> None:
    """withdrawal_until == today still holds the goat (the sale guard reads
    withdrawal_until >= the sale day): the creator may not void it (owner
    only), the owner needs the acknowledgement, and the preview names the
    date. After the void the goat can be sold today."""
    owner = await owner_with_farm(client)
    vet = await worker_headers(client, owner, "VET", "wd-today-vet@farm.in")
    goat = await adult(client, owner, "WD-TODAY")
    held = await treatment(client, vet, goat, until=farm_today(), on=ago(4))

    assert (await sell(client, owner, goat)).status_code == 409

    by_creator = await void(client, vet, held, lift=True)
    assert by_creator.status_code == 403, by_creator.text
    assert by_creator.json()["detail"] == OWNER_ONLY
    creator_preview = await preview(client, vet, held)
    assert creator_preview.status_code == 403, creator_preview.text

    looked = await preview(client, owner, held)
    assert looked.status_code == 200, looked.text
    assert looked.json()["withdrawal_until"] == farm_today().isoformat()

    unconfirmed = await void(client, owner, held)
    assert unconfirmed.status_code == 409, unconfirmed.text
    assert unconfirmed.json()["detail"] == WITHDRAWAL_ACK
    assert await event_column(held, "voided_at") is None

    await voided_ok(client, owner, held, lift=True)
    sold = await sell(client, owner, goat)
    assert sold.status_code == 200, sold.text


async def test_the_creator_voids_a_hold_that_ended_yesterday_without_a_confirmation(
    client: httpx.AsyncClient,
) -> None:
    """A withdrawal that ended yesterday holds nothing: the creator's own
    same-day record is theirs to void, with no acknowledgement, and the
    preview reports no withdrawal."""
    owner = await owner_with_farm(client)
    vet = await worker_headers(client, owner, "VET", "wd-ended-vet@farm.in")
    goat = await adult(client, owner, "WD-ENDED")
    ended = await treatment(client, vet, goat, until=ago(1), on=ago(6))
    looked = await preview(client, vet, ended)
    assert looked.status_code == 200, looked.text
    assert looked.json()["withdrawal_until"] is None
    body = await voided_ok(client, vet, ended)
    assert [json_int(row["id"]) for row in json_objects(body["voided"])] == [ended]


async def test_voiding_one_of_two_holds_lifts_only_that_hold(client: httpx.AsyncClient) -> None:
    """A goat with two live withdrawals: voiding the longer one leaves the
    shorter one holding her; voiding that too frees the sale."""
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "WD-TWO")
    longer = await treatment(client, owner, goat, until=farm_today() + timedelta(days=12))
    shorter = await treatment(
        client, owner, goat, until=farm_today() + timedelta(days=3), product="Meloxicam"
    )
    await voided_ok(client, owner, longer, lift=True)
    still = await sell(client, owner, goat)
    assert still.status_code == 409, still.text
    await voided_ok(client, owner, shorter, lift=True)
    sold = await sell(client, owner, goat)
    assert sold.status_code == 200, sold.text


# ---------------------------------------------------------------------------
# Who may void, and tenancy, for the void and the preview
# ---------------------------------------------------------------------------
async def test_role_presets_and_tenancy_for_the_void_and_its_preview(
    client: httpx.AsyncClient,
) -> None:
    """The VET who recorded it may void it the same day; a MANAGER (who holds
    health.manage) may not; a BUYER (health.view only) may not even preview
    it; another farm's owner gets 404 from both routes; the log keeps the
    voided record with who voided it and why."""
    owner = await owner_with_farm(client)
    vet = await worker_headers(client, owner, "VET", "roles-vet@farm.in")
    manager = await worker_headers(client, owner, "MANAGER", "roles-manager@farm.in")
    buyer = await worker_headers(client, owner, "BUYER", "roles-buyer@farm.in")
    goat = await adult(client, owner, "ROLES-1")
    event_id = await dose(client, vet, goat, "PPR", farm_today())

    for headers in (manager, buyer):
        assert (await preview(client, headers, event_id)).status_code == 403
        refused = await void(client, headers, event_id, ask_again=False)
        assert refused.status_code == 403, refused.text
    manager_refusal = await void(client, manager, event_id, ask_again=False)
    assert manager_refusal.json()["detail"] == OWNER_ONLY

    stranger = await owner_with_farm(client, email="roles-other@farm.in", farm_name="Other")
    assert (await preview(client, stranger, event_id)).status_code == 404
    assert (await void(client, stranger, event_id, ask_again=False)).status_code == 404
    assert event_id not in await log_rows(client, stranger)
    assert await event_column(event_id, "voided_at") is None

    assert (await preview(client, vet, event_id)).status_code == 200
    await voided_ok(client, vet, event_id, ask_again=False, reason="  Wrong goat, typo  ")
    row = (await log_rows(client, owner))[event_id]
    assert row["voided_at"] is not None
    assert row["void_reason"] == "Wrong goat, typo"
    vet_id = await event_column(event_id, "created_by_id")
    assert row["voided_by_id"] == vet_id
    assert row["created_by_id"] == vet_id
    # Voided now: the owner's preview and void both answer 409, the creator's too.
    for headers in (owner, vet):
        again = await preview(client, headers, event_id)
        assert again.status_code == 409, again.text
        assert again.json()["detail"] == ALREADY_VOIDED


# ---------------------------------------------------------------------------
# entry_id on new records; the ledger and the animals' P&L
# ---------------------------------------------------------------------------
async def test_new_records_carry_their_entry_and_creator(client: httpx.AsyncClient) -> None:
    """Every record of one submission names its first record as entry_id,
    costed or not; a single record is its own entry; the creator is exposed."""
    owner = await owner_with_farm(client)
    for index in range(3):
        await adult(client, owner, f"ENTRY-{index}")
    costed = await record_pen(
        client, owner, "FOUNDATION", type="VITAMIN", product_name="B-complex", cost=90
    )
    free = await record_pen(
        client,
        owner,
        "FOUNDATION",
        type="VITAMIN",
        product_name="Mineral mix",
        recent_dose_acknowledged=True,
    )
    for rows in (costed, free):
        first = json_int(rows[0]["id"])
        assert len(rows) == 3
        assert [json_int(row["entry_id"]) for row in rows] == [first] * 3
    # herd-round-deferrals-and-spacing re-baseline: RESTING, not BREEDING,
    # whose doe may be in kid (the one deferral rule leaves her out of PPR).
    lone = await adult(client, owner, "ENTRY-LONE", bucket="RESTING")
    single = await dose(client, owner, lone, "PPR", farm_today())
    logged = await log_rows(client, owner)
    assert logged[single]["entry_id"] == single
    assert logged[single]["created_by_id"] is not None
    assert logged[single]["voided_at"] is None


async def test_an_uneven_split_is_rebooked_to_the_paise_and_pnl_follows_the_books(
    client: httpx.AsyncClient,
) -> None:
    """₹100 over three goats is 33.34 + 33.33 + 33.33. Voiding the middle one
    re-books 66.67 for the other two (still a farm-level row); voiding the
    first leaves 33.33 booked against the last goat, whose lifetime P&L now
    carries it; the whole entry voided from the last goat leaves no active
    expense and no goat carries a health cost. A void clicked on an already
    voided record of the entry is refused, also for the whole entry."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goats = [await adult(client, owner, f"PAISE-{index}") for index in range(3)]
    # medicine-register (CAL-BAKRID B): a vitamin naming a product not on the
    # farm's list holds 28 days, so this costed entry is an exam (the same VET
    # spend, no hold) and the ledger stays the subject.
    rows = await record_pen(
        client, owner, "FOUNDATION", type="EXAM", product_name="Tonic", cost=100
    )
    by_animal = {json_int(row["animal_id"]): json_int(row["id"]) for row in rows}
    costs = {json_int(row["animal_id"]): float(row["cost"]) for row in rows}
    assert sorted(costs.values()) == [33.33, 33.33, 33.34]
    first_id, middle_id, last_id = (by_animal[goat] for goat in goats)

    body = await voided_ok(client, owner, middle_id, reason="Middle goat was not dosed")
    assert body["ledger_adjusted"] is True
    active = [row for row in await health_transactions(farm_id) if row["voided_at"] is None]
    assert len(active) == 1
    remaining_two = costs[goats[0]] + costs[goats[2]]
    assert float(active[0]["amount"]) == round(remaining_two, 2)
    assert active[0]["related_animal_id"] is None
    assert active[0]["correction_of_id"] is not None

    whole_from_voided = await void(client, owner, middle_id, scope="entry")
    assert whole_from_voided.status_code == 409, whole_from_voided.text

    await voided_ok(client, owner, first_id, reason="First goat was not dosed")
    (active_one,) = [row for row in await health_transactions(farm_id) if row["voided_at"] is None]
    assert float(active_one["amount"]) == costs[goats[2]]
    assert active_one["related_animal_id"] == goats[2]
    assert await health_cost(client, owner, goats[2]) == costs[goats[2]]
    assert await health_cost(client, owner, goats[0]) == 0.0

    whole = await voided_ok(client, owner, last_id, scope="entry", reason="Whole pen wrong")
    assert [json_int(row["id"]) for row in json_objects(whole["voided"])] == [last_id]
    assert whole["ledger_adjusted"] is True
    ledger = await health_transactions(farm_id)
    assert all(row["voided_at"] is not None for row in ledger)
    assert all(float(row["amount"]) >= 0 for row in ledger)
    assert all(str(row["void_reason"]).startswith("Health record voided: ") for row in ledger)
    for goat in goats:
        assert await health_cost(client, owner, goat) == 0.0
    logged = await log_rows(client, owner)
    assert all(logged[event_id]["voided_at"] is not None for event_id in by_animal.values())


async def test_a_departed_goats_costed_record_is_voided_and_asks_nothing(
    client: httpx.AsyncClient,
) -> None:
    """A sold goat's wrong costed vaccine record: the expense is reversed,
    and nothing is asked or reported for a goat no longer on the farm."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "GONE-1")
    (event,) = await record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": goat,
            "type": "VACCINE",
            "disease_target": "PPR",
            "schedule_template_name": "PPR",
            "product_name": "Raksha PPR",
            "cost": 55,
            "date": ago(3).isoformat(),
        },
    )
    event_id = json_int(event["id"])
    assert (await sell(client, owner, goat)).status_code == 200
    assert await health_cost(client, owner, goat) == 55.0
    body = await voided_ok(client, owner, event_id)
    assert body["catch_ups"] == [] and body["catch_up_task_id"] is None
    assert body["unasked"] == []
    assert body["ledger_adjusted"] is True
    assert await health_cost(client, owner, goat) == 0.0
    assert all(row["voided_at"] is not None for row in await health_transactions(farm_id))
    assert await catch_up_rounds(farm_id) == []


# ---------------------------------------------------------------------------
# The preview leaves no trace; the catch-up survives the sweep, once
# ---------------------------------------------------------------------------
async def test_repeated_previews_leave_no_trace_and_the_void_issues_one_catch_up(
    client: httpx.AsyncClient,
) -> None:
    """A goat whose only PPR dose (10 days ago) was wrong: three previews
    agree with one another and change no task, round or coverage row; the
    void then issues one catch-up listing her; two cadence sweeps neither
    duplicate it nor close it; the preview of the voided record is refused."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "PREVIEW-1")
    event_id = await seed_dose(farm_id, goat, "PPR", ago(10))
    before = await table_counts(farm_id)
    answers: list[JsonObject] = []
    for _ in range(3):
        looked = await preview(client, owner, event_id)
        assert looked.status_code == 200, looked.text
        answers.append(json_object(looked.json()))
        assert await table_counts(farm_id) == before
        assert await event_column(event_id, "voided_at") is None
    assert answers[0] == answers[1] == answers[2]
    planned = [
        (list(row["components"]), [json_int(a) for a in row["animal_ids"]])
        for row in answers[0]["catch_ups"]
    ]
    assert planned == [(["PPR"], [goat])]

    body = await voided_ok(client, owner, event_id)
    issued = [
        (list(row["components"]), [json_int(a) for a in row["animal_ids"]])
        for row in body["catch_ups"]
    ]
    assert issued == planned
    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.id == body["catch_up_task_id"]
    assert catch_up.status == "PENDING"
    assert catch_up.due_date == farm_today()

    await run_ensure(farm_id)
    await run_ensure(farm_id)
    after = await catch_up_rounds(farm_id)
    assert [(task.id, task.status) for task in after] == [(catch_up.id, "PENDING")]
    assert await round_targets(catch_up.id) == [goat]

    refused = await preview(client, owner, event_id)
    assert refused.status_code == 409, refused.text


# ---------------------------------------------------------------------------
# The schedule page reads each brand-named linked dose for its own programme
# ---------------------------------------------------------------------------
async def test_schedule_counts_each_brand_named_linked_dose_for_its_own_programme_only(
    client: httpx.AsyncClient,
) -> None:
    """The shared evidence predicate now reads a linked record's product and
    target text too. A farm's usual brand-named records, each linked to its
    own programme, must not light up another programme's row: TT, Black
    Quarter, Anthrax and Johne's stay without a dose."""
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "BRANDS-1")
    doses: dict[str, tuple[str, str, int]] = {
        "FMD": ("Raksha Ovac", "FMD", 30),
        "PPR": ("Raksha PPR", "PPR", 60),
        "Goat Pox": ("Goatpox vaccine (Uttarkashi)", "Goat Pox", 90),
        "Enterotoxaemia (ET)": ("Raksha ET", "Enterotoxaemia (ET)", 120),
        "Haemorrhagic Septicaemia (HS)": (
            "Raksha HS",
            "Haemorrhagic Septicaemia (HS)",
            150,
        ),
    }
    for template, (product, target, days) in doses.items():
        payload: dict[str, Any] = {
            "scope": "animal",
            "animal_id": goat,
            "type": "VACCINE",
            "disease_target": target,
            "schedule_template_name": template,
            "product_name": product,
            "date": ago(days).isoformat(),
            "et_repeat_acknowledged": True,
        }
        await record(client, owner, payload)
    await record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": goat,
            "type": "DEWORMING",
            # medicine-register (CAL-DEWORMING): albendazole is cautioned for a
            # doe from 6 months, so the drench is fenbendazole.
            "product_name": "Fenbendazole",
            "date": ago(10).isoformat(),
        },
    )
    read = await client.get(f"/api/health/schedule/{goat}", headers=owner)
    assert read.status_code == 200, read.text
    rows = {row["template_name"]: row for row in json_objects(read.json()["rows"])}
    for template, (_product, _target, days) in doses.items():
        assert rows[template]["last_done"] == ago(days).isoformat(), (template, rows[template])
    assert rows["Deworming"]["last_done"] == ago(10).isoformat()
    for untouched in ("Tetanus (TT)", "Black Quarter", "Anthrax", "Johne's Disease"):
        if untouched in rows:
            assert rows[untouched]["last_done"] is None, (untouched, rows[untouched])


async def test_the_catch_up_task_row_is_a_server_owned_herd_vaccine_duty(
    client: httpx.AsyncClient,
) -> None:
    """The catch-up is herd level (no animal, no batch), a VACCINE duty due
    on the farm day, keyed for the duty board, and its args carry the
    components, the listed animals and the voided record."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "ARGS-1")
    event_id = await seed_dose(farm_id, goat, "Goat Pox", ago(20))
    body = await voided_ok(client, owner, event_id)
    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.title_key == CATCH_UP_KEY
    assert catch_up.category == "VACCINE"
    assert catch_up.animal_id is None and catch_up.purchase_batch_id is None
    args = catch_up.title_args
    assert args["components"] == ["Goat Pox"]
    assert args["animal_ids"] == [goat]
    assert args["source_event_ids"] == [event_id]
    assert args["due_date"] == farm_today().isoformat()
    assert body["catch_up_task_id"] == catch_up.id
    # The duty list serves it like any other duty, with its key and args.
    async with get_sessionmaker()() as db:
        stored = (
            await db.execute(
                text("SELECT title FROM tasks WHERE id = :t"),
                {"t": catch_up.id},
            )
        ).scalar_one()
    assert "Goat Pox" in str(stored)


# ---------------------------------------------------------------------------
# A closed round's pen entered twice; a closed round's only dose voided
# ---------------------------------------------------------------------------
async def fmd_round_closed_by_one_pen_entry(
    client: httpx.AsyncClient, owner: Headers, tags: tuple[str, str]
) -> tuple[int, list[int], list[int]]:
    """Two adults in FOUNDATION, an FMD round declared today and closed by
    one pen record through it. Returns the round, the goats and the
    round entry's record ids (goat order)."""
    farm_id = int(owner["X-Farm-Id"])
    goats = [await adult(client, owner, tag) for tag in tags]
    day0 = farm_today()
    task_id = await herd_round(
        farm_id,
        title_key="fmd_vaccination_round",
        title=FMD_ROUND_TITLE,
        snapshot_day=day0,
        snapshot_at=ist_morning(day0),
        title_args=FMD_TITLE_ARGS | {"due_date": day0.isoformat()},
    )
    dosed = await dose_through_round(client, owner, task_id, "FMD", day0)
    assert dosed.status_code == 201, dosed.text
    by_goat = {
        json_int(row["animal_id"]): json_int(row["id"]) for row in json_objects(dosed.json())
    }
    assert (await task_row(task_id)).status == "DONE"
    return task_id, goats, [by_goat[goat] for goat in goats]


async def test_a_closed_rounds_entry_voided_while_its_unlinked_duplicate_stands_asks_nothing(
    client: httpx.AsyncClient,
) -> None:
    """The crew recorded the FMD pen through the round and then again from
    the pen form (unlinked, the same vial name). The owner voids the round's
    copy as a whole entry. The goats were dosed once, the duplicate is that
    dose: nothing is asked, nothing reported, the schedule still shows FMD
    given today, and the round stays DONE."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    task_id, goats, round_records = await fmd_round_closed_by_one_pen_entry(
        client, owner, ("DUP-1", "DUP-2")
    )
    duplicate = await record_pen(
        client,
        owner,
        "FOUNDATION",
        type="VACCINE",
        disease_target="FMD",
        product_name="Round dose",
        same_day_repeat_acknowledged=True,
    )
    assert len(duplicate) == 2
    body = await voided_ok(client, owner, round_records[0], scope="entry", reason="Entered twice")
    assert sorted(json_int(row["id"]) for row in json_objects(body["voided"])) == sorted(
        round_records
    )
    assert body["catch_ups"] == [], body
    assert body["unasked"] == [], body
    assert await catch_up_rounds(farm_id) == []
    assert (await task_row(task_id)).status == "DONE"
    for goat in goats:
        row = await schedule_row(client, owner, goat, "FMD")
        assert row["last_done"] == farm_today().isoformat(), row
        assert row["status"] == "DONE", row


async def test_voiding_the_unlinked_duplicate_leaves_the_closed_round_and_asks_nothing(
    client: httpx.AsyncClient,
) -> None:
    """The mirror: the owner voids the unlinked copy instead. The round's
    coverage cites the live round records and is untouched."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    task_id, goats, round_records = await fmd_round_closed_by_one_pen_entry(
        client, owner, ("DUPB-1", "DUPB-2")
    )
    before = await coverage(task_id)
    duplicate = await record_pen(
        client,
        owner,
        "FOUNDATION",
        type="VACCINE",
        disease_target="FMD",
        product_name="Round dose",
        same_day_repeat_acknowledged=True,
    )
    body = await voided_ok(
        client, owner, json_int(duplicate[0]["id"]), scope="entry", reason="Entered twice"
    )
    assert body["catch_ups"] == [] and body["unasked"] == []
    assert await coverage(task_id) == before
    assert set(before.values()) == set(round_records)
    assert await catch_up_rounds(farm_id) == []
    for goat in goats:
        assert (await schedule_row(client, owner, goat, "FMD"))["status"] == "DONE"


async def test_a_closed_rounds_only_dose_voided_is_asked_once_and_the_catch_up_closes_on_the_dose(
    client: httpx.AsyncClient,
) -> None:
    """The FMD pen recorded through the round was the wrong pen: voided as a
    whole entry with no duplicate, both goats owe FMD. One herd-rule catch-up
    anchored on the round's day lists both; the crew doses the pen through
    the catch-up today and it closes; the schedule shows FMD given."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    _task_id, goats, round_records = await fmd_round_closed_by_one_pen_entry(
        client, owner, ("ONLY-1", "ONLY-2")
    )
    body = await voided_ok(client, owner, round_records[1], scope="entry", reason="Wrong pen")
    sets = [
        (
            list(row["components"]),
            list(row["herd_components"]),
            sorted(json_int(a) for a in row["animal_ids"]),
        )
        for row in body["catch_ups"]
    ]
    assert sets == [(["FMD"], ["FMD"], sorted(goats))], body
    assert body["unasked"] == []
    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.title_args["herd_anchors"] == {"FMD": farm_today().isoformat()}
    looked = await progress(client, owner, catch_up.id)
    assert looked["remaining_units"] == 2
    dosed = await dose_through_round(client, owner, catch_up.id, "FMD", farm_today())
    assert dosed.status_code == 201, dosed.text
    assert (await task_row(catch_up.id)).status == "DONE"
    for goat in goats:
        assert (await schedule_row(client, owner, goat, "FMD"))["status"] == "DONE"


async def test_a_full_pen_set_of_250_round_records_is_voided_whole_in_one_request(
    client: httpx.AsyncClient,
) -> None:
    """The plan's performance risk: a whole-pen entry at the pen-set ceiling
    (250 goats, health-05), recorded through an open PPR round and voided as
    a whole entry. The preview and the void each finish in one request well
    inside a request budget; the open round asks every goat again (so no
    catch-up and no line), and the coverage is gone."""
    import time

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    for index in range(250):
        await adult(client, owner, f"BIG-{index:03d}")
    # A goat in another pen keeps the round open after the pen is dosed.
    # herd-round-deferrals-and-spacing re-baseline: RESTING, not BREEDING,
    # whose doe may be in kid (the one deferral rule then defers her PPR and
    # the round would close on the pen's records).
    await adult(client, owner, "BIG-OTHER", bucket="RESTING")
    day0 = farm_today()
    task_id = await herd_round(
        farm_id, title_key="ppr_vaccination_round", title=PPR_TITLE, snapshot_day=day0
    )
    dosed = await dose_through_round(client, owner, task_id, "PPR", day0)
    assert dosed.status_code == 201, dosed.text
    records = json_objects(dosed.json())
    assert len(records) == 250
    assert (await progress(client, owner, task_id))["remaining_units"] == 1
    assert (await task_row(task_id)).status == "PENDING"

    started = time.monotonic()
    looked = await preview(client, owner, json_int(records[0]["id"]), scope="entry")
    preview_seconds = time.monotonic() - started
    assert looked.status_code == 200, looked.text
    assert looked.json()["target_count"] == 250
    assert looked.json()["catch_ups"] == [] and looked.json()["unasked"] == []

    started = time.monotonic()
    body = await voided_ok(
        client, owner, json_int(records[0]["id"]), scope="entry", reason="Wrong vaccine"
    )
    void_seconds = time.monotonic() - started
    assert len(body["voided"]) == 250
    assert body["catch_ups"] == [] and body["unasked"] == []
    assert await coverage(task_id) == {}
    assert (await progress(client, owner, task_id))["remaining_units"] == 251
    assert preview_seconds < 120, preview_seconds
    assert void_seconds < 120, void_seconds


async def test_the_right_date_typed_as_a_brand_only_closes_the_catch_up(
    client: httpx.AsyncClient,
) -> None:
    """Go-live correction the way the crew types it: the goat's only PPR
    dose was entered with the wrong date and is voided (a catch-up asks her
    today); the right dose is then entered from the goat's page with only the
    vial's brand and its true date, no programme and no target. The catch-up
    stops asking and the schedule shows PPR given on that date."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "BRAND-ONLY")
    wrong = await seed_dose(farm_id, goat, "PPR", ago(400))
    body = await voided_ok(client, owner, wrong, reason="Wrong year typed")
    (catch_up,) = await catch_up_rounds(farm_id)
    assert body["catch_up_task_id"] == catch_up.id
    assert (await progress(client, owner, catch_up.id))["remaining_units"] == 1
    (right,) = await record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": goat,
            "type": "VACCINE",
            "product_name": "Raksha PPR",
            "date": ago(35).isoformat(),
        },
    )
    assert right["voided_at"] is None
    assert (await task_row(catch_up.id)).status == "DONE"
    row = await schedule_row(client, owner, goat, "PPR")
    assert row["last_done"] == ago(35).isoformat(), row
    assert row["status"] == "DONE", row


# ===========================================================================
# Verification round 2 (independent tester)
# ===========================================================================
async def test_r2_an_arrivals_catch_up_is_dosed_through_its_duty_in_the_quarantine_pen(
    client: httpx.AsyncClient,
) -> None:
    """O3 in normal use: the day-10 PPR duty is DONE and one arrival's record
    is voided (she was not dosed). The catch-up due today lists her while she
    is still in quarantine; the crew opens that duty, reviews the QUARANTINE
    pen, and doses her there. The review lists her alone, the record is
    accepted, and the catch-up closes on it."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    # herd-round-deferrals-and-spacing re-baseline: bucks, so the one deferral
    # rule's bought-doe clause (may be in kid: no PPR until a service, scan or
    # kidding dates her) does not leave the arrivals out of the PPR doses.
    batch_id = await purchase_batch(client, owner, ago(12), count=2, sex="M")
    arrivals = await batch_animals(batch_id)
    # quarantine-v2 round A, repair 1 re-baseline (S2): the day-4 drench first.
    await seed_quarantine_drench(batch_id)
    duty = await batch_duty(farm_id, batch_id, "quarantine_ppr_vaccine")
    rows = await record_batch_duty(client, owner, batch_id, duty, duty.due_date)
    first = next(row for row in rows if json_int(row["animal_id"]) == arrivals[0])
    body = await voided_ok(client, owner, json_int(first["id"]), reason="She was not dosed")
    (catch_up,) = json_objects(body["catch_ups"])
    task_id = json_int(catch_up["task_id"])
    assert [json_int(a) for a in catch_up["animal_ids"]] == [arrivals[0]]
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "task_id": task_id,
            "round_component": "PPR",
        },
        headers=owner,
    )
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == [arrivals[0]], review.json()
    dosed = await dose_through_round(
        client, owner, task_id, "PPR", farm_today(), bucket="QUARANTINE"
    )
    assert dosed.status_code == 201, dosed.text
    assert [json_int(row["animal_id"]) for row in json_objects(dosed.json())] == [arrivals[0]]
    assert (await task_row(task_id)).status == "DONE"
    assert (await schedule_row(client, owner, arrivals[0], "PPR"))["status"] == "DONE"


async def _goat_on_a_void_catch_up_and_a_later_herd_round(
    client: httpx.AsyncClient, owner: Headers, tag: str
) -> tuple[int, int, int]:
    """A goat whose only PPR record is voided (a catch-up asks her by her
    schedule), then the herd's PPR round declared today lists her too.
    Returns (goat, catch-up task, herd round task)."""
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, tag)
    wrong = await vaccine(client, owner, goat, ago(10), target="PPR", template="PPR")
    body = await voided_ok(client, owner, wrong, reason="Typed for the wrong goat")
    assert catch_up_sets_of(body) == [(["PPR"], [], [goat])], body
    catch_up = json_int(json_objects(body["catch_ups"])[0]["task_id"])
    herd_task = await herd_round(
        farm_id, title_key="ppr_vaccination_round", title=PPR_TITLE, snapshot_day=farm_today()
    )
    assert goat in await round_targets(herd_task)
    assert coverage_of_goat(await coverage(herd_task), goat) == {}
    return goat, catch_up, herd_task


def catch_up_sets_of(body: JsonObject) -> list[tuple[list[str], list[str], list[int]]]:
    return [
        (
            list(row["components"]),
            list(row["herd_components"]),
            sorted(json_int(animal) for animal in row["animal_ids"]),
        )
        for row in json_objects(body["catch_ups"])
    ]


def coverage_of_goat(rows: dict[tuple[int, str], int], goat: int) -> dict[str, int]:
    return {component: event for (animal, component), event in rows.items() if animal == goat}


async def test_r2_one_dose_through_the_herd_round_also_closes_the_void_catch_up(
    client: httpx.AsyncClient,
) -> None:
    """Two duties ask the goat for PPR (the void's catch-up, then the herd's
    round declared after it). One dose recorded through the herd round must
    close both, or the catch-up card stays on the board and she is dosed
    twice."""
    owner = await owner_with_farm(client)
    goat, catch_up, herd_task = await _goat_on_a_void_catch_up_and_a_later_herd_round(
        client, owner, "BOTH-1"
    )
    dosed = await dose_through_round(client, owner, herd_task, "PPR", farm_today())
    assert dosed.status_code == 201, dosed.text
    (event,) = json_objects(dosed.json())
    assert coverage_of_goat(await coverage(herd_task), goat) == {"PPR": json_int(event["id"])}
    assert coverage_of_goat(await coverage(catch_up), goat) == {"PPR": json_int(event["id"])}
    assert (await task_row(catch_up)).status == "DONE"


async def test_r2_one_dose_through_the_void_catch_up_also_covers_the_herd_round(
    client: httpx.AsyncClient,
) -> None:
    """The reverse: the crew works the catch-up card first; the herd round
    must not ask her again."""
    owner = await owner_with_farm(client)
    goat, catch_up, herd_task = await _goat_on_a_void_catch_up_and_a_later_herd_round(
        client, owner, "BOTH-2"
    )
    dosed = await dose_through_round(client, owner, catch_up, "PPR", farm_today())
    assert dosed.status_code == 201, dosed.text
    (event,) = json_objects(dosed.json())
    assert (await task_row(catch_up)).status == "DONE"
    assert coverage_of_goat(await coverage(herd_task), goat) == {"PPR": json_int(event["id"])}


async def test_r2_a_two_vaccine_catch_up_asks_the_second_until_it_is_given(
    client: httpx.AsyncClient,
) -> None:
    """A mistyped 'PPR + Goat Pox' (no programme chosen) is voided: one
    catch-up asks both. Recording PPR through it closes PPR only; the card
    stays on the board for Goat Pox (never closed early, so Goat Pox is not
    missed), and the Goat Pox dose then closes it. No second catch-up."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "TWO-1")
    wrong = await vaccine(client, owner, goat, ago(10), target="PPR + Goat Pox")
    body = await voided_ok(client, owner, wrong, reason="Typed on the wrong day")
    assert catch_up_sets_of(body) == [(["Goat Pox", "PPR"], [], [goat])], body
    task_id = json_int(body["catch_up_task_id"])
    assert (await progress(client, owner, task_id))["remaining_units"] == 2
    first = await dose_through_round(client, owner, task_id, "PPR", farm_today())
    assert first.status_code == 201, first.text
    assert (await task_row(task_id)).status == "PENDING"
    assert coverage_of_goat(await coverage(task_id), goat).keys() == {"PPR"}
    assert (await progress(client, owner, task_id))["remaining_units"] == 1
    second = await dose_through_round(client, owner, task_id, "Goat Pox", farm_today())
    assert second.status_code == 201, second.text
    assert (await task_row(task_id)).status == "DONE"
    assert len(await catch_up_rounds(farm_id)) == 1
    for name in ("PPR", "Goat Pox"):
        assert (await schedule_row(client, owner, goat, name))["status"] == "DONE"


async def test_r2_an_unlinked_twin_keeps_the_fmd_credit_until_its_primary_dose_is_voided(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round-1 remediation, end to end over two voids. The goat's FMD course:
    a primary dose D (-200, linked) and a booster entered twice on one day
    (-40), once linked (W) and once typed 'FMD + HS' with no programme (U).
    The FMD round declared today pre-credits W, primed by D.

    1. Voiding W (a duplicate) re-covers her from U: the round's own rule,
       counting U as the FMD dose, still admits it (D primes it). Nothing
       is asked or reported, and the preview says the same.
    2. Voiding D (typed for the wrong goat) leaves U a lone dose past its
       booster date: the round's rule no longer admits it, so the round asks
       her again (one ask: no catch-up, no line), and her schedule shows FMD
       overdue.

    hfu-08 verification round 1: whether W (40 days before the round)
    reaches the next FMD round less 28 days depends on the day, so the
    business day is pinned to 19 December 2026, the day this was written
    for (next round 1 March 2027)."""
    pin_business_day(monkeypatch, date(2026, 12, 19), modules=(test_health_event_void,))
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "PRIME-1")
    await adult(client, owner, "PRIME-KEEP", bucket="BREEDING")
    primary = await dose(client, owner, goat, "FMD", ago(200))
    wrong = await vaccine(client, owner, goat, ago(40), target="FMD", template="FMD")
    twin = await vaccine(client, owner, goat, ago(40), target="FMD + HS", product="Other vial")
    assert await event_column(twin, "schedule_template_id") is None
    day0 = farm_today()
    task_id = await herd_round(
        farm_id,
        title_key="fmd_vaccination_round",
        title=FMD_ROUND_TITLE,
        snapshot_day=day0,
        snapshot_at=ist_morning(day0),
        title_args=FMD_TITLE_ARGS | {"due_date": day0.isoformat()},
    )
    assert await coverage(task_id) == {(goat, "FMD"): wrong}
    assert (await progress(client, owner, task_id))["remaining_units"] == 1

    looked = await preview(client, owner, wrong)
    assert looked.status_code == 200, looked.text
    assert looked.json()["catch_ups"] == [] and looked.json()["unasked"] == []
    body = await voided_ok(client, owner, wrong, reason="Entered twice")
    assert body["catch_ups"] == [] and body["unasked"] == []
    assert await coverage(task_id) == {(goat, "FMD"): twin}
    assert (await progress(client, owner, task_id))["remaining_units"] == 1
    assert (await schedule_row(client, owner, goat, "FMD"))["status"] == "DONE"

    body = await voided_ok(client, owner, primary, reason="Typed for the wrong goat")
    assert body["catch_ups"] == [] and body["unasked"] == [], body
    assert await coverage(task_id) == {}
    assert (await progress(client, owner, task_id))["remaining_units"] == 2
    assert (await task_row(task_id)).status == "PENDING"
    assert (await schedule_row(client, owner, goat, "FMD"))["status"] == "OVERDUE"
    assert await catch_up_rounds(farm_id) == []
