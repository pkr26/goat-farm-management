"""quarantine-v2 round B, repair 5: her pregnancy (F1, V1, W1, RC1, RC7, RC8,
VR1, VR5, VR6, VR9, RR4; IR37-IR40, IR12, I11).

A scan replaces an estimated date and its void gives the person's back; one much
earlier than her record waits for a confirmation; the vet's look at arrival ends
only on evidence; and every dose, pen move and kidding watch follows the date
that stands.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import BreedingRecordAudit, Task
from app.utils import add_months

from .quarantine_v2_b_helpers import goat_row, sample_of
from .quarantine_v2_b_world import BOUGHT, NOT_SURE_SCAN, OPEN_SCAN, POOL_OK, World, pregnant
from .quarantine_v2_helpers import listed_on, own_age, review, step
from .type_helpers import JsonObject

REVIEW = "quarantine_scan_review"
OWNER = "quarantine_record_pregnancy_owner"
PPR = "quarantine_ppr_vaccine"
DEWORM = "quarantine_deworm"


async def _does(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, age: float = 30
) -> tuple[World, int, int]:
    w = await World.start(client, monkeypatch)
    _batch, (doe, other) = await w.buy(2, "F", age)
    return w, doe, other


async def _open(w: World, doe: int) -> tuple[date, int | None]:
    """Her one open pregnancy: (service day, kids counted)."""
    (record,) = [row for row in await w.pregnancies(doe) if row.outcome == "CONFIRMED_PREGNANT"]
    return record.breeding_date, record.kid_count_detected


async def _duties_of(doe: int, *keys: str, status: str | None = "PENDING") -> list[Task]:
    """Her own duties of these keys, planned from her pregnancy."""
    async with get_sessionmaker()() as db:
        query = select(Task).where(Task.animal_id == doe, Task.title_key.in_(keys))
        if status is not None:
            query = query.where(Task.status == status)
        return list((await db.execute(query.order_by(Task.due_date, Task.id))).scalars())


async def _ppr(w: World, doe: int) -> dict[str, object] | None:
    """Why the day's PPR list leaves her out (None: it lists her)."""
    shown = await review(
        w.client, w.headers, w.batch, await step(w.batch, PPR), event_date=w.day.isoformat()
    )
    if doe in shown["target_animal_ids"]:
        return None
    row = next(item for item in shown["deferred"] if item["animal_id"] == doe)
    return {"reason": row["reason"], **(row["detail"] or {})}


async def _correct_estimate(w: World, doe: int, **answer: object) -> httpx.Response:
    record = next(row for row in await w.pregnancies(doe) if row.outcome == "CONFIRMED_PREGNANT")
    body = {
        "seen_on": w.day.isoformat(),
        "vet_name": "Dr Rao",
        "reason": "Scanned again by hand",
        **answer,
    }
    return await w.client.post(
        f"/api/breeding/{record.id}/correct-estimate",
        json=body,
        headers={**w.headers, "Idempotency-Key": f"estimate-{doe}-{w.day.isoformat()}"},
    )


# ---------------------------------------------------------------------------
# A scan against the seller's word (F1, V1, IR37)
# ---------------------------------------------------------------------------
async def test_a_scan_re_dates_the_sellers_word_and_its_void_gives_it_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-16 (F1, V1): 74 days by the seller, 120 by the scan: her record, her
    kids, her duties and what she may be given follow the scan, with an audit
    row; its void restores the seller's date."""
    w, doe, _other = await _does(client, monkeypatch)
    await w.seller_says(doe, 45)
    said = w.day - timedelta(days=45)
    w.at(30)
    seen = await w.visit(scans={doe: pregnant(120)})
    scanned = w.d(30) - timedelta(days=120)
    assert await _open(w, doe) == (scanned, 2)
    (kidding,) = await _duties_of(doe, "kidding_due")
    assert kidding.due_date == scanned + timedelta(days=150)
    async with get_sessionmaker()() as db:
        audits = list((await db.execute(select(BreedingRecordAudit))).scalars())
    assert [row.action for row in audits] == ["RESULT_CORRECTED"]
    shelf = await w.shelf()
    marks = await w.cautions(await step(w.batch, DEWORM), [doe], shelf.four)
    assert ("LEVAMISOLE_LATE_PREGNANCY", doe) in marks
    left_out = await _ppr(w, doe)
    assert left_out is not None and left_out["reason"] == "PPR_LATE_PREGNANCY"
    reading = sample_of(seen, doe, "PREGNANCY_SCAN")["results"][0]
    await w.void_result(int(reading["id"]), "Another doe's scan")
    assert await _open(w, doe) == (said, None)
    (kidding,) = await _duties_of(doe, "kidding_due")
    assert kidding.due_date == said + timedelta(days=150)


async def test_a_record_only_a_scan_made_closes_with_it_and_opens_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-17 (V1, RRm5): 35 typed for 135: one record, re-opened at the true
    date; corrected to empty it closes with no loss, and she may be bred."""
    w, doe, _other = await _does(client, monkeypatch)
    w.at(30)
    seen = await w.visit(scans={doe: pregnant(35)})
    scan = sample_of(seen, doe, "PREGNANCY_SCAN")
    await w.void_result(int(scan["results"][0]["id"]), "135, not 35")
    assert [row.outcome for row in await w.pregnancies(doe)] == ["UNASSESSED"]
    corrected = await w.results(int(scan["id"]), [pregnant(135)])
    (record,) = await w.pregnancies(doe)
    assert (record.outcome, record.breeding_date) == (
        "CONFIRMED_PREGNANT",
        w.d(30) - timedelta(days=135),
    )
    await w.enter_again(corrected["sample"], OPEN_SCAN)
    (record,) = await w.pregnancies(doe)
    assert (record.outcome, record.loss_date) == ("UNASSESSED", None)


async def test_a_scan_corrected_to_not_sure_is_asked_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-17 (V1): nothing stands on it any more; the re-scan is asked."""
    w, doe, _other = await _does(client, monkeypatch)
    w.at(30)
    seen = await w.visit(scans={doe: pregnant(35)})
    await w.enter_again(sample_of(seen, doe, "PREGNANCY_SCAN"), NOT_SURE_SCAN)
    assert [row.outcome for row in await w.pregnancies(doe)] == ["UNASSESSED"]
    rescan = await w.one("quarantine_rescan")
    assert listed_on(rescan) == [doe]


async def test_a_scan_that_found_her_empty_after_all_gives_her_goat_pox(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-17 (V1): the wrong doe's scan: once corrected she is on the same goat
    pox list as her mate."""
    w, doe, other = await _does(client, monkeypatch, 20)
    await w.arrival([goat_row(goat, age_months="20") for goat in (doe, other)])
    await w.worked(25)
    w.at(30)
    seen = await w.visit(scans={doe: pregnant(35)})
    await w.sweep(31)
    assert doe not in await _goat_pox_goats(w)
    await w.enter_again(sample_of(seen, doe, "PREGNANCY_SCAN"), OPEN_SCAN)
    await w.sweep(31)
    assert {doe, other} <= await _goat_pox_goats(w)


async def _goat_pox_goats(w: World) -> set[int]:
    return {
        goat
        for task in await w.tasks(
            "quarantine_catch_up_goat_pox", "quarantine_goat_pox_open_females"
        )
        for goat in listed_on(task)
    }


async def test_a_scan_of_an_ended_pregnancy_never_dates_the_next(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-17 (EC9): scanned at 89 days, lost on day 33, served again on day 45:
    the old scan says nothing about the new pregnancy."""
    w, doe, _other = await _does(client, monkeypatch)
    await w.seller_says(doe, 60)
    w.at(30)
    await w.visit(scans={doe: pregnant(89)})
    w.at(33)
    (first,) = await w.pregnancies(doe)
    lost = await client.post(
        f"/api/breeding/{first.id}/abort",
        json={"loss_date": w.day.isoformat(), "cause": "UNKNOWN"},
        headers=w.headers,
    )
    assert lost.status_code == 200, lost.text
    w.at(80)
    second = await w.unrecorded_service(doe, w.d(45), confirmed_by="VET")
    assert second.status_code == 201, second.text
    await w.sweep(81)
    assert await _open(w, doe) == (w.d(45), None)
    assert (await w.pregnancies(doe))[0].outcome == "ABORTED"


async def test_a_scan_that_puts_the_service_in_the_shed_asks_the_owner(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-18, P5-80 (RC8, EC10): the seller's 45 days cannot be the pregnancy a
    scan finds at 22 days on day 30: that record closes with no loss, the owner
    records the service, which closes his duty; the void gives the seller's
    word back."""
    w, doe, _other = await _does(client, monkeypatch)
    await w.seller_says(doe, 45)
    w.at(30)
    seen = await w.visit(scans={doe: pregnant(22, gestation_confirmed=True)})
    (said,) = await w.pregnancies(doe)
    assert (said.outcome, said.loss_date) == ("UNASSESSED", None)
    duty = await w.one(OWNER)
    reading = sample_of(seen, doe, "PREGNANCY_SCAN")["results"][0]
    await w.void_result(int(reading["id"]), "Another doe's scan")
    assert await w.tasks(OWNER) == []
    assert (await w.pregnancies(doe))[0].outcome == "CONFIRMED_PREGNANT"
    await w.results(
        int(sample_of(seen, doe, "PREGNANCY_SCAN")["id"]), [pregnant(22, gestation_confirmed=True)]
    )
    assert [task.id for task in await w.tasks(OWNER)] != [duty.id]
    w.at(34)
    own = await w.unrecorded_service(doe, w.d(9), confirmed_by="VET")
    assert own.status_code == 201, own.text
    assert await w.tasks(OWNER) == []
    assert (await _open(w, doe))[0] == w.d(9)


# ---------------------------------------------------------------------------
# How far a scan may move a date (RR4, VR9, IR40)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("scanned", "moves"), [(77, False), (66, False), (90, True)])
async def test_a_scan_within_eight_days_moves_no_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, scanned: int, moves: bool
) -> None:
    """P5-80 (VR9): the seller's 45 days make 74 on day 30. Three days more or
    eight fewer are the scan's own error; sixteen more are not."""
    w, doe, _other = await _does(client, monkeypatch)
    await w.seller_says(doe, 45)
    w.at(30)
    await w.visit(scans={doe: pregnant(scanned)})
    service, kids = await _open(w, doe)
    assert kids == 2
    assert service == (w.d(30) - timedelta(days=scanned) if moves else BOUGHT - timedelta(days=45))
    assert await w.tasks(REVIEW) == []


@pytest.mark.parametrize("known_by", ["seller", "look"])
async def test_a_scan_much_earlier_changes_nothing_until_it_is_confirmed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, known_by: str
) -> None:
    """P5-80 (RR4, IR40): 35 typed for 135. The visit is saved and says so; her
    later stage stands for every dose until somebody answers 'yes, 35 is
    right'."""
    w, doe, other = await _does(client, monkeypatch)
    if known_by == "seller":
        await w.seller_says(doe, 105)
    else:
        rows = [goat_row(doe, age_months="30", visibly_late_pregnant=True), goat_row(other)]
        await w.arrival(rows)
    w.at(30)
    duty = await w.one("quarantine_vet_visit")
    asks = (await w.page(duty.id))["asks"]
    below = {
        row["animal_id"]: row["confirm_below_day"]
        for row in asks
        if row["kind"] == "PREGNANCY_SCAN"
    }
    assert below[doe] is not None and below[doe] > 35 and below[other] is None
    seen = await w.visit(scans={doe: pregnant(35)})
    (asked,) = await w.tasks(REVIEW)
    assert (asked.title_args or {})["problem"] == "SCAN_MUCH_EARLIER"
    assert (await w.done(asked.id)).status_code == 409
    if known_by == "seller":
        assert (await _open(w, doe))[0] == BOUGHT - timedelta(days=105)
    left_out = await _ppr(w, doe)
    assert left_out is not None and left_out["reason"] == "PPR_LATE_PREGNANCY"
    scan = sample_of(seen, doe, "PREGNANCY_SCAN")
    await w.enter_again(scan, pregnant(35, gestation_confirmed=True))
    assert (await _open(w, doe))[0] == w.d(30) - timedelta(days=35)
    assert await w.tasks(REVIEW) == []


@pytest.mark.parametrize(
    ("confirmed", "problem"), [(False, "SCAN_MUCH_EARLIER"), (True, "RECORDS_CONFLICT")]
)
async def test_two_scans_that_disagree_go_to_the_vet(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, confirmed: bool, problem: str
) -> None:
    """P5-80 (VRm3): two live scans five days apart, thirty days apart in what
    they say: the one that puts her earlier is questioned; confirmed, the two
    conflict."""
    w, doe, _other = await _does(client, monkeypatch)
    w.at(30)
    await w.visit(scans={doe: pregnant(60, gestation_confirmed=confirmed)})
    w.at(35)
    (record,) = await w.pregnancies(doe)
    from app.models import AnimalTestResult, AnimalTestSample, Farm

    async with get_sessionmaker()() as db:
        owner = (await db.get_one(Farm, w.farm_id)).owner_id
        again = AnimalTestSample(
            recorded_by_id=owner,
            farm_id=w.farm_id,
            animal_id=doe,
            purchase_batch_id=w.batch,
            kind="PREGNANCY_SCAN",
            sampled_on=w.day,
            tests_requested=["PREGNANCY_SCAN"],
        )
        db.add(again)
        await db.flush()
        db.add(
            AnimalTestResult(
                recorded_by_id=owner,
                farm_id=w.farm_id,
                sample_id=again.id,
                test="PREGNANCY_SCAN",
                result="PREGNANT",
                resulted_on=w.day,
                scan_route="TRANSABDOMINAL",
                gestation_day=95,
                kid_count=2,
            )
        )
        await db.commit()
    await w.sweep(35)
    (asked,) = await w.tasks(REVIEW)
    assert (asked.title_args or {})["problem"] == problem
    assert record.id == (await w.pregnancies(doe))[0].id


async def test_a_date_the_records_refuse_is_saved_and_reviewed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-92 (VRm4): 149 typed for a doeling of 9 months: she would have been
    served at 5 months. The form is saved, the record stays."""
    w, doe, other = await _does(client, monkeypatch, 9)
    await w.arrival([goat_row(goat, age_months="9") for goat in (doe, other)])
    await w.seller_says(doe, 30)
    w.at(30)
    saved = await w.visit(scans={doe: pregnant(149)})
    assert saved["task_status"] == "DONE"
    assert (await _open(w, doe))[0] == BOUGHT - timedelta(days=30)
    (asked,) = await w.tasks(REVIEW)
    assert (asked.title_args or {})["problem"] == "RECORDS_CONFLICT"


# ---------------------------------------------------------------------------
# The vet's look at arrival (W1, RC1, VR1, IR39)
# ---------------------------------------------------------------------------
async def _looked(w: World, doe: int, other: int) -> JsonObject:
    return await w.arrival(
        [
            goat_row(doe, age_months="30", visibly_late_pregnant=True),
            goat_row(other, age_months="30"),
        ]
    )


@pytest.mark.parametrize("seller_first", [True, False])
async def test_the_look_counts_whatever_the_seller_said(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, seller_first: bool
) -> None:
    """P5-28, P5-74 (W1, VR1): 55 days by the seller, a filling udder by the
    vet, in either order: no levamisole, not on the PPR list, and the review
    stays open. The vet's own record ends it."""
    w, doe, other = await _does(client, monkeypatch)
    if seller_first:
        await w.seller_says(doe, 55)
        await _looked(w, doe, other)
    else:
        await _looked(w, doe, other)
        w.at(2)
        await w.seller_says(doe, 56)
    shelf = await w.shelf()
    w.at(4)
    duty = await step(w.batch, DEWORM)
    assert ("LEVAMISOLE_LATE_PREGNANCY", doe) in await w.cautions(duty, [doe, other], shelf.four)
    own = await w.own_record(doe, shelf.but("levamisole"))
    assert own.status_code == 201, own.text
    (asked,) = await w.tasks(REVIEW)
    assert (asked.title_args or {})["problem"] == "ARRIVAL_LATE_PREGNANT"
    assert (await w.done(asked.id)).status_code == 409
    w.at(11)
    left_out = await _ppr(w, doe)
    assert left_out is not None and left_out["reason"] == "PPR_LATE_PREGNANCY"
    answered = await _correct_estimate(w, doe, gestation_day=70)
    assert answered.status_code == 200, answered.text
    assert answered.json()["confirmed_by"] == "VET"
    assert await w.tasks(REVIEW) == []
    assert await _ppr(w, doe) is None


@pytest.mark.parametrize("evidence", ["cleared by the vet", "scanned empty", "130 days", "kidded"])
async def test_what_ends_the_look(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, evidence: str
) -> None:
    """P5-74 (RC1, EC3, IR39): the vet's referenced clearance, an empty scan, a
    scan that agrees, or her kidding."""
    w, doe, other = await _does(client, monkeypatch)
    if evidence == "kidded":
        await w.seller_says(doe, 140)
    check = await _looked(w, doe, other)
    if evidence == "cleared by the vet":
        w.at(5)
        (finding,) = [row for row in check["findings"] if row["kind"] == "LATE_PREGNANT"]
        await w.clear(int(finding["id"]), "Bloat, not a pregnancy: vet note 12")
    elif evidence == "kidded":
        w.at(12)
        await w.kids(doe, "F")
    else:
        w.at(30)
        await w.visit(scans={doe: pregnant(130)} if evidence == "130 days" else None)
    await w.sweep()
    left = [(task.title_args or {})["problem"] for task in await w.tasks(REVIEW)]
    assert "ARRIVAL_LATE_PREGNANT" not in left


async def test_a_look_that_was_wrong_gives_her_ppr_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-07 (R5, T7): left out of the day-11 PPR for the look, she is scanned
    empty on day 30, a handling day: her PPR is asked on it."""
    w, doe, other = await _does(client, monkeypatch)
    await _looked(w, doe, other)
    # No fluke eggs, so no later drench spaces her vaccine.
    await w.pool(POOL_OK)
    await w.treated_all(4)
    w.at(11)
    assert await w.vaccinate(PPR) == [other]
    await w.sweep(12)
    assert await w.asked_of(doe, "quarantine_catch_up_ppr") == []
    w.at(30)
    await w.visit()
    assert await w.asked_of(doe, "quarantine_catch_up_ppr") == [("quarantine_catch_up_ppr", 30)]


async def test_the_pregnancy_form_knows_that_her_look_still_stands(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR39: 'who says how far on she is' decides whether the look ends, so the
    form's own goat list says for whom it must be answered."""
    w, doe, other = await _does(client, monkeypatch)
    check = await _looked(w, doe, other)

    async def asked_for() -> dict[int, bool]:
        listed = await client.get(
            "/api/breeding/candidates", params={"kind": "pregnancy_record"}, headers=w.headers
        )
        assert listed.status_code == 200, listed.text
        return {row["id"]: row["looks_late_pregnant"] for row in listed.json()["candidates"]}

    assert await asked_for() == {doe: True, other: False}
    w.at(5)
    (finding,) = [row for row in check["findings"] if row["kind"] == "LATE_PREGNANT"]
    await w.clear(int(finding["id"]))
    assert await asked_for() == {doe: False, other: False}


async def test_a_look_that_held_on_day_11_stays_a_verdict(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-08 (I11): she kidded on day 20 and scans empty on day 36: she was late
    on day 11, so her PPR is owed after the release, never re-planned now."""
    w, doe, other = await _does(client, monkeypatch)
    await w.seller_says(doe, 130)
    await _looked(w, doe, other)
    await w.treated_all(4)
    w.at(11)
    assert await w.vaccinate(PPR) == [other]
    w.at(20)
    await w.kids(doe, "M")
    w.at(36)
    await w.visit()
    await w.sweep(37)
    assert await w.asked_of(doe, "quarantine_catch_up_ppr") == []


# ---------------------------------------------------------------------------
# 'The estimate was wrong' (VR9, R19)
# ---------------------------------------------------------------------------
async def test_the_vet_says_the_estimate_was_wrong(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-92 (VR9): recorded pregnant on the seller's word, scanned empty. The
    vet closes the estimate: no loss, no investigation, an audit row with his
    name. The same key again answers the same; the closed record is refused."""
    w, doe, _other = await _does(client, monkeypatch)
    await w.seller_says(doe, 60)
    w.at(30)
    await w.visit()
    (asked,) = await w.tasks(REVIEW)
    assert (asked.title_args or {})["problem"] == "OPEN_BUT_RECORDED_PREGNANT"
    closed = await _correct_estimate(w, doe, not_pregnant=True)
    assert closed.status_code == 200, closed.text
    (record,) = await w.pregnancies(doe)
    assert (record.outcome, record.loss_date, record.expected_kidding_date) == (
        "UNASSESSED",
        None,
        None,
    )
    assert await w.tasks(REVIEW) == []
    assert await _duties_of(doe, "kidding_due", "pre_kidding_vaccine") == []
    async with get_sessionmaker()() as db:
        (audit,) = list((await db.execute(select(BreedingRecordAudit))).scalars())
    assert "Dr Rao" in (audit.reason or "")
    again = await client.post(
        f"/api/breeding/{record.id}/correct-estimate",
        json={
            "seen_on": w.day.isoformat(),
            "vet_name": "Dr Rao",
            "reason": "Twice",
            "not_pregnant": True,
        },
        headers={**w.headers, "Idempotency-Key": "estimate-again"},
    )
    assert again.status_code == 409, again.text


async def test_only_an_estimate_is_corrected(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-92: one answer, and a day the recorder's rules refuse is refused."""
    w, doe, _other = await _does(client, monkeypatch)
    await w.seller_says(doe, 60)
    w.at(10)
    both = await _correct_estimate(w, doe, gestation_day=70, not_pregnant=True)
    neither = await _correct_estimate(w, doe)
    early = await _correct_estimate(w, doe, gestation_day=3)
    assert [both.status_code, neither.status_code, early.status_code] == [422, 422, 422]
    assert (await _open(w, doe))[0] == BOUGHT - timedelta(days=60)


# ---------------------------------------------------------------------------
# After the release (VR5) and the doses before kidding (EC8, VR6)
# ---------------------------------------------------------------------------
async def _released(w: World, doe: int, scan: JsonObject | None) -> JsonObject:
    w.at(30)
    seen = await w.visit(scans={doe: scan} if scan is not None else None)
    w.at(45)
    await w.rest_done()
    released = await w.release()
    assert released.status_code == 200, released.text
    return sample_of(seen, doe, "PREGNANCY_SCAN")


async def test_a_scan_corrected_after_the_release_moves_her_on(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-81 (VR5): 40 typed for 140 and put right on day 46: she stands in the
    early pen at 156 days: her move and her kidding watch are asked at once."""
    w, doe, _other = await _does(client, monkeypatch)
    scan = await _released(w, doe, pregnant(35))
    assert (await w.goat(doe)).current_bucket == "PREGNANCY_EARLY"
    w.at(46)
    await w.enter_again(scan, pregnant(120))
    assert (await _open(w, doe))[0] == w.d(30) - timedelta(days=120)
    moves = await _duties_of(doe, "move_to_delivery", "move_to_pregnancy_late")
    assert moves and all(task.due_date <= w.d(47) for task in moves)
    assert await _duties_of(doe, "kidding_due")


async def test_a_doe_found_empty_after_the_release_leaves_the_pregnancy_pen(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-81 (VR5, RC8): the wrong doe's scan: today every move out of the pen
    was refused. The duty takes her to FOUNDATION."""
    w, doe, _other = await _does(client, monkeypatch)
    scan = await _released(w, doe, pregnant(60))
    w.at(46)
    await w.enter_again(scan, OPEN_SCAN)
    (leave,) = await _duties_of(doe, "leave_pregnancy_pen")
    assert await _duties_of(doe, "kidding_due", "pre_kidding_vaccine") == []
    done = await w.done(leave.id)
    assert done.status_code == 200, done.text
    assert (await w.goat(doe)).current_bucket == "FOUNDATION"


async def _pre_kidding(w: World, doe: int) -> list[tuple[str, int | None]]:
    keys = ("pre_kidding_vaccine", "pre_kidding_vaccine_booster", "pre_kidding_booster")
    return [(str(task.title_key), w.n(task.due_date)) for task in await _duties_of(doe, *keys)]


async def _give_pre_kidding(w: World, doe: int) -> None:
    """The first pending pre-kidding dose, on its day, through its duty."""
    keys = ("pre_kidding_vaccine", "pre_kidding_vaccine_booster", "pre_kidding_booster")
    task = (await _duties_of(doe, *keys))[0]
    w.at(max((task.due_date - BOUGHT).days + 1, 1))
    body = {
        "animal_id": doe,
        "type": "VACCINE",
        "task_id": task.id,
        "product_name": "ET + TT",
        "disease_target": "ET + TT",
        "date": w.day.isoformat(),
        "et_repeat_acknowledged": True,
    }
    given = await w.client.post("/api/health/events", json=body, headers=w.headers)
    assert given.status_code == 201, given.text


async def test_a_dose_given_for_the_wrong_date_is_owed_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-91 (VR6): 118 days by the seller, the dose given on day 1; the scan
    says 60 on day 30: both doses are asked again for her true date, inside the
    register's window (EKD-44 to EKD-14)."""
    w, doe, _other = await _does(client, monkeypatch)
    await w.seller_says(doe, 118)
    await _give_pre_kidding(w, doe)
    w.at(30)
    await w.visit(scans={doe: pregnant(60, gestation_confirmed=True)})
    kidding = w.d(30) + timedelta(days=90)
    doses = await _pre_kidding(w, doe)
    assert len(doses) == 2
    first, second = (w.d(int(day or 0)) for _key, day in doses)
    assert kidding - timedelta(days=44) <= first < second <= kidding - timedelta(days=14)


async def test_a_scan_three_days_off_asks_no_third_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-91 (EC8): both doses given, then a scan within its own error."""
    w, doe, _other = await _does(client, monkeypatch)
    await w.seller_says(doe, 100)
    await _give_pre_kidding(w, doe)
    await _give_pre_kidding(w, doe)
    assert await _pre_kidding(w, doe) == []
    w.at(30)
    await w.visit(scans={doe: pregnant(126)})
    assert await _pre_kidding(w, doe) == []


# ---------------------------------------------------------------------------
# A guard that rested on a wrong date (RC7, IR12)
# ---------------------------------------------------------------------------
async def test_a_quiet_period_from_a_wrong_date_gives_the_vaccines_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-79 (RC7, IR12): 130 days by the seller put day 11 in her quiet weeks;
    the day-30 scan says 60. PPR and FMD were never due to be withheld: both
    are planned again."""
    w, doe, other = await _does(client, monkeypatch)
    await w.seller_says(doe, 130)
    await w.treated_all(4)
    w.at(4)
    await w.vaccinate("quarantine_et_dose1")
    w.at(11)
    assert await w.vaccinate(PPR) == [other]
    w.at(30)
    await w.visit(scans={doe: pregnant(60, gestation_confirmed=True)})
    await w.sweep(31)
    asked = {key for key, _day in await w.asked_of(doe, "quarantine_catch_up_ppr")}
    assert asked == {"quarantine_catch_up_ppr"}
    assert await w.asked_of(other, "quarantine_catch_up_ppr") == []


async def test_a_bakrid_guard_goes_with_his_corrected_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-79 (RC7, IR12): held back as a Bakrid male; he is 6 months old by his
    teeth, so PPR is owed again before the release."""
    from app.simulation import market

    monkeypatch.setattr(
        market, "BAKRID_DATES_BY_YEAR", {**market.BAKRID_DATES_BY_YEAR, 2027: ((4, 8),)}
    )
    w = await World.start(client, monkeypatch)
    _batch, (male, young) = await w.buy(2, "M", 8)
    await own_age(male, add_months(BOUGHT, -16), BOUGHT)
    await own_age(young, add_months(BOUGHT, -6), BOUGHT)
    await w.treated_all(4)
    w.at(11)
    assert await w.vaccinate(PPR) == [young]
    await own_age(male, add_months(BOUGHT, -6), BOUGHT)
    await w.sweep(33)
    assert [key for key, _day in await w.asked_of(male, "quarantine_catch_up_ppr")] == [
        "quarantine_catch_up_ppr"
    ]
