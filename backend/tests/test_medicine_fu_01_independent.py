"""medicine-fu-01, independent tests (verification round 1).

Antibiotic stewardship (pa-22 parts 1-4) and the tick check (pa-27 part 2,
OD-7), aimed at what the implementer's own tests leave out:

* a quarantine batch's acaricide treatment: its tick recheck duty, its void,
  and the batch's day-45 release (the plan leaves release gating on tick
  checks to quarantine-v2, so a tick duty must never hold or deadlock it);
* the boundaries: Bakrid exactly 42 days after a reserve antibiotic for a lot
  male, an open pregnancy at gestation day 99 and 100, another acaricide
  exactly 7 and 8 days before, the recheck window's first and last day;
* a departed marked goat's ticks left out of both sums of the verdict;
* a correction whose replacement counts would record a failure: nothing is
  kept until the counts are confirmed;
* a voided first set no longer stands for its pen's treatment;
* a goat whose row was voided cannot be picked for an uncounted recheck;
* a pen whose goats get different antibiotics: the reserve rule per row, the
  escape and its one review duty, the review kept while a MISSING row lives;
* a batch's FAILED recheck moves the farm's tick drug;
* the 400-day purge of terminal duties deletes an old recheck duty and keeps
  its check (the single-column task key nulls task_id).

Verification round 2 adds:

* a released batch's failure entered through the owner's correction (the
  other writer of a FAILED verdict) re-treats the pens its goats are in, and
  those re-treats close by the vet's Done and the manager's skip;
* the re-treat follows only the goats the record still treats (live rows)
  and that are still in the herd;
* each Bakrid-lot male's caution is worded by his own row of a pen record,
  and an oral coccidiostat, an unknown-route coccidiostat and an injected
  deworming read as drenches while a drench mixed with an NSAID does not;
* the tick fever medicines are recorded with their label (or floor)
  withdrawals, registered and typed;
* a replayed pen tick treatment (the tablet outbox) leaves one check and one
  recheck duty;
* voiding a released batch's treatment closes every pen re-treat its
  failure left (found by the check's id) and the farm goes back to the
  pyrethroids;
* the migration's data step over older rows marks only paperwork rows
  (SELLER, MISSING), leaves a vaccine and a drench alone, keeps a banned
  drug's hold and mark, writes no duty, and survives a second round trip.
"""

from __future__ import annotations

from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any, NamedTuple
from uuid import uuid4

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select, text, update
from sqlalchemy.engine import Connection

from app.core.config import Settings
from app.db import get_engine, get_sessionmaker
from app.models import Animal, Task, TickCheckAudit
from app.models import medicine_reference as ref
from app.services.retention import run_retention_sweep
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import (
    CULTURE,
    CYPERMETHRIN,
    RX,
    VET_REASON,
    board,
    counted,
    counted_pen,
    farm_checks,
    farm_tasks,
    goats,
    medicine_check,
    patch_bakrid,
    post_pen,
    pregnant,
    qurbani_male,
    recheck,
)
from .medicine_register_helpers import (
    days_ago,
    make_goat,
    reason,
    record,
    register_product,
    set_bucket,
)
from .role_change_helpers import worker
from .test_breeding_unrecorded_service import batch_tasks, buy_batch

JsonObject = dict[str, Any]

TICK_TREATMENT: dict[str, object] = {
    "type": "TREATMENT",
    "product_name": CYPERMETHRIN,
    "route": "TOPICAL",
}
NOT_COUNTED: dict[str, object] = {"answer": "NOT_COUNTED"}
PREREQUISITES = "All recorded quarantine prerequisite tasks must be completed first"


async def _void(
    client: httpx.AsyncClient, owner: dict[str, str], event_id: int, scope: str = "entry"
) -> httpx.Response:
    return await client.post(
        f"/api/health/events/{event_id}/void",
        json={
            "reason": "Recorded on the wrong goats",
            "scope": scope,
            "lift_withdrawal_acknowledged": True,
        },
        headers=owner,
    )


async def _void_recheck(
    client: httpx.AsyncClient, headers: dict[str, str], check_id: int, body: JsonObject
) -> httpx.Response:
    return await client.post(
        f"/api/health/tick-checks/{check_id}/recheck/void",
        json=body,
        headers={**headers, "Idempotency-Key": f"t-{uuid4()}"},
    )


async def _batch_treatment(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    batch_id: int,
    goat_ids: list[int],
    treated: date,
    tick_check: JsonObject,
) -> list[JsonObject]:
    """A cypermethrin treatment of the whole quarantine batch."""
    resp = await record(
        client,
        owner,
        201,
        scope="batch",
        purchase_batch_id=batch_id,
        expected_animal_ids=sorted(goat_ids),
        date=treated,
        tick_check=tick_check,
        **TICK_TREATMENT,
    )
    rows: list[JsonObject] = resp.json()
    return rows


async def _work_quarantine_protocol(
    client: httpx.AsyncClient, owner: dict[str, str], farm_id: int, batch_id: int
) -> int:
    """Do every quarantine protocol duty but the release (as
    test_breeding_unrecorded_service.work_protocol does), leaving any tick
    duty of the batch as it is; return the release duty's id."""
    release_id: int | None = None
    for duty in await batch_tasks(farm_id, batch_id):
        if duty.status != "PENDING" or duty.title_key in ("tick_recheck", "tick_retreat"):
            continue
        if duty.category == "BUCKET_MOVE":
            release_id = duty.id
        elif duty.category == "QUARANTINE":
            done = await client.post(f"/api/tasks/{duty.id}/complete", headers=owner)
            assert done.status_code == 200, done.text
        else:
            preview = await client.post(
                "/api/health/events/preview",
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "task_id": duty.id,
                    # herd-round-deferrals-and-spacing: reviewed on the day it is
                    # recorded, as the writer judges the deferrals.
                    "event_date": duty.due_date.isoformat(),
                },
                headers=owner,
            )
            assert preview.status_code == 200, preview.text
            given = await client.post(
                "/api/health/events",
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "expected_animal_ids": preview.json()["target_animal_ids"],
                    "type": duty.category,
                    "product_name": "Protocol dose",
                    "task_id": duty.id,
                    "date": duty.due_date.isoformat(),
                },
                headers=owner,
            )
            assert given.status_code == 201, given.text
    assert release_id is not None
    return release_id


# ---------------------------------------------------------------------------
# 1. A quarantine batch's tick treatment never holds or deadlocks its release
# ---------------------------------------------------------------------------
async def test_a_batch_tick_check_voided_with_its_record_never_blocks_the_release(
    client: httpx.AsyncClient,
) -> None:
    """The crew treats a quarantine batch for ticks (treated without
    counting: a recheck duty for days 5-7), then the owner voids that wrong
    record: the check is voided and its recheck duty skipped. The batch's
    day-45 release must still go through once its protocol is done. A
    skipped duty of the batch can never be reopened, so if the release
    counted it as an unfinished quarantine prerequisite the goats would be
    stuck in quarantine for good."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=50), count=2)
    rows = await _batch_treatment(client, owner, batch_id, goat_ids, days_ago(3), NOT_COUNTED)
    (check,) = await farm_checks(farm_id)
    assert check.purchase_batch_id == batch_id and check.task_id is not None

    voided = await _void(client, owner, int(rows[0]["id"]))
    assert voided.status_code == 200, voided.text
    assert voided.json()["tick_checks_voided"] == [check.id]
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    assert duty.status == "SKIPPED"

    release_id = await _work_quarantine_protocol(client, owner, farm_id, batch_id)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert released.status_code == 200, (
        "a voided tick treatment's skipped recheck duty must not hold the quarantine release: "
        + released.text
    )


async def test_a_pending_batch_tick_recheck_neither_holds_the_release_nor_strands_the_duty(
    client: httpx.AsyncClient,
) -> None:
    """A quarantine batch treated for ticks the day before its release is
    due has its recheck due 5 to 7 days later. Before this cluster a batch
    tick treatment created no duty and the release went ahead; release
    gating on tick checks is quarantine-v2's (out of scope here). The
    release must not be refused for that recheck, and the manager must be
    able to skip a recheck whose window passed (duties-05: a form duty is
    skipped on the manager board with a typed reason)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker(client, owner, "MANAGER", "mfu01-ind-mgr@farm.in")
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=46), count=2)
    await _batch_treatment(client, owner, batch_id, goat_ids, days_ago(1), NOT_COUNTED)
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    assert duty.status == "PENDING"

    release_id = await _work_quarantine_protocol(client, owner, farm_id, batch_id)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert released.status_code == 200, (
        "a pending tick recheck must not hold the batch's quarantine release: " + released.text
    )
    skipped = await client.post(
        f"/api/tasks/{duty.id}/skip",
        json={"reason": "The recheck window passed without a count"},
        headers=manager,
    )
    assert skipped.status_code == 200, skipped.text


async def test_a_voided_batch_recheck_leaves_no_retreat_duty_that_blocks_the_release(
    client: httpx.AsyncClient,
) -> None:
    """A quarantine batch's recount is recorded FAILED by mistake; the owner
    voids that recheck (R20), which skips the re-treat duty it created. The
    batch's day-45 release must still go through: a duty the system skipped
    for a voided recheck is no unfinished quarantine prerequisite."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=50), count=2)
    await _batch_treatment(
        client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15])
    )
    (check,) = await farm_checks(farm_id)
    failed = await recheck(
        client,
        owner,
        check.id,
        [(goat_ids[0], 8), (goat_ids[1], 8)],
        failure_confirmed=True,
        application_ok=True,
    )
    assert failed.json()["result"] == "FAILED"
    (retreat,) = await farm_tasks(farm_id, "tick_retreat")
    assert retreat.title_args["batch"] == batch_id and retreat.status == "PENDING"
    assert retreat.purchase_batch_id is None

    voided = await _void_recheck(
        client, owner, check.id, {"reason": "Counted the goats of another pen"}
    )
    assert voided.status_code == 200, voided.text
    (retreat,) = await farm_tasks(farm_id, "tick_retreat")
    assert retreat.status == "SKIPPED"

    release_id = await _work_quarantine_protocol(client, owner, farm_id, batch_id)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert released.status_code == 200, (
        "a re-treat duty skipped with its voided recheck must not hold the quarantine release: "
        + released.text
    )


async def test_a_batch_failure_counts_for_the_farm_and_its_retreat_names_the_batch(
    client: httpx.AsyncClient,
) -> None:
    """A quarantine batch's FAILED recheck moves the farm's tick drug (its
    ticks are now on the farm): amitraz, a re-treat duty for that batch and,
    with no amitraz on the list, a buy duty for the owner."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=20), count=2)
    await _batch_treatment(
        client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15])
    )
    (check,) = await farm_checks(farm_id)
    assert check.purchase_batch_id == batch_id and check.answer == "COUNTED"
    refused = await recheck(
        client, owner, check.id, [(goat_ids[0], 8), (goat_ids[1], 8)], expect=409
    )
    assert reason(refused) == "TICK_FAILURE_CONFIRM"
    failed = await recheck(
        client,
        owner,
        check.id,
        [(goat_ids[0], 8), (goat_ids[1], 8)],
        failure_confirmed=True,
        application_ok=True,
    )
    assert failed.json()["result"] == "FAILED"
    register = (await client.get("/api/health/medicines", headers=owner)).json()
    assert register["tick_drug"]["drug"] == "AMITRAZ"
    (retreat,) = await farm_tasks(farm_id, "tick_retreat")
    assert retreat.title_args["batch"] == batch_id
    assert retreat.title_args["next"] == "AMITRAZ"
    assert len(retreat.title) <= 200
    (buy,) = await farm_tasks(farm_id, "buy_tick_drug")
    assert buy.status == "PENDING" and buy.purchase_batch_id is None


# ---------------------------------------------------------------------------
# 2. The reserve rule's Bakrid window: 42 days is still inside it
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("days_ahead", [42, 0])
async def test_a_reserve_antibiotic_exactly_six_weeks_before_bakrid_needs_a_culture(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    days_ahead: int,
) -> None:
    """R3: a category A or B row for a male of the coming Bakrid's lot needs
    a culture result when that Bakrid is RESERVE_BAKRID_WINDOW_DAYS (42) or
    fewer days after the first dose day: 42 itself is inside, and so is
    Bakrid day."""
    assert ref.RESERVE_BAKRID_WINDOW_DAYS == 42
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=days_ahead)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, f"IND-RB-{days_ahead}", festival)
    enro = await register_product(
        client, owner, "Enrofloxacin 10% inj", route="IM", ingredients=[("enrofloxacin", 100)]
    )
    check = await medicine_check(
        client, owner, type="TREATMENT", animal_ids=[male], product_ids=[enro["id"]]
    )
    assert check["prescription"]["culture_only"] is True
    assert check["prescription"]["culture_reason"] == "BAKRID_LOT"
    body: dict[str, object] = {
        "animal_id": male,
        "type": "TREATMENT",
        "product_ids": [enro["id"]],
        # On Bakrid day the 14-day hold also takes him out of the lot: that
        # caution is answered, the subject here is the culture rule.
        "medicine_cautions_acknowledged": [{"kind": "BAKRID_WITHDRAWAL", "animal_id": male}],
        **RX,
        **VET_REASON,
    }
    refused = await record(client, owner, 409, **body)
    assert reason(refused) == "PRESCRIPTION_REQUIRED"
    assert refused.json()["params"]["culture_for"] == ["enrofloxacin"]
    body.update(CULTURE)
    (saved,) = (await record(client, owner, 201, **body)).json()
    assert saved["prescription_state"] == "PRESCRIBED"
    assert saved["reserve_justification_kind"] == "CULTURE"


async def test_a_reserve_antibiotic_dosed_later_counts_its_window_from_the_dose_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window counts from the first dose day: a record dated 45 days
    before Bakrid whose doses were given today (dosed_on, 40 days before) is
    inside the window."""
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=40)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, "IND-RB-DOSED", festival)
    enro = await register_product(
        client, owner, "Enrofloxacin 10% inj", route="IM", ingredients=[("enrofloxacin", 100)]
    )
    refused = await record(
        client,
        owner,
        409,
        animal_id=male,
        type="TREATMENT",
        product_ids=[enro["id"]],
        date=days_ago(5),
        dosed_on=today(),
        **RX,
        **VET_REASON,
    )
    assert reason(refused) == "PRESCRIPTION_REQUIRED"
    assert refused.json()["params"]["culture_for"] == ["enrofloxacin"]


# ---------------------------------------------------------------------------
# 3. A pen whose goats get different antibiotics
# ---------------------------------------------------------------------------
async def test_the_reserve_rule_and_the_escape_are_judged_per_goat_on_a_pen(
    client: httpx.AsyncClient,
) -> None:
    """Goat A gets enrofloxacin and oxytetracycline, goat B (left out of the
    enrofloxacin) oxytetracycline only. With the vet and the prescription but
    no justification only enrofloxacin is refused; with the escape goat A is
    MISSING and goat B PRESCRIBED, and the vet's one review names goat A
    only. With the vet's reason both are PRESCRIBED and only goat A keeps
    the justification."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat_a, goat_b = await goats(client, owner, "IND-MIX-", 2)
    enro = await register_product(
        client, owner, "Enrofloxacin 10% inj", route="IM", ingredients=[("enrofloxacin", 100)]
    )
    oxy = await register_product(
        client, owner, "Oxytetracycline LA 20%", route="IM", ingredients=[("oxytetracycline", 200)]
    )
    base: dict[str, object] = {
        "type": "TREATMENT",
        "product_ids": [enro["id"], oxy["id"]],
        "omitted_products": [{"animal_id": goat_b, "product_id": enro["id"]}],
        **RX,
    }
    refused = await post_pen(client, owner, [goat_a, goat_b], base, expect=409)
    assert reason(refused) == "PRESCRIPTION_REQUIRED"
    assert refused.json()["params"] == {
        "prescription_for": [],
        "justification_for": ["enrofloxacin"],
        "culture_for": [],
    }
    escaped = (
        await post_pen(client, owner, [goat_a, goat_b], {**base, "prescription_missing": True})
    ).json()
    by_goat = {row["animal_id"]: row for row in escaped}
    assert by_goat[goat_a]["prescription_state"] == "MISSING"
    assert by_goat[goat_b]["prescription_state"] == "PRESCRIBED"
    assert by_goat[goat_b]["prescription_ref"] == RX["prescription_ref"]
    (review,) = await farm_tasks(farm_id, "prescription_review")
    assert review.animal_id is None and review.category == "HEALTH_CHECK"
    assert review.title_args["tags"] == ["IND-MIX-0"]
    assert review.title_args["drugs"] == ["oxytetracycline", "enrofloxacin"]
    justified = (
        await post_pen(
            client,
            owner,
            [goat_a, goat_b],
            {
                **base,
                **VET_REASON,
                "same_day_repeat_acknowledged": True,
                "recent_dose_acknowledged": True,
            },
        )
    ).json()
    by_goat = {row["animal_id"]: row for row in justified}
    assert by_goat[goat_a]["prescription_state"] == "PRESCRIBED"
    assert by_goat[goat_a]["reserve_justification_kind"] == "VET_REASON"
    assert by_goat[goat_b]["prescription_state"] == "PRESCRIBED"
    assert by_goat[goat_b]["reserve_justification_kind"] is None
    assert by_goat[goat_b]["reserve_justification"] is None
    assert len(await farm_tasks(farm_id, "prescription_review")) == 1


async def test_the_review_stays_while_a_missing_row_of_its_entry_lives(
    client: httpx.AsyncClient,
) -> None:
    """R5: voiding a MISSING row skips the review only when no live MISSING
    row of the entry is left."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, "IND-REV-", 2)
    rows = (
        await post_pen(
            client,
            owner,
            ids,
            {
                "type": "TREATMENT",
                "product_name": "Oxytetracycline LA",
                "route": "IM",
                "prescription_missing": True,
            },
        )
    ).json()
    assert {row["prescription_state"] for row in rows} == {"MISSING"}
    (review,) = await farm_tasks(farm_id, "prescription_review")
    first = await _void(client, owner, int(rows[0]["id"]), scope="event")
    assert first.status_code == 200, first.text
    assert first.json()["prescription_reviews_closed"] == []
    (still,) = await farm_tasks(farm_id, "prescription_review")
    assert still.status == "PENDING"
    second = await _void(client, owner, int(rows[1]["id"]), scope="event")
    assert second.status_code == 200, second.text
    assert second.json()["prescription_reviews_closed"] == [review.id]
    (closed,) = await farm_tasks(farm_id, "prescription_review")
    assert closed.status == "SKIPPED"


# ---------------------------------------------------------------------------
# 4. Who may be counted: the boundaries
# ---------------------------------------------------------------------------
async def test_gestation_day_99_may_be_counted_and_day_100_may_not(
    client: httpx.AsyncClient,
) -> None:
    """R15: no open pregnancy at or past SPOT_TREAT_ONLY_FROM_GESTATION_DAY
    (100) on the treatment day."""
    assert ref.SPOT_TREAT_ONLY_FROM_GESTATION_DAY == 100
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, "IND-GD-", 4)
    await pregnant(ids[0], farm_id, today() - timedelta(days=99))
    await pregnant(ids[1], farm_id, today() - timedelta(days=100))
    check = await medicine_check(
        client,
        owner,
        type="TREATMENT",
        scope="bucket",
        bucket="FOUNDATION",
        animal_ids=ids,
        product_name=CYPERMETHRIN,
        route="TOPICAL",
    )
    ask = check["tick_check"]
    assert ask["asked"] is True
    assert ids[0] in ask["eligible_animal_ids"]
    assert ids[1] not in ask["eligible_animal_ids"]
    assert ask["ineligible"] == [{"animal_id": ids[1], "why": "LATE_PREGNANT"}]
    assert ask["count_goats"] == 3
    refused = await post_pen(
        client,
        owner,
        ids,
        {**TICK_TREATMENT, "tick_check": counted(ids[1:4], [5, 5, 5])},
        expect=422,
    )
    assert reason(refused) == "TICK_CHECK_GOATS"
    assert refused.json()["params"] == {"problem": "LATE_PREGNANT", "tags": ["IND-GD-1"]}
    saved = await post_pen(
        client,
        owner,
        ids,
        {**TICK_TREATMENT, "tick_check": counted([ids[0], ids[2], ids[3]], [5, 5, 5])},
    )
    assert len(saved.json()) == 4


async def test_another_acaricide_seven_days_before_bars_a_goat_and_eight_days_does_not(
    client: httpx.AsyncClient,
) -> None:
    """R15: no other live acaricide dose whose last day falls in the 7 days
    before the treatment day (7 days before included)."""
    owner = await owner_with_farm(client)
    ids = await goats(client, owner, "IND-RT-", 3)
    for animal_id, back in ((ids[0], 7), (ids[1], 8)):
        await record(
            client,
            owner,
            201,
            animal_id=animal_id,
            type="TREATMENT",
            product_name="Amitraz 12.5%",
            route="TOPICAL",
            date=days_ago(back),
            medicine_cautions_acknowledged=[
                {"kind": "NON_PYRETHROID_ACARICIDE", "animal_id": None}
            ],
        )
    check = await medicine_check(
        client,
        owner,
        type="TREATMENT",
        scope="bucket",
        bucket="FOUNDATION",
        animal_ids=ids,
        product_name=CYPERMETHRIN,
        route="TOPICAL",
    )
    ask = check["tick_check"]
    assert ask["ineligible"] == [{"animal_id": ids[0], "why": "RECENTLY_TREATED"}]
    assert ask["eligible_animal_ids"] == [ids[1], ids[2]]
    assert ask["count_goats"] == 2


# ---------------------------------------------------------------------------
# 5. The recheck window's first and last day, and the verdict's sums
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("day", [5, 7])
async def test_the_recheck_window_takes_its_first_and_last_day(
    client: httpx.AsyncClient, day: int
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids, _row = await counted_pen(client, owner, f"IND-WIN{day}-", treated=days_ago(7))
    (check,) = await farm_checks(farm_id)
    counted_on = days_ago(7) + timedelta(days=day)
    out = await recheck(client, owner, check.id, [(a, 0) for a in ids], counted_on=counted_on)
    body = out.json()
    assert body["result"] == "WORKED"
    assert body["counted_on"] == counted_on.isoformat()
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    assert duty.status in ("DONE", "VERIFIED")


def test_a_departed_goats_ticks_are_left_out_of_both_sums() -> None:
    """The heavy goat that left the herd before the recount does not pad the
    before-count: the four goats still here went from 20 ticks to 4 (80%),
    which is a failure to confirm, not 93% worked."""
    goats_counted = [
        ref.TickGoatCount(before=40, after=None, departed=True),
        ref.TickGoatCount(before=5, after=1),
        ref.TickGoatCount(before=5, after=1),
        ref.TickGoatCount(before=5, after=1),
        ref.TickGoatCount(before=5, after=1),
    ]
    verdict = ref.tick_verdict("COUNTED", goats_counted)
    assert verdict.result == "CONFIRM"
    assert verdict.efficacy == ref.tick_efficacy_percent(20, 4)
    assert str(verdict.efficacy) == "80.0"
    failed = ref.tick_verdict("COUNTED", goats_counted, failure_confirmed=True, application_ok=True)
    assert (failed.result, failed.reason) == ("FAILED", None)
    # Below the 20-tick minimum without the departed goat: never a failure.
    few = ref.tick_verdict(
        "COUNTED",
        [
            ref.TickGoatCount(before=60, after=None, departed=True),
            ref.TickGoatCount(before=4, after=2),
            ref.TickGoatCount(before=4, after=2),
        ],
        failure_confirmed=True,
        application_ok=True,
    )
    assert (few.result, few.reason) == ("UNCLEAR", "FEW_TICKS")


# ---------------------------------------------------------------------------
# 6. A correction whose replacement would record a failure keeps nothing
# ---------------------------------------------------------------------------
async def test_a_correction_whose_counts_need_confirming_keeps_nothing_until_confirmed(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids, _row = await counted_pen(
        client, owner, "IND-COR-", treated=days_ago(6), counts=(10, 10, 10, 10, 10)
    )
    (check,) = await farm_checks(farm_id)
    worked = await recheck(client, owner, check.id, [(a, 0) for a in ids])
    assert worked.json()["result"] == "WORKED"
    replacement: JsonObject = {"goats": [{"animal_id": a, "ticks": 5} for a in ids]}
    asked = await _void_recheck(
        client, owner, check.id, {"reason": "Counted the wrong pen", "replacement": replacement}
    )
    assert asked.status_code == 409, asked.text
    assert reason(asked) == "TICK_FAILURE_CONFIRM"
    assert asked.json()["params"]["efficacy_percent"] == 50.0
    detail = (await client.get(f"/api/health/tick-checks/{check.id}", headers=owner)).json()
    assert detail["result"] == "WORKED"
    assert detail["audit"] == []
    async with get_sessionmaker()() as db:
        audits = list(
            (
                await db.execute(select(TickCheckAudit).where(TickCheckAudit.check_id == check.id))
            ).scalars()
        )
    assert audits == []
    assert await farm_tasks(farm_id, "tick_retreat") == []
    confirmed = await _void_recheck(
        client,
        owner,
        check.id,
        {
            "reason": "Counted the wrong pen",
            "replacement": {**replacement, "failure_confirmed": True, "application_ok": True},
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["result"] == "FAILED"
    assert body["tick_drug"]["drug"] == "AMITRAZ"
    assert [row["old_values"]["result"] for row in body["audit"]] == ["WORKED"]
    assert len(await farm_tasks(farm_id, "tick_retreat")) == 1


# ---------------------------------------------------------------------------
# 7. Voided rows and checks
# ---------------------------------------------------------------------------
async def test_a_voided_first_set_no_longer_stands_for_the_pens_treatment(
    client: httpx.AsyncClient,
) -> None:
    """A first set's COUNTED check stands for the pen's same treatment (a
    second set is not asked) only while it lives: once its record is voided,
    the next set is asked again."""
    owner = await owner_with_farm(client)
    ids = await goats(client, owner, "IND-SET-", 8)
    first = (
        await post_pen(
            client,
            owner,
            ids[:5],
            {**TICK_TREATMENT, "tick_check": counted(ids[:5], [9, 9, 9, 9, 9])},
        )
    ).json()
    question: dict[str, object] = {
        "type": "TREATMENT",
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "animal_ids": ids[5:],
        "product_name": CYPERMETHRIN,
        "route": "TOPICAL",
    }
    standing = await medicine_check(client, owner, **question)
    assert standing["tick_check"]["asked"] is False
    assert standing["tick_check"]["reason"] == "SAME_TREATMENT"
    voided = await _void(client, owner, int(first[0]["id"]))
    assert voided.status_code == 200, voided.text
    asked = await medicine_check(client, owner, **question)
    assert asked["tick_check"]["asked"] is True
    assert asked["tick_check"]["reason"] == "ASK"
    assert asked["tick_check"]["existing_check_id"] is None


async def test_an_uncounted_recheck_cannot_pick_a_goat_whose_row_was_voided(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, "IND-PICK-", 3)
    rows = (
        await post_pen(
            client,
            owner,
            ids,
            {**TICK_TREATMENT, "date": days_ago(6), "tick_check": NOT_COUNTED},
        )
    ).json()
    by_goat = {row["animal_id"]: row for row in rows}
    gone = await _void(client, owner, int(by_goat[ids[0]]["id"]), scope="event")
    assert gone.status_code == 200, gone.text
    assert gone.json()["tick_checks_voided"] == []
    (check,) = await farm_checks(farm_id)
    detail = (await client.get(f"/api/health/tick-checks/{check.id}", headers=owner)).json()
    assert [goat["animal_id"] for goat in detail["pickable"]] == ids[1:]
    refused = await recheck(client, owner, check.id, [(ids[0], 0)], expect=422)
    assert reason(refused) == "TICK_CHECK_GOATS"
    assert refused.json()["params"]["problem"] == "NOT_MARKED"
    worked = await recheck(client, owner, check.id, [(ids[1], 0), (ids[2], 0)])
    assert worked.json()["result"] == "WORKED"


async def test_a_goat_that_died_after_the_counting_day_is_still_counted(
    client: httpx.AsyncClient,
) -> None:
    """R17: a goat is departed when its status is not ACTIVE and its status
    date is on or before the counting day. A goat that died the day after
    the recount was made (entered late) still needs her count, and a count
    sent for her is taken."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids, _row = await counted_pen(
        client, owner, "IND-DEP-", treated=days_ago(7), counts=(10, 10, 10, 10, 10)
    )
    (check,) = await farm_checks(farm_id)
    died = await client.post(
        f"/api/animals/{ids[0]}/status",
        json={"new_status": "DEAD", "date": today().isoformat(), "mortality_cause": "Snake bite"},
        headers=owner,
    )
    assert died.status_code in (200, 201), died.text
    counted_on = days_ago(1)
    out = await recheck(client, owner, check.id, [(a, 0) for a in ids], counted_on=counted_on)
    body = out.json()
    assert body["result"] == "WORKED"
    dead = next(goat for goat in body["goats"] if goat["animal_id"] == ids[0])
    assert dead["departed"] is False
    assert dead["ticks_after"] == 0


# ---------------------------------------------------------------------------
# 8. The recheck duty is a form duty for every board
# ---------------------------------------------------------------------------
async def test_the_recheck_duty_offers_no_treatment_link_and_the_bare_done_is_refused(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await counted_pen(client, owner, "IND-FORM-", treated=days_ago(5))
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    shown = (await client.get(f"/api/tasks/{duty.id}", headers=owner)).json()
    assert shown["requires_form"] is True
    assert shown["treatment_record_url"] is None
    assert shown["action_url"] == f"/health/tick-checks/{duty.title_args['check_id']}"
    bare = await client.post(f"/api/tasks/{duty.id}/complete", headers=owner)
    assert bare.status_code == 409, bare.text
    async with get_sessionmaker()() as db:
        row = await db.get(Task, duty.id)
        assert row is not None and row.status == "PENDING"


# ---------------------------------------------------------------------------
# 9. The terminal-duty purge and a check's recheck duty
# ---------------------------------------------------------------------------
async def test_the_terminal_duty_purge_deletes_an_old_recheck_duty_and_keeps_its_check(
    client: httpx.AsyncClient,
) -> None:
    """The retention sweep deletes DONE duties past the terminal-duty horizon.
    A tick check keeps its history when its recheck duty goes: task_id is set
    to NULL (the single-column key ON DELETE SET NULL; the deferred tenant
    key then holds nothing), and the check still reads."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids, _row = await counted_pen(client, owner, "IND-RET-", treated=days_ago(6))
    (check,) = await farm_checks(farm_id)
    worked = await recheck(client, owner, check.id, [(a, 0) for a in ids])
    assert worked.json()["result"] == "WORKED"
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    assert duty.status == "DONE"
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == duty.id)
            .values(completed_at=utcnow() - timedelta(days=500))
        )
        await db.commit()
    async with get_sessionmaker()() as db:
        await run_retention_sweep(db, Settings(environment="development", s3_bucket="test-bucket"))
    assert await farm_tasks(farm_id, "tick_recheck") == []
    (kept,) = await farm_checks(farm_id)
    assert kept.task_id is None
    assert kept.result == "WORKED"
    detail = await client.get(f"/api/health/tick-checks/{check.id}", headers=owner)
    assert detail.status_code == 200, detail.text
    assert detail.json()["task_status"] is None
    assert detail.json()["can_recheck"] is False


# ===========================================================================
# Verification round 2
# ===========================================================================
async def _release_batch(
    client: httpx.AsyncClient, owner: dict[str, str], farm_id: int, batch_id: int
) -> None:
    release_id = await _work_quarantine_protocol(client, owner, farm_id, batch_id)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert released.status_code == 200, released.text


async def _protocol_rows(farm_id: int, batch_id: int) -> list[tuple[str | None, str]]:
    """The batch's linked rows (its quarantine protocol) as (key, status)."""
    return sorted(
        ((duty.title_key, duty.status) for duty in await batch_tasks(farm_id, batch_id)),
        key=lambda item: (item[0] or "", item[1]),
    )


# ---------------------------------------------------------------------------
# 10. A released batch's failure, entered through the owner's correction
# ---------------------------------------------------------------------------
async def test_r2_a_failure_entered_by_correction_after_the_release_re_treats_the_pens(
    client: httpx.AsyncClient,
) -> None:
    """The round-1 repair sends a batch's re-treat to the pens its goats are
    in once they left quarantine (_retreat_places). A FAILED verdict is also
    written by the owner's correction (R20: a voided WORKED recheck with a
    replacement recount, judged at once). Through that path too, a released
    batch's failure re-treats FOUNDATION and MALE_KIDS, never the empty
    batch: every re-treat carries the check's id and no batch link, the owner
    gets one buy duty, the farm moves to amitraz and the protocol keeps
    exactly its own rows. The vet closes one re-treat with Done (it is no
    form duty) and the manager skips the other."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    vet = await worker(client, owner, "VET", "mfu01-r2-vet@farm.in")
    manager = await worker(client, owner, "MANAGER", "mfu01-r2-mgr@farm.in")
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=46), count=3)
    async with get_sessionmaker()() as db:
        male = await db.get(Animal, goat_ids[2])
        assert male is not None
        male.sex = "M"
        await db.commit()
    await _batch_treatment(
        client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15, 15])
    )
    await _release_batch(client, owner, farm_id, batch_id)
    protocol_after_release = await _protocol_rows(farm_id, batch_id)
    # quarantine-v2 round A, repair 1 re-baseline (S1, INV11): the schedule's rows.
    from app.models import PurchaseBatch, quarantine_schedule

    async with get_sessionmaker()() as db:
        bought = await db.get(PurchaseBatch, batch_id)
        assert bought is not None
        assert len(protocol_after_release) == len(quarantine_schedule(bought))
    (check,) = await farm_checks(farm_id)
    worked = await recheck(client, owner, check.id, [(goat, 0) for goat in goat_ids])
    assert worked.json()["result"] == "WORKED"
    assert await farm_tasks(farm_id, "tick_retreat") == []

    corrected = await _void_recheck(
        client,
        owner,
        check.id,
        {
            "reason": "Read out the counts of another pen",
            "replacement": {
                "goats": [{"animal_id": goat, "ticks": 8} for goat in goat_ids],
                "failure_confirmed": True,
                "application_ok": True,
            },
        },
    )
    assert corrected.status_code == 200, corrected.text
    body = corrected.json()
    assert body["result"] == "FAILED"
    assert body["tick_drug"]["drug"] == "AMITRAZ"
    assert [row["old_values"]["result"] for row in body["audit"]] == ["WORKED"]
    retreats = await farm_tasks(farm_id, "tick_retreat")
    assert [duty.title_args.get("bucket") for duty in retreats] == ["FOUNDATION", "MALE_KIDS"], (
        "a released batch's failure must re-treat the pens its goats are in, not the empty batch"
    )
    for duty in retreats:
        assert "batch" not in duty.title_args
        assert duty.title_args["check_id"] == check.id
        assert duty.title_args["next"] == "AMITRAZ"
        assert duty.purchase_batch_id is None
        assert duty.status == "PENDING"
        assert len(duty.title) <= 200
    (buy,) = await farm_tasks(farm_id, "buy_tick_drug")
    assert buy.status == "PENDING" and buy.purchase_batch_id is None
    assert {duty.id for duty in retreats} | {buy.id} <= set(body["follow_up_task_ids"])
    assert await _protocol_rows(farm_id, batch_id) == protocol_after_release

    foundation, male_kids = retreats
    shown = {row["id"]: row for row in await board(client, vet)}
    assert shown[foundation.id]["requires_form"] is False
    done = await client.post(f"/api/tasks/{foundation.id}/complete", headers=vet)
    assert done.status_code == 200, done.text
    skipped = await client.post(
        f"/api/tasks/{male_kids.id}/skip",
        json={"reason": "Treated the male pen with amitraz yesterday"},
        headers=manager,
    )
    assert skipped.status_code == 200, skipped.text


async def test_r2_a_post_release_retreat_follows_only_living_goats_whose_rows_live(
    client: httpx.AsyncClient,
) -> None:
    """_retreat_places reads the record's live acaricide rows and their
    ACTIVE goats. A batch of 7 is counted on 5 goats. The row of an unmarked
    goat is voided (the check stands: R21 voids it only for a marked goat's
    row, or every acaricide row) and, once released, she goes to BREEDING;
    another unmarked goat dies in RESTING. The FAILED verdict re-treats
    FOUNDATION only: never the pen of a goat this record no longer treats,
    nor a dead goat's."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=46), count=7)
    marked, voided_goat, dead_goat = goat_ids[:5], goat_ids[5], goat_ids[6]
    rows = await _batch_treatment(
        client, owner, batch_id, goat_ids, days_ago(6), counted(marked, [15, 15, 15, 15, 15])
    )
    row_of = {int(row["animal_id"]): int(row["id"]) for row in rows}
    gone = await _void(client, owner, row_of[voided_goat], scope="event")
    assert gone.status_code == 200, gone.text
    assert gone.json()["tick_checks_voided"] == []
    await _release_batch(client, owner, farm_id, batch_id)
    await set_bucket(voided_goat, "BREEDING")
    await set_bucket(dead_goat, "RESTING")
    died = await client.post(
        f"/api/animals/{dead_goat}/status",
        json={"new_status": "DEAD", "date": today().isoformat(), "mortality_cause": "Snake bite"},
        headers=owner,
    )
    assert died.status_code in (200, 201), died.text
    (check,) = await farm_checks(farm_id)
    failed = await recheck(
        client,
        owner,
        check.id,
        [(goat, 8) for goat in marked],
        failure_confirmed=True,
        application_ok=True,
    )
    assert failed.json()["result"] == "FAILED"
    retreats = await farm_tasks(farm_id, "tick_retreat")
    assert [(duty.title_args.get("batch"), duty.title_args.get("bucket")) for duty in retreats] == [
        (None, "FOUNDATION")
    ]


# ---------------------------------------------------------------------------
# 11. The Bakrid caution is worded by each male's own row
# ---------------------------------------------------------------------------
async def test_r2_each_lot_males_bakrid_caution_follows_his_own_row_on_a_pen(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two Bakrid-lot males on one pen record: one gets the antibiotic and
    the painkiller, the other is left out of the antibiotic. The first one's
    caution says never to switch antibiotics (ANTIBIOTIC); the second one's
    gives neither piece of advice (OTHER), since his own row gives no
    antibiotic."""
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=20)
    patch_bakrid(monkeypatch, festival)
    given = await qurbani_male(client, owner, "IND-R2-BK-A", festival)
    spared = await qurbani_male(client, owner, "IND-R2-BK-B", festival)
    oxy = await register_product(
        client, owner, "Oxytetracycline LA 20%", route="IM", ingredients=[("oxytetracycline", 200)]
    )
    melox = await register_product(
        client, owner, "Meloxicam 0.5% inj", route="IM", ingredients=[("meloxicam", 5)]
    )
    medicines: dict[str, object] = {
        "type": "TREATMENT",
        "product_ids": [oxy["id"], melox["id"]],
        "omitted_products": [{"animal_id": spared, "product_id": oxy["id"]}],
    }
    check = await medicine_check(
        client,
        owner,
        scope="bucket",
        bucket="MALE_KIDS",
        animal_ids=sorted([given, spared]),
        **medicines,
    )
    kinds = {
        caution["animal_id"]: caution["params"]["medicine"]
        for caution in check["cautions"]
        if caution["kind"] == "BAKRID_WITHDRAWAL"
    }
    assert kinds == {given: "ANTIBIOTIC", spared: "OTHER"}
    saved = await post_pen(
        client,
        owner,
        [given, spared],
        {
            **medicines,
            **RX,
            "medicine_cautions_acknowledged": [
                {"kind": "BAKRID_WITHDRAWAL", "animal_id": given},
                {"kind": "BAKRID_WITHDRAWAL", "animal_id": spared},
            ],
        },
        bucket="MALE_KIDS",
    )
    by_goat = {row["animal_id"]: row for row in saved.json()}
    for goat in (given, spared):
        assert "BAKRID_WITHDRAWAL" in by_goat[goat]["medicine_cautions"]
        assert by_goat[goat]["prescription_state"] == "PRESCRIBED"
    assert by_goat[given]["substances"] == ["oxytetracycline", "meloxicam"]
    assert by_goat[spared]["substances"] == ["meloxicam"]


@pytest.mark.parametrize(
    ("name", "body", "medicine"),
    [
        (
            "toltrazuril-oral-treatment",
            {"type": "TREATMENT", "product_name": "Toltrazuril 5% oral", "route": "ORAL"},
            "DRENCH",
        ),
        (
            "amprolium-route-unknown",
            {"type": "TREATMENT", "product_name": "Amprolium powder"},
            "DRENCH",
        ),
        (
            "ivermectin-injected-deworming",
            {"type": "DEWORMING", "product_name": "Ivermectin injection", "route": "SC"},
            "DRENCH",
        ),
        (
            "levamisole-with-meloxicam",
            {"type": "TREATMENT", "product_name": "Levamisole + Meloxicam", "route": "ORAL"},
            "OTHER",
        ),
    ],
)
async def test_r2_coccidiostats_and_any_deworming_read_as_drenches_a_mixed_row_does_not(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    body: dict[str, object],
    medicine: str,
) -> None:
    """R1: DRENCH for a deworming record, or for substances that are all
    dewormers or coccidiostats given by mouth or by an unknown route; a row
    that also gives an NSAID is OTHER (no shorter-hold advice)."""
    owner = await owner_with_farm(client)
    festival = today() + timedelta(days=20)
    patch_bakrid(monkeypatch, festival)
    male = await qurbani_male(client, owner, f"IND-R2-DR-{name}", festival)
    check = await medicine_check(client, owner, animal_ids=[male], **body)
    (caution,) = [item for item in check["cautions"] if item["kind"] == "BAKRID_WITHDRAWAL"]
    assert caution["params"]["medicine"] == medicine
    assert caution["params"]["festival"] == festival.isoformat()


# ---------------------------------------------------------------------------
# 12. The tick fever medicines hold their label (or floor) withdrawals
# ---------------------------------------------------------------------------
class TickFeverCase(NamedTuple):
    """A tick fever medicine record: a registered product (``ingredient``
    set, with its label's goat and longest meat days) or a typed name."""

    tag: str
    ingredient: str | None
    goat_days: int | None
    longest_days: int | None
    text: str
    route: str
    days: int
    rule: str


TICK_FEVER_CASES: list[TickFeverCase] = [
    TickFeverCase(
        "DIMINACIN", "diminazene", 21, None, "Diminazene aceturate 7% w/v", "IM", 21, "LABEL"
    ),
    TickFeverCase(
        "BERENIL-CATTLE",
        "diminazene",
        None,
        20,
        "Diminazene aceturate 7% w/v",
        "IM",
        30,
        "OFF_LABEL",
    ),
    TickFeverCase(
        "BUTALEX-CATTLE", "buparvaquone", None, 42, "Buparvaquone 5% w/v", "IM", 63, "TABLE"
    ),
    TickFeverCase(
        "IMIZOL-CATTLE",
        "imidocarb",
        None,
        213,
        "Imidocarb dipropionate 12% w/v",
        "SC",
        320,
        "TABLE",
    ),
    TickFeverCase("TYPED-BUTALEX", None, None, None, "Butalex", "IM", 63, "UNREGISTERED"),
    TickFeverCase("TYPED-IMIZOL", None, None, None, "Imizol", "SC", 320, "UNREGISTERED"),
    TickFeverCase("TYPED-BERENIL", None, None, None, "Berenil", "IM", 28, "UNREGISTERED"),
]


@pytest.mark.parametrize("case", TICK_FEVER_CASES, ids=[case.tag for case in TICK_FEVER_CASES])
async def test_r2_tick_fever_medicines_are_recorded_with_their_withdrawals(
    client: httpx.AsyncClient, case: TickFeverCase
) -> None:
    """pa-27 part 8 acceptance: buparvaquone, diminazene and imidocarb can be
    recorded with label withdrawals. Each needs the vet's prescription (R4)
    and holds the longest of its label, the off-label term and its goat floor
    (R11): Diminacin's goat label 21; a cattle-only Berenil 30; Butalex 63;
    Imizol 320; typed names Butalex 63, Imizol 320 and Berenil 28."""
    owner = await owner_with_farm(client)
    goat = (await make_goat(client, owner, f"IND-R2-TF-{case.tag}"))["id"]
    medicine: dict[str, object]
    if case.ingredient is not None:
        registered = await register_product(
            client,
            owner,
            f"{case.tag.title()} {case.text}",
            route=case.route,
            composition=case.text,
            ingredients=[(case.ingredient, None)],
            goat=case.goat_days,
            longest=case.longest_days,
        )
        medicine = {"product_ids": [registered["id"]]}
    else:
        medicine = {"product_name": case.text, "route": case.route}
    refused = await record(client, owner, 409, animal_id=goat, type="TREATMENT", **medicine)
    assert reason(refused) == "PRESCRIPTION_REQUIRED"
    (saved,) = (
        await record(client, owner, 201, animal_id=goat, type="TREATMENT", **medicine, **RX)
    ).json()
    assert saved["prescription_state"] == "PRESCRIBED"
    assert saved["withdrawal_until"] == (today() + timedelta(days=case.days)).isoformat()
    assert saved["withdrawal_rule"] == case.rule


# ---------------------------------------------------------------------------
# 13. A replayed pen tick treatment (the tablet outbox)
# ---------------------------------------------------------------------------
async def test_r2_a_replayed_pen_tick_treatment_leaves_one_check_and_one_recheck_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, "IND-R2-REP-", 3)
    body: dict[str, object] = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "expected_animal_ids": ids,
        "type": "TREATMENT",
        "product_name": CYPERMETHRIN,
        "route": "TOPICAL",
        "tick_check": counted(ids, [9, 9, 9]),
    }
    key = {"Idempotency-Key": f"tablet-outbox-{uuid4()}"}
    first = await client.post("/api/health/events", json=body, headers={**owner, **key})
    assert first.status_code == 201, first.text
    second = await client.post("/api/health/events", json=body, headers={**owner, **key})
    assert second.status_code == 201, second.text
    assert second.json() == first.json()
    assert len(await farm_checks(farm_id)) == 1
    assert len(await farm_tasks(farm_id, "tick_recheck")) == 1


async def test_r2_voiding_a_released_batchs_treatment_closes_every_pen_retreat_it_left(
    client: httpx.AsyncClient,
) -> None:
    """R21 after the round-1 repair: a released batch's failure left one
    re-treat per pen (FOUNDATION, MALE_KIDS) and a buy duty, all carrying the
    check's id. Voiding the treatment record voids the check, skips every one
    of those duties (the record void finds them by check id, not by a batch
    link) and moves the farm back to the pyrethroids; the batch's protocol
    rows are untouched."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=46), count=3)
    async with get_sessionmaker()() as db:
        male = await db.get(Animal, goat_ids[2])
        assert male is not None
        male.sex = "M"
        await db.commit()
    rows = await _batch_treatment(
        client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15, 15])
    )
    await _release_batch(client, owner, farm_id, batch_id)
    protocol_after_release = await _protocol_rows(farm_id, batch_id)
    (check,) = await farm_checks(farm_id)
    failed = await recheck(
        client,
        owner,
        check.id,
        [(goat, 8) for goat in goat_ids],
        failure_confirmed=True,
        application_ok=True,
    )
    assert failed.json()["result"] == "FAILED"
    retreats = await farm_tasks(farm_id, "tick_retreat")
    assert [duty.title_args.get("bucket") for duty in retreats] == ["FOUNDATION", "MALE_KIDS"]
    (buy,) = await farm_tasks(farm_id, "buy_tick_drug")

    voided = await _void(client, owner, int(rows[0]["id"]))
    assert voided.status_code == 200, voided.text
    outcome = voided.json()
    assert outcome["tick_checks_voided"] == [check.id]
    assert sorted(outcome["tick_duties_closed"]) == sorted(
        [*(duty.id for duty in retreats), buy.id]
    )
    assert outcome["tick_drug_before"] == "AMITRAZ"
    assert outcome["tick_drug_after"] == "PYRETHROID"
    assert {duty.status for duty in await farm_tasks(farm_id, "tick_retreat")} == {"SKIPPED"}
    assert {duty.status for duty in await farm_tasks(farm_id, "buy_tick_drug")} == {"SKIPPED"}
    register = (await client.get("/api/health/medicines", headers=owner)).json()
    assert register["tick_drug"]["drug"] == "PYRETHROID"
    assert await _protocol_rows(farm_id, batch_id) == protocol_after_release


# ---------------------------------------------------------------------------
# 14. The migration's data step over older rows, both ways and again
# ---------------------------------------------------------------------------
_MIGRATION = (
    Path(__file__).resolve().parent.parent
    / "alembic"
    / "versions"
    / "a1c3e5f7b9d2_medicine_stewardship_and_tick_checks.py"
)


def _run_revision(connection: Connection, direction: str) -> None:
    spec = spec_from_file_location("medicine_fu_01_revision_r2", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


async def test_r2_the_data_step_marks_only_paperwork_rows_and_survives_a_second_round_trip(
    client: httpx.AsyncClient,
) -> None:
    """Rows written by the older release, at the previous head: a vaccine
    and a drench (no paperwork code: left unmarked), a seller's painkiller
    dated before the goat's purchase (SELLER), a banned drug already given
    (MISSING, its 730-day hold and mark untouched) and a row giving an
    antibiotic beside a dewormer (MISSING). The data step writes no review
    duty. A downgrade drops the column and keeps the banned drug's hold and
    mark; a second upgrade marks the same rows the same way."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = (await make_goat(client, owner, "IND-R2-MG-1", purchase_date=days_ago(5).isoformat()))[
        "id"
    ]
    herd = (await make_goat(client, owner, "IND-R2-MG-2"))["id"]
    seed = (
        "INSERT INTO health_events (farm_id, animal_id, date, type, substances, "
        "withdrawal_until, medicine_cautions, suspected_scheduled_disease) VALUES (:farm, "
        ":animal, :day, :type, CAST(:substances AS jsonb), :until, CAST(:marks AS jsonb), "
        "false) RETURNING id"
    )

    async def states(connection: object, ids: dict[str, int]) -> dict[str, object]:
        rows = (
            await connection.execute(  # type: ignore[attr-defined]
                text("SELECT id, prescription_state FROM health_events WHERE farm_id = :farm"),
                {"farm": farm_id},
            )
        ).all()
        by_id = {int(row[0]): row[1] for row in rows}
        return {name: by_id[event_id] for name, event_id in ids.items()}

    expected: dict[str, object] = {
        "vaccine": None,
        "drench": None,
        "seller_nsaid": "SELLER",
        "banned": "MISSING",
        "mixed": "MISSING",
    }
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_run_revision, "downgrade")
            ids: dict[str, int] = {}
            for name, animal, day, kind, substances, until, marks in (
                ("vaccine", bought, days_ago(9), "VACCINE", "[]", None, "[]"),
                ("drench", herd, days_ago(3), "DEWORMING", '["fenbendazole"]', days_ago(3), "[]"),
                (
                    "seller_nsaid",
                    bought,
                    days_ago(9),
                    "TREATMENT",
                    '["meloxicam"]',
                    days_ago(9) + timedelta(days=28),
                    "[]",
                ),
                (
                    "banned",
                    herd,
                    days_ago(2),
                    "TREATMENT",
                    '["streptomycin"]',
                    days_ago(2) + timedelta(days=ref.PROHIBITED_GIVEN_HOLD_DAYS),
                    '["PROHIBITED_GIVEN"]',
                ),
                (
                    "mixed",
                    herd,
                    days_ago(1),
                    "TREATMENT",
                    '["oxytetracycline", "fenbendazole"]',
                    days_ago(1) + timedelta(days=28),
                    "[]",
                ),
            ):
                result = await connection.execute(
                    text(seed),
                    {
                        "farm": farm_id,
                        "animal": animal,
                        "day": day,
                        "type": kind,
                        "substances": substances,
                        "until": until,
                        "marks": marks,
                    },
                )
                ids[name] = int(result.scalar_one())
            await connection.run_sync(_run_revision, "upgrade")
            assert await states(connection, ids) == expected
            reviews = await connection.execute(
                text(
                    "SELECT count(*) FROM tasks WHERE farm_id = :farm "
                    "AND title_key = 'prescription_review'"
                ),
                {"farm": farm_id},
            )
            assert reviews.scalar_one() == 0

            await connection.run_sync(_run_revision, "downgrade")
            gone = await connection.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns WHERE "
                    "table_name = 'health_events' AND column_name = 'prescription_state'"
                )
            )
            assert gone.scalar_one() == 0
            banned = (
                await connection.execute(
                    text(
                        "SELECT substances::text, medicine_cautions::text, "
                        "withdrawal_until - date FROM health_events WHERE id = :id"
                    ),
                    {"id": ids["banned"]},
                )
            ).one()
            assert tuple(banned) == (
                '["streptomycin"]',
                '["PROHIBITED_GIVEN"]',
                ref.PROHIBITED_GIVEN_HOLD_DAYS,
            )
            await connection.run_sync(_run_revision, "upgrade")
            assert await states(connection, ids) == expected
        finally:
            await transaction.rollback()
