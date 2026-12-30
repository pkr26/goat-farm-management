"""Independent tests for herd-round-deferrals-and-spacing (verification round 1).

Written by the cluster's independent tester from the SPEC (the owner's
research register of 18 December 2026: Q17, CAL-GOAT-POX, CAL-FMD,
CAL-BAKRID, Q2, Q14, H06-PARTIAL; principles audit pa-01 parts 1-2 and
pa-23 part 4) and the approved plan's test matrix, aiming at what the
implementer's own tests leave out:

* the pure rule's neighbouring cases: a kidding with no service record, the
  kidding pen entered after a kidding, a bought doe's open scan followed by a
  new service, the six-month purchase boundary, a batch list's ILL-only and
  mixed marks, a late round's market-ready owed day, drenches for a held goat,
  an unrecognised vaccine;
* the owed-dose sessions through the real sweep: a male who turns
  market-ready while owed (O-MARKET-OWED), the Qurbani lot's catch-up day
  (O-BAKRID-CATCHUP) and the worm-check month after it, a new farm's first
  rounds (S-NEW-FARM), a person's skip of an owed round;
* the routes: pa-01's acceptance with a hold placed by a real suspicion
  record and cleared by the clearance route (S-HOLD-ACCEPTANCE,
  S-HOLD-BANNER), drenches and treatments never refused for a held goat, a
  goat's own pre-kidding duty inside the quiet period (R-ANIMAL-DUTY), a
  batch duty's fever and eyelid marks (B-QUARANTINE-FITNESS-DAYS), the
  fever threshold's exact boundary, the exclusion kinds' refusals, the mark
  void by a second worker;
* the retention purge of a closed round that holds deferral rows and marks.

Sweep tests run on pinned 2027 days (the sweep writes nothing a route must
accept as past); route tests run on the farm's real business date with
dates counted from it, as every route refuses a future record.

Verification round 2 adds the repair's neighbours: an ending exclusion once
no open owed list asks her (a mark there, a person's skip) and a mixed
request refused whole (RI12); a late dose the source list would not credit
(RI10); a voided withdrawal that must not end a market hold (I10); goats
re-deferred on an open owed list and listed again once their reason ends;
the fitness classes on a goat's own ET + TT duty; and a Bakrid re-deferral
on an owed list that brings a lot male to the catch-up day.

Verification round 3 adds the round-2 repair's neighbours: a 'Not eligible'
waiver ends only the round's own vaccines and a later list owes again; a
person's skip of every list that left a goat out owes nothing; and RI12's
redirect where I4's overlap stands (the herd round the vet was sent away
from, and a combined [ET, TT] owed list).

Verification round 4 adds the round-3 repair's neighbours: a list whose ask a
decision on another list ended, then worked from a list read before the
decision (a crew's 'not found'), a kids' round and the course after a
decision, and the decision's day against the owed rule's day.

Verification round 5 adds the mark void's transport: the void route requires
an Idempotency-Key, so the published contract and the frontend transport's
registry must both carry it, or every void from the Not-fit panel is a 422.

Verification round 6 (convergence) records the normal day's facts through
the real routes (a service, a scan, a pregnancy loss, a kidding) instead of
writing them into their tables, and works the lists as the vet's crew does
(the VET preset): the one-goat check and the pen reviews must read what the
routes store, and a doe left out for a pregnancy reason is asked again at
the right session, with her post-kidding ET + TT duty spacing her FMD.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import func, select, update

from app.api.health import QUARANTINE_PEN_VACCINE_DETAIL
from app.core.config import Settings
from app.db import get_sessionmaker
from app.models import (
    Animal,
    BreedingRecord,
    Farm,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Role,
    Task,
    VaccineDeferral,
    VaccineFitnessMark,
)
from app.models.enums import Bucket, DeferralReason
from app.schemas.health import (
    FITNESS_FEVER_TEMPERATURE_DETAIL,
    FITNESS_MARK_VOID_FORBIDDEN_DETAIL,
    FITNESS_TEMPERATURE_IS_FEVER_DETAIL,
)
from app.services.cadence import WORM_CHECK_MONTHS
from app.services.health_rounds import ROUND_DECISION_ENDED_DETAIL, owed_doses
from app.services.retention import run_retention_sweep
from app.services.screening.s3 import ScreeningStorage
from app.services.vaccine_deferrals import (
    BucketMoveFact,
    DeferralFacts,
    ListKind,
    Mark,
    Service,
    all_deferrals,
    deferral_for,
)
from app.simulation import market as _market
from app.utils import today, utcnow

from .conftest import BACKEND_DIR, owner_with_farm
from .herd_round_deferrals_helpers import (
    age_animal_introduction,
    age_farm_creation,
    bakrid_calendar_on,
    clear_hold_route,
    confirmed_pregnancy,
    declared_round,
    exclude,
    fmd_round,
    hold_action,
    kid_courses,
    latest_round,
    listed_for,
    move_to,
    new_animal,
    no_other_herd_rounds,
    noon_utc,
    owed_on,
    owed_rounds_of,
    pen_record,
    pending_service,
    pin,
    pin_routes,
    record_kidding,
    rows_of,
    set_bucket,
    set_status,
    suspicion_record,
    sweep_on,
    weigh,
    withdrawal_record,
)
from .herd_round_deferrals_helpers import farm as farm_since
from .quarantine_v2_legacy import seed_pooled_baseline, seed_quarantine_drench
from .test_animals_01_release_by_sex import finish_prerequisites, new_batch
from .test_breeding_unrecorded_service import buy_batch, recorded
from .test_cadence import (
    farm_tasks,
    herd_rounds,
    round_target_ids,
)
from .test_e2e_lifecycle_audit import breed as route_breed
from .test_e2e_lifecycle_audit import make_animal as route_animal
from .test_e2e_lifecycle_audit import record_kidding as route_kidding
from .test_feeding_extended import worker_headers
from .test_hfu_02_release_rounds import herd_round
from .test_young_stock_course import seed_dose
from .type_helpers import Headers

FMD = "FMD"
PPR = "PPR"
ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
GOAT_POX = "Goat Pox"
FMD_KEY = "fmd_vaccination_round"
FMD_TITLE = "FMD vaccination round (independent test) — listed animals only"
PPR_TITLE = "PPR annual vaccination round (independent test) — listed animals only"
EVENTS = "/api/health/events"
PREVIEW = "/api/health/events/preview"
MARKS = "/api/health/fitness-marks"
CHECK = "/api/health/events/vaccine-deferral-check"
R = DeferralReason
EVERY_KIND = tuple(ListKind)
NOT_TRIGGERED = tuple(kind for kind in ListKind if kind != ListKind.TRIGGERED)


def farm_today() -> date:
    return today("Asia/Kolkata")


# ---------------------------------------------------------------------------
# Pure rule: the neighbouring cases
# ---------------------------------------------------------------------------
def adult_doe(**changes: Any) -> DeferralFacts:
    values: dict[str, Any] = {
        "animal_id": 7,
        "tag": "IND-DOE",
        "sex": "F",
        "dob": date(2023, 2, 1),
        "current_bucket": Bucket.FOUNDATION.value,
        "today": date(2026, 11, 1),
    }
    values.update(changes)
    return DeferralFacts(**values)


@pytest.mark.parametrize("programme", [FMD, PPR, ET, GOAT_POX, None])
def test_a_kidding_with_no_service_record_is_quiet_on_every_list_but_a_triggered_one(
    programme: str | None,
) -> None:
    """A doe bought in kid with no service recorded kids on 10 Nov: no
    vaccine of any kind from the kidding through kidding + 13 (register Q2,
    Q14, H06-PARTIAL), owed from kidding + 14; a triggered list (the tetanus
    after a hard kidding) is never touched by the quiet period."""
    kidded = date(2026, 11, 10)
    facts = adult_doe(kiddings=(kidded,))
    for day in (kidded, kidded + timedelta(days=13)):
        for kind in NOT_TRIGGERED:
            found = deferral_for(facts, programme, day, kind)
            assert found is not None and found.reason == R.QUIET_PERIOD, (day, kind)
            assert found.give_from == kidded + timedelta(days=14)
        assert deferral_for(facts, programme, day, ListKind.TRIGGERED) is None
    # The day before the kidding (no open service, FOUNDATION) and kidding + 14.
    for day in (kidded - timedelta(days=1), kidded + timedelta(days=14)):
        assert deferral_for(facts, programme, day, ListKind.HERD) is None, day


def test_the_kidding_pen_counts_only_a_kidding_since_she_entered_it() -> None:
    """R6: the DELIVERY pen is quiet for a female 6 months or older with no
    open service who has not kidded or lost a pregnancy since entering it. A
    doe that kidded in another pen a month before and was then moved into
    DELIVERY is quiet (owed when she leaves it); one that kidded after
    entering it is not, once kidding + 13 is past; a doeling under 6 months
    in the pen never is."""
    entered = date(2026, 11, 20)
    moved = BucketMoveFact(entered, Bucket.RECOVERY.value, Bucket.DELIVERY.value)
    kidded_before = adult_doe(
        current_bucket=Bucket.DELIVERY.value,
        bucket_moves=(moved,),
        kiddings=(date(2026, 10, 1),),
    )
    found = deferral_for(kidded_before, FMD, date(2026, 11, 25), ListKind.HERD)
    assert found is not None and found.reason == R.QUIET_PERIOD
    assert found.give_from is None
    assert found.detail.get("variant") == "kidding_pen"
    # Judged before she entered the pen: no reason (kidding + 13 long past).
    assert deferral_for(kidded_before, FMD, date(2026, 11, 19), ListKind.HERD) is None
    kidded_there = adult_doe(
        current_bucket=Bucket.DELIVERY.value,
        bucket_moves=(moved,),
        kiddings=(date(2026, 11, 22),),
    )
    assert deferral_for(kidded_there, FMD, date(2026, 12, 6), ListKind.HERD) is None
    still_quiet = deferral_for(kidded_there, FMD, date(2026, 12, 5), ListKind.HERD)
    assert still_quiet is not None and still_quiet.reason == R.QUIET_PERIOD
    assert still_quiet.give_from == date(2026, 12, 6)
    doeling = adult_doe(
        dob=date(2026, 7, 1),
        current_bucket=Bucket.DELIVERY.value,
        bucket_moves=(BucketMoveFact(date(2026, 7, 1), None, Bucket.DELIVERY.value),),
    )
    assert deferral_for(doeling, FMD, date(2026, 11, 25), ListKind.HERD) is None


def test_a_bought_does_open_scan_ends_her_purchase_clause_until_a_later_service() -> None:
    """R2 (c): a female bought at any adult age may be in kid until an open
    scan from quarantine day 30 with no later service. Re-served after that
    scan, she may be in kid again (the service), and her later open scan
    ends it for good."""
    bought = date(2026, 6, 1)
    scanned_open = bought + timedelta(days=30)
    facts = adult_doe(dob=None, purchase_on=bought, failed_scans=(scanned_open,))
    for kind in NOT_TRIGGERED:
        assert deferral_for(facts, GOAT_POX, date(2026, 7, 15), kind) is None, kind
    # The day before the scan she may still be in kid from her purchase.
    before = deferral_for(facts, GOAT_POX, scanned_open - timedelta(days=1), ListKind.HERD)
    assert before is not None and before.reason == R.LIVE_VACCINE_POSSIBLE_PREGNANCY
    served = date(2026, 7, 10)
    reserved = adult_doe(
        dob=None,
        purchase_on=bought,
        failed_scans=(scanned_open,),
        services=(Service(served, served + timedelta(days=150), pending=True),),
    )
    found = deferral_for(reserved, GOAT_POX, date(2026, 7, 20), ListKind.BATCH)
    assert found is not None and found.reason == R.LIVE_VACCINE_POSSIBLE_PREGNANCY
    rescanned = date(2026, 8, 15)
    ended = adult_doe(
        dob=None,
        purchase_on=bought,
        failed_scans=(scanned_open, rescanned),
        services=(Service(served, served + timedelta(days=150), failed_on=rescanned),),
    )
    assert deferral_for(ended, GOAT_POX, date(2026, 8, 20), ListKind.HERD) is None


def test_the_purchase_clause_starts_at_exactly_three_months_old_on_the_purchase_day() -> None:
    """R2 (c): bought at 3 months or older (or of unknown age). A doeling
    bought one day short of 3 months is never possibly pregnant from her
    purchase, even once she is older; one bought on the day she turns 3
    months is. quarantine-v2 round A, repair 1 re-baseline (S6, design 4 (f),
    BOUGHT_FEMALE_POSSIBLE_PREGNANCY_MIN_AGE_MONTHS): the line was 6 months
    (this test was
    test_the_purchase_clause_starts_at_exactly_six_months_old_on_the_purchase_day)."""
    bought = date(2026, 7, 1)
    judged = date(2026, 9, 1)
    young = adult_doe(dob=date(2026, 4, 2), purchase_on=bought)
    assert deferral_for(young, GOAT_POX, judged, ListKind.HERD) is None
    of_age = adult_doe(dob=date(2026, 4, 1), purchase_on=bought)
    found = deferral_for(of_age, GOAT_POX, judged, ListKind.HERD)
    assert found is not None and found.reason == R.LIVE_VACCINE_POSSIBLE_PREGNANCY
    # Only the purchase clause: owed at purchase + 214 (estimated).
    assert found.give_from == bought + timedelta(days=214)
    assert found.estimated


def test_a_batch_lists_ill_only_mark_is_7_days_and_a_mixed_mark_14_for_a_live_vaccine() -> None:
    """R8, OD-18: on a batch list a mark whose stopping signs are only FEVER
    or ILL defers 7 days; a mark that also has an eyelid, jaw or condition
    sign stops a live vaccine for 14; the same mixed mark stops a killed
    vaccine only through its ILL sign, so 7 days on the batch list and 14
    on a herd list."""
    marked = date(2026, 3, 11)
    ill = adult_doe(marks=(Mark(marked, frozenset({"ILL"}), 1),))
    mixed = adult_doe(marks=(Mark(marked, frozenset({"ILL", "FAMACHA_4_5"}), 2),))
    eyelid = adult_doe(marks=(Mark(marked, frozenset({"FAMACHA_4_5"}), 3),))

    def owed_from(facts: DeferralFacts, programme: str, kind: ListKind) -> date | None:
        found = deferral_for(facts, programme, marked, kind)
        assert found is not None and found.reason == R.FITNESS, (programme, kind)
        return found.give_from

    assert owed_from(ill, PPR, ListKind.BATCH) == marked + timedelta(days=7)
    assert owed_from(ill, PPR, ListKind.HERD) == marked + timedelta(days=14)
    assert owed_from(mixed, PPR, ListKind.BATCH) == marked + timedelta(days=14)
    assert owed_from(mixed, FMD, ListKind.BATCH) == marked + timedelta(days=7)
    assert owed_from(mixed, FMD, ListKind.HERD) == marked + timedelta(days=14)
    # An eyelid sign alone never stops a killed vaccine, on any list.
    for kind in EVERY_KIND:
        assert deferral_for(eyelid, FMD, marked, kind) is None, kind
        assert deferral_for(eyelid, ET, marked, kind) is None, kind
    # A batch fever mark is over on day 18, not on day 17.
    batch_fever = adult_doe(marks=(Mark(marked, frozenset({"FEVER"}), 4),))
    assert deferral_for(batch_fever, PPR, marked + timedelta(days=6), ListKind.BATCH) is not None
    assert deferral_for(batch_fever, PPR, marked + timedelta(days=7), ListKind.BATCH) is None


def test_a_late_rounds_market_ready_male_is_owed_60_days_after_the_day_judged() -> None:
    """R10, R23: on a herd round judged after its due date, his FMD is owed
    from max(due, day) + 60, never a day already past; judged before the due
    date, from the due date + 60."""
    male = DeferralFacts(
        animal_id=9,
        tag="IND-M",
        sex="M",
        dob=date(2026, 6, 1),
        current_bucket=Bucket.MALE_KIDS.value,
        market_ready_days=frozenset({date(2027, 4, 10)}),
        today=date(2027, 4, 10),
    )
    late = deferral_for(male, FMD, date(2027, 4, 10), ListKind.HERD, round_due=date(2027, 3, 1))
    assert late is not None and late.reason == R.MARKET_READY_FMD
    assert late.give_from == date(2027, 6, 9)
    early = deferral_for(
        male, FMD, date(2027, 4, 10), ListKind.BOOSTER, round_due=date(2027, 4, 15)
    )
    assert early is not None and early.give_from == date(2027, 6, 14)
    # Never on a batch duty, his own duty or an unlinked record.
    for kind in (ListKind.BATCH, ListKind.DUTY, ListKind.RECORD):
        assert deferral_for(male, FMD, date(2027, 4, 10), kind) is None, kind


@pytest.mark.parametrize("drench", ["Deworming", "Anti-coccidial drench"])
def test_a_drench_is_never_deferred_even_for_a_held_quiet_marked_goat(drench: str) -> None:
    """I7: drenches are never deferred: a goat under a disease hold, inside
    her quiet period and marked FAMACHA 4-5 is still drenched (the Five Point
    Check's 'drench her now')."""
    day = date(2026, 11, 1)
    facts = adult_doe(
        held_now=True,
        kiddings=(day - timedelta(days=3),),
        marks=(Mark(day, frozenset({"FAMACHA_4_5"}), 5),),
    )
    for kind in EVERY_KIND:
        assert all_deferrals(facts, drench, day, kind) == [], kind
    # The same goat is held off every vaccine, first by the hold.
    held = deferral_for(facts, FMD, day, ListKind.TRIGGERED)
    assert held is not None and held.reason == R.DISEASE_HOLD


def test_an_unrecognised_vaccine_is_judged_live_for_the_fitness_rule() -> None:
    """An unrecognised named vaccine is not one of the killed vaccines, so
    any sign stops it (Q17 decision 6: only the killed vaccines wait for a
    fever alone); the Bakrid lot's 28-day hold covers it too."""
    day = date(2027, 4, 20)
    marked = adult_doe(marks=(Mark(day, frozenset({"BCS_UNDER_2"}), 6),), today=day)
    found = deferral_for(marked, "Rabies", day, ListKind.RECORD)
    assert found is not None and found.reason == R.FITNESS
    lot_male = DeferralFacts(
        animal_id=10,
        sex="M",
        dob=date(2026, 1, 1),
        current_bucket=Bucket.MALE_KIDS.value,
        qurbani_lots=frozenset({date(2027, 5, 17)}),
        today=day,
    )
    held = deferral_for(lot_male, "Rabies", day, ListKind.RECORD)
    assert held is not None and held.reason == R.BAKRID_VACCINE
    assert held.give_from == date(2027, 5, 24)


# ---------------------------------------------------------------------------
# Shared helpers (sweeps on pinned days; rows read back in fresh sessions)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# O-MARKET-OWED: a male who becomes market-ready while owed (review 1's M)
# ---------------------------------------------------------------------------
async def test_o_market_owed_a_male_turning_market_ready_while_owed_waits_60_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Male M (born 20 Jun 2026) weighs 23 kg on 1 Mar 2027 and is marked
    FEVER on the 1 Mar FMD round; he weighs 24.3 kg on 10 Mar, so he became
    market-ready on 10 Mar. On an owed list he is left out while he has been
    market-ready for under 60 days and no MARKET_READY row started his hold
    (R10): not listed on 15 Mar, 1 Apr, 15 Apr or 1 May, listed on 15 May
    (10 Mar + 60 = 9 May). A twin sold before 15 May is never listed.

    matrix: HRDS-O-MARKET-OWED, HRDS-O-MARKET-OWED-SINCE
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    born = date(2026, 6, 20)
    male = await new_animal(client, headers, "M-OWED", sex="M", born=born)
    twin = await new_animal(client, headers, "M-SOLD", sex="M", born=born)
    await new_animal(client, headers, "ADULT-F")
    await age_farm_creation(farm_id, date(2027, 2, 20))
    await age_animal_introduction(farm_id, date(2027, 2, 20))
    for goat in (male, twin):
        # Complete kid courses (FMD; ET at 2 and 3 months), so the whole-herd
        # FMD round lists them and no kids' ET round holds their FMD.
        # dated-repeats-and-young-stock-guards re-baseline: the ET course's
        # second dose carries the vet's yearly date. Without it these meat
        # males' farm-protocol ET repeat is due 1 December 2026 (3 months on,
        # register KNOWN-GAP), March's booster-and-repeat round asks it, and
        # that ask holds their 1 March FMD 7 days (CAL-FMD).
        await seed_dose(farm_id, goat, FMD, date(2026, 11, 1))
        await seed_dose(farm_id, goat, FMD, date(2026, 11, 29))
        await seed_dose(farm_id, goat, ET, date(2026, 8, 20))
        await seed_dose(farm_id, goat, ET, date(2026, 9, 17), next_due=date(2027, 9, 17))
        await weigh(farm_id, goat, date(2027, 3, 1), 23.0)
    await sweep_on(monkeypatch, farm_id, date(2027, 3, 1))
    fmd = await latest_round(farm_id, FMD_KEY)
    assert {male, twin} <= set(await round_target_ids(fmd.id))
    assert (male, FMD) not in await rows_of(fmd.id), "23 kg: not market-ready on 1 Mar"
    marked = await client.post(
        MARKS,
        json={
            "task_id": fmd.id,
            "animal_ids": [male, twin],
            "signs": ["FEVER"],
            "temperature_c": 40.6,
        },
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    rows = await rows_of(fmd.id)
    assert rows[(male, FMD)].reason == "FITNESS"
    assert rows[(male, FMD)].give_from == date(2027, 3, 15)
    for goat in (male, twin):
        await weigh(farm_id, goat, date(2027, 3, 10), 24.3)
        # Their yearly ET, given just before the 1 May ET + HS round (which
        # credits it): without it that round's open ET ask would hold their
        # owed FMD 7 days past it (FMD_CLOSTRIDIAL_SPACING, R7).
        await seed_dose(farm_id, goat, ET, date(2027, 4, 28))
    for session in (date(2027, 3, 15), date(2027, 4, 1), date(2027, 4, 15), date(2027, 5, 1)):
        await sweep_on(monkeypatch, farm_id, session)
        listed = await listed_for(farm_id, session, FMD)
        assert male not in listed and twin not in listed, (session, listed)
    await set_status(twin, "SOLD", date(2027, 4, 20))
    await sweep_on(monkeypatch, farm_id, date(2027, 5, 15))
    listed = await listed_for(farm_id, date(2027, 5, 15), FMD)
    assert male in listed, await owed_on(farm_id, date(2027, 5, 15))
    assert twin not in listed


# ---------------------------------------------------------------------------
# O-BAKRID-CATCHUP: the Qurbani lot's held doses come on Bakrid + 7
# ---------------------------------------------------------------------------
async def test_o_bakrid_catch_up_the_held_doses_come_on_bakrid_plus_7_never_before(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CAL-BAKRID (2027: Bakrid 17 May): the lot gets no FMD from 18 Mar and
    no other vaccine from 19 Apr, through 23 May; the held doses are asked
    on the catch-up day, 24 May, never at the 15 May session before it, and
    the catch-up rounds carry the festival. A lot male who is market-ready
    since January is dosed FMD at the catch-up (R10, R11), unless that same
    day lists his held ET: FMD then waits 7 days after it (CAL-FMD (3),
    FMD_CLOSTRIDIAL_SPACING), so the catch-up never pairs FMD with an ET
    dose. A second sweep of the catch-up day, and the day after, add
    nothing.

    matrix: HRDS-O-BAKRID-CATCHUP, HRDS-O-BAKRID-CATCHUP-BASE
    """
    bakrid_calendar_on(monkeypatch)
    assert _market.BAKRID_DATES_BY_YEAR[2027] == ((5, 17),)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    born = date(2026, 1, 1)  # 16 months on Bakrid: the 2027 Qurbani lot
    held_et = await new_animal(client, headers, "LOT-HELD-ET", sex="M", born=born)
    had_et = await new_animal(client, headers, "LOT-HAD-ET", sex="M", born=born)
    await new_animal(client, headers, "ADULT-F")
    await age_farm_creation(farm_id, date(2027, 3, 25))
    await age_animal_introduction(farm_id, date(2027, 3, 25))
    for goat in (held_et, had_et):
        await seed_dose(farm_id, goat, FMD, date(2026, 5, 1))
        await seed_dose(farm_id, goat, FMD, date(2026, 5, 29))
        await seed_dose(farm_id, goat, ET, date(2026, 3, 1))
        await seed_dose(farm_id, goat, ET, date(2026, 3, 29))
        await weigh(farm_id, goat, date(2027, 1, 10), 30.0)
    # His yearly ET before the 19 Apr hold: the May ET round credits it.
    await seed_dose(farm_id, had_et, ET, date(2027, 4, 10))
    pin(monkeypatch, date(2027, 4, 1))
    april_fmd = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title=FMD_TITLE,
        snapshot_day=date(2027, 4, 1),
        title_args={"year": 2027, "month": "April", "due_date": "2027-04-01"},
    )
    rows = await rows_of(april_fmd)
    for goat in (held_et, had_et):
        assert rows[(goat, FMD)].reason == "BAKRID_FMD"
        assert rows[(goat, FMD)].give_from == date(2027, 5, 24)
        assert dict(rows[(goat, FMD)].detail) == {"festival": "2027-05-17"}
    for day in (date(2027, 5, 1), date(2027, 5, 15)):
        await sweep_on(monkeypatch, farm_id, day)
    for programme in (FMD, ET, PPR):
        listed = await listed_for(farm_id, date(2027, 5, 15), programme)
        assert not listed & {held_et, had_et}, (programme, listed)
    before = len(await owed_rounds_of(farm_id))
    await sweep_on(monkeypatch, farm_id, date(2027, 5, 24))
    catch_up = [
        task
        for task in await owed_rounds_of(farm_id)
        if dict(task.title_args or {}).get("session") == "2027-05-24"
    ]
    assert catch_up, "no catch-up round on Bakrid + 7"
    assert all(dict(task.title_args or {}).get("festival") == "2027-05-17" for task in catch_up)
    assert all(task.due_date == date(2027, 5, 24) for task in catch_up)
    assert all(task.purchase_batch_id is None and task.animal_id is None for task in catch_up)
    assert had_et in await listed_for(farm_id, date(2027, 5, 24), FMD)
    assert held_et in await listed_for(farm_id, date(2027, 5, 24), ET)
    assert held_et not in await listed_for(farm_id, date(2027, 5, 24), FMD)
    after = len(await owed_rounds_of(farm_id))
    await sweep_on(monkeypatch, farm_id, date(2027, 5, 24))
    await sweep_on(monkeypatch, farm_id, date(2027, 5, 25))
    assert len(await owed_rounds_of(farm_id)) == after > before


# ---------------------------------------------------------------------------
# S-NEW-FARM: a farm's first rounds get their deferrals (R20, BUILD NOTES)
# ---------------------------------------------------------------------------
async def test_s_new_farm_its_first_rounds_carry_deferrals_and_owed_rounds_wait_for_a_session(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new farm records its first goats on 3 Mar 2027, among them a doe at
    EKD - 5. The 3 Mar sweep issues the March FMD round with her QUIET_PERIOD
    row (no round for a month already past, no owed round: 3 Mar is no
    session day). On 15 Mar the owed rounds list only goats listable that
    day: she is still quiet (past her date, no kidding recorded), so she is
    not listed; 16 Mar adds nothing. Once she kids (18 Mar) she is listed
    at the first session on or after kidding + 14 (1 Apr).

    matrix: HRDS-S-NEW-FARM
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    doe = await new_animal(client, headers, "EKD-MAR08")
    herd = [await new_animal(client, headers, f"ADULT-{index}") for index in range(2)]
    first_day = date(2027, 3, 3)
    await age_farm_creation(farm_id, first_day)
    await age_animal_introduction(farm_id, first_day)
    record = await confirmed_pregnancy(farm_id, doe, buck, date(2026, 10, 9), date(2027, 3, 8))
    await sweep_on(monkeypatch, farm_id, first_day)
    tasks = await farm_tasks(farm_id)
    assert not [task for task in tasks if task.due_date < date(2027, 3, 1)], [
        (task.title_key, task.due_date) for task in tasks if task.due_date < date(2027, 3, 1)
    ]
    fmd = await latest_round(farm_id, FMD_KEY)
    assert {doe, *herd} <= set(await round_target_ids(fmd.id))
    rows = await rows_of(fmd.id)
    assert rows[(doe, FMD)].reason == "QUIET_PERIOD"
    assert rows[(doe, FMD)].deferred_on == first_day
    assert rows[(doe, FMD)].give_from == date(2027, 3, 22)
    assert rows[(doe, FMD)].give_from_estimated
    assert all((goat, FMD) not in rows for goat in herd)
    assert await owed_rounds_of(farm_id) == []
    await sweep_on(monkeypatch, farm_id, date(2027, 3, 15))
    assert doe not in await listed_for(farm_id, date(2027, 3, 15), FMD)
    owed_after_15 = len(await owed_rounds_of(farm_id))
    await sweep_on(monkeypatch, farm_id, date(2027, 3, 16))
    assert len(await owed_rounds_of(farm_id)) == owed_after_15
    await record_kidding(farm_id, doe, date(2027, 3, 18), record)
    await sweep_on(monkeypatch, farm_id, date(2027, 4, 1))
    # Kidding + 14 is 1 Apr: a dosing day, so the 1 Apr session lists her.
    assert doe in await listed_for(farm_id, date(2027, 4, 1), FMD)


# ---------------------------------------------------------------------------
# S-HOLD-ACCEPTANCE and S-HOLD-BANNER (pa-01 parts 1-2), through the routes
# ---------------------------------------------------------------------------


async def test_s_hold_acceptance_held_goats_are_left_off_every_round_and_refused_unless_given(
    client: httpx.AsyncClient,
) -> None:
    """pa-01's acceptance: with a suspected-PPR hold on H1 and H2 (placed by
    their suspicion records two days ago) the FMD and PPR rounds declared
    today give them DISEASE_HOLD rows (owed when the hold is cleared, no
    date) and nobody else in the pen is deferred; the pen review leaves them
    out, lists them, and shows the farm's open holds; a pen record naming H1
    is refused with 409 VACCINE_DEFERRED unless vaccine_deferral_given_ids
    names her (the AHD team's dose), which saves her reasons. A drench and a
    treatment for a held goat are never refused (I7). After H2's clearance
    the banner lists only H1, an unlinked vaccine review leaves out only H1,
    and H2 may be vaccinated on a one-goat record with no answer needed.

    matrix: HRDS-S-HOLD-ACCEPTANCE, HRDS-S-HOLD-BANNER
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    held_1 = await new_animal(client, headers, "HELD-1")
    held_2 = await new_animal(client, headers, "HELD-2")
    free = [await new_animal(client, headers, f"FREE-{index}") for index in range(2)]
    day = farm_today()
    suspected_on = day - timedelta(days=2)
    for goat in (held_1, held_2):
        await suspicion_record(client, headers, goat, suspected_on, "PPR")
    fmd = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title=FMD_TITLE,
        snapshot_day=day,
        title_args={"year": day.year, "month": "March", "due_date": day.isoformat()},
    )
    ppr = await herd_round(
        farm_id,
        title_key="ppr_vaccination_round",
        title=PPR_TITLE,
        snapshot_day=day,
        title_args={"year": day.year, "month": "March", "due_date": day.isoformat()},
    )
    for task_id, programme in ((fmd, FMD), (ppr, PPR)):
        rows = await rows_of(task_id)
        assert set(rows) == {(held_1, programme), (held_2, programme)}, (programme, rows)
        for row in rows.values():
            assert row.reason == "DISEASE_HOLD"
            assert row.give_from is None
            assert row.deferred_on == day
            assert row.detail.get("since") == suspected_on.isoformat()
    review = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": fmd,
            "round_component": "FMD",
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    body = review.json()
    assert sorted(body["target_animal_ids"]) == sorted(free)
    deferred = {(item["animal_id"], item["reason"]) for item in body["deferred"]}
    assert deferred == {(held_1, "DISEASE_HOLD"), (held_2, "DISEASE_HOLD")}
    assert body["open_disease_hold_count"] == 2
    assert {hold["animal_id"] for hold in body["open_disease_holds"]} == {held_1, held_2}
    refused = await client.post(
        EVENTS, json=pen_record(fmd, [free[0], held_1], day), headers=headers
    )
    assert refused.status_code == 409, refused.text
    refusal = refused.json()
    assert refusal["reason"] == "VACCINE_DEFERRED"
    assert refusal["params"]["animal_ids"] == [str(held_1)]
    assert refusal["params"]["reasons"] == ["DISEASE_HOLD"]
    assert refusal["params"]["give_from"] == [""]
    assert refusal["params"]["count"] == 1
    async with get_sessionmaker()() as db:
        written = (
            await db.execute(
                select(func.count())
                .select_from(HealthEvent)
                .where(HealthEvent.farm_id == farm_id, HealthEvent.type == "VACCINE")
            )
        ).scalar_one()
    assert written == 0, "a refused record wrote a dose"
    given = await client.post(
        EVENTS,
        json=pen_record(fmd, [free[0], held_1], day, vaccine_deferral_given_ids=[held_1]),
        headers=headers,
    )
    assert given.status_code == 201, given.text
    by_animal = {row["animal_id"]: row for row in given.json()}
    assert by_animal[held_1]["deferral_reasons"] == ["DISEASE_HOLD"]
    assert by_animal[free[0]]["deferral_reasons"] == []
    # I7: a drench and a treatment for the held goat are never refused.
    for record in (
        {"type": "DEWORMING", "product_name": "Fenbendazole", "disease_target": "Worms"},
        {"type": "TREATMENT", "disease_target": "Fever", "no_medicine_given": True},
    ):
        saved = await client.post(
            EVENTS,
            json={"scope": "animal", "animal_id": held_1, "date": day.isoformat(), **record},
            headers=headers,
        )
        assert saved.status_code == 201, saved.text
    await clear_hold_route(client, headers, held_2)
    progress = await client.get(f"/api/health/rounds/{fmd}", headers=headers)
    assert progress.status_code == 200, progress.text
    round_body = progress.json()
    assert round_body["open_disease_hold_count"] == 1
    assert [hold["animal_id"] for hold in round_body["open_disease_holds"]] == [held_1]
    by_target = {target["animal_id"]: target for target in round_body["targets"]}
    # Rows stay after the clearance (append-only); the dose is owed.
    assert [item["reason"] for item in by_target[held_2]["deferrals"]] == ["DISEASE_HOLD"]
    unlinked = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "vaccine": {"date": day.isoformat(), "schedule_template_name": "PPR"},
        },
        headers=headers,
    )
    assert unlinked.status_code == 200, unlinked.text
    unlinked_body = unlinked.json()
    assert [item["animal_id"] for item in unlinked_body["deferred"]] == [held_1]
    assert held_2 in unlinked_body["target_animal_ids"]
    assert unlinked_body["open_disease_hold_count"] == 1
    one_goat = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": held_2,
            "type": "VACCINE",
            "schedule_template_name": "FMD",
            "disease_target": "FMD",
            "date": day.isoformat(),
        },
        headers=headers,
    )
    assert one_goat.status_code == 201, one_goat.text
    assert one_goat.json()[0]["deferral_reasons"] == []


# ---------------------------------------------------------------------------
# R-ANIMAL-DUTY: a goat's own pre-kidding duty inside her quiet period
# ---------------------------------------------------------------------------
async def test_r_animal_duty_a_pre_kidding_dose_at_ekd_minus_10_is_refused_unless_given(
    client: httpx.AsyncClient,
) -> None:
    """H06-PARTIAL, Q14: no vaccine of any kind from EKD - 13. A doe bought
    in kid is recorded at gestation day 140, so her pre-kidding ET + TT duty
    falls due today, at EKD - 10. The deferral check and the record route
    judge it by her own duty's list (DUTY): QUIET_PERIOD, owed from EKD + 14;
    the record is refused (409) unless 'Vaccinated anyway' names her, and then
    it is saved with the reason it overrode and closes her duty.

    matrix: HRDS-R-ANIMAL-DUTY, HRDS-R-ANIMAL-DUTY-QUIET
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    day = farm_today()
    _batch, (doe,) = await buy_batch(client, headers, day - timedelta(days=3))
    estimate = day - timedelta(days=140)
    await recorded(client, headers, doe, estimate, day - timedelta(days=2))
    ekd = estimate + timedelta(days=150)
    duties = [
        task
        for task in await farm_tasks(farm_id)
        if task.animal_id == doe and task.title_key == "pre_kidding_vaccine"
    ]
    assert len(duties) == 1, duties
    duty = duties[0]
    assert duty.due_date == day
    check = await client.post(
        CHECK,
        json={"animal_id": doe, "type": "VACCINE", "task_id": duty.id, "date": day.isoformat()},
        headers=headers,
    )
    assert check.status_code == 200, check.text
    answer = check.json()
    assert answer["applies"] is True
    assert {item["reason"] for item in answer["deferrals"]} == {"QUIET_PERIOD"}
    record = {
        "scope": "animal",
        "animal_id": doe,
        "type": "VACCINE",
        "disease_target": "ET + TT",
        "task_id": duty.id,
        "date": day.isoformat(),
    }
    refused = await client.post(EVENTS, json=record, headers=headers)
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "VACCINE_DEFERRED"
    assert refused.json()["params"]["reasons"] == ["QUIET_PERIOD"]
    assert refused.json()["params"]["give_from"] == [(ekd + timedelta(days=14)).isoformat()]
    given = await client.post(
        EVENTS, json={**record, "vaccine_deferral_given_ids": [doe]}, headers=headers
    )
    if given.status_code == 409 and given.json().get("reason") == "ET_REPEAT":
        given = await client.post(
            EVENTS,
            json={**record, "vaccine_deferral_given_ids": [doe], "et_repeat_acknowledged": True},
            headers=headers,
        )
    assert given.status_code == 201, given.text
    assert given.json()[0]["deferral_reasons"] == ["QUIET_PERIOD"]
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, duty.id)
        assert closed is not None and closed.status == "DONE"


# ---------------------------------------------------------------------------
# B-QUARANTINE-FITNESS-DAYS: a batch duty's marks (OD-18 durations)
# ---------------------------------------------------------------------------
async def test_b_quarantine_fitness_days_a_fever_mark_waits_7_days_and_an_eyelid_mark_14(
    client: httpx.AsyncClient,
) -> None:
    """On the day-11 PPR step, goat A is marked FEVER (40.5) and goat B
    FAMACHA 4-5: the step's rows owe A's PPR from day 18 (a batch fever mark
    lasts 7 days, OD-18) and B's from day 25 (14 days); the step's review
    leaves both out and the rest record and close it. The killed ET + TT of
    the day-4 dose 1 step, still pending, waits for A's fever (inside its 7
    days) but never for B's eyelid score. quarantine-v2 round A, repair 1
    re-baseline (S1, S2): the day-4 drench is given first.

    matrix: HRDS-B-QUARANTINE-FITNESS-DAYS
    """
    from app.services.health_rounds import batch_duty_deferrals

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    day = farm_today()
    batch_id, goats = await buy_batch(client, headers, day - timedelta(days=10), count=3)
    await seed_quarantine_drench(batch_id)
    fevered, eyelid, fit = goats
    duties = {
        task.title_key: task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id
    }
    ppr_duty = duties["quarantine_ppr_vaccine"]
    assert ppr_duty.due_date <= day
    for goat, signs, temperature in (
        (fevered, ["FEVER"], 40.5),
        (eyelid, ["FAMACHA_4_5"], None),
    ):
        marked = await client.post(
            MARKS,
            json={
                "task_id": ppr_duty.id,
                "animal_ids": [goat],
                "signs": signs,
                "temperature_c": temperature,
            },
            headers=headers,
        )
        assert marked.status_code == 200, marked.text
    rows = await rows_of(ppr_duty.id)
    assert rows[(fevered, PPR)].reason == "FITNESS"
    assert rows[(fevered, PPR)].give_from == day + timedelta(days=7)
    assert rows[(eyelid, PPR)].give_from == day + timedelta(days=14)
    assert all(row.round_task_id is None for row in rows.values())
    review = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": ppr_duty.id},
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == [fit]
    assert {item["animal_id"] for item in review.json()["deferred"]} == {fevered, eyelid}
    saved = await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": [fit],
            "type": "VACCINE",
            "product_name": "PPR vaccine",
            "task_id": ppr_duty.id,
            "date": day.isoformat(),
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    assert [row["animal_id"] for row in saved.json()] == [fit]
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, ppr_duty.id)
        assert closed is not None and closed.status == "DONE"
        et_duty = await db.get(Task, duties["quarantine_et_dose1"].id)
        assert et_duty is not None
        held = await batch_duty_deferrals(db, et_duty, goats, day, today=day)
    assert set(held) == {fevered}, held
    assert {programme for programme, _deferral in held[fevered]} == {ET, "Tetanus (TT)"}
    assert all(deferral.reason == R.FITNESS for _programme, deferral in held[fevered])


# ---------------------------------------------------------------------------
# S-FITNESS-ROUTE: the fever threshold's exact boundary
# ---------------------------------------------------------------------------
async def test_the_fever_sign_starts_at_exactly_40_0_and_illness_needs_no_fever(
    client: httpx.AsyncClient,
) -> None:
    """Q17 decision 6: 40.0 °C or more is a fever. FEVER at 40.0 is stored;
    FEVER at 39.9 or with no temperature is 422 (byte-pinned); 40.0 without
    FEVER is 422; a sick goat at 39.9 needs no fever sign; a second decimal
    is refused. A task-less mark (the one-goat form) keeps no task.

    matrix: HRDS-S-FITNESS-ROUTE
    """
    headers = await owner_with_farm(client)
    goats = [await new_animal(client, headers, f"TEMP-{index}") for index in range(3)]

    async def mark(**body: object) -> httpx.Response:
        return await client.post(MARKS, json=body, headers=headers)

    stored = await mark(animal_ids=[goats[0]], signs=["FEVER"], temperature_c=40.0)
    assert stored.status_code == 200, stored.text
    assert stored.json()["marks"][0]["task_id"] is None
    assert stored.json()["marks"][0]["temperature_c"] == 40.0
    assert stored.json()["killed_vaccines_wait"] is True
    for body, detail in (
        ({"signs": ["FEVER"], "temperature_c": 39.9}, FITNESS_FEVER_TEMPERATURE_DETAIL),
        ({"signs": ["FEVER"]}, FITNESS_FEVER_TEMPERATURE_DETAIL),
        ({"signs": ["ILL"], "temperature_c": 40.0}, FITNESS_TEMPERATURE_IS_FEVER_DETAIL),
        ({"signs": ["BOTTLE_JAW"], "temperature_c": 41.2}, FITNESS_TEMPERATURE_IS_FEVER_DETAIL),
    ):
        refused = await mark(animal_ids=[goats[1]], **body)
        assert refused.status_code == 422, (body, refused.text)
        assert refused.json()["detail"] == detail
    two_decimals = await mark(animal_ids=[goats[1]], signs=["FEVER"], temperature_c=40.25)
    assert two_decimals.status_code == 422, two_decimals.text
    sick = await mark(animal_ids=[goats[2]], signs=["ILL"], temperature_c=39.9)
    assert sick.status_code == 200, sick.text
    assert sick.json()["killed_vaccines_wait"] is True
    eyelid = await mark(animal_ids=[goats[1]], signs=["FAMACHA_4_5", "BCS_UNDER_2"])
    assert eyelid.status_code == 200, eyelid.text
    assert eyelid.json()["killed_vaccines_wait"] is False
    async with get_sessionmaker()() as db:
        marks = list(
            (
                await db.execute(
                    select(VaccineFitnessMark).where(VaccineFitnessMark.animal_id.in_(goats))
                )
            ).scalars()
        )
    assert len(marks) == 3


# ---------------------------------------------------------------------------
# S-FITNESS-VOID: another worker may not void a mark
# ---------------------------------------------------------------------------
async def test_a_mark_is_voided_by_its_recorder_or_the_owner_never_by_another_worker(
    client: httpx.AsyncClient,
) -> None:
    """R29: the farm owner may void any mark; its recorder may void it on the
    day it was recorded; another manager may not (403, byte-pinned, nothing
    changed); a second void is 409. A voided mark no longer defers her.

    matrix: HRDS-S-FITNESS-VOID
    """
    owner = await owner_with_farm(client)
    goat = await new_animal(client, owner, "WRONG-GOAT")
    recorder = await worker_headers(client, owner, "MANAGER", "recorder@farm.in")
    other = await worker_headers(client, owner, "MANAGER", "other-manager@farm.in")
    stored = await client.post(
        MARKS, json={"animal_ids": [goat], "signs": ["BOTTLE_JAW"]}, headers=recorder
    )
    assert stored.status_code == 200, stored.text
    mark_id = stored.json()["marks"][0]["id"]
    day = farm_today()
    check = {
        "animal_id": goat,
        "type": "VACCINE",
        "schedule_template_name": "PPR",
        "date": day.isoformat(),
    }
    before = await client.post(CHECK, json=check, headers=owner)
    assert [item["reason"] for item in before.json()["deferrals"]] == ["FITNESS"]

    def keyed(headers: Headers) -> Headers:
        return headers | {"Idempotency-Key": f"void-{uuid4().hex}"}

    forbidden = await client.post(
        f"{MARKS}/{mark_id}/void", json={"reason": "Not my goat"}, headers=keyed(other)
    )
    assert forbidden.status_code == 403, forbidden.text
    assert forbidden.json()["detail"] == FITNESS_MARK_VOID_FORBIDDEN_DETAIL
    async with get_sessionmaker()() as db:
        untouched = await db.get(VaccineFitnessMark, mark_id)
        assert untouched is not None and untouched.voided_at is None
    voided = await client.post(
        f"{MARKS}/{mark_id}/void", json={"reason": "Marked the wrong goat"}, headers=keyed(recorder)
    )
    assert voided.status_code == 200, voided.text
    assert voided.json()["void_reason"] == "Marked the wrong goat"
    again = await client.post(
        f"{MARKS}/{mark_id}/void", json={"reason": "Twice"}, headers=keyed(owner)
    )
    assert again.status_code == 409, again.text
    after = await client.post(CHECK, json=check, headers=owner)
    assert after.json() == {"applies": True, "deferrals": []}


# ---------------------------------------------------------------------------
# S-SPACING-OVERDUE: an overdue clostridial duty holds an owed FMD dose
# ---------------------------------------------------------------------------
async def test_s_spacing_overdue_a_pending_et_duty_holds_her_owed_fmd_until_7_days_after_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CAL-FMD (3), R7 (critique E): a pending clostridial duty due by the
    day judged + 6 holds FMD whatever its age. A dam that kidded on 20 Feb
    is quiet on the 1 Mar FMD round; her ET + TT after kidding is due 15 Mar
    and still pending on 1 Apr, 17 days overdue: the 15 Mar and 1 Apr owed
    FMD rounds leave her out (the reason names her duty; owed from 8 Apr,
    estimated). Her ET is given on 2 Apr: the 15 Apr session lists her.

    matrix: HRDS-S-SPACING-OVERDUE
    """
    from app.services.health import POST_KIDDING_ET_TT_KEY, POST_KIDDING_ET_TT_TITLE
    from app.services.health_rounds import vaccine_deferrals_for

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    dam = await new_animal(client, headers, "DAM-FEB20")
    other = await new_animal(client, headers, "ADULT-F")
    await age_farm_creation(farm_id, date(2027, 2, 1))
    await age_animal_introduction(farm_id, date(2027, 2, 1))
    record = await confirmed_pregnancy(farm_id, dam, buck, date(2026, 9, 23), date(2027, 2, 20))
    await record_kidding(farm_id, dam, date(2027, 2, 20), record)
    async with get_sessionmaker()() as db:
        duty = Task(
            farm_id=farm_id,
            title=f"{POST_KIDDING_ET_TT_TITLE}: DAM-FEB20 — one ET + TT dose, 2 ml under the skin",
            title_key=POST_KIDDING_ET_TT_KEY,
            title_args={"tag": "DAM-FEB20", "kidding_date": "2027-02-20", "due_date": "2027-03-15"},
            due_date=date(2027, 3, 15),
            category="VACCINE",
            status="PENDING",
            animal_id=dam,
            breeding_record_id=record,
            auto_generated=True,
        )
        db.add(duty)
        await db.commit()
        duty_id = duty.id
    await sweep_on(monkeypatch, farm_id, date(2027, 3, 1))
    fmd = await latest_round(farm_id, FMD_KEY)
    rows = await rows_of(fmd.id)
    assert rows[(dam, FMD)].reason == "QUIET_PERIOD"
    assert rows[(dam, FMD)].give_from == date(2027, 3, 6)
    assert (other, FMD) not in rows
    for session in (date(2027, 3, 15), date(2027, 4, 1)):
        await sweep_on(monkeypatch, farm_id, session)
        assert dam not in await listed_for(farm_id, session, FMD), session
    async with get_sessionmaker()() as db:
        judged = await vaccine_deferrals_for(
            db, farm_id, [dam], [FMD], date(2027, 4, 1), ListKind.OWED, today=date(2027, 4, 1)
        )
    held = judged[(dam, FMD)]
    assert held.reason == R.FMD_CLOSTRIDIAL_SPACING
    assert held.give_from == date(2027, 4, 8) and held.estimated
    assert held.detail.get("task_id") == duty_id
    # Her ET + TT is given on 2 Apr.
    await seed_dose(farm_id, dam, ET, date(2027, 4, 2))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == duty_id)
            .values(status="DONE", completed_at=datetime(2027, 4, 2, 6, 30))
        )
        await db.commit()
    await sweep_on(monkeypatch, farm_id, date(2027, 4, 15))
    assert dam in await listed_for(farm_id, date(2027, 4, 15), FMD)


# ---------------------------------------------------------------------------
# Retention: a closed round leaves with its rows and marks (append-only)
# ---------------------------------------------------------------------------
async def test_the_retention_purge_removes_a_closed_round_with_its_rows_and_marks(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """docs/data-retention (D14): a list's deferral rows and its marks die
    with it; a task-less mark stays with the goat. The append-only triggers
    let the terminal-task purge cascade (the parent task is gone) and never
    fail the farm's retention cohort."""
    monkeypatch.setattr(ScreeningStorage, "delete_permanently", lambda _storage, _keys: None)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2019, 1, 1))
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    doe = await new_animal(client, headers, "QUIET-DOE")
    sick = await new_animal(client, headers, "SICK")
    day = farm_today()
    await confirmed_pregnancy(
        farm_id, doe, buck, day - timedelta(days=145), day + timedelta(days=5)
    )
    fmd = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title=FMD_TITLE,
        snapshot_day=day,
        title_args={"year": day.year, "month": "March", "due_date": day.isoformat()},
    )
    marked = await client.post(
        MARKS,
        json={"task_id": fmd, "animal_ids": [sick], "signs": ["ILL"]},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    loose = await client.post(MARKS, json={"animal_ids": [doe], "signs": ["ILL"]}, headers=headers)
    assert loose.status_code == 200, loose.text
    assert set(await rows_of(fmd)) >= {(doe, FMD), (sick, FMD)}
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == fmd)
            .values(status="DONE", completed_at=datetime(2020, 1, 1, 6, 30))
        )
        await db.commit()
    async with get_sessionmaker()() as db:
        summary = await run_retention_sweep(
            db, Settings(environment="development", s3_bucket="test-bucket")
        )
    assert summary.failed_farms == 0
    assert summary.terminal_tasks >= 1
    async with get_sessionmaker()() as db:
        assert await db.get(Task, fmd) is None
        left_rows = (
            await db.execute(select(func.count()).select_from(VaccineDeferral))
        ).scalar_one()
        marks = list((await db.execute(select(VaccineFitnessMark))).scalars())
    assert left_rows == 0
    assert [(mark.animal_id, mark.task_id) for mark in marks] == [(doe, None)]


# ---------------------------------------------------------------------------
# O-CORRECTIONS: a later fact ends the reason; the dose is pulled, no hook
# ---------------------------------------------------------------------------


async def test_o_corrections_each_later_fact_that_ends_a_reason_lists_her_at_the_next_session(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 1 Nov 2026 goat pox round defers four does: B in the breeding
    pen, S served on 1 Oct (both may be in kid: no live vaccine), H under a
    disease hold and Q at EKD - 9 (quiet). Later facts end the reasons with
    no hook: B moves to RESTING (10 Nov), S scans open (5 Nov), Q's pregnancy
    is lost (3 Nov, quiet to 16 Nov) and H's hold is cleared (20 Nov). Each
    is listed at the first session after her reason ends: B and S on
    15 Nov, H and Q on 1 Dec; none twice.

    herd-vaccines-01-cadence re-baseline: the Goat Pox herd round comes on
    15 December, so the 1 Nov 2026 round is this farm's first Goat Pox round
    (goat_pox_first_round, the first session of a farm with no 15 December
    round yet); the one deferral rule and the owed sessions are the same.

    matrix: HRDS-O-CORRECTIONS, HRDS-O-CORRECTIONS-HOLD, HRDS-O-CORRECTIONS-ABORTION
    matrix: HRDS-O-CORRECTIONS-SCAN, HRDS-O-CORRECTIONS-RESTING
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    breeding = await new_animal(client, headers, "B-BREEDING")
    served = await new_animal(client, headers, "S-SERVED")
    held = await new_animal(client, headers, "H-HELD")
    quiet = await new_animal(client, headers, "Q-QUIET")
    plain = await new_animal(client, headers, "PLAIN")
    await age_farm_creation(farm_id, date(2026, 10, 20))
    await age_animal_introduction(farm_id, date(2026, 10, 20))
    await move_to(farm_id, breeding, "BREEDING", date(2026, 10, 25))
    service_id = await pending_service(farm_id, served, buck, date(2026, 10, 1))
    pregnancy = await confirmed_pregnancy(
        farm_id, quiet, buck, date(2026, 6, 13), date(2026, 11, 10)
    )
    await hold_action(farm_id, held, "PLACED", date(2026, 10, 25), held=True)
    await sweep_on(monkeypatch, farm_id, date(2026, 11, 1))
    pox = await latest_round(farm_id, "goat_pox_first_round")
    rows = await rows_of(pox.id)
    assert {key: row.reason for key, row in rows.items()} == {
        (breeding, GOAT_POX): "LIVE_VACCINE_POSSIBLE_PREGNANCY",
        (served, GOAT_POX): "LIVE_VACCINE_POSSIBLE_PREGNANCY",
        (held, GOAT_POX): "DISEASE_HOLD",
        (quiet, GOAT_POX): "QUIET_PERIOD",
    }
    assert plain in await round_target_ids(pox.id)
    # The corrections, each recorded as it happens.
    await move_to(farm_id, breeding, "RESTING", date(2026, 11, 10))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(BreedingRecord)
            .where(BreedingRecord.id == service_id)
            .values(
                outcome="FAILED",
                ultrasound_done=True,
                pregnant=False,
                ultrasound_result_date=date(2026, 11, 5),
            )
        )
        await db.execute(
            update(BreedingRecord)
            .where(BreedingRecord.id == pregnancy)
            .values(
                outcome="ABORTED",
                pregnant=False,
                expected_kidding_date=None,
                loss_date=date(2026, 11, 3),
                loss_cause="UNKNOWN",
                loss_recorded_at=noon_utc(date(2026, 11, 3)),
            )
        )
        await db.commit()
    await sweep_on(monkeypatch, farm_id, date(2026, 11, 15))
    assert await listed_for(farm_id, date(2026, 11, 15), GOAT_POX) == {breeding, served}
    await hold_action(farm_id, held, "CLEARED", date(2026, 11, 20), held=False)
    await sweep_on(monkeypatch, farm_id, date(2026, 12, 1))
    assert await listed_for(farm_id, date(2026, 12, 1), GOAT_POX) == {held, quiet}
    # Nobody is on two owed goat pox rounds.
    everyone: list[int] = []
    for task in await owed_rounds_of(farm_id):
        args = dict(task.title_args or {})
        if GOAT_POX in args["components"]:
            everyone.extend(int(item) for item in args["animal_ids"])
    assert sorted(everyone) == sorted({breeding, served, held, quiet})


# ---------------------------------------------------------------------------
# O-OVERLAP-HERD: an owed round still open when the herd round is snapshotted
# ---------------------------------------------------------------------------
async def test_o_overlap_herd_both_lists_mark_the_overlap_and_one_dose_credits_both(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I4: doe D, marked FEVER on the 1 Aug 2026 FMD round, is listed on the
    15 Aug owed FMD round; it is still open when the 1 Sep FMD round is
    snapshotted, which lists her too. Each pen review marks the other
    (also asked by); her dose recorded through the owed round credits the
    September round, and nobody is asked twice afterwards.

    matrix: HRDS-O-OVERLAP-HERD
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await new_animal(client, headers, "DOE-D")
    adult = await new_animal(client, headers, "ADULT-A")
    await age_farm_creation(farm_id, date(2026, 7, 20))
    await age_animal_introduction(farm_id, date(2026, 7, 20))
    pin(monkeypatch, date(2026, 8, 1))
    august = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title=FMD_TITLE,
        snapshot_day=date(2026, 8, 1),
        title_args={"year": 2026, "month": "August", "due_date": "2026-08-01"},
    )
    marked = await client.post(
        MARKS,
        json={"task_id": august, "animal_ids": [doe], "signs": ["FEVER"], "temperature_c": 40.5},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    dosed = await client.post(
        EVENTS, json=pen_record(august, [adult], date(2026, 8, 1)), headers=headers
    )
    assert dosed.status_code == 201, dosed.text
    await sweep_on(monkeypatch, farm_id, date(2026, 8, 15))
    (owed,) = await owed_rounds_of(farm_id)
    assert dict(owed.title_args or {})["animal_ids"] == [doe]
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 1))
    september = await latest_round(farm_id, FMD_KEY)
    assert september.id != august and doe in await round_target_ids(september.id)

    async def review(task_id: int) -> dict[str, Any]:
        resp = await client.post(
            PREVIEW,
            json={
                "scope": "bucket",
                "bucket": "FOUNDATION",
                "task_id": task_id,
                "round_component": "FMD",
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        body: dict[str, Any] = resp.json()
        return body

    owed_review = await review(owed.id)
    assert owed_review["target_animal_ids"] == [doe]
    assert [ask["task_id"] for ask in owed_review["target_animal_also_asked_by"][0]] == [
        september.id
    ]
    herd_review = await review(september.id)
    index = herd_review["target_animal_ids"].index(doe)
    assert [ask["task_id"] for ask in herd_review["target_animal_also_asked_by"][index]] == [
        owed.id
    ]
    saved = await client.post(
        EVENTS, json=pen_record(owed.id, [doe], date(2026, 9, 1)), headers=headers
    )
    assert saved.status_code == 201, saved.text
    after = await review(september.id)
    assert doe not in after["target_animal_ids"]
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, owed.id)
        assert closed is not None and closed.status == "DONE"
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 15))
    assert doe not in await listed_for(farm_id, date(2026, 9, 15), FMD)


# ---------------------------------------------------------------------------
# M12: the refresh never waits for, nor deadlocks with, a writer's lock
# ---------------------------------------------------------------------------
async def test_the_refresh_skips_a_goat_or_round_a_writer_holds_and_catches_up_next_sweep(
    client: httpx.AsyncClient,
) -> None:
    """S-REFRESH's concurrent pen record: while another transaction holds a
    doe's row FOR UPDATE (a pen record in progress), the refresh writes the
    other doe's row and skips her, without waiting; while one holds the
    round's task, it skips the round. Once the locks are gone the next
    refresh writes what was skipped, and a repeat writes nothing.

    matrix: HRDS-S-REFRESH, HRDS-S-REFRESH-LOCKS
    """
    import asyncio

    from app.services.health_rounds import refresh_round_deferrals

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    locked_doe = await new_animal(client, headers, "LOCKED")
    free_doe = await new_animal(client, headers, "FREE")
    await new_animal(client, headers, "ASKED")
    day = farm_today()
    # Both enter their quiet period today (EKD - 13): not at yesterday's snapshot.
    for doe in (locked_doe, free_doe):
        await confirmed_pregnancy(
            farm_id, doe, buck, day - timedelta(days=137), day + timedelta(days=13)
        )
    fmd = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title=FMD_TITLE,
        snapshot_day=day - timedelta(days=1),
        title_args={
            "year": day.year,
            "month": "March",
            "due_date": (day - timedelta(days=1)).isoformat(),
        },
    )
    assert await rows_of(fmd) == {}
    sessionmaker = get_sessionmaker()
    async with sessionmaker() as holder:
        await holder.execute(select(Animal.id).where(Animal.id == locked_doe).with_for_update())
        async with sessionmaker() as sweep_db:
            inserted, completed = await asyncio.wait_for(
                refresh_round_deferrals(sweep_db, farm_id, day), timeout=20
            )
            await sweep_db.commit()
        await holder.rollback()
    assert (inserted, completed) == (1, [])
    assert set(await rows_of(fmd)) == {(free_doe, FMD)}
    async with sessionmaker() as holder:
        await holder.execute(select(Task.id).where(Task.id == fmd).with_for_update())
        async with sessionmaker() as sweep_db:
            inserted, _completed = await asyncio.wait_for(
                refresh_round_deferrals(sweep_db, farm_id, day), timeout=20
            )
            await sweep_db.commit()
        await holder.rollback()
    assert inserted == 0
    async with sessionmaker() as sweep_db:
        inserted, _completed = await refresh_round_deferrals(sweep_db, farm_id, day)
        await sweep_db.commit()
    assert inserted == 1
    assert set(await rows_of(fmd)) == {(free_doe, FMD), (locked_doe, FMD)}
    assert all(row.reason == "QUIET_PERIOD" for row in (await rows_of(fmd)).values())
    async with sessionmaker() as sweep_db:
        repeat, _completed = await refresh_round_deferrals(sweep_db, farm_id, day)
        await sweep_db.commit()
    assert repeat == 0


# ---------------------------------------------------------------------------
# R-BACKDATED: a record is judged on its dose day, with facts dated by then
# ---------------------------------------------------------------------------
async def test_r_backdated_a_record_is_judged_on_its_dose_day_and_a_mark_made_since_the_review(
    client: httpx.AsyncClient,
) -> None:
    """R24, I12: an FMD dose given four days ago and entered today is
    judged on its date: the ET dose given since (two days ago) never refuses
    it, while an FMD dose dated today is refused (FMD waits 7 days after the
    ET, CAL-FMD (3)) until named as given. A goat marked not fit on another
    list after the pen was reviewed is named by the pen record's refusal and
    saved, with FITNESS among the reasons it overrode, once named as given.

    matrix: HRDS-R-BACKDATED, HRDS-R-BACKDATED-B, HRDS-R-BACKDATED-C
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    spaced = await new_animal(client, headers, "ET-2-DAYS")
    first = await new_animal(client, headers, "PEN-0")
    second = await new_animal(client, headers, "PEN-1")
    day = farm_today()
    await seed_dose(farm_id, spaced, ET, day - timedelta(days=2))

    def single(on: date, **extra: object) -> dict[str, Any]:
        return {
            "scope": "animal",
            "animal_id": spaced,
            "type": "VACCINE",
            "schedule_template_name": "FMD",
            "disease_target": "FMD",
            "date": on.isoformat(),
            **extra,
        }

    backdated = await client.post(EVENTS, json=single(day - timedelta(days=4)), headers=headers)
    assert backdated.status_code == 201, backdated.text
    assert backdated.json()[0]["deferral_reasons"] == []
    today_dose = await client.post(EVENTS, json=single(day), headers=headers)
    assert today_dose.status_code == 409, today_dose.text
    assert today_dose.json()["params"]["reasons"] == ["FMD_CLOSTRIDIAL_SPACING"]
    assert today_dose.json()["params"]["give_from"] == [(day + timedelta(days=5)).isoformat()]
    # The pen review, then a mark on another list, then the record.
    fmd = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title=FMD_TITLE,
        snapshot_day=day,
        title_args={"year": day.year, "month": "March", "due_date": day.isoformat()},
    )
    reviewed = await client.post(
        PREVIEW,
        json={"scope": "bucket", "bucket": "FOUNDATION", "task_id": fmd, "round_component": "FMD"},
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    assert {first, second} <= set(reviewed.json()["target_animal_ids"])
    marked = await client.post(
        MARKS,
        json={"animal_ids": [second], "signs": ["FEVER"], "temperature_c": 40.4},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    refused = await client.post(EVENTS, json=pen_record(fmd, [first, second], day), headers=headers)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["animal_ids"] == [str(second)]
    assert refused.json()["params"]["reasons"] == ["FITNESS"]
    saved = await client.post(
        EVENTS,
        json=pen_record(fmd, [first, second], day, vaccine_deferral_given_ids=[second]),
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    reasons = {row["animal_id"]: row["deferral_reasons"] for row in saved.json()}
    assert reasons == {first: [], second: ["FITNESS"]}
    # The stored reasons are read back on the health log.
    listed = await client.get("/api/health/events", headers=headers)
    assert listed.status_code == 200, listed.text
    logged = {
        (row["animal_id"], row["type"]): row["deferral_reasons"] for row in listed.json()["events"]
    }
    assert logged[(second, "VACCINE")] == ["FITNESS"]
    assert logged[(first, "VACCINE")] == []


# ---------------------------------------------------------------------------
# P2 step 3, R12, R26: leaving a goat out of an owed round
# ---------------------------------------------------------------------------


async def test_an_owed_round_exclusion_waives_only_when_not_eligible_and_never_owes_twice(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2 step 3: on an owed list, 'Not eligible' (or the owner's 'No dose
    owed') stops asking; any other reason keeps the dose owed, so she is
    listed again at the next session; a dose recorded through the owed list
    settles it. Three goats marked sick on the 1 Sep 2026 FMD round are
    listed on 15 Sep: X is left out 'Not eligible', Y 'not found' (OTHER),
    Z is dosed. 1 Oct is a worm-check 1st (no owed FMD round); on 15 Oct
    only Y is listed.

    matrix: HRDS-X-EXCLUSION-KINDS, HRDS-O-HAND-EXCLUSION
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    waived, missing, dosed = (
        await new_animal(client, headers, "X-WAIVED"),
        await new_animal(client, headers, "Y-NOT-FOUND"),
        await new_animal(client, headers, "Z-DOSED"),
    )
    await new_animal(client, headers, "HERD")
    await age_farm_creation(farm_id, date(2026, 8, 25))
    await age_animal_introduction(farm_id, date(2026, 8, 25))
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 1))
    fmd = await latest_round(farm_id, FMD_KEY)
    marked = await client.post(
        MARKS,
        json={"task_id": fmd.id, "animal_ids": [waived, missing, dosed], "signs": ["ILL"]},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    assert {row.reason for row in (await rows_of(fmd.id)).values()} == {"FITNESS"}
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 15))
    owed = [
        task
        for task in await owed_rounds_of(farm_id)
        if dict(task.title_args or {}).get("session") == "2026-09-15"
    ]
    assert len(owed) == 1
    owed_id = owed[0].id
    assert dict(owed[0].title_args or {})["animal_ids"] == sorted([waived, missing, dosed])
    not_eligible = await exclude(
        client,
        headers,
        owed_id,
        [waived],
        "Cull candidate: vet says no",
        exclusion_kind="NOT_ELIGIBLE",
    )
    assert not_eligible.status_code == 200, not_eligible.text
    not_found = await exclude(client, headers, owed_id, [missing], "Not found in the pen")
    assert not_found.status_code == 200, not_found.text
    saved = await client.post(
        EVENTS, json=pen_record(owed_id, [dosed], date(2026, 9, 15)), headers=headers
    )
    assert saved.status_code == 201, saved.text
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, owed_id)
        assert closed is not None and closed.status == "DONE"
        kinds = {
            row.animal_id: row.exclusion_kind
            for row in (
                await db.execute(
                    select(HealthRoundExclusion).where(HealthRoundExclusion.task_id == owed_id)
                )
            ).scalars()
        }
    assert kinds == {waived: "NOT_ELIGIBLE", missing: "OTHER"}
    await sweep_on(monkeypatch, farm_id, date(2026, 10, 1))
    assert await listed_for(farm_id, date(2026, 10, 1), FMD) == set()
    await sweep_on(monkeypatch, farm_id, date(2026, 10, 15))
    assert await listed_for(farm_id, date(2026, 10, 15), FMD) == {missing}


# ---------------------------------------------------------------------------
# Permissions on the new routes
# ---------------------------------------------------------------------------
async def test_only_health_managers_mark_void_and_check(client: httpx.AsyncClient) -> None:
    """The fitness-mark, mark-void and deferral-check routes take
    health.manage: the VET preset may mark; a viewer and a mover may not
    (403), and a refused mark stores nothing.

    matrix: HRDS-S-FITNESS-ROUTE
    """
    owner = await owner_with_farm(client)
    goat = await new_animal(client, owner, "PERM-1")
    vet = await worker_headers(client, owner, "VET", "vet-perm@farm.in")
    viewer = await worker_headers(client, owner, "VIEWER", "viewer-perm@farm.in")
    mover = await worker_headers(client, owner, "MOVER", "mover-perm@farm.in")
    body = {"animal_ids": [goat], "signs": ["ILL"]}
    stored = await client.post(MARKS, json=body, headers=vet)
    assert stored.status_code == 200, stored.text
    mark_id = stored.json()["marks"][0]["id"]
    check = {"animal_id": goat, "type": "VACCINE", "schedule_template_name": "FMD"}
    for worker in (viewer, mover):
        refused = await client.post(MARKS, json=body, headers=worker)
        assert refused.status_code == 403, refused.text
        voided = await client.post(
            f"{MARKS}/{mark_id}/void",
            json={"reason": "Not allowed"},
            headers=worker | {"Idempotency-Key": f"perm-{uuid4().hex}"},
        )
        assert voided.status_code == 403, voided.text
        checked = await client.post(CHECK, json=check, headers=worker)
        assert checked.status_code == 403, checked.text
    async with get_sessionmaker()() as db:
        marks = list(
            (
                await db.execute(
                    select(VaccineFitnessMark).where(VaccineFitnessMark.animal_id == goat)
                )
            ).scalars()
        )
    assert [(mark.id, mark.voided_at) for mark in marks] == [(mark_id, None)]


# ---------------------------------------------------------------------------
# S-HOLD-QUARANTINE: a held goat in a purchase batch's quarantine
# ---------------------------------------------------------------------------
async def test_s_hold_quarantine_the_batch_vaccine_duty_leaves_a_held_goat_out_but_not_the_drench(
    client: httpx.AsyncClient,
) -> None:
    """R14, R25: batch goat Q is put under a suspected-PPR hold on day 9.
    The day-11 PPR step's review leaves her out (DISEASE_HOLD, owed when the
    hold is cleared), the rest are recorded and the step closes DONE with
    her author-less row; the batch's day-4 drench still lists her (I7: a
    drench is never deferred). quarantine-v2 round A, repair 1 re-baseline
    (S1, S2): the day-4 drench is in the log first (its step left pending).

    matrix: HRDS-S-HOLD-QUARANTINE, HRDS-S-HOLD-QUARANTINE-REVIEW
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    day = farm_today()
    batch_id, goats = await buy_batch(client, headers, day - timedelta(days=10), count=3)
    await seed_quarantine_drench(batch_id)
    held, *others = goats
    await suspicion_record(client, headers, held, day - timedelta(days=2), "PPR")
    duties = {
        task.title_key: task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id
    }
    ppr_duty = duties["quarantine_ppr_vaccine"]
    review = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": ppr_duty.id},
        headers=headers,
    )
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == sorted(others)
    assert [(item["animal_id"], item["reason"]) for item in body["deferred"]] == [
        (held, "DISEASE_HOLD")
    ]
    assert body["open_disease_hold_count"] == 1
    full = await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": sorted(goats),
            "type": "VACCINE",
            "product_name": "PPR vaccine",
            "task_id": ppr_duty.id,
            "date": day.isoformat(),
        },
        headers=headers,
    )
    assert full.status_code == 409, full.text
    assert full.json()["params"]["animal_ids"] == [str(held)]
    saved = await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": sorted(others),
            "type": "VACCINE",
            "product_name": "PPR vaccine",
            "task_id": ppr_duty.id,
            "date": day.isoformat(),
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    assert sorted(row["animal_id"] for row in saved.json()) == sorted(others)
    rows = await rows_of(ppr_duty.id)
    assert set(rows) == {(held, PPR)}
    assert rows[(held, PPR)].reason == "DISEASE_HOLD"
    assert rows[(held, PPR)].give_from is None
    assert rows[(held, PPR)].round_task_id is None
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, ppr_duty.id)
        assert closed is not None and closed.status == "DONE"
    drench = duties["quarantine_deworm"]
    drench_review = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": drench.id},
        headers=headers,
    )
    assert drench_review.status_code == 200, drench_review.text
    assert held in drench_review.json()["target_animal_ids"]
    assert drench_review.json()["deferred"] == []


# ---------------------------------------------------------------------------
# S-LATE-ROUNDS: a round started long after its due date
# ---------------------------------------------------------------------------
async def test_s_late_rounds_a_start_70_days_late_owes_from_today_never_a_past_day(
    client: httpx.AsyncClient,
) -> None:
    """R23 (critique MF1): a manual FMD round due 70 days ago is started
    today. Its market-ready male is owed from today + 60 (not the due date
    + 60, already past), and a doe whose ET + TT duty is 10 days overdue
    is owed from today + 7 (estimated): the start answers 200, never an
    IntegrityError on give_from > deferred_on; the plain adult is asked.

    matrix: HRDS-S-LATE-ROUNDS, HRDS-S-LATE-ROUNDS-START
    """
    from app.services.health import POST_KIDDING_ET_TT_KEY, POST_KIDDING_ET_TT_TITLE

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    day = farm_today()
    born = day - timedelta(days=300)
    male = await new_animal(client, headers, "MARKET-M", sex="M", born=born)
    doe = await new_animal(client, headers, "ET-OVERDUE")
    adult = await new_animal(client, headers, "ADULT")
    await seed_dose(farm_id, male, FMD, born + timedelta(days=120))
    await seed_dose(farm_id, male, FMD, born + timedelta(days=148))
    await weigh(farm_id, male, day - timedelta(days=5), 25.0)
    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=farm_id,
                title=f"{POST_KIDDING_ET_TT_TITLE}: ET-OVERDUE — one ET + TT dose",
                title_key=POST_KIDDING_ET_TT_KEY,
                title_args={
                    "tag": "ET-OVERDUE",
                    "due_date": (day - timedelta(days=10)).isoformat(),
                },
                due_date=day - timedelta(days=10),
                category="VACCINE",
                status="PENDING",
                animal_id=doe,
                auto_generated=True,
            )
        )
        due = day - timedelta(days=70)
        late = Task(
            farm_id=farm_id,
            title=FMD_TITLE,
            title_key=FMD_KEY,
            title_args={"year": due.year, "month": "March", "due_date": due.isoformat()},
            due_date=due,
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(late)
        await db.commit()
        late_id = late.id
    started = await client.post(f"/api/health/rounds/{late_id}/start", headers=headers)
    assert started.status_code == 200, started.text
    rows = await rows_of(late_id)
    assert rows[(male, FMD)].reason == "MARKET_READY_FMD"
    assert rows[(male, FMD)].give_from == day + timedelta(days=60)
    assert rows[(doe, FMD)].reason == "FMD_CLOSTRIDIAL_SPACING"
    assert rows[(doe, FMD)].give_from == day + timedelta(days=7)
    assert rows[(doe, FMD)].give_from_estimated
    assert (adult, FMD) not in rows
    assert all(row.give_from is None or row.give_from > row.deferred_on for row in rows.values())
    body = started.json()
    assert body["deferred_targets"] == 2


# ---------------------------------------------------------------------------
# S-FITNESS-PROPAGATES: a mark on one list holds her on every other
# ---------------------------------------------------------------------------
async def test_s_fitness_propagates_a_mark_on_one_round_holds_her_on_every_vaccine_it_stops(
    client: httpx.AsyncClient,
) -> None:
    """R8: goat G is marked FEVER on the FMD round; the PPR round also lists
    her: its pen review leaves her out at once (live), the refresh writes
    her FITNESS row there (owed 14 days after the mark), and a one-goat ET
    record for her is refused (ET is killed, but a fever stops it) unless
    named as given. A task-less ILL mark of another goat reaches both open
    rounds through the refresh.

    matrix: HRDS-S-FITNESS-PROPAGATES
    """
    from app.services.health_rounds import refresh_round_deferrals

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    fevered = await new_animal(client, headers, "G-FEVER")
    sick = await new_animal(client, headers, "A-SICK")
    await new_animal(client, headers, "FIT")
    day = farm_today()
    args = {"year": day.year, "month": "March", "due_date": day.isoformat()}
    fmd = await herd_round(
        farm_id, title_key=FMD_KEY, title=FMD_TITLE, snapshot_day=day, title_args=args
    )
    ppr = await herd_round(
        farm_id,
        title_key="ppr_vaccination_round",
        title=PPR_TITLE,
        snapshot_day=day,
        title_args=args,
    )
    assert fevered in await round_target_ids(ppr)
    marked = await client.post(
        MARKS,
        json={"task_id": fmd, "animal_ids": [fevered], "signs": ["FEVER"], "temperature_c": 40.6},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    assert set(await rows_of(fmd)) == {(fevered, FMD)}
    assert await rows_of(ppr) == {}
    review = await client.post(
        PREVIEW,
        json={"scope": "bucket", "bucket": "FOUNDATION", "task_id": ppr, "round_component": "PPR"},
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert fevered not in review.json()["target_animal_ids"]
    live = [item for item in review.json()["deferred"] if item["animal_id"] == fevered]
    assert [(item["reason"], item["stored"]) for item in live] == [("FITNESS", False)]
    loose = await client.post(MARKS, json={"animal_ids": [sick], "signs": ["ILL"]}, headers=headers)
    assert loose.status_code == 200, loose.text
    async with get_sessionmaker()() as db:
        inserted, _completed = await refresh_round_deferrals(db, farm_id, day)
        await db.commit()
    assert inserted == 3
    ppr_rows = await rows_of(ppr)
    assert ppr_rows[(fevered, PPR)].reason == "FITNESS"
    assert ppr_rows[(fevered, PPR)].give_from == day + timedelta(days=14)
    assert ppr_rows[(sick, PPR)].reason == "FITNESS"
    assert (await rows_of(fmd))[(sick, FMD)].reason == "FITNESS"
    record = {
        "scope": "animal",
        "animal_id": fevered,
        "type": "VACCINE",
        "schedule_template_name": "Enterotoxaemia (ET)",
        "disease_target": "Enterotoxaemia (ET)",
        "date": day.isoformat(),
    }
    refused = await client.post(EVENTS, json=record, headers=headers)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["reasons"] == ["FITNESS"]
    given = await client.post(
        EVENTS, json={**record, "vaccine_deferral_given_ids": [fevered]}, headers=headers
    )
    assert given.status_code == 201, given.text
    assert given.json()[0]["deferral_reasons"] == ["FITNESS"]


# ---------------------------------------------------------------------------
# S-KIDS-FITNESS: a kids' round, live and killed vaccines apart
# ---------------------------------------------------------------------------
async def test_s_kids_fitness_an_eyelid_mark_holds_the_live_vaccines_and_a_fever_all_three(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q17 decision 6 on a KIDS list: the 1 Nov 2026 kids' 4-month round
    (FMD, PPR, Goat Pox). Kid A is marked FAMACHA 4-5: PPR and Goat Pox wait
    (live) and FMD is still asked; kid B is marked FEVER at 40.3: all three
    wait. On 15 Nov the owed PPR and Goat Pox rounds list both kids, and the
    owed FMD round lists only kid B.

    matrix: HRDS-S-KIDS-FITNESS
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    born = date(2026, 7, 1)
    eyelid = await new_animal(client, headers, "KID-A", born=born)
    fevered = await new_animal(client, headers, "KID-B", born=born)
    await new_animal(client, headers, "ADULT")
    await age_farm_creation(farm_id, date(2026, 10, 20))
    await age_animal_introduction(farm_id, date(2026, 10, 20))
    for kid in (eyelid, fevered):
        # Their ET course is complete, so no kids' ET round holds their FMD.
        await seed_dose(farm_id, kid, ET, born + timedelta(days=60))
        await seed_dose(farm_id, kid, ET, born + timedelta(days=88))
    await sweep_on(monkeypatch, farm_id, date(2026, 11, 1))
    kids_rounds = [
        task
        for task in await herd_rounds(farm_id, "young_stock_first_dose_round")
        if sorted(dict(task.title_args or {}).get("components", [])) == sorted([FMD, PPR, GOAT_POX])
    ]
    assert len(kids_rounds) == 1, [
        (task.id, task.title_args)
        for task in await herd_rounds(farm_id, "young_stock_first_dose_round")
    ]
    kids_round = kids_rounds[0].id
    assert {eyelid, fevered} <= set(await round_target_ids(kids_round))
    for kid, signs, temperature in (
        (eyelid, ["FAMACHA_4_5"], None),
        (fevered, ["FEVER"], 40.3),
    ):
        marked = await client.post(
            MARKS,
            json={
                "task_id": kids_round,
                "animal_ids": [kid],
                "signs": signs,
                "temperature_c": temperature,
            },
            headers=headers,
        )
        assert marked.status_code == 200, marked.text
    rows = await rows_of(kids_round)
    assert {key for key in rows if key[0] == eyelid} == {(eyelid, PPR), (eyelid, GOAT_POX)}
    assert {key for key in rows if key[0] == fevered} == {
        (fevered, FMD),
        (fevered, PPR),
        (fevered, GOAT_POX),
    }
    assert all(row.reason == "FITNESS" for row in rows.values())
    assert all(row.give_from == date(2026, 11, 15) for row in rows.values())
    await sweep_on(monkeypatch, farm_id, date(2026, 11, 15))
    assert {eyelid, fevered} <= await listed_for(farm_id, date(2026, 11, 15), PPR)
    assert {eyelid, fevered} <= await listed_for(farm_id, date(2026, 11, 15), GOAT_POX)
    owed_fmd = await listed_for(farm_id, date(2026, 11, 15), FMD)
    assert fevered in owed_fmd and eyelid not in owed_fmd


# ---------------------------------------------------------------------------
# B-ET-DUTY: the day-20 ET + Tetanus duty leaves out a doe near kidding
# ---------------------------------------------------------------------------
async def test_b_et_duty_a_doe_near_kidding_is_left_out_of_both_halves_of_the_vial(
    client: httpx.AsyncClient,
) -> None:
    """R14, H06-PARTIAL: a doe bought in kid, recorded at gestation day 140
    (EKD in 10 days), is in her quiet period on the batch's ET + TT dose 1
    step, reviewed today: the review leaves her out, the rest of the batch is
    recorded and the step closes DONE; her rows name both halves of the
    combined vial (ET and Tetanus), owed from EKD + 14. quarantine-v2 round A,
    repair 1 re-baseline (S1): the day-4 ET + TT dose 1 took the day-20
    duty's place.

    matrix: HRDS-B-ET-DUTY, HRDS-B-ET-DUTY-QUIET
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    day = farm_today()
    batch_id, (near_term, open_doe) = await buy_batch(
        client, headers, day - timedelta(days=20), count=2
    )
    estimate = day - timedelta(days=140)
    await recorded(client, headers, near_term, estimate, day - timedelta(days=15))
    ekd = estimate + timedelta(days=150)
    duties = {
        task.title_key: task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id
    }
    et_duty = duties["quarantine_et_dose1"]
    assert et_duty.due_date <= day
    review = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": et_duty.id},
        headers=headers,
    )
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == [open_doe]
    assert {
        (item["animal_id"], item["programme"], item["reason"]) for item in body["deferred"]
    } == {
        (near_term, ET, "QUIET_PERIOD"),
        (near_term, "Tetanus (TT)", "QUIET_PERIOD"),
    }
    saved = await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": [open_doe],
            "type": "VACCINE",
            "product_name": "ET + TT vaccine",
            "task_id": et_duty.id,
            "date": day.isoformat(),
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    rows = await rows_of(et_duty.id)
    assert set(rows) == {(near_term, ET), (near_term, "Tetanus (TT)")}
    for row in rows.values():
        assert row.reason == "QUIET_PERIOD"
        assert row.give_from == ekd + timedelta(days=14)
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, et_duty.id)
        assert closed is not None and closed.status == "DONE"


# ---------------------------------------------------------------------------
# O-SETTLE-BY-SOURCE: an earlier dose entered late settles by its list's rule
# ---------------------------------------------------------------------------
async def test_o_settle_by_source_a_camp_dose_entered_late_settles_the_herd_and_batch_rows(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R12 settlement (ii): doe Q is quiet on the 1 Sep 2026 FMD round; on
    25 Sep her camp FMD dose of 25 Aug is entered. The herd round's own
    credit admits it as of 1 Sep, so her owed FMD is settled and the 15 Oct
    session does not list her. A bought male marked FEVER on his batch's PPR
    duty, whose PPR dose given after the purchase is entered late, is
    settled the same way (a batch duty admits any dose since the purchase).

    matrix: HRDS-O-SETTLE-BY-SOURCE, HRDS-O-SETTLE-BY-SOURCE-HERD, HRDS-O-SETTLE-BY-SOURCE-BATCH
    """
    from app.services.health_rounds import owed_doses

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    doe = await new_animal(client, headers, "Q-CAMP")
    await new_animal(client, headers, "ADULT")
    await age_farm_creation(farm_id, date(2026, 8, 20))
    await age_animal_introduction(farm_id, date(2026, 8, 20))
    record = await confirmed_pregnancy(farm_id, doe, buck, date(2026, 4, 13), date(2026, 9, 10))
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 1))
    fmd = await latest_round(farm_id, FMD_KEY)
    assert (await rows_of(fmd.id))[(doe, FMD)].reason == "QUIET_PERIOD"
    await record_kidding(farm_id, doe, date(2026, 9, 10), record)
    pin(monkeypatch, date(2026, 9, 25))
    camp = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": doe,
            "type": "VACCINE",
            "schedule_template_name": "FMD",
            "disease_target": "FMD",
            "date": "2026-08-25",
            "notes": "Government camp dose, slip found late",
        },
        headers=headers,
    )
    assert camp.status_code == 201, camp.text
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[doe], programmes=[FMD])
    assert owed == {}, owed
    await sweep_on(monkeypatch, farm_id, date(2026, 10, 15))
    assert doe not in await listed_for(farm_id, date(2026, 10, 15), FMD)
    # The batch duty's row, settled by a dose since the purchase.
    day = farm_today()
    batch_id, (male, _other) = await buy_batch(
        client, headers, day - timedelta(days=15), count=2, sex="M"
    )
    # quarantine-v2 round A, repair 1 re-baseline (S2): the day-4 drench
    # first, and the late PPR dose a week after it (day 11).
    await seed_quarantine_drench(batch_id)
    ppr_duty = next(
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == "quarantine_ppr_vaccine"
    )
    # Back on the farm's real business date for the batch's routes.
    pin(monkeypatch, day)
    marked = await client.post(
        MARKS,
        json={
            "task_id": ppr_duty.id,
            "animal_ids": [male],
            "signs": ["FEVER"],
            "temperature_c": 40.8,
        },
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    assert (await rows_of(ppr_duty.id))[(male, PPR)].reason == "FITNESS"
    async with get_sessionmaker()() as db:
        assert set(await owed_doses(db, farm_id, animal_ids=[male], programmes=[PPR])) == {
            (male, PPR)
        }
    late = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": male,
            "type": "VACCINE",
            "schedule_template_name": "PPR",
            "disease_target": "PPR",
            "date": (day - timedelta(days=5)).isoformat(),
        },
        headers=headers,
    )
    assert late.status_code == 201, late.text
    async with get_sessionmaker()() as db:
        assert await owed_doses(db, farm_id, animal_ids=[male], programmes=[PPR]) == {}


# ---------------------------------------------------------------------------
# S-VOID-CATCHUP (case 2): voiding the dose that settled an owed deferral
# ---------------------------------------------------------------------------
async def test_s_void_catch_up_voiding_the_settling_dose_makes_it_owed_again_with_no_catch_up(
    client: httpx.AsyncClient,
) -> None:
    """R12, R21, D11: a doe deferred QUIET_PERIOD on today's FMD round is
    given a camp FMD dose, named as given anyway: it covers her unit and
    settles her owed dose. Voiding that dose (with 'ask again') removes the
    coverage and makes the dose owed again; the void issues no FMD catch-up
    round for her, because the farm's next owed-dose round asks it.

    matrix: HRDS-S-VOID-CATCHUP, HRDS-S-VOID-CATCHUP-2
    """
    from app.services.health import VOID_CATCH_UP_ROUND_KEY
    from app.services.health_rounds import owed_doses

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    doe = await new_animal(client, headers, "Q-VOID")
    await new_animal(client, headers, "ADULT")
    day = farm_today()
    await confirmed_pregnancy(
        farm_id, doe, buck, day - timedelta(days=145), day + timedelta(days=5)
    )
    fmd = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title=FMD_TITLE,
        snapshot_day=day,
        title_args={"year": day.year, "month": "March", "due_date": day.isoformat()},
    )
    assert (await rows_of(fmd))[(doe, FMD)].reason == "QUIET_PERIOD"
    camp = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": doe,
            "type": "VACCINE",
            "schedule_template_name": "FMD",
            "disease_target": "FMD",
            "date": day.isoformat(),
            "vaccine_deferral_given_ids": [doe],
        },
        headers=headers,
    )
    assert camp.status_code == 201, camp.text
    event_id = camp.json()[0]["id"]
    async with get_sessionmaker()() as db:
        assert await owed_doses(db, farm_id, animal_ids=[doe], programmes=[FMD]) == {}
    voided = await client.post(
        f"{EVENTS}/{event_id}/void",
        json={"reason": "Recorded on the wrong goat", "ask_again": True},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[doe], programmes=[FMD])
    assert set(owed) == {(doe, FMD)}
    assert owed[(doe, FMD)].reason == "QUIET_PERIOD"
    catch_ups = [
        task
        for task in await farm_tasks(farm_id)
        if task.title_key == VOID_CATCH_UP_ROUND_KEY and doe in await round_target_ids(task.id)
    ]
    assert catch_ups == [], [(task.id, task.title_args) for task in catch_ups]


# ---------------------------------------------------------------------------
# B-FMD-SPACING: the day-40 FMD duty and a pregnant arrival's ET + TT
# ---------------------------------------------------------------------------
async def test_b_fmd_spacing_the_day_11_fmd_step_waits_for_a_pending_et_dose_of_any_age(
    client: httpx.AsyncClient,
) -> None:
    """R7, R14: on the day-11 FMD dose 1 step, a doe bought in kid whose
    pre-kidding ET + TT duty is due in 3 days, and one whose ET + TT duty is
    20 days overdue, are both left out with FMD_CLOSTRIDIAL_SPACING (owed 7
    days after the ET dose, estimated); the third goat is recorded and the
    step closes. quarantine-v2 round A, repair 1 re-baseline (S1, S2): the
    batch's day-4 drench and ET + TT dose 1 are given on day 4, 7 days before
    (this test was
    test_b_fmd_spacing_the_day_40_fmd_duty_waits_for_a_pending_et_dose_of_any_age).

    matrix: HRDS-B-FMD-SPACING
    """
    from app.services.health import POST_KIDDING_ET_TT_KEY, POST_KIDDING_ET_TT_TITLE

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    day = farm_today()
    batch_id, (soon, overdue, plain) = await buy_batch(
        client, headers, day - timedelta(days=10), count=3
    )
    estimate = day - timedelta(days=107)
    await recorded(client, headers, soon, estimate, day - timedelta(days=9))
    pre_kidding = [
        task
        for task in await farm_tasks(farm_id)
        if task.animal_id == soon and task.title_key == "pre_kidding_vaccine"
    ]
    assert [task.due_date for task in pre_kidding] == [day + timedelta(days=3)]
    # The batch's day-4 ET + TT dose 1 was given on day 4 (else its pending
    # ask would hold every goat's FMD), with the day-4 drench.
    await seed_quarantine_drench(batch_id)
    et_duty = next(
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == "quarantine_et_dose1"
    )
    et_saved = await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": sorted([soon, overdue, plain]),
            "type": "VACCINE",
            "product_name": "ET + TT vaccine",
            "task_id": et_duty.id,
            "date": (day - timedelta(days=7)).isoformat(),
        },
        headers=headers,
    )
    assert et_saved.status_code == 201, et_saved.text
    # Her own ET + TT duty, still pending 20 days after it fell due.
    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=farm_id,
                title=f"{POST_KIDDING_ET_TT_TITLE}: OVERDUE — one ET + TT dose",
                title_key=POST_KIDDING_ET_TT_KEY,
                title_args={"tag": "OVERDUE", "due_date": (day - timedelta(days=20)).isoformat()},
                due_date=day - timedelta(days=20),
                category="VACCINE",
                status="PENDING",
                animal_id=overdue,
                auto_generated=True,
            )
        )
        await db.commit()
    fmd_duty = next(
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == "quarantine_fmd_vaccine"
    )
    review = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": fmd_duty.id},
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == [plain]
    held = {item["animal_id"]: item for item in review.json()["deferred"]}
    assert set(held) == {soon, overdue}
    assert {item["reason"] for item in held.values()} == {"FMD_CLOSTRIDIAL_SPACING"}
    assert held[soon]["give_from"] == (day + timedelta(days=10)).isoformat()
    assert held[overdue]["give_from"] == (day + timedelta(days=7)).isoformat()
    saved = await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": [plain],
            "type": "VACCINE",
            "product_name": "FMD vaccine",
            "task_id": fmd_duty.id,
            "date": day.isoformat(),
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    rows = await rows_of(fmd_duty.id)
    assert set(rows) == {(soon, FMD), (overdue, FMD)}
    assert all(row.give_from_estimated for row in rows.values())


# ---------------------------------------------------------------------------
# R-UNLINKED-BATCH: an unlinked batch-scope goat pox review
# ---------------------------------------------------------------------------
async def test_r_unlinked_batch_a_goat_pox_review_leaves_out_the_bought_females(
    client: httpx.AsyncClient,
) -> None:
    """R22, R2: an unlinked batch-scope VACCINE review of Goat Pox (with the
    vaccine field) leaves out the batch's adult females (bought at 3 months
    or older: possibly pregnant for 213 days) with their reason.
    quarantine-v2 round A, repair 1 re-baseline (S2, S13): the day-4 drench
    is in the log first, and the writer refuses an unlinked batch-scope
    vaccine record while the batch has goats in QUARANTINE (422; their
    vaccines come from their steps), with the female named or not; it writes
    nothing.

    matrix: HRDS-R-UNLINKED-BATCH
    """
    headers = await owner_with_farm(client)
    day = farm_today()
    batch_id, goats = await buy_batch(client, headers, day - timedelta(days=12), count=3)
    await seed_quarantine_drench(batch_id)
    female, male_1, male_2 = goats
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id.in_([male_1, male_2])).values(sex="M"))
        await db.commit()
    review = await client.post(
        PREVIEW,
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "vaccine": {"date": day.isoformat(), "schedule_template_name": GOAT_POX},
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == sorted([male_1, male_2])
    assert [
        (item["animal_id"], item["reason"], item["programme"]) for item in body["deferred"]
    ] == [(female, "LIVE_VACCINE_POSSIBLE_PREGNANCY", GOAT_POX)]
    record = {
        "scope": "batch",
        "purchase_batch_id": batch_id,
        "type": "VACCINE",
        "schedule_template_name": GOAT_POX,
        "disease_target": GOAT_POX,
        "date": day.isoformat(),
    }
    for expected in (sorted(goats), sorted([male_1, male_2])):
        refused = await client.post(
            EVENTS, json={**record, "expected_animal_ids": expected}, headers=headers
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == QUARANTINE_PEN_VACCINE_DETAIL
    async with get_sessionmaker()() as db:
        assert (
            await db.execute(select(func.count()).select_from(VaccineDeferral))
        ).scalar_one() == 0
        assert (
            await db.execute(
                select(func.count())
                .select_from(HealthEvent)
                .where(HealthEvent.purchase_batch_id == batch_id)
            )
        ).scalar_one() == len(goats)


# ---------------------------------------------------------------------------
# O-REDEFER: re-deferrals on an owed round
# ---------------------------------------------------------------------------
async def test_o_redefer_an_owed_round_re_defers_a_mark_and_a_late_quiet_period_and_closes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On the 15 Sep 2026 owed FMD round, goat A is marked FEVER (a FITNESS
    row on the owed round) and doe B enters her quiet period two days later
    (the refresh writes her QUIET row there); C is dosed, so the owed round
    closes. A is listed again at the first session at least 14 days after
    her mark that may give FMD (15 Oct: 1 Oct is a worm-check 1st); B, quiet
    until she kids, is not.

    matrix: HRDS-O-REDEFER
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    marked_goat = await new_animal(client, headers, "A-MARKED")
    late_quiet = await new_animal(client, headers, "B-QUIET-LATER")
    dosed = await new_animal(client, headers, "C-DOSED")
    await age_farm_creation(farm_id, date(2026, 8, 25))
    await age_animal_introduction(farm_id, date(2026, 8, 25))
    # B is due on 30 Sep: quiet from 17 Sep (EKD - 13).
    await confirmed_pregnancy(farm_id, late_quiet, buck, date(2026, 5, 3), date(2026, 9, 30))
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 1))
    fmd = await latest_round(farm_id, FMD_KEY)
    first = await client.post(
        MARKS,
        json={
            "task_id": fmd.id,
            "animal_ids": [marked_goat, late_quiet, dosed],
            "signs": ["ILL"],
        },
        headers=headers,
    )
    assert first.status_code == 200, first.text
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 15))
    (owed,) = [
        task
        for task in await owed_rounds_of(farm_id)
        if dict(task.title_args or {}).get("session") == "2026-09-15"
    ]
    assert dict(owed.title_args or {})["animal_ids"] == sorted([marked_goat, late_quiet, dosed])
    again = await client.post(
        MARKS,
        json={
            "task_id": owed.id,
            "animal_ids": [marked_goat],
            "signs": ["FEVER"],
            "temperature_c": 40.2,
        },
        headers=headers,
    )
    assert again.status_code == 200, again.text
    saved = await client.post(
        EVENTS, json=pen_record(owed.id, [dosed], date(2026, 9, 15)), headers=headers
    )
    assert saved.status_code == 201, saved.text
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 17))
    rows = await rows_of(owed.id)
    assert rows[(marked_goat, FMD)].reason == "FITNESS"
    assert rows[(marked_goat, FMD)].give_from == date(2026, 9, 29)
    assert rows[(late_quiet, FMD)].reason == "QUIET_PERIOD"
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, owed.id)
        assert closed is not None and closed.status == "DONE"
    await sweep_on(monkeypatch, farm_id, date(2026, 10, 1))
    assert await listed_for(farm_id, date(2026, 10, 1), FMD) == set()
    await sweep_on(monkeypatch, farm_id, date(2026, 10, 15))
    assert await listed_for(farm_id, date(2026, 10, 15), FMD) == {marked_goat}


# ===========================================================================
# Verification round 2 (independent tester): the repair's neighbours
# ===========================================================================


async def owed_round_of(farm_id: int, session: date, components: list[str]) -> Task:
    """The one owed round of ``session`` giving exactly ``components``."""
    found = [
        task
        for task in await owed_rounds_of(farm_id)
        if dict(task.title_args or {}).get("session") == session.isoformat()
        and dict(task.title_args or {}).get("components") == components
    ]
    assert len(found) == 1, [(task.id, task.title_args) for task in await owed_rounds_of(farm_id)]
    return found[0]


async def fmd_owed(farm_id: int, animal_ids: list[int]) -> set[int]:
    """The goats owed_doses (the one definition, I3) still owes FMD."""
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=animal_ids, programmes=[FMD])
    return {animal_id for animal_id, _programme in owed}


async def owed_coverage(task_id: int, animal_id: int, component: str) -> int | None:
    """The health event an owed round's coverage of the goat points at."""
    async with get_sessionmaker()() as db:
        found = (
            await db.execute(
                select(HealthRoundCoverage.health_event_id).where(
                    HealthRoundCoverage.task_id == task_id,
                    HealthRoundCoverage.animal_id == animal_id,
                    HealthRoundCoverage.component == component,
                )
            )
        ).scalar_one_or_none()
    return int(found) if found is not None else None


async def exclusion_kind_of(task_id: int, animal_id: int) -> str | None:
    async with get_sessionmaker()() as db:
        found = await db.get(HealthRoundExclusion, (task_id, animal_id))
    return found.exclusion_kind if found is not None else None


async def status_of(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task.status


async def quiet_on_a_march_round(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    headers: Headers,
    farm_id: int,
    tags: list[str],
    others: tuple[str, ...] = (),
) -> tuple[int, list[int], list[int]]:
    """A real FMD round snapshotted on 1 Mar 2026 (calendar, PPR and young-stock
    rounds off) on which each doe of ``tags`` is QUIET (due to kid on 6 Mar)
    and each adult of ``others`` is asked; each doe kids on 5 Mar (recorded
    directly: no post-kidding ET duty holds her FMD), so the 1 Apr session
    owes her FMD."""
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    does = [await new_animal(client, headers, tag) for tag in tags]
    adults = [await new_animal(client, headers, tag) for tag in others]
    records = [
        await confirmed_pregnancy(farm_id, doe, buck, date(2025, 10, 7), date(2026, 3, 6))
        for doe in does
    ]
    source = await fmd_round(monkeypatch, farm_id, date(2026, 3, 1))
    rows = await rows_of(source)
    for doe in does:
        assert rows[(doe, FMD)].reason == "QUIET_PERIOD", rows
    assert set(adults) <= set(await round_target_ids(source))
    assert not {goat for goat, _programme in rows} & set(adults)
    for doe, record in zip(does, records, strict=True):
        await record_kidding(farm_id, doe, date(2026, 3, 5), record)
    for session in (date(2026, 3, 15), date(2026, 4, 1)):
        await sweep_on(monkeypatch, farm_id, session)
    assert set(does) <= await listed_for(farm_id, date(2026, 4, 1), FMD)
    return source, does, adults


# ---------------------------------------------------------------------------
# RI12's neighbours: an ending decision on the source list while an open owed
# list asks her (RI12 as revised in verification round 3)
# ---------------------------------------------------------------------------
async def test_r2_an_ending_exclusion_waits_only_while_an_open_owed_list_asks_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RI12's neighbours: does Q1 and Q2 are QUIET on a real 1 Mar 2026 FMD
    round R (kept open by goat O) and listed on the 1 Apr owed FMD round. On
    R, while that owed list asks them:

    * the owner's 'No dose owed' for Q1 is taken (200): the owed list no
      longer asks her FMD (its pen review leaves her out and its panel says
      which list's decision ended it) and owed_doses owes her nothing, while
      it still asks Q2;
    * 'Not eligible' for P, whom no owed list asks, is taken too (200).

    Q2's decision comes after the owner skips the owed list (a person's skip,
    the real skip route): 'Not eligible' on R, 200. All three doses end at
    their source (owed_doses owes none) and no later session lists Q1, Q2 or
    P; R stays open for O.

    Rewritten by the verification round 3 remediation: this test pinned
    repair 1's RI12 refusal (409 OWED_ROUND_LISTS_HER_DETAIL while an owed
    list asked her, 'record it on that list instead'), which round 3 found
    wrong: following it left the other list asking her (the September round)
    and, on a combined [ET, TT] owed list, ended her tetanus too. RI12 as
    revised takes the decision on whichever list it is recorded and ends
    that vaccine's ask on every other open list.

    matrix: HRDS-X-ENDING-AFTER-ISSUE, HRDS-X-EXCLUSION-KINDS
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    source, (first, second), (keeps_open, plain) = await quiet_on_a_march_round(
        client,
        monkeypatch,
        headers,
        farm_id,
        ["Q1-DECIDED", "Q2-SKIPPED"],
        others=("O-OPEN", "P-PLAIN"),
    )
    owed = await owed_round_of(farm_id, date(2026, 4, 1), [FMD])
    pin(monkeypatch, date(2026, 4, 2))
    assert {first, second} <= set(await fmd_pen_review_ids(client, headers, owed.id))
    no_dose = await exclude(
        client, headers, source, [first], "Owner: no dose owed", exclusion_kind="NO_DOSE_OWED"
    )
    assert no_dose.status_code == 200, no_dose.text
    assert await exclusion_kind_of(source, first) == "NO_DOSE_OWED"
    assert await exclusion_kind_of(owed.id, first) is None, "only the owed list's ask ends"
    review = await fmd_pen_review_ids(client, headers, owed.id)
    assert first not in review and second in review, review
    progress = await client.get(f"/api/health/rounds/{owed.id}", headers=headers)
    assert progress.status_code == 200, progress.text
    ended = {
        row["animal_id"]: [
            (item["component"], item["task_id"], item["exclusion_kind"])
            for item in row["ended_elsewhere"]
        ]
        for row in progress.json()["targets"]
    }
    assert ended[first] == [(FMD, source, "NO_DOSE_OWED")]
    assert ended[second] == []
    assert await status_of(owed.id) == "PENDING", "Q2 is still asked there"
    assert await fmd_owed(farm_id, [first, second]) == {second}
    alone = await exclude(
        client, headers, source, [plain], "Vet: not eligible", exclusion_kind="NOT_ELIGIBLE"
    )
    assert alone.status_code == 200, alone.text
    assert await exclusion_kind_of(source, plain) == "NOT_ELIGIBLE"
    skipped = await client.post(
        f"/api/tasks/{owed.id}/skip", json={"reason": "No FMD vaccine in stock"}, headers=headers
    )
    assert skipped.status_code == 200, skipped.text
    assert await status_of(owed.id) == "SKIPPED"
    after_skip = await exclude(
        client, headers, source, [second], "Vet: not eligible", exclusion_kind="NOT_ELIGIBLE"
    )
    assert after_skip.status_code == 200, after_skip.text
    assert await fmd_owed(farm_id, [first, second, plain, keeps_open]) == set()
    for session in (date(2026, 4, 15), date(2026, 5, 1)):
        await sweep_on(monkeypatch, farm_id, session)
        assert not (await listed_for(farm_id, session, FMD)) & {first, second, plain}, session
    assert await status_of(source) == "PENDING", "goat O still asks R"


# ---------------------------------------------------------------------------
# RI10's neighbour: a late dose the source list would not credit
# ---------------------------------------------------------------------------
async def test_r2_a_late_dose_the_source_list_would_not_credit_leaves_both_readers_asking(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RI10 (one settlement): doe Q is QUIET on a real 1 Mar 2026 FMD round
    and listed on the 1 Apr owed FMD round. On 2 Apr a camp slip of an FMD
    dose of 1 May 2025 (ten months before the round, outside the FMD round's
    six-month credit) is entered on a one-animal record: it settles nothing,
    so owed_doses still owes her and the owed round holds no coverage for her
    (it still asks her). Her dose given today, entered the same way, settles
    both: owed_doses owes nothing and the owed round's coverage points at
    that event (credit_open_rounds through the owed rule).

    matrix: HRDS-O-SETTLE-OPEN-OWED, HRDS-O-SETTLED
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    _source, (doe,), _adults = await quiet_on_a_march_round(
        client, monkeypatch, headers, farm_id, ["Q-OLD-SLIP"]
    )
    await age_animal_introduction(farm_id, date(2025, 1, 1))
    owed = await owed_round_of(farm_id, date(2026, 4, 1), [FMD])
    pin(monkeypatch, date(2026, 4, 2))

    def one_goat(on: date) -> dict[str, Any]:
        return {
            "scope": "animal",
            "animal_id": doe,
            "type": "VACCINE",
            "schedule_template_name": FMD,
            "disease_target": FMD,
            "date": on.isoformat(),
            "notes": "Camp slip",
        }

    old = await client.post(EVENTS, json=one_goat(date(2025, 5, 1)), headers=headers)
    assert old.status_code == 201, old.text
    assert old.json()[0]["deferral_reasons"] == []
    assert await fmd_owed(farm_id, [doe]) == {doe}
    assert await owed_coverage(owed.id, doe, FMD) is None
    assert await status_of(owed.id) == "PENDING"
    fresh = await client.post(EVENTS, json=one_goat(date(2026, 4, 2)), headers=headers)
    assert fresh.status_code == 201, fresh.text
    assert await fmd_owed(farm_id, [doe]) == set()
    assert await owed_coverage(owed.id, doe, FMD) == fresh.json()[0]["id"]
    assert await status_of(owed.id) == "DONE"


# ---------------------------------------------------------------------------
# I10 on the market hold: a voided withdrawal holds nothing
# ---------------------------------------------------------------------------
async def test_r2_a_voided_withdrawal_never_ends_a_market_hold_and_a_live_long_one_does(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off. Three males (born 1 Jul 2026,
    MALE_KIDS from 1 Oct 2026, complete kid courses, 24.0 kg on 20 Feb 2027)
    are left out of the real 1 Mar 2027 FMD round as market-ready (give_from
    30 Apr). On 10 Mar two of them get a treatment whose withdrawal runs to
    30 Jun (no sale possible within the 60-day hold: they leave the sale
    stream and are dosed now), and one of those records is voided the next
    day (entered on the wrong goat). The voided record holds nothing (I10,
    hfu-09): that male stays held like the untreated one, not listed on 15
    Mar, 1 Apr or 15 Apr and listed on 1 May; the live long withdrawal is
    listed at once, on 15 Mar.

    matrix: HRDS-O-MARKET-WITHDRAWAL
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    born = date(2026, 7, 1)
    males: dict[str, int] = {}
    for tag in ("WD-VOIDED", "WD-LIVE", "WD-NONE"):
        male = await new_animal(client, headers, tag, sex="M", born=born)
        await set_bucket(male, "MALE_KIDS", moved_on=date(2026, 10, 1))
        await kid_courses(farm_id, male, born)
        await weigh(farm_id, male, date(2027, 2, 20), 24.0)
        males[tag] = male
    source = await fmd_round(monkeypatch, farm_id, date(2027, 3, 1))
    rows = await rows_of(source)
    for male in males.values():
        assert rows[(male, FMD)].reason == "MARKET_READY_FMD"
        assert rows[(male, FMD)].give_from == date(2027, 4, 30)
    voided = await withdrawal_record(
        farm_id, males["WD-VOIDED"], date(2027, 3, 10), date(2027, 6, 30)
    )
    await withdrawal_record(farm_id, males["WD-LIVE"], date(2027, 3, 10), date(2027, 6, 30))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(HealthEvent)
            .where(HealthEvent.id == voided)
            .values(voided_at=datetime(2027, 3, 11, 9), void_reason="Entered on the wrong goat")
        )
        await db.commit()
    await sweep_on(monkeypatch, farm_id, date(2027, 3, 15))
    listed = await listed_for(farm_id, date(2027, 3, 15), FMD)
    assert males["WD-LIVE"] in listed, await owed_on(farm_id, date(2027, 3, 15))
    assert males["WD-VOIDED"] not in listed, "a voided record's withdrawal ended his hold"
    assert males["WD-NONE"] not in listed
    held = {males["WD-VOIDED"], males["WD-NONE"]}
    for session in (date(2027, 4, 1), date(2027, 4, 15)):
        await sweep_on(monkeypatch, farm_id, session)
        assert not (await listed_for(farm_id, session, FMD)) & held, session
    await sweep_on(monkeypatch, farm_id, date(2027, 5, 1))
    assert held <= await listed_for(farm_id, date(2027, 5, 1), FMD)


# ---------------------------------------------------------------------------
# Re-deferred on an open owed list: listed again once her reason ends
# ---------------------------------------------------------------------------
async def test_r2_a_goat_re_deferred_on_an_open_owed_list_is_listed_again_after_her_reason(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026 timeline, calendar, PPR and young-stock rounds off. Goats A, B and
    H are marked 'Not fit today' (ill) on a real 1 Sep 2026 FMD round and
    listed on the 15 Sep owed FMD round, which stays open: A is not dosed
    there. B, due to kid on 30 Sep, enters her quiet period on 17 Sep and H is
    put under a suspected-PPR hold on 16 Sep: the refresh re-defers both on
    the open owed list (QUIET_PERIOD, DISEASE_HOLD), so it no longer asks
    them. B kids on 30 Sep; H's hold is cleared on 1 Oct. On 15 Oct (1 Oct is
    a worm-check 1st: no owed FMD) a new owed FMD round lists B and H, never
    A, whom the open 15 Sep list still asks (I4: one list asks a goat). Once
    A is dosed on the 15 Sep list it closes, and the doses of B and H given
    on the new list leave nothing owed.

    matrix: HRDS-O-REDEFER, HRDS-S-HOLD-LIFECYCLE, HRDS-O-WORM-MONTH
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    asked = await new_animal(client, headers, "A-ASKED")
    late_quiet = await new_animal(client, headers, "B-QUIET")
    held = await new_animal(client, headers, "H-HELD")
    record = await confirmed_pregnancy(
        farm_id, late_quiet, buck, date(2026, 5, 3), date(2026, 9, 30)
    )
    source = await fmd_round(monkeypatch, farm_id, date(2026, 9, 1))
    marked = await client.post(
        MARKS,
        json={"task_id": source, "animal_ids": [asked, late_quiet, held], "signs": ["ILL"]},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    rows = await rows_of(source)
    assert {rows[(goat, FMD)].reason for goat in (asked, late_quiet, held)} == {"FITNESS"}
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 15))
    first_owed = await owed_round_of(farm_id, date(2026, 9, 15), [FMD])
    assert set(dict(first_owed.title_args or {})["animal_ids"]) == {asked, late_quiet, held}
    await hold_action(farm_id, held, "PLACED", date(2026, 9, 16), held=True)
    for day in (date(2026, 9, 16), date(2026, 9, 17)):
        await sweep_on(monkeypatch, farm_id, day)
    redeferred = await rows_of(first_owed.id)
    assert redeferred[(late_quiet, FMD)].reason == "QUIET_PERIOD"
    assert redeferred[(held, FMD)].reason == "DISEASE_HOLD"
    assert (asked, FMD) not in redeferred
    await record_kidding(farm_id, late_quiet, date(2026, 9, 30), record)
    await hold_action(farm_id, held, "CLEARED", date(2026, 10, 1), held=False)
    await sweep_on(monkeypatch, farm_id, date(2026, 10, 1))
    assert await listed_for(farm_id, date(2026, 10, 1), FMD) == set()
    await sweep_on(monkeypatch, farm_id, date(2026, 10, 15))
    second_owed = await owed_round_of(farm_id, date(2026, 10, 15), [FMD])
    assert set(dict(second_owed.title_args or {})["animal_ids"]) == {late_quiet, held}
    assert await status_of(first_owed.id) == "PENDING"
    saved = await client.post(
        EVENTS, json=pen_record(first_owed.id, [asked], date(2026, 10, 15)), headers=headers
    )
    assert saved.status_code == 201, saved.text
    assert await status_of(first_owed.id) == "DONE"
    both = await client.post(
        EVENTS,
        json=pen_record(second_owed.id, [late_quiet, held], date(2026, 10, 15)),
        headers=headers,
    )
    assert both.status_code == 201, both.text
    assert await fmd_owed(farm_id, [asked, late_quiet, held]) == set()
    await sweep_on(monkeypatch, farm_id, date(2026, 11, 1))
    assert await listed_for(farm_id, date(2026, 11, 1), FMD) == set()


# ---------------------------------------------------------------------------
# A goat's own killed-vaccine duty and the fitness classes (Q17 decision 6)
# ---------------------------------------------------------------------------
async def test_r2_an_eyelid_or_jaw_mark_never_stops_her_own_et_tt_duty_but_a_fever_does(
    client: httpx.AsyncClient,
) -> None:
    """Q17 decision 6, OD-18: a killed vaccine waits only for a fever or a sick
    goat. Two does bought in kid (gestation day 120, EKD - 30: no quiet
    period) have their own pre-kidding ET + TT duties (DUTY lists). Doe E is
    marked FAMACHA 4-5 and bottle jaw with no duty (the one-animal form): the
    deferral check finds nothing and her duty records with no answer needed
    (deferral_reasons []). Doe F is marked FEVER 40.2: the check answers
    FITNESS, the record is refused (409 VACCINE_DEFERRED, reasons
    ['FITNESS']) and is saved only with 'Vaccinated anyway' naming her.

    matrix: HRDS-R-ANIMAL-DUTY, HRDS-R-ANIMAL-DUTY-FEVER, HRDS-T-RULE-FITNESS
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    day = farm_today()
    _batch, (eyelid, fever) = await buy_batch(client, headers, day - timedelta(days=5), count=2)
    for doe in (eyelid, fever):
        await recorded(client, headers, doe, day - timedelta(days=120), day - timedelta(days=2))
    duties = {
        task.animal_id: task
        for task in await farm_tasks(farm_id)
        if task.animal_id in (eyelid, fever) and task.title_key == "pre_kidding_vaccine"
    }
    assert set(duties) == {eyelid, fever}
    assert all(task.due_date <= day for task in duties.values()), [
        task.due_date for task in duties.values()
    ]
    for doe, body in (
        (eyelid, {"signs": ["FAMACHA_4_5", "BOTTLE_JAW"]}),
        (fever, {"signs": ["FEVER"], "temperature_c": 40.2}),
    ):
        marked = await client.post(MARKS, json={"animal_ids": [doe], **body}, headers=headers)
        assert marked.status_code == 200, marked.text
        assert marked.json()["deferred"] == []

    def duty_record(doe: int, **extra: object) -> dict[str, Any]:
        return {
            "scope": "animal",
            "animal_id": doe,
            "type": "VACCINE",
            "disease_target": "ET + TT",
            "task_id": duties[doe].id,
            "date": day.isoformat(),
            **extra,
        }

    async def checked(doe: int) -> list[str]:
        answer = await client.post(
            CHECK,
            json={
                "animal_id": doe,
                "type": "VACCINE",
                "task_id": duties[doe].id,
                "date": day.isoformat(),
            },
            headers=headers,
        )
        assert answer.status_code == 200, answer.text
        assert answer.json()["applies"] is True
        return [item["reason"] for item in answer.json()["deferrals"]]

    assert await checked(eyelid) == []
    fever_reasons = await checked(fever)
    assert fever_reasons and set(fever_reasons) == {"FITNESS"}, fever_reasons
    saved = await client.post(EVENTS, json=duty_record(eyelid), headers=headers)
    assert saved.status_code == 201, saved.text
    assert saved.json()[0]["deferral_reasons"] == []
    refused = await client.post(EVENTS, json=duty_record(fever), headers=headers)
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "VACCINE_DEFERRED"
    assert refused.json()["params"]["reasons"] == ["FITNESS"]
    given = await client.post(
        EVENTS, json=duty_record(fever, vaccine_deferral_given_ids=[fever]), headers=headers
    )
    assert given.status_code == 201, given.text
    assert given.json()[0]["deferral_reasons"] == ["FITNESS"]
    for doe in (eyelid, fever):
        assert await status_of(duties[doe].id) == "DONE"


# ---------------------------------------------------------------------------
# A Bakrid re-deferral on an owed list brings the goat to the catch-up day
# ---------------------------------------------------------------------------
async def test_r2_a_lot_male_held_for_bakrid_on_an_owed_list_comes_back_on_the_catch_up_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CAL-BAKRID (2027: Bakrid 17 May): lot male L (16 months on Bakrid, 30
    kg, MALE_KIDS) is dosed nothing on the real 1 Mar 2027 FMD round: he is
    marked FEVER there (a FITNESS row, owed from 15 Mar). The 15 Mar owed FMD
    round lists him, but he is not dosed and on 18 Mar the lot's FMD hold
    opens: the refresh re-defers him on that owed list (BAKRID_FMD, owed on
    the catch-up day, 24 May). No session before Bakrid lists him (I15); the
    24 May catch-up round, keyed 24 May with the festival, does: his chain's
    Bakrid row (on the owed list) marks the catch-up, and an unsold lot male
    market-ready for months is dosed FMD there (R10, R11).

    matrix: HRDS-O-BAKRID-CATCHUP, HRDS-O-REDEFER, HRDS-T-RULE-BAKRID
    """
    no_other_herd_rounds(monkeypatch)
    bakrid_calendar_on(monkeypatch)
    assert _market.BAKRID_DATES_BY_YEAR[2027] == ((5, 17),)
    headers, farm_id = await farm_since(client)
    born = date(2026, 1, 1)
    lot = await new_animal(client, headers, "LOT-L", sex="M", born=born)
    await set_bucket(lot, "MALE_KIDS", moved_on=date(2026, 4, 1))
    await kid_courses(farm_id, lot, born)
    await weigh(farm_id, lot, date(2027, 1, 10), 30.0)
    source = await fmd_round(monkeypatch, farm_id, date(2027, 3, 1))
    assert (lot, FMD) not in await rows_of(source), "the lot's last FMD day: asked"
    marked = await client.post(
        MARKS,
        json={"task_id": source, "animal_ids": [lot], "signs": ["FEVER"], "temperature_c": 40.5},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    assert (await rows_of(source))[(lot, FMD)].reason == "FITNESS"
    await sweep_on(monkeypatch, farm_id, date(2027, 3, 15))
    first_owed = await owed_round_of(farm_id, date(2027, 3, 15), [FMD])
    assert dict(first_owed.title_args or {})["animal_ids"] == [lot]
    await sweep_on(monkeypatch, farm_id, date(2027, 3, 18))
    redeferred = (await rows_of(first_owed.id))[(lot, FMD)]
    assert redeferred.reason == "BAKRID_FMD"
    assert redeferred.give_from == date(2027, 5, 24)
    for session in (date(2027, 4, 1), date(2027, 4, 15), date(2027, 5, 1), date(2027, 5, 15)):
        await sweep_on(monkeypatch, farm_id, session)
        assert lot not in await listed_for(farm_id, session, FMD), session
    await sweep_on(monkeypatch, farm_id, date(2027, 5, 24))
    catch_up = await owed_round_of(farm_id, date(2027, 5, 24), [FMD])
    assert dict(catch_up.title_args or {})["animal_ids"] == [lot]
    assert dict(catch_up.title_args or {}).get("festival") == "2027-05-17"
    assert catch_up.due_date == date(2027, 5, 24)


# ---------------------------------------------------------------------------
# A person's skip of the source list, through the real skip route
# ---------------------------------------------------------------------------
async def test_r2_the_owners_skip_of_the_source_round_owes_none_of_its_deferred_doses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R12 (a person's skip owes nothing), through POST /api/tasks/{id}/skip
    rather than a stored status: doe Q is QUIET on a real 1 Mar 2026 FMD
    round R and kids on 5 Mar; on 2 Mar the owner skips R (the herd skips
    that dose). Owed_doses owes her nothing, and the 15 Mar and 1 Apr
    sessions issue no owed FMD round for her (nor for goat O, whom R asked).

    matrix: HRDS-O-SKIPPED-SOURCE
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    buck = await new_animal(client, headers, "BUCK", sex="M", born=date(2023, 1, 1))
    doe = await new_animal(client, headers, "Q-SKIPPED-SOURCE")
    other = await new_animal(client, headers, "O-ASKED")
    record = await confirmed_pregnancy(farm_id, doe, buck, date(2025, 10, 7), date(2026, 3, 6))
    source = await fmd_round(monkeypatch, farm_id, date(2026, 3, 1))
    assert (await rows_of(source))[(doe, FMD)].reason == "QUIET_PERIOD"
    assert await fmd_owed(farm_id, [doe, other]) == {doe}
    await record_kidding(farm_id, doe, date(2026, 3, 5), record)
    pin(monkeypatch, date(2026, 3, 2))
    skipped = await client.post(
        f"/api/tasks/{source}/skip", json={"reason": "No FMD vaccine this month"}, headers=headers
    )
    assert skipped.status_code == 200, skipped.text
    async with get_sessionmaker()() as db:
        task = await db.get(Task, source)
        assert task is not None
        assert (task.status, task.skipped_by_id is not None) == ("SKIPPED", True)
    assert await fmd_owed(farm_id, [doe, other]) == set()
    for session in (date(2026, 3, 15), date(2026, 4, 1)):
        await sweep_on(monkeypatch, farm_id, session)
        assert not (await listed_for(farm_id, session, FMD)) & {doe, other}, session


# ---------------------------------------------------------------------------
# The approved crew procedures P2 and P4, as written in the field guide
# ---------------------------------------------------------------------------
def _guide_section(text: str, heading: str) -> str:
    """One '## heading' section of docs/field-workflows.md, whitespace folded."""
    start = text.index(f"\n## {heading}\n")
    end = text.find("\n## ", start + 1)
    return " ".join(text[start : end if end != -1 else len(text)].split())


def test_r2_the_owed_list_and_quarantine_procedures_carry_the_approved_crew_lines() -> None:
    """The approved plan's crew procedures, written once in the field guide
    (D14, R16): P2 'Working an Owed doses list' tells the crew that a goat
    owing PPR and goat pox gets both in one handling, on opposite sides of
    the neck (plan interaction 44), that a whole list is put off by leaving
    it open, what a skip does (the owner decision on skips: a person's skip
    of a vaccine round owes none of the doses it left out; a skipped owed
    list keeps them owed), and that a goat in the quarantine pen is worked
    last with that pen's own boots and tools; P4 (quarantine dose days)
    repeats the quarantine-pen-last line. The key phrases must be there.

    matrix: HRDS-D2
    """
    text = (BACKEND_DIR.parent / "docs" / "field-workflows.md").read_text()
    owed = _guide_section(text, "Working an Owed doses list")
    quarantine = _guide_section(text, "A pregnant doe in quarantine")
    # herd-vaccines-01-cadence re-baseline (pa-23 part 1): the handling of
    # PPR and goat pox in one handling, on opposite sides of the neck, has one
    # wording, in 'Before you vaccinate' step 5; P2 points to its steps 2 to 7.
    missing = [
        phrase
        for phrase in ("steps 2 to 7", "leave it open", "own boots and tools")
        if phrase not in owed
    ]
    if "skip" not in owed.lower():
        missing.append("what a skip does (P2 step 4)")
    if "own boots and tools" not in quarantine:
        missing.append("P4: the quarantine pen is worked last, with its own boots and tools")
    assert not missing, f"approved crew lines missing from the field guide: {missing}"


# ===========================================================================
# Verification round 3 (independent tester): the round-2 repair's waivers
# and skips, and RI12's redirect where I4's overlap stands
# ===========================================================================
# An exclusion is dated the farm-local day it is recorded (the wall clock, as
# on the farm), so these timelines run before the farm's real today for the
# lists a decision ends, and after it for a list that must owe again.
async def fmd_pen_review_ids(
    client: httpx.AsyncClient, headers: Headers, task_id: int
) -> list[int]:
    """The goats a herd round's FOUNDATION pen review asks for FMD now."""
    resp = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": FMD,
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return [int(item) for item in resp.json()["target_animal_ids"]]


@pytest.mark.parametrize("recorded_on", ["september", "owed"])
async def test_r3_a_vet_sent_from_a_herd_round_to_the_owed_list_leaves_no_fmd_list_asking_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, recorded_on: str
) -> None:
    """RI12 where I4's overlap stands. Doe D, marked FEVER on the 1 Aug 2026
    FMD round, is listed on the 15 Aug owed FMD round; that list is still
    open when the 1 Sep FMD round is snapshotted, which lists her too (each
    review marks the other). On 2 Sep the vet decides D is not eligible for
    FMD and records it on one of the two lists: the September round, the
    farm's main list, or the owed list.

    Expected: wherever her decision is recorded, no open FMD list asks her,
    so the crew never doses a goat the vet ruled out. The decision is taken
    (200) and owed_doses owes her nothing; the owed list, whose only goat she
    was, closes DONE; the September round's pen review does not list her,
    and a pen record with the set read before the decision is refused (409).

    Changed by the verification round 3 remediation, with this test's own
    finding: repair 1's RI12 refused the decision on the September round
    (409 OWED_ROUND_LISTS_HER_DETAIL, 'leave her out on that list instead')
    and, once the vet followed it, left the September round asking her (the
    crew dosed her). RI12 as revised takes the decision on whichever list it
    is recorded, so the refusal step is gone and both lists are tried; the
    expectation above is the test's own, unchanged.

    matrix: HRDS-X-DECISION-HERD-TO-OWED, HRDS-X-DECISION-OWED-TO-HERD, HRDS-X-DECISION-STALE-REVIEW
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await new_animal(client, headers, "DOE-RULED-OUT")
    adult = await new_animal(client, headers, "ADULT-A")
    await age_farm_creation(farm_id, date(2026, 7, 20))
    await age_animal_introduction(farm_id, date(2026, 7, 20))
    pin(monkeypatch, date(2026, 8, 1))
    august = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title=FMD_TITLE,
        snapshot_day=date(2026, 8, 1),
        title_args={"year": 2026, "month": "August", "due_date": "2026-08-01"},
    )
    marked = await client.post(
        MARKS,
        json={"task_id": august, "animal_ids": [doe], "signs": ["FEVER"], "temperature_c": 40.5},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    dosed = await client.post(
        EVENTS, json=pen_record(august, [adult], date(2026, 8, 1)), headers=headers
    )
    assert dosed.status_code == 201, dosed.text
    await sweep_on(monkeypatch, farm_id, date(2026, 8, 15))
    owed = await owed_round_of(farm_id, date(2026, 8, 15), [FMD])
    assert dict(owed.title_args or {})["animal_ids"] == [doe]
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 1))
    september = await latest_round(farm_id, FMD_KEY)
    assert september.id != august
    read_before = await fmd_pen_review_ids(client, headers, september.id)
    assert doe in read_before, "I4: both lists ask"
    assert doe in await fmd_pen_review_ids(client, headers, owed.id)
    pin(monkeypatch, date(2026, 9, 2))
    decided_on = september.id if recorded_on == "september" else owed.id
    decided = await exclude(
        client,
        headers,
        decided_on,
        [doe],
        "Vet: not eligible for FMD (reaction last year)",
        exclusion_kind="NOT_ELIGIBLE",
    )
    assert decided.status_code == 200, decided.text
    assert await exclusion_kind_of(decided_on, doe) == "NOT_ELIGIBLE"
    other_list = owed.id if recorded_on == "september" else september.id
    assert await exclusion_kind_of(other_list, doe) is None, "the other list's ask ends, no row"
    assert await fmd_owed(farm_id, [doe]) == set()
    assert await status_of(owed.id) == "DONE", "she was the owed list's only goat"
    assert await status_of(september.id) == "PENDING", "the adult is still asked"
    still_asked = await fmd_pen_review_ids(client, headers, september.id)
    assert doe not in still_asked, (
        f"the vet's 'Not eligible', recorded on the {recorded_on} list, leaves the September "
        f"FMD round asking the doe: its pen review lists her {still_asked} and the crew "
        "doses her"
    )
    stale = await client.post(
        EVENTS, json=pen_record(september.id, read_before, date(2026, 9, 2)), headers=headers
    )
    assert stale.status_code == 409, stale.text
    if recorded_on == "owed":
        assert stale.json()["detail"] == ROUND_DECISION_ENDED_DETAIL
        progress = await client.get(f"/api/health/rounds/{september.id}", headers=headers)
        assert progress.status_code == 200, progress.text
        (row,) = [item for item in progress.json()["targets"] if item["animal_id"] == doe]
        assert [
            (item["component"], item["task_id"], item["exclusion_kind"])
            for item in row["ended_elsewhere"]
        ] == [(FMD, owed.id, "NOT_ELIGIBLE")]
        assert row["exclusion_reason"] is None
    async with get_sessionmaker()() as db:
        assert (
            await db.execute(
                select(func.count())
                .select_from(HealthEvent)
                .where(HealthEvent.animal_id == doe, HealthEvent.type == "VACCINE")
            )
        ).scalar_one() == 0, "nobody dosed her"


async def test_r3_not_eligible_for_fmd_ends_only_her_owed_fmd_and_a_later_list_owes_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round-2 waiver is about the goat and the round's vaccines only
    (R12, R26). Calendar, PPR and young-stock rounds off. Doe Q is marked
    FEVER on an owner's [FMD, PPR] round on 1 Sep 2026: FITNESS rows for
    both, owed from 15 Sep. On 5 Sep, before any owed list asks her, the vet
    leaves her out of an FMD-only round as 'Not eligible' (200). Her owed FMD
    ends there; her owed PPR, which that round never asked, stands: owed_doses
    owes PPR only, and the 15 Sep session lists her for PPR and not for FMD.
    A list that leaves her out after the decision owes its own dose again,
    through a real snapshot: an FMD round three days after the farm's real
    today (the decision's day), on which she is marked FEVER, anchors a fresh
    owed FMD dose, and the first FMD session 14 days on lists her.
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    doe = await new_animal(client, headers, "Q-TWO-VACCINES")
    other = await new_animal(client, headers, "O-ASKED")
    both = await declared_round(
        farm_id, [FMD, PPR], date(2026, 9, 1), [doe, other], title="Owner's FMD + PPR round"
    )
    pin(monkeypatch, date(2026, 9, 1))
    marked = await client.post(
        MARKS,
        json={"task_id": both, "animal_ids": [doe], "signs": ["FEVER"], "temperature_c": 40.6},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    rows = await rows_of(both)
    assert {
        programme: (row.reason, row.give_from)
        for (goat, programme), row in rows.items()
        if goat == doe
    } == {FMD: ("FITNESS", date(2026, 9, 15)), PPR: ("FITNESS", date(2026, 9, 15))}
    fmd_only = await declared_round(
        farm_id, [FMD], date(2026, 9, 5), [doe, other], title="Vet's FMD round"
    )
    pin(monkeypatch, date(2026, 9, 5))
    decided = await exclude(
        client, headers, fmd_only, [doe], "Vet: no FMD for her", exclusion_kind="NOT_ELIGIBLE"
    )
    assert decided.status_code == 200, decided.text
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[doe, other])
    assert set(owed) == {(doe, PPR)}, owed
    assert owed[(doe, PPR)].anchor_task_id == both
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 15))
    assert doe in await listed_for(farm_id, date(2026, 9, 15), PPR)
    assert doe not in await listed_for(farm_id, date(2026, 9, 15), FMD)
    # The later list is dated after the decision, which is dated the farm's
    # real day: counted from it, so the test holds on any run date.
    later = farm_today() + timedelta(days=3)
    relisted = await fmd_round(monkeypatch, farm_id, later)
    assert doe in await round_target_ids(relisted)
    again = await client.post(
        MARKS,
        json={
            "task_id": relisted,
            "animal_ids": [doe],
            "signs": ["FEVER"],
            "temperature_c": 40.4,
        },
        headers=headers,
    )
    assert again.status_code == 200, again.text
    row = (await rows_of(relisted))[(doe, FMD)]
    assert (row.reason, row.deferred_on, row.give_from) == (
        "FITNESS",
        later,
        later + timedelta(days=14),
    )
    async with get_sessionmaker()() as db:
        owed_again = await owed_doses(db, farm_id, animal_ids=[doe], programmes=[FMD])
    assert owed_again[(doe, FMD)].anchor_task_id == relisted
    session = first_fmd_session_on_or_after(later + timedelta(days=14))
    await sweep_on(monkeypatch, farm_id, session)
    assert doe in await listed_for(farm_id, session, FMD), session


def first_fmd_session_on_or_after(day: date) -> date:
    """The first 1st or 15th on or after ``day`` an owed FMD round may be
    issued (R27: never the 1st of a worm-check month)."""
    while not (day.day == 15 or (day.day == 1 and day.month not in WORM_CHECK_MONTHS)):
        day += timedelta(days=1)
    return day


async def test_r3_a_persons_skip_of_every_list_that_left_her_out_owes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round-2 skip decision's boundary (R12): a person's skip ends only
    the doses that list left out, so an earlier live list's dose stands; once
    the owner has skipped every list that left her out, nothing is owed.
    Calendar, PPR and young-stock rounds off. Doe Q is marked FEVER on a real
    1 Sep 2026 FMD round R0 (owed from 15 Sep) and again on an owner's FMD
    round R1 on 10 Sep (owed from 24 Sep): R1 is her anchor. The owner skips
    R1: owed_doses falls back to R0. The owner then skips R0 too: nothing is
    owed, and no session lists her (15 Sep: her 10 Sep mark still holds her;
    1 Oct: a worm-check 1st; 15 Oct and 1 Nov: nothing owed). A list the
    system skipped (health-09) is the other boundary, pinned elsewhere.
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    doe = await new_animal(client, headers, "Q-SKIPPED-TWICE")
    other = await new_animal(client, headers, "O-ASKED")
    first = await fmd_round(monkeypatch, farm_id, date(2026, 9, 1))
    second = await declared_round(
        farm_id, [FMD], date(2026, 9, 10), [doe, other], title="Owner's FMD round"
    )
    for task_id, day, temperature in (
        (first, date(2026, 9, 1), 40.5),
        (second, date(2026, 9, 10), 40.3),
    ):
        pin(monkeypatch, day)
        marked = await client.post(
            MARKS,
            json={
                "task_id": task_id,
                "animal_ids": [doe],
                "signs": ["FEVER"],
                "temperature_c": temperature,
            },
            headers=headers,
        )
        assert marked.status_code == 200, marked.text
    assert (await rows_of(second))[(doe, FMD)].give_from == date(2026, 9, 24)
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[doe], programmes=[FMD])
    assert owed[(doe, FMD)].anchor_task_id == second
    pin(monkeypatch, date(2026, 9, 12))
    for task_id, expected_anchor in ((second, first), (first, None)):
        skipped = await client.post(
            f"/api/tasks/{task_id}/skip",
            json={"reason": "No FMD vaccine in stock"},
            headers=headers,
        )
        assert skipped.status_code == 200, skipped.text
        async with get_sessionmaker()() as db:
            owed = await owed_doses(db, farm_id, animal_ids=[doe, other], programmes=[FMD])
        if expected_anchor is None:
            assert owed == {}, owed
        else:
            assert set(owed) == {(doe, FMD)}
            assert owed[(doe, FMD)].anchor_task_id == expected_anchor
    for session in (date(2026, 9, 15), date(2026, 10, 1), date(2026, 10, 15), date(2026, 11, 1)):
        await sweep_on(monkeypatch, farm_id, session)
        assert doe not in await listed_for(farm_id, session, FMD), session


async def test_r3_no_dose_owed_for_et_sent_to_a_combined_owed_list_never_ends_her_tetanus(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RI12 and a combined [ET, TT] owed list. Calendar, PPR and young-stock
    rounds off. Doe Q owes ET and tetanus: she is marked FEVER on 1 Sep 2026
    on a list giving both (a stand-in for a batch's day-20 ET + Tetanus duty,
    the farm's real source of an [ET, TT] owed group), so the 15 Sep session
    lists her on one owed [ET, TT] round (the combined vial). An ET list (a
    stand-in for the May ET + HS round) snapshotted on 16 Sep asks her too.
    On 17 Sep the owner records on that ET list that she owes no ET dose (an
    AHD camp gave ET; the slip is lost).

    Expected: the owner's decision was about ET; nobody gave her tetanus and
    nobody ruled it out, so her tetanus dose stays owed (the approved plan
    rejected carrying a whole-animal exclusion onto a combined [ET, TT] owed
    round for exactly this reason). owed_doses must still owe her TT, and
    the combined owed round must keep asking her for it: its tetanus review
    lists her, its combined-vial review does not (she must get no ET), its
    panel says which list's decision ended her ET there, and a tetanus
    record closes it.

    Changed by the verification round 3 remediation, with this test's own
    finding: repair 1's RI12 refused the decision on the ET list (409
    OWED_ROUND_LISTS_HER_DETAIL) and sent the owner to the combined owed
    list, where a whole-animal exclusion ended her tetanus too. RI12 as
    revised takes it on the ET list and ends only her ET, there and on every
    other open list; the refusal step is gone, the expectation is the
    test's own.

    matrix: HRDS-X-DECISION-COMBINED-KEEPS-TT
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    doe = await new_animal(client, headers, "Q-ET-TT")
    other = await new_animal(client, headers, "O-ASKED")
    source = await declared_round(
        farm_id, [ET, TT], date(2026, 9, 1), [doe, other], title="ET + Tetanus list"
    )
    pin(monkeypatch, date(2026, 9, 1))
    marked = await client.post(
        MARKS,
        json={"task_id": source, "animal_ids": [doe], "signs": ["FEVER"], "temperature_c": 40.5},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    rows = await rows_of(source)
    assert {programme for goat, programme in rows if goat == doe} == {ET, TT}
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 15))
    combined = await owed_round_of(farm_id, date(2026, 9, 15), [ET, TT])
    assert dict(combined.title_args or {})["animal_ids"] == [doe]
    et_list = await declared_round(
        farm_id, [ET], date(2026, 9, 16), [doe, other], title="Owner's ET round"
    )
    pin(monkeypatch, date(2026, 9, 17))
    decided = await exclude(
        client,
        headers,
        et_list,
        [doe],
        "AHD camp gave ET on 10 Sep; slip lost",
        exclusion_kind="NO_DOSE_OWED",
    )
    assert decided.status_code == 200, decided.text
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[doe], programmes=[ET, TT])
    assert (doe, TT) in owed, (
        "the owner's 'No dose owed' for ET, recorded on the ET list, also ended the doe's "
        f"tetanus dose: owed_doses owes {sorted(owed)}"
    )
    assert (doe, ET) not in owed, sorted(owed)
    assert await exclusion_kind_of(combined.id, doe) is None
    assert await status_of(combined.id) == "PENDING", "her tetanus is still asked there"

    async def review(component: str) -> list[int]:
        """The goats the combined owed round's pen review lists for
        ``component`` (a pen with nobody left to dose answers 400, as when
        every goat is covered or excluded)."""
        resp = await client.post(
            PREVIEW,
            json={
                "scope": "bucket",
                "bucket": "FOUNDATION",
                "task_id": combined.id,
                "round_component": component,
            },
            headers=headers,
        )
        if resp.status_code == 400:
            assert resp.json()["detail"] == "No active animals match the given scope", resp.text
            return []
        assert resp.status_code == 200, resp.text
        return [int(item) for item in resp.json()["target_animal_ids"]]

    assert await review(TT) == [doe]
    assert await review(f"{ET} + {TT}") == []
    assert await review(ET) == []
    progress = await client.get(f"/api/health/rounds/{combined.id}", headers=headers)
    assert progress.status_code == 200, progress.text
    (row,) = progress.json()["targets"]
    assert [
        (item["component"], item["task_id"], item["exclusion_kind"])
        for item in row["ended_elsewhere"]
    ] == [(ET, et_list, "NO_DOSE_OWED")]
    assert progress.json()["remaining_units"] == 1
    tetanus = await client.post(
        EVENTS,
        json=pen_record(
            combined.id,
            [doe],
            date(2026, 9, 17),
            disease_target=TT,
            schedule_template_name=TT,
            product_name="Tetanus toxoid",
        ),
        headers=headers,
    )
    assert tetanus.status_code == 201, tetanus.text
    assert await status_of(combined.id) == "DONE"
    async with get_sessionmaker()() as db:
        assert await owed_doses(db, farm_id, animal_ids=[doe], programmes=[ET, TT]) == {}


# ===========================================================================
# Verification round 4 (independent tester): the round-3 repair's neighbours
# ===========================================================================
# A decision's carry-over (ended_by_decision_clause) compares the moment a
# list took the goat in with the moment the decision was recorded, and the
# owed rule's waiver compares farm days. A decision recorded on an earlier
# farm day than today is written directly with its own time (the route
# stamps the wall clock), on lists whose snapshot took the goats in before it.
MALE_PEN = "MALE_KIDS"


async def declared_round_taken_in(
    farm_id: int,
    components: list[str],
    due: date,
    animal_ids: list[int],
    *,
    taken_in: datetime,
    title: str,
) -> int:
    """An owner-declared VACCINE herd round whose snapshot took these goats in
    at ``taken_in`` (naive UTC, as every stored time)."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            title_key="deferral_test_round",
            title_args={"due_date": due.isoformat()},
            due_date=due,
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        db.add(HealthRound(farm_id=farm_id, task_id=task.id, required_components=components))
        await db.flush()
        for animal_id in animal_ids:
            db.add(
                HealthRoundTarget(
                    farm_id=farm_id, task_id=task.id, animal_id=animal_id, added_at=taken_in
                )
            )
        await db.commit()
        return task.id


async def decision_recorded_at(
    farm_id: int, task_id: int, animal_id: int, kind: str, reason: str, at: datetime
) -> None:
    """A person's ending decision on a round, recorded by the owner at ``at``
    (what POST /rounds/{id}/exclusions stores, on an earlier farm day)."""
    async with get_sessionmaker()() as db:
        farm_row = await db.get(Farm, farm_id)
        assert farm_row is not None
        db.add(
            HealthRoundExclusion(
                farm_id=farm_id,
                task_id=task_id,
                animal_id=animal_id,
                reason=reason,
                recorded_by_id=farm_row.owner_id,
                recorded_at=at,
                exclusion_kind=kind,
            )
        )
        await db.commit()


async def male_pen_review_ids(
    client: httpx.AsyncClient, headers: Headers, task_id: int, component: str
) -> list[int]:
    """The goats a round's male kids' pen review lists for ``component`` now
    (a pen with nobody left to dose answers 400)."""
    resp = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": MALE_PEN,
            "task_id": task_id,
            "round_component": component,
        },
        headers=headers,
    )
    if resp.status_code == 400:
        assert resp.json()["detail"] == "No active animals match the given scope", resp.text
        return []
    assert resp.status_code == 200, resp.text
    return [int(item) for item in resp.json()["target_animal_ids"]]


async def test_r4_a_not_found_exclusion_on_a_list_a_decision_ended_never_owes_the_dose_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RI12 as revised in round 3, against R26's OTHER exclusion. Calendar,
    PPR and young-stock rounds off. Adult males D and O (male kids' pen, no
    weight: no pregnancy, sale or Bakrid rule touches their FMD) are listed
    by two FMD rounds whose snapshots took them in three days ago: the herd's
    round H and the vet's list V. Two farm days ago the vet recorded on V
    that D is not eligible for FMD (a reaction last season). That decision
    ended H's FMD ask of D: H's pen review leaves him out and owed_doses owes
    him nothing (the round-2 waiver).

    Today the crew, working H from the list they read before the decision,
    leave D out of H as 'not found' (an OTHER exclusion, the default kind).
    H no longer asked D for FMD when they did (its panel said so), so that
    exclusion owes nothing, exactly as the refresh and a fitness mark write
    no row on an ask a decision ended (the round-3 remediation: 'a row would
    owe the dose again'). Expected: owed_doses still owes D nothing, and the
    next FMD session lists him nowhere, so the crew never doses a goat the vet
    ruled out. O, still asked by H, is untouched.

    matrix: HRDS-X-DECISION-OTHER-EXCLUSION
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    decided = await new_animal(client, headers, "D-RULED-OUT", sex="M")
    other = await new_animal(client, headers, "O-STILL-ASKED", sex="M")
    day = farm_today()
    taken_in = utcnow() - timedelta(days=3)
    herd = await declared_round_taken_in(
        farm_id,
        [FMD],
        day - timedelta(days=3),
        [decided, other],
        taken_in=taken_in,
        title="Herd FMD round",
    )
    vets = await declared_round_taken_in(
        farm_id,
        [FMD],
        day - timedelta(days=3),
        [decided, other],
        taken_in=taken_in,
        title="Vet's FMD list",
    )
    await decision_recorded_at(
        farm_id,
        vets,
        decided,
        "NOT_ELIGIBLE",
        "Vet: no FMD for him (a reaction last season)",
        utcnow() - timedelta(days=2),
    )
    assert await male_pen_review_ids(client, headers, herd, FMD) == [other]
    assert await fmd_owed(farm_id, [decided, other]) == set()
    progress = await client.get(f"/api/health/rounds/{herd}", headers=headers)
    assert progress.status_code == 200, progress.text
    (row,) = [item for item in progress.json()["targets"] if item["animal_id"] == decided]
    assert [(item["component"], item["task_id"]) for item in row["ended_elsewhere"]] == [
        (FMD, vets)
    ]
    not_found = await exclude(client, headers, herd, [decided], "Not found in the pen")
    assert not_found.status_code == 200, not_found.text
    assert await exclusion_kind_of(herd, decided) == "OTHER"
    assert await fmd_owed(farm_id, [decided]) == set(), (
        "a 'not found' exclusion on the herd round, whose FMD ask of D the vet's 'Not "
        "eligible' had already ended, makes D's FMD owed again"
    )
    session = first_fmd_session_on_or_after(day + timedelta(days=1))
    await sweep_on(monkeypatch, farm_id, session)
    assert decided not in await listed_for(farm_id, session, FMD), (
        f"the {session} owed FMD round lists D, whom the vet ruled not eligible"
    )


async def test_r4_a_mark_on_a_list_a_decision_ended_writes_no_row_there_and_owes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round-3 remediation's own rule on its task-linked path (its tests
    cover a task-less mark through the refresh): calendar, PPR and
    young-stock rounds off. As above, the vet's 'Not eligible' for D, two farm
    days ago on V, ended H's FMD ask of him. Today the crew mark D FEVER at
    40.6 on H itself. The mark is stored (it still defers him on every list
    for 14 days), but H holds no FMD row for him: a row dated today, after
    the decision, would owe him the dose the vet ended. owed_doses owes him
    nothing; O is still asked on H.
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    decided = await new_animal(client, headers, "D-RULED-OUT", sex="M")
    other = await new_animal(client, headers, "O-STILL-ASKED", sex="M")
    day = farm_today()
    taken_in = utcnow() - timedelta(days=3)
    herd, vets = [
        await declared_round_taken_in(
            farm_id,
            [FMD],
            day - timedelta(days=3),
            [decided, other],
            taken_in=taken_in,
            title=title,
        )
        for title in ("Herd FMD round", "Vet's FMD list")
    ]
    await decision_recorded_at(
        farm_id,
        vets,
        decided,
        "NOT_ELIGIBLE",
        "Vet: no FMD for him (a reaction last season)",
        utcnow() - timedelta(days=2),
    )
    marked = await client.post(
        MARKS,
        json={"task_id": herd, "animal_ids": [decided], "signs": ["FEVER"], "temperature_c": 40.6},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    assert [mark.signs for mark in await marks_stored(decided)] == [["FEVER"]]
    assert (decided, FMD) not in await rows_of(herd), "a row would owe the dose the vet ended"
    assert await fmd_owed(farm_id, [decided, other]) == set()
    assert await male_pen_review_ids(client, headers, herd, FMD) == [other]
    assert await status_of(herd) == "PENDING", "O is still asked"


async def marks_stored(animal_id: int) -> list[VaccineFitnessMark]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(VaccineFitnessMark)
                    .where(VaccineFitnessMark.animal_id == animal_id)
                    .order_by(VaccineFitnessMark.id)
                )
            ).scalars()
        )


async def test_r4_a_decision_on_another_list_ends_one_vaccine_of_a_kids_round_and_never_the_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RI12 on a young-stock list. Young-stock rounds on (calendar and PPR
    rounds off). The 1 Nov 2026 kids' 4-month round (FMD, PPR, Goat Pox)
    lists male kids K and T (born 1 Jul 2026, ET course complete). The vet's
    own FMD list, declared that day, lists them too; on it the vet records
    that K is not eligible for FMD this month. The kids' round stops asking K
    for FMD only: its FMD review leaves him out, its PPR and Goat Pox reviews
    still list him, and its panel names the vet's list for FMD. The decision
    is about that day's lists, never the kid's course: the 1 Dec kids' round
    takes K in again and asks him for FMD (a list that takes him in after the
    decision asks again), so his first FMD dose is not lost.
    """
    no_other_herd_rounds(monkeypatch, keep=("_ensure_young_stock_rounds",))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    born = date(2026, 7, 1)
    kid = await new_animal(client, headers, "KID-K", sex="M", born=born)
    twin = await new_animal(client, headers, "KID-T", sex="M", born=born)
    await new_animal(client, headers, "ADULT")
    await age_farm_creation(farm_id, date(2026, 10, 20))
    await age_animal_introduction(farm_id, date(2026, 10, 20))
    # dated-repeats-and-young-stock-guards re-baseline: the ET course's second
    # dose carries the vet's yearly date. Without it these meat males'
    # farm-protocol ET repeat is due 1 December (3 months on, register
    # KNOWN-GAP), December's booster-and-repeat round asks it, and a kid
    # listed for ET in a month gets its FMD the next month (Q6), so the
    # December round would rightly not ask K's FMD.
    for goat in (kid, twin):
        await seed_dose(farm_id, goat, ET, born + timedelta(days=60))
        await seed_dose(
            farm_id,
            goat,
            ET,
            born + timedelta(days=88),
            next_due=born + timedelta(days=88 + 365),
        )

    async def four_month_rounds() -> list[Task]:
        return [
            task
            for task in await herd_rounds(farm_id, "young_stock_first_dose_round")
            if sorted(dict(task.title_args or {}).get("components", []))
            == sorted([FMD, PPR, GOAT_POX])
        ]

    await sweep_on(monkeypatch, farm_id, date(2026, 11, 1))
    (november,) = await four_month_rounds()
    assert {kid, twin} <= set(await round_target_ids(november.id))
    vets = await declared_round(
        farm_id, [FMD], date(2026, 11, 1), [kid, twin], title="Vet's FMD list"
    )
    decided = await exclude(
        client,
        headers,
        vets,
        [kid],
        "Vet: too light for FMD this month",
        exclusion_kind="NOT_ELIGIBLE",
    )
    assert decided.status_code == 200, decided.text
    assert await male_pen_review_ids(client, headers, november.id, FMD) == [twin]
    for live in (PPR, GOAT_POX):
        assert kid in await male_pen_review_ids(client, headers, november.id, live), live
    progress = await client.get(f"/api/health/rounds/{november.id}", headers=headers)
    assert progress.status_code == 200, progress.text
    (row,) = [item for item in progress.json()["targets"] if item["animal_id"] == kid]
    assert [(item["component"], item["task_id"]) for item in row["ended_elsewhere"]] == [
        (FMD, vets)
    ]
    assert await status_of(november.id) == "PENDING"
    await sweep_on(monkeypatch, farm_id, date(2026, 12, 1))
    december = [task for task in await four_month_rounds() if task.id != november.id]
    assert len(december) == 1, [(task.id, task.title_args) for task in await four_month_rounds()]
    assert kid in await round_target_ids(december[0].id), "the decision dropped K from his course"
    assert kid in await male_pen_review_ids(client, headers, december[0].id, FMD)


async def test_r4_on_a_combined_owed_list_tetanus_recorded_first_survives_an_et_decision_there(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The panel's own guidance for a whole-goat exclusion on a list of two
    vaccines ('record the doses the vet still wants them to have first, then
    exclude them'), on the combined [ET, TT] owed list with no ET-only list
    open. Calendar, PPR and young-stock rounds off. Doe Q is marked FEVER on
    1 Sep 2026 on a list giving both; the 15 Sep session lists her on one
    combined owed round. On 17 Sep the vet gives and records her tetanus there
    (its tetanus review lists her), then records on the same list that she is
    not eligible for ET (a reaction last year). Expected: the decision ends
    only her ET, as she had tetanus there: owed_doses owes her neither, the
    combined list closes DONE, and no later session lists her for either.
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    doe = await new_animal(client, headers, "Q-TT-FIRST")
    other = await new_animal(client, headers, "O-ASKED")
    source = await declared_round(
        farm_id, [ET, TT], date(2026, 9, 1), [doe, other], title="ET + Tetanus list"
    )
    pin(monkeypatch, date(2026, 9, 1))
    marked = await client.post(
        MARKS,
        json={"task_id": source, "animal_ids": [doe], "signs": ["FEVER"], "temperature_c": 40.5},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    await sweep_on(monkeypatch, farm_id, date(2026, 9, 15))
    combined = await owed_round_of(farm_id, date(2026, 9, 15), [ET, TT])
    assert dict(combined.title_args or {})["animal_ids"] == [doe]
    pin(monkeypatch, date(2026, 9, 17))
    review = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": combined.id,
            "round_component": TT,
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == [doe]
    tetanus = await client.post(
        EVENTS,
        json=pen_record(
            combined.id,
            [doe],
            date(2026, 9, 17),
            disease_target=TT,
            schedule_template_name=TT,
            product_name="Tetanus toxoid",
        ),
        headers=headers,
    )
    assert tetanus.status_code == 201, tetanus.text
    assert await owed_coverage(combined.id, doe, TT) is not None
    decided = await exclude(
        client,
        headers,
        combined.id,
        [doe],
        "Vet: no ET for her (a reaction last year)",
        exclusion_kind="NOT_ELIGIBLE",
    )
    assert decided.status_code == 200, decided.text
    async with get_sessionmaker()() as db:
        assert await owed_doses(db, farm_id, animal_ids=[doe], programmes=[ET, TT]) == {}
    assert await status_of(combined.id) == "DONE"
    for session in (date(2026, 10, 1), date(2026, 10, 15)):
        await sweep_on(monkeypatch, farm_id, session)
        assert not any(
            doe in (dict(task.title_args or {}).get("animal_ids") or [])
            for task in await owed_rounds_of(farm_id)
            if dict(task.title_args or {}).get("session") == session.isoformat()
        ), session


# ---------------------------------------------------------------------------
# Verification round 5: the mark void's Idempotency-Key reaches the server
# ---------------------------------------------------------------------------
REPO_ROOT = BACKEND_DIR.parent
OPENAPI_JSON = REPO_ROOT / "shared" / "openapi.json"
FRONTEND_IDEMPOTENCY_REGISTRY = REPO_ROOT / "frontend" / "src" / "lib" / "idempotent-request.ts"
MARK_VOID_SPEC_PATH = "/api/health/fitness-marks/{mark_id}/void"


def _frontend_registry_covers(concrete_path: str) -> bool:
    """isIdempotencyProtectedMutation's exact paths and anchored regexes (the
    same extraction tests/test_contract_drift.py makes)."""
    source = FRONTEND_IDEMPOTENCY_REGISTRY.read_text()
    exact = set(re.findall(r'path === "(/api/[^"]+)"', source))
    patterns = [
        re.compile(literal.replace("\\/", "/")) for literal in re.findall(r"/\^(.+?)\$/", source)
    ]
    return concrete_path in exact or any(p.fullmatch(concrete_path) for p in patterns)


async def test_r5_a_mark_void_the_server_requires_a_key_for_is_published_and_keyed_by_the_ui(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R29 (a 'Not fit today' mark on the wrong goat is voided from every
    Not-fit panel): POST /api/health/fitness-marks/{id}/void depends on
    RequiredIdempotencyKey, so a request with no Idempotency-Key is refused
    422 before any work. The generated client carries no header parameter
    (frontend/src/api/custom-instance.ts, the Orval 8 gap): only the
    transport's registry (isIdempotencyProtectedMutation) adds the key, and
    the published contract must say the key is required (app/main.py
    _REQUIRED_IDEMPOTENCY_HEADER_ROUTES: 'the generated contract must tell
    clients the truth'). Either the server accepts a keyless void, or the
    spec marks the key required and the registry covers the route; otherwise
    every void from the panel fails and the wrong goat stays off every
    vaccine her mark's signs stop for 14 days, counting toward a vet review.
    """
    owner = await owner_with_farm(client)
    goat = await new_animal(client, owner, "R5-WRONG-GOAT")
    stored = await client.post(
        MARKS, json={"animal_ids": [goat], "signs": ["FEVER"], "temperature_c": 40.4}, headers=owner
    )
    assert stored.status_code == 200, stored.text
    mark_id = stored.json()["marks"][0]["id"]
    # Remediation round 5: the test client's auto-key hook now covers the
    # mark void (tests/conftest.py IDEMPOTENCY_REQUIRED_PATHS must equal the
    # spec's required set), which would key this request and pass the first
    # branch below untested; leave it out of the hook for this one call, as
    # test_v21_voiding_requires_an_idempotency_key does, so it stays keyless.
    from tests import conftest

    monkeypatch.setattr(
        conftest,
        "IDEMPOTENCY_REQUIRED_PATHS",
        conftest.IDEMPOTENCY_REQUIRED_PATHS - {"/api/health/fitness-marks-void"},
    )
    keyless = await client.post(
        f"{MARKS}/{mark_id}/void", json={"reason": "Marked the wrong goat"}, headers=owner
    )
    if keyless.status_code == 200:
        return  # the server accepts a keyless void: the panel's request reaches it
    assert keyless.status_code == 422, keyless.text
    assert "Idempotency-Key" in keyless.text, keyless.text
    async with get_sessionmaker()() as db:
        untouched = await db.get(VaccineFitnessMark, mark_id)
        assert untouched is not None and untouched.voided_at is None
    problems: list[str] = []
    schema = json.loads(OPENAPI_JSON.read_text())
    header = [
        parameter
        for parameter in schema["paths"][MARK_VOID_SPEC_PATH]["post"].get("parameters", [])
        if parameter.get("name") == "Idempotency-Key" and parameter.get("in") == "header"
    ]
    if not header or header[0].get("required") is not True:
        problems.append(
            "shared/openapi.json publishes the mark void's Idempotency-Key as optional "
            "(app/main.py _REQUIRED_IDEMPOTENCY_HEADER_ROUTES does not list it)"
        )
    if not _frontend_registry_covers(f"/api/health/fitness-marks/{mark_id}/void"):
        problems.append(
            "frontend isIdempotencyProtectedMutation does not cover the mark void, so the "
            "Not-fit panel's Void sends no key and the server answers 422"
        )
    assert not problems, problems


async def test_r5_one_not_found_request_for_two_goats_owes_each_only_the_vaccine_still_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round-4 repair (_exclusions_on_ended_asks) per goat and per vaccine
    in one request. Calendar, PPR and young-stock rounds off; adult males A
    and B (male kids' pen, no weight: no pregnancy, sale or Bakrid rule).
    Three lists took both in three days ago: the herd's [FMD, PPR] round H,
    the vet's FMD list and the vet's PPR list. Two farm days ago the vet
    recorded A 'Not eligible' on the FMD list and B 'Not eligible' on the PPR
    list. Today the crew leave A and B out of H in one 'not found' request
    (OTHER). Each decision ended one vaccine of H's ask for one goat only: A
    is still owed H's PPR and B H's FMD, never the vaccine the vet ruled out,
    and neither decision reaches the other goat. Once the vet's two lists are
    skipped (nothing else asks them), the next session lists A for PPR only
    and B for FMD only.
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    goat_a = await new_animal(client, headers, "R5-A-NO-FMD", sex="M")
    goat_b = await new_animal(client, headers, "R5-B-NO-PPR", sex="M")
    day = farm_today()
    taken_in = utcnow() - timedelta(days=3)
    due = day - timedelta(days=3)
    herd = await declared_round_taken_in(
        farm_id, [FMD, PPR], due, [goat_a, goat_b], taken_in=taken_in, title="Herd FMD + PPR"
    )
    fmd_list = await declared_round_taken_in(
        farm_id, [FMD], due, [goat_a, goat_b], taken_in=taken_in, title="Vet's FMD list"
    )
    ppr_list = await declared_round_taken_in(
        farm_id, [PPR], due, [goat_a, goat_b], taken_in=taken_in, title="Vet's PPR list"
    )
    decided = utcnow() - timedelta(days=2)
    await decision_recorded_at(
        farm_id, fmd_list, goat_a, "NOT_ELIGIBLE", "Vet: no FMD for A (a reaction)", decided
    )
    await decision_recorded_at(
        farm_id, ppr_list, goat_b, "NOT_ELIGIBLE", "Vet: no PPR for B (convalescent)", decided
    )
    assert await male_pen_review_ids(client, headers, herd, FMD) == [goat_b]
    assert await male_pen_review_ids(client, headers, herd, PPR) == [goat_a]
    not_found = await exclude(client, headers, herd, [goat_a, goat_b], "Not found in the pen")
    assert not_found.status_code == 200, not_found.text
    assert await exclusion_kind_of(herd, goat_a) == "OTHER"
    assert await exclusion_kind_of(herd, goat_b) == "OTHER"
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[goat_a, goat_b])
    assert sorted(owed) == sorted([(goat_a, PPR), (goat_b, FMD)]), sorted(owed)
    assert {owed[(goat_a, PPR)].anchor_task_id, owed[(goat_b, FMD)].anchor_task_id} == {herd}
    for task_id in (fmd_list, ppr_list):
        skipped = await client.post(
            f"/api/tasks/{task_id}/skip", json={"reason": "Vet's list worked"}, headers=headers
        )
        assert skipped.status_code == 200, skipped.text
    session = first_fmd_session_on_or_after(day + timedelta(days=1))
    await sweep_on(monkeypatch, farm_id, session)
    assert await listed_for(farm_id, session, PPR) == {goat_a}
    assert await listed_for(farm_id, session, FMD) == {goat_b}


async def route_to_vet_role(farm_id: int, *task_ids: int) -> None:
    """Route directly declared rounds to the farm's VET role, as the sweep's
    _add_task routes every VACCINE duty (services/_common), so the VET
    preset's crew may work them."""
    async with get_sessionmaker()() as db:
        role_id = (
            await db.execute(select(Role.id).where(Role.farm_id == farm_id, Role.code == "VET"))
        ).scalar_one()
        await db.execute(update(Task).where(Task.id.in_(task_ids)).values(assigned_role_id=role_id))
        await db.commit()


async def test_r5_a_not_found_before_a_later_decision_owes_nothing_and_a_replay_changes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round-4 repair's other order and its idempotency. Calendar, PPR and
    young-stock rounds off; adult males D and R (male kids' pen, no weight).
    The herd's FMD round H (with K, still asked there, so H stays open) and
    the vet's FMD list V took both in three days ago.

    D: the crew left D out of H as 'not found' two farm days ago (an OTHER
    exclusion, owed at the next session), and a farm day later the owner
    recorded 'No dose owed' for D on V. The decision came after the 'not
    found', so it settles that source by its day (the round-2 waiver):
    owed_doses owes D nothing.

    R: two farm days ago the owner recorded 'No dose owed' for R on V. Today
    the vet's crew (the VET preset) leave R out of H as 'not found' through
    the route, and the identical request is replayed (a retry): both answer
    200 and the one exclusion stays OTHER. R is owed nothing; two sweeps on
    the next session day list neither goat for FMD.

    A list that took R in after the decision (the owner's later FMD list L)
    still owes its own dose: the crew's 'tag unreadable' on L owes R FMD
    again (anchored on L), and the session after lists him.
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm_since(client)
    crew = await worker_headers(client, headers, "VET", "r5-vet-crew@farm.in")
    goat_d = await new_animal(client, headers, "R5-D-EARLIER-OTHER", sex="M")
    goat_r = await new_animal(client, headers, "R5-R-LATER-OTHER", sex="M")
    goat_k = await new_animal(client, headers, "R5-K-STILL-ASKED", sex="M")
    day = farm_today()
    taken_in = utcnow() - timedelta(days=3)
    due = day - timedelta(days=3)
    herd = await declared_round_taken_in(
        farm_id, [FMD], due, [goat_d, goat_r, goat_k], taken_in=taken_in, title="Herd FMD round"
    )
    vets = await declared_round_taken_in(
        farm_id, [FMD], due, [goat_d, goat_r], taken_in=taken_in, title="Vet's FMD list"
    )
    await route_to_vet_role(farm_id, herd, vets)
    await decision_recorded_at(
        farm_id, herd, goat_d, "OTHER", "Not found in the pen", utcnow() - timedelta(days=2)
    )
    assert await fmd_owed(farm_id, [goat_d]) == {goat_d}
    await decision_recorded_at(
        farm_id,
        vets,
        goat_d,
        "NO_DOSE_OWED",
        "Owner: FMD given at the camp, slip lost",
        utcnow() - timedelta(days=1),
    )
    assert await fmd_owed(farm_id, [goat_d]) == set()
    await decision_recorded_at(
        farm_id,
        vets,
        goat_r,
        "NO_DOSE_OWED",
        "Owner: FMD given at the camp, slip lost",
        utcnow() - timedelta(days=2),
    )
    for _attempt in range(2):
        not_found = await exclude(client, crew, herd, [goat_r], "Not found in the pen")
        assert not_found.status_code == 200, not_found.text
    assert await exclusion_kind_of(herd, goat_r) == "OTHER"
    async with get_sessionmaker()() as db:
        exclusions = (
            await db.execute(
                select(func.count())
                .select_from(HealthRoundExclusion)
                .where(
                    HealthRoundExclusion.task_id == herd, HealthRoundExclusion.animal_id == goat_r
                )
            )
        ).scalar_one()
    assert exclusions == 1
    assert await fmd_owed(farm_id, [goat_d, goat_r]) == set()
    session = first_fmd_session_on_or_after(day + timedelta(days=1))
    for _sweep in range(2):
        await sweep_on(monkeypatch, farm_id, session)
        assert await listed_for(farm_id, session, FMD) == set(), session
    later = await declared_round_taken_in(
        farm_id, [FMD], day, [goat_r], taken_in=utcnow(), title="Owner's later FMD list"
    )
    await route_to_vet_role(farm_id, later)
    unreadable = await exclude(client, crew, later, [goat_r], "Tag unreadable")
    assert unreadable.status_code == 200, unreadable.text
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[goat_r], programmes=[FMD])
    assert set(owed) == {(goat_r, FMD)}
    assert owed[(goat_r, FMD)].anchor_task_id == later
    following = first_fmd_session_on_or_after(session + timedelta(days=1))
    await sweep_on(monkeypatch, farm_id, following)
    assert await listed_for(farm_id, following, FMD) == {goat_r}


# ===========================================================================
# Verification round 6 (convergence): the normal day's facts through the real
# routes. Every earlier scenario wrote services, scans, losses and kiddings
# straight into their tables; these record them as the vet does (the
# breeding, scan, loss and kidding routes) and read the rule back through
# the one-goat check, the pen reviews and the owed sessions, so a route that
# stores a fact the helpers do not can never hide a pregnant or kidding doe
# from the rule. Route facts are dated on the farm's real today (every route
# refuses a future record); the sweeps and records after it run on pinned
# later days, counted from it.
# ===========================================================================
def next_fmd_session_after(day: date) -> date:
    """The first owed-FMD session day strictly after ``day``."""
    return first_fmd_session_on_or_after(day + timedelta(days=1))


async def one_goat_check(
    client: httpx.AsyncClient,
    headers: Headers,
    goat: int,
    programme: str,
    *,
    on: date | None = None,
) -> list[dict[str, Any]]:
    """What the one-goat vaccine form's check answers for a dose of
    ``programme`` given ``on`` (today): the reasons the one rule leaves her
    out (an empty list: she may be dosed)."""
    resp = await client.post(
        CHECK,
        json={
            "animal_id": goat,
            "type": "VACCINE",
            "date": (on or farm_today()).isoformat(),
            "schedule_template_name": programme,
            "disease_target": programme,
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["applies"] is True, body
    deferrals: list[dict[str, Any]] = body["deferrals"]
    return deferrals


async def scanned_pregnant(
    client: httpx.AsyncClient, headers: Headers, doe: int, buck: int, served: date
) -> int:
    """A service recorded through the route, scanned pregnant on its first
    planned check (the route's own date): the doe moves to PREGNANCY_EARLY
    and gets her pre-kidding duties."""
    record = await route_breed(client, headers, doe, buck, served)
    detail = await client.get(f"/api/breeding/{record['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    scan = await client.post(
        f"/api/breeding/{record['id']}/ultrasound",
        json={"result": "PREGNANT", "kid_count": 1, "date": detail.json()["ultrasound_date"]},
        headers=headers,
    )
    assert scan.status_code == 200, scan.text
    return int(record["id"])


def reasons_of(rows: list[dict[str, Any]]) -> list[str]:
    return [str(row["reason"]) for row in rows]


async def test_r6_the_breeding_scan_loss_and_kidding_routes_facts_reach_the_one_goat_check(
    client: httpx.AsyncClient,
) -> None:
    """The one-goat vaccine form (a camp dose, the vet's own dose) asks the
    rule before saving, on facts the vet recorded through the real routes:

    * a service recorded 25 days ago (POST /api/breeding): FMD and PPR wait
      for day 42 (EARLY_PREGNANCY, owed from service + 42), and goat pox
      waits while she may be in kid (the route moved her to BREEDING);
    * the vet's not-pregnant scan yesterday (the ultrasound route) ends the
      early pregnancy: FMD may be given; she stays in BREEDING with the buck,
      so goat pox still waits (R2 (a));
    * a confirmed pregnancy lost 3 days ago (the abort route): no vaccine of
      any kind until loss + 14 (QUIET_PERIOD, variant aborted);
    * a kidding 5 days ago (the kidding route): no vaccine until kidding +
      14 (variant kidded);
    * a kidding 20 days ago: her quiet period and her pregnancy are over
      (she is in RECOVERY, the service kidded), so goat pox and PPR may be
      given (FMD may wait only for the ET + TT duty the kidding left her:
      FMD_CLOSTRIDIAL_SPACING, never a pregnancy reason).
    """
    owner = await owner_with_farm(client)
    day = farm_today()
    buck = (await route_animal(client, owner, "R6-BUCK", sex="M", dob_days=1100))["id"]

    served = (await route_animal(client, owner, "R6-SERVED"))["id"]
    served_on = day - timedelta(days=25)
    service = await route_breed(client, owner, served, buck, served_on)
    for programme in (FMD, PPR):
        early = await one_goat_check(client, owner, served, programme)
        assert [(row["reason"], row["give_from"]) for row in early] == [
            ("EARLY_PREGNANCY", (served_on + timedelta(days=42)).isoformat())
        ], (programme, early)
    pox = await one_goat_check(client, owner, served, GOAT_POX)
    assert reasons_of(pox) == ["LIVE_VACCINE_POSSIBLE_PREGNANCY"], pox
    scan = await client.post(
        f"/api/breeding/{service['id']}/ultrasound",
        json={"result": "NOT_PREGNANT", "date": (day - timedelta(days=1)).isoformat()},
        headers=owner,
    )
    assert scan.status_code == 200, scan.text
    assert await one_goat_check(client, owner, served, FMD) == []
    assert reasons_of(await one_goat_check(client, owner, served, GOAT_POX)) == [
        "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    ]

    lost = (await route_animal(client, owner, "R6-LOST"))["id"]
    pregnancy = await scanned_pregnant(client, owner, lost, buck, day - timedelta(days=70))
    lost_on = day - timedelta(days=3)
    loss = await client.post(
        f"/api/breeding/{pregnancy}/abort",
        json={"loss_date": lost_on.isoformat(), "cause": "UNKNOWN"},
        headers=owner,
    )
    assert loss.status_code == 200, loss.text
    for programme in (FMD, PPR, GOAT_POX, ET):
        quiet = await one_goat_check(client, owner, lost, programme)
        assert quiet and quiet[0]["reason"] == "QUIET_PERIOD", (programme, quiet)
        assert quiet[0]["give_from"] == (lost_on + timedelta(days=14)).isoformat()
        assert quiet[0]["detail"].get("variant") == "aborted", quiet

    kid = {"sex": "M", "status": "ALIVE", "birth_weight": 2.6}
    fresh = (await route_animal(client, owner, "R6-FRESH"))["id"]
    fresh_service = await scanned_pregnant(client, owner, fresh, buck, day - timedelta(days=153))
    fresh_on = day - timedelta(days=5)
    await route_kidding(client, owner, fresh_service, fresh_on, [kid])
    for programme in (FMD, PPR, GOAT_POX, ET):
        quiet = await one_goat_check(client, owner, fresh, programme)
        assert quiet and quiet[0]["reason"] == "QUIET_PERIOD", (programme, quiet)
        assert quiet[0]["give_from"] == (fresh_on + timedelta(days=14)).isoformat()
        assert quiet[0]["detail"].get("variant") == "kidded", quiet

    nursing = (await route_animal(client, owner, "R6-NURSING"))["id"]
    nursing_service = await scanned_pregnant(
        client, owner, nursing, buck, day - timedelta(days=170)
    )
    await route_kidding(client, owner, nursing_service, day - timedelta(days=20), [kid])
    async with get_sessionmaker()() as db:
        dam = await db.get(Animal, nursing)
        assert dam is not None and dam.current_bucket == Bucket.RECOVERY.value
    assert await one_goat_check(client, owner, nursing, GOAT_POX) == []
    assert await one_goat_check(client, owner, nursing, PPR) == []
    assert set(reasons_of(await one_goat_check(client, owner, nursing, FMD))) <= {
        "FMD_CLOSTRIDIAL_SPACING"
    }


async def pen_review(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    bucket: str,
    component: str,
) -> dict[str, Any]:
    """A herd round's linked pen review for ``component`` (200 expected)."""
    resp = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": task_id,
            "round_component": component,
            "allow_partial": True,
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def test_r6_a_doe_served_through_the_route_waits_out_day_41_and_is_owed_her_fmd_after(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The register's pregnancy programme ('Service to day 41: no herd- or
    booster-round vaccine; owed from day 42') on the real path. Calendar,
    PPR and young-stock rounds off. The vet records a service 30 days ago
    (the route moves the doe to BREEDING); the owner's FMD round lists her
    and an open doe today. The sweep's refresh writes her EARLY_PREGNANCY
    row (owed from service + 42); the BREEDING pen review leaves her out and
    says why; the open doe is recorded from the FOUNDATION pen and the round
    closes, every unit covered or deferred. No owed FMD round asks her
    before day 42; the first FMD session from it lists her (the register:
    'Day 42-89: herd FMD rounds dose her'), its BREEDING pen review asks her,
    and her record there closes it and settles her owed dose."""
    no_other_herd_rounds(monkeypatch)
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    day = farm_today()
    buck = (await route_animal(client, owner, "R6-ROUND-BUCK", sex="M", dob_days=1100))["id"]
    served = (await route_animal(client, owner, "R6-ROUND-SERVED"))["id"]
    open_doe = (await route_animal(client, owner, "R6-ROUND-OPEN"))["id"]
    served_on = day - timedelta(days=30)
    await route_breed(client, owner, served, buck, served_on)
    fmd = await declared_round(farm_id, [FMD], day, [served, open_doe], title="R6 FMD round")
    await sweep_on(monkeypatch, farm_id, day)
    rows = await rows_of(fmd)
    assert rows[(served, FMD)].reason == "EARLY_PREGNANCY", rows
    assert rows[(served, FMD)].give_from == served_on + timedelta(days=42)
    assert (open_doe, FMD) not in rows
    breeding_pen = await pen_review(client, owner, fmd, "BREEDING", FMD)
    assert breeding_pen["target_animal_ids"] == []
    assert [(row["animal_id"], row["reason"]) for row in breeding_pen["deferred"]] == [
        (served, "EARLY_PREGNANCY")
    ]
    foundation = await pen_review(client, owner, fmd, "FOUNDATION", FMD)
    assert foundation["target_animal_ids"] == [open_doe]
    recorded_open = await client.post(EVENTS, json=pen_record(fmd, [open_doe], day), headers=owner)
    assert recorded_open.status_code == 201, recorded_open.text
    assert await status_of(fmd) == "DONE"
    day_42 = served_on + timedelta(days=42)
    session = next_fmd_session_after(day)
    while session < day_42:
        await sweep_on(monkeypatch, farm_id, session)
        assert served not in await listed_for(farm_id, session, FMD), session
        session = next_fmd_session_after(session)
    await sweep_on(monkeypatch, farm_id, session)
    assert await listed_for(farm_id, session, FMD) == {served}
    pin_routes(monkeypatch, session)
    owed = await owed_round_of(farm_id, session, [FMD])
    owed_pen = await pen_review(client, owner, owed.id, "BREEDING", FMD)
    assert owed_pen["target_animal_ids"] == [served], owed_pen
    assert owed_pen["deferred"] == []
    dosed = await client.post(
        EVENTS, json=pen_record(owed.id, [served], session, bucket="BREEDING"), headers=owner
    )
    assert dosed.status_code == 201, dosed.text
    assert await status_of(owed.id) == "DONE"
    assert await fmd_owed(farm_id, [served]) == set()
    after = next_fmd_session_after(session)
    await sweep_on(monkeypatch, farm_id, after)
    assert served not in await listed_for(farm_id, after, FMD)


async def test_r6_a_doe_kidding_through_the_route_is_owed_fmd_a_week_after_her_et_tt_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register Q2 and the pregnancy programme ('EKD-14 to kidding + 14: no
    vaccine of any kind'; 'Kidding + 14: owed doses at the next 1st/15th
    session'), with CAL-FMD (3) (FMD at least 7 days after an ET-containing
    dose), on the real path. Calendar, PPR and young-stock rounds off. A doe
    served 140 days ago and scanned pregnant through the routes is near
    term today (EKD in 10 days), so the owner's FMD round leaves her out
    (QUIET_PERIOD, near term) while her pen-mate is recorded and the round
    closes. She kids today (the kidding route): she moves to RECOVERY, her
    unanswered pre-kidding ET + TT duty is skipped and her ET + TT after
    kidding is due at the first session from kidding + 14. That session's
    owed FMD round never lists her while that duty is pending (the vial and
    FMD are 7 days apart); once the crew records the vial on that session,
    the first FMD session a week or more later lists her, and her record
    there settles her FMD."""
    no_other_herd_rounds(monkeypatch)
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    day = farm_today()
    buck = (await route_animal(client, owner, "R6-KID-BUCK", sex="M", dob_days=1100))["id"]
    doe = (await route_animal(client, owner, "R6-KID-DOE"))["id"]
    mate = (await route_animal(client, owner, "R6-KID-MATE"))["id"]
    pregnancy = await scanned_pregnant(client, owner, doe, buck, day - timedelta(days=140))
    fmd = await declared_round(farm_id, [FMD], day, [doe, mate], title="R6 near-term FMD round")
    await sweep_on(monkeypatch, farm_id, day)
    rows = await rows_of(fmd)
    assert rows[(doe, FMD)].reason == "QUIET_PERIOD", rows
    assert dict(rows[(doe, FMD)].detail or {}).get("variant") == "near_term"
    recorded_mate = await client.post(EVENTS, json=pen_record(fmd, [mate], day), headers=owner)
    assert recorded_mate.status_code == 201, recorded_mate.text
    assert await status_of(fmd) == "DONE"
    await route_kidding(
        client, owner, pregnancy, day, [{"sex": "F", "status": "ALIVE", "birth_weight": 2.4}]
    )
    async with get_sessionmaker()() as db:
        dam = await db.get(Animal, doe)
        assert dam is not None and dam.current_bucket == Bucket.RECOVERY.value
        after_kidding = list(
            (
                await db.execute(
                    select(Task).where(
                        Task.farm_id == farm_id,
                        Task.animal_id == doe,
                        Task.title_key == "post_kidding_et_tt",
                        Task.status == "PENDING",
                    )
                )
            ).scalars()
        )
    assert len(after_kidding) == 1, after_kidding
    duty = after_kidding[0]
    first_session = duty.due_date
    assert first_session >= day + timedelta(days=14)
    session = next_fmd_session_after(day)
    while session <= first_session:
        await sweep_on(monkeypatch, farm_id, session)
        assert doe not in await listed_for(farm_id, session, FMD), session
        session = next_fmd_session_after(session)
    pin_routes(monkeypatch, first_session)
    vial = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": doe,
            "type": "VACCINE",
            "task_id": duty.id,
            "schedule_template_name": ET,
            "disease_target": "ET + TT",
            "date": first_session.isoformat(),
        },
        headers=owner,
    )
    assert vial.status_code == 201, vial.text
    assert [row["deferral_reasons"] for row in vial.json()] == [[]]
    fmd_session = first_fmd_session_on_or_after(first_session + timedelta(days=7))
    session = next_fmd_session_after(first_session)
    while session < fmd_session:
        await sweep_on(monkeypatch, farm_id, session)
        assert doe not in await listed_for(farm_id, session, FMD), session
        session = next_fmd_session_after(session)
    await sweep_on(monkeypatch, farm_id, fmd_session)
    assert doe in await listed_for(farm_id, fmd_session, FMD)
    pin_routes(monkeypatch, fmd_session)
    owed = await owed_round_of(farm_id, fmd_session, [FMD])
    owed_pen = await pen_review(client, owner, owed.id, "RECOVERY", FMD)
    assert owed_pen["target_animal_ids"] == [doe], owed_pen
    dosed = await client.post(
        EVENTS, json=pen_record(owed.id, [doe], fmd_session, bucket="RECOVERY"), headers=owner
    )
    assert dosed.status_code == 201, dosed.text
    assert await fmd_owed(farm_id, [doe]) == set()


async def test_r6_the_vets_crew_works_an_owed_round_not_fit_not_found_and_dosed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2 'Working an Owed doses list' as the vet's crew (the VET preset, the
    tablet's user) does it. Calendar, PPR and young-stock rounds off. Three
    adult does were marked feverish today (task-less marks: every list
    reads them), so the owner's FMD round defers all three (the sweep's
    refresh) and closes. The first FMD session from mark + 14 issues an
    owed FMD round, routed to the VET role, listing all three. On it the
    crew marks B 'Not fit today' again (her second failure: one vet review
    duty for B), leaves C out as 'not found' (OTHER), and records A from the
    pen review: the owed round closes. The next session lists C (an OTHER
    exclusion keeps her dose owed); B comes back only once her new mark's
    14 days are over; A is never asked again."""
    no_other_herd_rounds(monkeypatch)
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    crew = await worker_headers(client, owner, "VET", "r6-vet-crew@farm.in")
    day = farm_today()
    does = [(await route_animal(client, owner, f"R6-OWED-{tag}"))["id"] for tag in "ABC"]
    goat_a, goat_b, goat_c = does
    fever = await client.post(
        MARKS, json={"animal_ids": does, "signs": ["FEVER"], "temperature_c": 40.4}, headers=owner
    )
    assert fever.status_code == 200, fever.text
    fmd = await declared_round(farm_id, [FMD], day, does, title="R6 owner's FMD round")
    await sweep_on(monkeypatch, farm_id, day)
    rows = await rows_of(fmd)
    assert {goat: rows[(goat, FMD)].reason for goat in does} == dict.fromkeys(does, "FITNESS")
    assert await status_of(fmd) == "DONE"
    session = first_fmd_session_on_or_after(day + timedelta(days=14))
    await sweep_on(monkeypatch, farm_id, session)
    assert await listed_for(farm_id, session, FMD) == set(does)
    owed = await owed_round_of(farm_id, session, [FMD])
    async with get_sessionmaker()() as db:
        vet_role = (
            await db.execute(select(Role.id).where(Role.farm_id == farm_id, Role.code == "VET"))
        ).scalar_one()
    assert owed.assigned_role_id == vet_role
    pin_routes(monkeypatch, session)
    again = await client.post(
        MARKS,
        json={
            "task_id": owed.id,
            "animal_ids": [goat_b],
            "signs": ["FEVER"],
            "temperature_c": 40.7,
        },
        headers=crew,
    )
    assert again.status_code == 200, again.text
    reviews = again.json()["vet_review_task_ids"]
    assert len(reviews) == 1, again.json()
    async with get_sessionmaker()() as db:
        review = await db.get(Task, reviews[0])
        assert review is not None
        assert review.animal_id == goat_b and review.purchase_batch_id is None
        assert review.assigned_role_id == vet_role
    owed_rows = await rows_of(owed.id)
    assert owed_rows[(goat_b, FMD)].reason == "FITNESS"
    assert owed_rows[(goat_b, FMD)].give_from == session + timedelta(days=14)
    missing = await exclude(client, crew, owed.id, [goat_c], "Not found in the pen")
    assert missing.status_code == 200, missing.text
    assert await exclusion_kind_of(owed.id, goat_c) == "OTHER"
    pen = await pen_review(client, crew, owed.id, "FOUNDATION", FMD)
    assert pen["target_animal_ids"] == [goat_a], pen
    assert [(row["animal_id"], row["reason"]) for row in pen["deferred"]] == [(goat_b, "FITNESS")]
    dosed = await client.post(EVENTS, json=pen_record(owed.id, [goat_a], session), headers=crew)
    assert dosed.status_code == 201, dosed.text
    assert await status_of(owed.id) == "DONE"
    after = next_fmd_session_after(session)
    await sweep_on(monkeypatch, farm_id, after)
    listed_after = await listed_for(farm_id, after, FMD)
    assert goat_c in listed_after and goat_a not in listed_after
    assert (goat_b in listed_after) == (after >= session + timedelta(days=14))
    back = first_fmd_session_on_or_after(session + timedelta(days=14))
    if back != after:
        await sweep_on(monkeypatch, farm_id, back)
        assert goat_b in await listed_for(farm_id, back, FMD)
    assert goat_a not in await fmd_owed(farm_id, [goat_a])


async def test_r6_a_goat_owing_et_and_tetanus_gets_one_vial_from_one_owed_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Farm policy ('ET+TT vial for every ET dose', H06-PARTIAL) on an owed
    list. Calendar, PPR and young-stock rounds off. A doe and her pen-mate
    were marked feverish today (task-less marks) while the owner's ET +
    tetanus round listed them: the refresh defers both vaccines for both and
    the round closes. The first session from mark + 14 issues one combined
    [ET, TT] owed round (never one per vaccine, I4); its combined-vial pen
    review asks both goats, one vial record covers both vaccines for both,
    the round closes, and neither goat is owed ET or tetanus again."""
    no_other_herd_rounds(monkeypatch)
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    day = farm_today()
    does = [(await route_animal(client, owner, f"R6-VIAL-{tag}"))["id"] for tag in "AB"]
    fever = await client.post(
        MARKS, json={"animal_ids": does, "signs": ["FEVER"], "temperature_c": 40.2}, headers=owner
    )
    assert fever.status_code == 200, fever.text
    source = await declared_round(farm_id, [ET, TT], day, does, title="R6 ET + TT round")
    await sweep_on(monkeypatch, farm_id, day)
    rows = await rows_of(source)
    assert {key: row.reason for key, row in rows.items()} == {
        (goat, programme): "FITNESS" for goat in does for programme in (ET, TT)
    }
    assert await status_of(source) == "DONE"
    session = day + timedelta(days=14)
    while session.day not in (1, 15):
        session += timedelta(days=1)
    await sweep_on(monkeypatch, farm_id, session)
    listing = await owed_on(farm_id, session)
    assert listing == {(ET, TT): sorted(does)}, listing
    owed = await owed_round_of(farm_id, session, [ET, TT])
    pin_routes(monkeypatch, session)
    vial = "Enterotoxaemia (ET) + Tetanus (TT)"
    pen = await pen_review(client, owner, owed.id, "FOUNDATION", vial)
    assert pen["target_animal_ids"] == sorted(does), pen
    recorded = await client.post(
        EVENTS,
        json=pen_record(
            owed.id,
            sorted(does),
            session,
            disease_target=vial,
            schedule_template_name=ET,
        ),
        headers=owner,
    )
    assert recorded.status_code == 201, recorded.text
    assert await status_of(owed.id) == "DONE"
    for goat in does:
        assert await owed_coverage(owed.id, goat, ET) is not None
        assert await owed_coverage(owed.id, goat, TT) is not None
    async with get_sessionmaker()() as db:
        left = await owed_doses(db, farm_id, animal_ids=does)
    assert left == {}, left


async def test_r6_a_male_the_weight_route_shows_ready_for_sale_waits_60_days_for_his_fmd(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CAL-FMD (5), CAL-BAKRID E on the real path. Calendar, PPR and
    young-stock rounds off; the Bakrid calendar stays off (no Qurbani lot).
    Three 9-month males in the male kids' pen, weighed today through the
    weight route: READY at 25 kg, LIGHT at 23 kg, and KEPT at 25 kg, whom
    the owner keeps as a sire (the animal update route). The owner's FMD
    round lists all three: the sweep's refresh leaves READY out
    (MARKET_READY_FMD, owed 60 days after the round), and the male kids' pen
    review asks LIGHT and KEPT. Recording them closes the round. No owed FMD
    round asks READY inside his 60 days; the first FMD session after them
    lists him."""
    no_other_herd_rounds(monkeypatch)
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    day = farm_today()
    males: dict[str, int] = {}
    for tag, kilograms in (("READY", 25.0), ("LIGHT", 23.0), ("KEPT", 25.0)):
        created = await route_animal(
            client, owner, f"R6-M-{tag}", sex="M", bucket="MALE_KIDS", dob_days=270, weight_kg=None
        )
        males[tag] = int(created["id"])
        weighed = await client.post(
            f"/api/animals/{created['id']}/weight",
            json={"weight_kg": kilograms, "date": day.isoformat()},
            headers=owner,
        )
        assert weighed.status_code == 201, weighed.text
    kept = await client.patch(
        f"/api/animals/{males['KEPT']}", json={"retain_as_sire": True}, headers=owner
    )
    assert kept.status_code == 200, kept.text
    fmd = await declared_round(farm_id, [FMD], day, sorted(males.values()), title="R6 male FMD")
    await sweep_on(monkeypatch, farm_id, day)
    rows = await rows_of(fmd)
    assert set(rows) == {(males["READY"], FMD)}, rows
    held = rows[(males["READY"], FMD)]
    assert held.reason == "MARKET_READY_FMD"
    assert held.give_from == day + timedelta(days=60)
    pen = await pen_review(client, owner, fmd, MALE_PEN, FMD)
    assert pen["target_animal_ids"] == sorted([males["LIGHT"], males["KEPT"]]), pen
    assert [(row["animal_id"], row["reason"]) for row in pen["deferred"]] == [
        (males["READY"], "MARKET_READY_FMD")
    ]
    dosed = await client.post(
        EVENTS,
        json=pen_record(fmd, sorted([males["LIGHT"], males["KEPT"]]), day, bucket=MALE_PEN),
        headers=owner,
    )
    assert dosed.status_code == 201, dosed.text
    assert await status_of(fmd) == "DONE"
    hold_ends = day + timedelta(days=60)
    session = next_fmd_session_after(day)
    while session < hold_ends:
        await sweep_on(monkeypatch, farm_id, session)
        assert males["READY"] not in await listed_for(farm_id, session, FMD), session
        session = next_fmd_session_after(session)
    await sweep_on(monkeypatch, farm_id, session)
    assert await listed_for(farm_id, session, FMD) == {males["READY"]}


async def test_r6_a_male_marked_feverish_on_his_day_11_ppr_is_caught_up_on_day_18(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P4 and OD-18 on a real purchase (the purchase route's protocol).
    Calendar, PPR and young-stock rounds off. Two 14-month males bought on
    1 Jul 2027, drenched and given ET + TT dose 1 on day 4. On the day-11 PPR
    step the crew marks HOT 'Not fit today' (fever 40.5) from the step's
    review: the review then leaves him out (FITNESS, a batch fever lasting 7
    days), and the day-11 PPR, Goat Pox and FMD steps record COOL and close.
    A week later the fever no longer counts: the catch-up planner lists HOT
    on day 18 for PPR, Goat Pox and FMD dose 1, the day-25 ET + TT booster
    and the day-39 FMD booster list both, and the release places both in the
    male kids' pen with nothing owed.

    quarantine-v2 round A, repair 1 re-baseline (S1, S2, S14): v1 left HOT's
    PPR to the first owed-dose session after the release (this test was
    test_r6_a_male_marked_feverish_on_his_day_10_ppr_is_owed_it_at_the_session_after_release);
    v2 catches him up on the next handling day in quarantine (P4 step 2)."""
    no_other_herd_rounds(monkeypatch)
    bought = date(2027, 7, 1)
    pin_routes(monkeypatch, bought)
    headers, farm_id = await farm_since(client)
    batch_id = await new_batch(client, headers, sex="M", count=2, batch_date=bought)
    async with get_sessionmaker()() as db:
        hot, cool = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
        await db.execute(
            update(Animal)
            .where(Animal.id.in_([hot, cool]))
            .values(date_of_birth=date(2026, 5, 1), estimated_dob=None)
        )
        await db.commit()
    for male in (hot, cool):
        await weigh(farm_id, male, bought, 20.0)

    def protocol_day(number: int) -> date:
        return bought + timedelta(days=number - 1)

    async def steps_due(day: date) -> list[Task]:
        return sorted(
            (
                task
                for task in await farm_tasks(farm_id)
                if task.purchase_batch_id == batch_id
                and task.status == "PENDING"
                and task.category in ("VACCINE", "DEWORMING")
                and task.due_date == day
            ),
            key=lambda task: task.id,
        )

    async def work(day: date, expected: dict[str, list[int]]) -> None:
        pin_routes(monkeypatch, day)
        due = await steps_due(day)
        assert {task.title_key for task in due} == set(expected), (day, due)
        for task in due:
            assert task.title_key is not None
            review = await client.post(
                PREVIEW,
                json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": task.id},
                headers=headers,
            )
            assert review.status_code == 200, (task.title_key, review.text)
            listed = expected[task.title_key]
            assert review.json()["target_animal_ids"] == listed, (task.title_key, review.json())
            combined = task.title_key in ("quarantine_et_dose1", "quarantine_et_booster")
            dose = await client.post(
                EVENTS,
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "task_id": task.id,
                    "type": task.category,
                    "product_name": "Fenbendazole"
                    if task.category == "DEWORMING"
                    else "Protocol dose",
                    "expected_animal_ids": listed,
                    "date": day.isoformat(),
                    **(
                        {"disease_target": "Enterotoxaemia (ET) + Tetanus (TT)"} if combined else {}
                    ),
                },
                headers=headers,
            )
            assert dose.status_code == 201, (task.title_key, dose.text)
            assert await status_of(task.id) == "DONE", task.title_key

    # quarantine-v2 round B, repair 4 re-baseline: the crew took the day-1 pooled
    # dung sample (no fluke eggs), so no safety fluke drench falls on day 18
    # (R16 (2), IR20), which would move that day's vaccines.
    await seed_pooled_baseline(batch_id)
    await work(
        protocol_day(4), {"quarantine_deworm": [hot, cool], "quarantine_et_dose1": [hot, cool]}
    )
    day_11 = protocol_day(11)
    pin_routes(monkeypatch, day_11)
    ppr_step = next(
        task for task in await steps_due(day_11) if task.title_key == "quarantine_ppr_vaccine"
    )
    marked = await client.post(
        MARKS,
        json={
            "task_id": ppr_step.id,
            "animal_ids": [hot],
            "signs": ["FEVER"],
            "temperature_c": 40.5,
        },
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    review = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": ppr_step.id},
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert [
        (row["animal_id"], row["reason"], row["give_from"]) for row in review.json()["deferred"]
    ] == [(hot, "FITNESS", protocol_day(18).isoformat())]
    await work(
        day_11,
        {
            "quarantine_ppr_vaccine": [cool],
            "quarantine_goat_pox_vaccine": [cool],
            "quarantine_fmd_vaccine": [cool],
        },
    )
    await work(
        protocol_day(18),
        {
            "quarantine_catch_up_ppr": [hot],
            "quarantine_catch_up_goat_pox": [hot],
            "quarantine_catch_up_fmd": [hot],
        },
    )
    await work(protocol_day(25), {"quarantine_et_booster": [hot, cool]})
    await work(protocol_day(39), {"quarantine_fmd_booster": [hot, cool]})
    release_id = await finish_prerequisites(batch_id)
    release_day = protocol_day(45)
    pin_routes(monkeypatch, release_day)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert released.status_code == 200, released.text
    async with get_sessionmaker()() as db:
        for male in (hot, cool):
            placed = await db.get(Animal, male)
            assert placed is not None and placed.current_bucket == MALE_PEN, male
        owed = await owed_doses(db, farm_id, animal_ids=[hot, cool])
    assert owed == {}, sorted(owed)


async def test_r6_an_open_doe_moved_out_of_breeding_by_the_route_is_owed_her_goat_pox(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CAL-GOAT-POX decision 4 on the real path: no goat pox while she may be
    in kid; owed after an open scan with no later service and a move out of
    the breeding pens. Calendar, PPR and young-stock rounds off. A doe served
    25 days ago (the service route moved her to BREEDING) is scanned open
    yesterday through the scan route. The owner's goat pox round lists her
    and a FOUNDATION doe today: the sweep's refresh leaves her out
    (LIVE_VACCINE_POSSIBLE_PREGNANCY: she is still in the breeding pen with
    the buck) and the FOUNDATION doe is recorded. The crew then moves her to
    RESTING through the move route: the one-goat check clears her goat pox
    at once, and the next goat pox session lists her on an owed round."""
    no_other_herd_rounds(monkeypatch)
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    day = farm_today()
    buck = (await route_animal(client, owner, "R6-POX-BUCK", sex="M", dob_days=1100))["id"]
    doe = (await route_animal(client, owner, "R6-POX-DOE"))["id"]
    mate = (await route_animal(client, owner, "R6-POX-MATE"))["id"]
    service = await route_breed(client, owner, doe, buck, day - timedelta(days=25))
    scan = await client.post(
        f"/api/breeding/{service['id']}/ultrasound",
        json={"result": "NOT_PREGNANT", "date": (day - timedelta(days=1)).isoformat()},
        headers=owner,
    )
    assert scan.status_code == 200, scan.text
    pox = await declared_round(farm_id, [GOAT_POX], day, [doe, mate], title="R6 goat pox round")
    await sweep_on(monkeypatch, farm_id, day)
    rows = await rows_of(pox)
    assert set(rows) == {(doe, GOAT_POX)}, rows
    assert rows[(doe, GOAT_POX)].reason == "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    recorded_mate = await client.post(
        EVENTS,
        json=pen_record(pox, [mate], day, disease_target=GOAT_POX, schedule_template_name=GOAT_POX),
        headers=owner,
    )
    assert recorded_mate.status_code == 201, recorded_mate.text
    assert await status_of(pox) == "DONE"
    moved = await client.post(
        f"/api/animals/{doe}/move",
        json={"to_bucket": "RESTING", "reason": "Scanned open: rest before the next joining"},
        headers=owner,
    )
    assert moved.status_code == 200, moved.text
    assert await one_goat_check(client, owner, doe, GOAT_POX) == []
    session = next_fmd_session_after(day)
    await sweep_on(monkeypatch, farm_id, session)
    assert await listed_for(farm_id, session, GOAT_POX) == {doe}
