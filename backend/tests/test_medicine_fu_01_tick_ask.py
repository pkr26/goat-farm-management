"""medicine-fu-01: a pen's acaricide treatment asks the tick question (test
matrix T30-T33, T44).

Principles audit pa-27 part 2 and owner decision OD-7: before a pen (or a
quarantine batch) is treated for ticks, the crew counts the live adult ticks
on 5 goats by ear tag (never a late-pregnant or kidding doe, never one given
an acaricide in the 7 days before), and a recheck duty counts them again 5 to
7 days later. The medicine check and the write ask with one function
(services/tick_checks.tick_check_ask).
"""

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import event, select

from app.db import get_engine, get_sessionmaker
from app.models import MAX_TASK_TITLE_LENGTH, Animal, Task
from app.utils import today

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import (
    CYPERMETHRIN,
    NO_TICKS,
    board,
    check_goats,
    counted,
    farm_checks,
    farm_tasks,
    goats,
    medicine_check,
    pen_record,
    pregnant,
)
from .medicine_register_helpers import days_ago, make_goat, reason, record, set_bucket

PEN_TREATMENT: dict[str, Any] = {
    "type": "TREATMENT",
    "product_name": CYPERMETHRIN,
    "route": "TOPICAL",
}


async def _batch(
    client: httpx.AsyncClient, owner: dict[str, str], count: int
) -> tuple[int, list[int]]:
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": days_ago(2).isoformat(),
            "count": count,
            "sex": "F",
            "avg_age_months": 8,
            "create_animals": True,
        },
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    batch_id = int(resp.json()["id"])
    async with get_sessionmaker()() as db:
        ids = sorted(
            (
                await db.execute(select(Animal.id).where(Animal.purchase_batch_id == batch_id))
            ).scalars()
        )
    return batch_id, ids


# ---------------------------------------------------------------------------
# T30: when the question is asked
# ---------------------------------------------------------------------------
async def test_t30_a_pen_or_batch_acaricide_treatment_asks_the_tick_question(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    ids = await goats(client, owner, "TA-30", 8)
    check = await medicine_check(
        client, owner, scope="bucket", bucket="FOUNDATION", animal_ids=ids, **PEN_TREATMENT
    )
    ask = check["tick_check"]
    assert ask["asked"] is True and ask["reason"] == "ASK"
    assert ask["count_goats"] == 5
    assert ask["treated_on"] == today().isoformat()
    assert ask["recheck_from"] == (today() + timedelta(days=5)).isoformat()
    assert ask["recheck_to"] == (today() + timedelta(days=7)).isoformat()
    assert ask["substances"] == ["cypermethrin"] and ask["classes"] == ["PYRETHROID"]
    assert sorted(ask["eligible_animal_ids"]) == ids
    assert check["tick_drug"] == {"drug": "PYRETHROID", "failures": []}
    batch_id, batch_ids = await _batch(client, owner, 3)
    batch = await medicine_check(
        client,
        owner,
        scope="batch",
        purchase_batch_id=batch_id,
        animal_ids=batch_ids,
        **PEN_TREATMENT,
    )
    assert batch["tick_check"]["asked"] is True
    assert batch["tick_check"]["count_goats"] == 3
    # An older client sends no pen: asked, without the dedupe.
    old = await medicine_check(client, owner, scope="bucket", animal_ids=ids, **PEN_TREATMENT)
    assert old["tick_check"]["asked"] is True


async def test_t30_no_question_off_a_pens_tick_treatment(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    ids = await goats(client, owner, "TA-30N", 3)
    single = await medicine_check(client, owner, animal_ids=ids[:1], **PEN_TREATMENT)
    assert single["tick_check"] is None
    drench = await medicine_check(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        animal_ids=ids,
        type="DEWORMING",
        product_name="Fenbendazole",
    )
    assert drench["tick_check"] is None
    footbath = await medicine_check(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        animal_ids=ids,
        type="FOOTBATH",
        product_name=CYPERMETHRIN,
    )
    assert footbath["tick_check"] is None
    late = await goats(client, owner, "TA-30L", 2, bucket="RESTING")
    for animal_id in late:
        await set_bucket(animal_id, "PREGNANCY_LATE")
    spot = await medicine_check(
        client, owner, scope="bucket", bucket="PREGNANCY_LATE", animal_ids=late, **PEN_TREATMENT
    )
    assert spot["tick_check"]["asked"] is False
    assert spot["tick_check"]["reason"] == "SPOT_ONLY_PEN"
    old = await medicine_check(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        animal_ids=ids,
        date=days_ago(8),
        **PEN_TREATMENT,
    )
    assert old["tick_check"]["asked"] is False and old["tick_check"]["reason"] == "LATE"


# ---------------------------------------------------------------------------
# T31: the write's validation
# ---------------------------------------------------------------------------
async def test_t31_the_write_refuses_a_missing_or_wrong_tick_answer(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, "TA-31", 6)
    missing = await pen_record(client, owner, ids, expect=422, **PEN_TREATMENT)
    assert reason(missing) == "TICK_CHECK_REQUIRED"
    few = await pen_record(
        client,
        owner,
        ids,
        expect=422,
        **PEN_TREATMENT,
        tick_check=counted(ids[:4], [5, 5, 5, 5]),
    )
    assert reason(few) == "TICK_CHECK_GOATS"
    assert few.json()["params"]["problem"] == "TOO_FEW"
    outsider = (await make_goat(client, owner, "TA-31X"))["id"]
    stranger = await pen_record(
        client,
        owner,
        ids,
        expect=422,
        **PEN_TREATMENT,
        tick_check=counted([*ids[:4], outsider], [5, 5, 5, 5, 5]),
    )
    assert stranger.json()["params"]["problem"] == "NOT_ON_RECORD"
    zero = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": ids,
            **PEN_TREATMENT,
            "tick_check": counted(ids[:5], [0, 5, 5, 5, 5]),
        },
        headers=owner,
    )
    assert zero.status_code == 422
    goats_with_no_ticks = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": ids,
            **PEN_TREATMENT,
            "tick_check": {"answer": "NO_TICKS", "marked": [{"animal_id": ids[0], "ticks": 3}]},
        },
        headers=owner,
    )
    assert goats_with_no_ticks.status_code == 422
    late = await pen_record(
        client,
        owner,
        ids,
        expect=422,
        **PEN_TREATMENT,
        date=days_ago(8),
        tick_check=NO_TICKS,
    )
    assert reason(late) == "TICK_RECHECK_WINDOW"
    assert await farm_checks(farm_id) == []


async def test_t31_late_pregnant_and_recently_treated_goats_are_never_counted(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, "TA-31P", 7)
    await pregnant(ids[0], farm_id, today() - timedelta(days=110))
    await record(
        client,
        owner,
        animal_id=ids[1],
        type="TREATMENT",
        product_name="Amitraz 12.5%",
        route="TOPICAL",
        date=days_ago(1),
        medicine_cautions_acknowledged=[{"kind": "NON_PYRETHROID_ACARICIDE", "animal_id": None}],
    )
    check = await medicine_check(
        client, owner, scope="bucket", bucket="FOUNDATION", animal_ids=ids, **PEN_TREATMENT
    )
    ask = check["tick_check"]
    assert ask["count_goats"] == 5
    assert sorted(ask["eligible_animal_ids"]) == ids[2:]
    assert {(item["animal_id"], item["why"]) for item in ask["ineligible"]} == {
        (ids[0], "LATE_PREGNANT"),
        (ids[1], "RECENTLY_TREATED"),
    }
    for marked, problem in ((ids[0], "LATE_PREGNANT"), (ids[1], "RECENTLY_TREATED")):
        refused = await pen_record(
            client,
            owner,
            ids,
            expect=422,
            **PEN_TREATMENT,
            tick_check=counted([marked, *ids[3:7]], [5, 5, 5, 5, 5]),
        )
        assert refused.json()["params"]["problem"] == problem
        assert refused.json()["params"]["tags"]
    duplicate = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": ids,
            **PEN_TREATMENT,
            "tick_check": counted([ids[2], ids[2], ids[3], ids[4], ids[5]], [5, 5, 5, 5, 5]),
        },
        headers=owner,
    )
    assert duplicate.status_code == 422


async def test_t31_a_pen_of_three_counts_its_three(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    ids = await goats(client, owner, "TA-31T", 3)
    rows = (
        await pen_record(client, owner, ids, **PEN_TREATMENT, tick_check=counted(ids, [4, 6, 8]))
    ).json()
    assert len(rows) == 3


# ---------------------------------------------------------------------------
# T32: what a save creates
# ---------------------------------------------------------------------------
async def test_t32_a_counted_save_creates_the_check_its_goats_and_the_recheck_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, "TA-32", 6)
    rows = (
        await pen_record(
            client, owner, ids, **PEN_TREATMENT, tick_check=counted(ids[:5], [12, 9, 7, 15, 6])
        )
    ).json()
    (check,) = await farm_checks(farm_id)
    assert check.answer == "COUNTED"
    assert check.classes == ["PYRETHROID"] and check.substances == ["cypermethrin"]
    assert check.treated_on == today()
    assert check.recheck_from == today() + timedelta(days=5)
    assert check.recheck_to == today() + timedelta(days=7)
    assert check.entry_id == rows[0]["entry_id"]
    marked = await check_goats(check.id)
    by_animal = {row["animal_id"]: row["id"] for row in rows}
    assert [(goat.animal_id, goat.ticks_before) for goat in marked] == list(
        zip(ids[:5], [12, 9, 7, 15, 6], strict=True)
    )
    assert all(goat.health_event_id == by_animal[goat.animal_id] for goat in marked)
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    assert duty.category == "SPRAYING" and duty.status == "PENDING"
    assert duty.due_date == today() + timedelta(days=5)
    assert duty.title_args["counted"] is True
    assert duty.title_args["check_id"] == check.id
    assert check.task_id == duty.id
    out = next(item for item in await board(client, owner) if item["id"] == duty.id)
    assert out["action_url"] == f"/health/tick-checks/{check.id}"
    assert out["requires_form"] is True
    assert out["treatment_record_url"] is None
    assert len(out["title"]) <= MAX_TASK_TITLE_LENGTH


async def test_t32_other_answers_and_long_tags(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    plain = await goats(client, owner, "TA-32N", 3)
    await pen_record(client, owner, plain, **PEN_TREATMENT, tick_check={"answer": "NOT_COUNTED"})
    (uncounted,) = await farm_tasks(farm_id, "tick_recheck")
    assert uncounted.title_args["counted"] is False
    lice = await goats(client, owner, "TA-32L", 2, bucket="MALE_KIDS", sex="M")
    await pen_record(client, owner, lice, bucket="MALE_KIDS", **PEN_TREATMENT, tick_check=NO_TICKS)
    dip = await goats(client, owner, "TA-32D", 2, bucket="FEMALE_KIDS")
    await pen_record(
        client,
        owner,
        dip,
        bucket="FEMALE_KIDS",
        **PEN_TREATMENT,
        tick_check={"answer": "TEST_DIP"},
    )
    checks = await farm_checks(farm_id)
    assert [item.answer for item in checks] == ["NOT_COUNTED", "NO_TICKS", "TEST_DIP"]
    assert [item.task_id is not None for item in checks] == [True, False, False]
    assert len(await farm_tasks(farm_id, "tick_recheck")) == 1
    long_ids = sorted(
        [
            (await make_goat(client, owner, f"{n}{'L' * 49}", bucket="RESTING"))["id"]
            for n in range(5)
        ]
    )
    await pen_record(
        client,
        owner,
        long_ids,
        bucket="RESTING",
        **PEN_TREATMENT,
        tick_check=counted(long_ids, [5, 5, 5, 5, 5]),
    )
    duty = (await farm_tasks(farm_id, "tick_recheck"))[-1]
    assert len(duty.title) <= MAX_TASK_TITLE_LENGTH
    assert " +" in duty.title


# ---------------------------------------------------------------------------
# T33: one check per treatment, and races
# ---------------------------------------------------------------------------
async def test_t33_a_second_set_of_the_same_pen_is_not_asked_again(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, "TA-33", 8)
    await pen_record(
        client, owner, ids[:5], **PEN_TREATMENT, tick_check=counted(ids[:5], [5, 6, 7, 8, 9])
    )
    (first,) = await farm_checks(farm_id)
    again = await medicine_check(
        client, owner, scope="bucket", bucket="FOUNDATION", animal_ids=ids[5:], **PEN_TREATMENT
    )
    assert again["tick_check"]["asked"] is False
    assert again["tick_check"]["reason"] == "SAME_TREATMENT"
    assert again["tick_check"]["existing_check_id"] == first.id
    await pen_record(client, owner, ids[5:], **PEN_TREATMENT)
    assert len(await farm_checks(farm_id)) == 1
    # An amitraz pen the same day is another class: asked (for goats no
    # acaricide met yet).
    fresh = await goats(client, owner, "TA-33F", 2)
    amitraz = await medicine_check(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        animal_ids=fresh,
        type="TREATMENT",
        product_name="Amitraz 12.5%",
        route="TOPICAL",
    )
    assert amitraz["tick_check"]["asked"] is True
    assert amitraz["tick_check"]["count_goats"] == 2
    # A set saved under yesterday's treatment, dosed today, is that treatment.
    rest = await goats(client, owner, "TA-33Y", 7, bucket="RESTING")
    await pen_record(
        client,
        owner,
        rest[:5],
        bucket="RESTING",
        **PEN_TREATMENT,
        date=days_ago(1),
        tick_check=counted(rest[:5], [5, 5, 5, 5, 5]),
    )
    dosed_today = await medicine_check(
        client,
        owner,
        scope="bucket",
        bucket="RESTING",
        animal_ids=rest[5:],
        date=days_ago(1),
        dosed_on=today(),
        **PEN_TREATMENT,
    )
    assert dosed_today["tick_check"]["reason"] == "SAME_TREATMENT"


async def test_t33_a_test_dip_the_day_before_still_asks_a_counted_one_does_not(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    ids = await goats(client, owner, "TA-33D", 7)
    await pen_record(
        client, owner, ids[:2], **PEN_TREATMENT, date=days_ago(1), tick_check={"answer": "TEST_DIP"}
    )
    after_dip = await medicine_check(
        client, owner, scope="bucket", bucket="FOUNDATION", animal_ids=ids, **PEN_TREATMENT
    )
    assert after_dip["tick_check"]["asked"] is True
    # The goats dipped the day before cannot be counted.
    assert set(after_dip["tick_check"]["eligible_animal_ids"]) == set(ids[2:])
    other = await goats(client, owner, "TA-33C", 6, bucket="RESTING")
    await pen_record(
        client,
        owner,
        other[:5],
        bucket="RESTING",
        **PEN_TREATMENT,
        date=days_ago(1),
        tick_check=counted(other[:5], [5, 5, 5, 5, 5]),
    )
    next_day = await medicine_check(
        client, owner, scope="bucket", bucket="RESTING", animal_ids=other[5:], **PEN_TREATMENT
    )
    assert next_day["tick_check"]["asked"] is False
    assert next_day["tick_check"]["reason"] == "SAME_TREATMENT"


async def test_t33_an_answer_sent_when_not_asked(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, "TA-33R", 10)
    await pen_record(
        client, owner, ids[:5], **PEN_TREATMENT, tick_check=counted(ids[:5], [5, 5, 5, 5, 5])
    )
    # Two tablets: the second set's counts are kept as their own check.
    await pen_record(
        client, owner, ids[5:], **PEN_TREATMENT, tick_check=counted(ids[5:], [4, 4, 4, 4, 4])
    )
    assert len(await farm_checks(farm_id)) == 2
    assert len(await farm_tasks(farm_id, "tick_recheck")) == 2
    more = await goats(client, owner, "TA-33S", 2)
    await pen_record(client, owner, more, **PEN_TREATMENT, tick_check=NO_TICKS)
    assert len(await farm_checks(farm_id)) == 2


# ---------------------------------------------------------------------------
# T44: statements constant in the pen's size
# ---------------------------------------------------------------------------
async def _selects(client: httpx.AsyncClient, owner: dict[str, str], body: dict[str, Any]) -> int:
    count = 0

    def before(*_args: object, **_kwargs: object) -> None:
        nonlocal count
        statement = str(_args[2]) if len(_args) > 2 else ""
        if statement.lstrip().upper().startswith("SELECT"):
            count += 1

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", before)
    try:
        await medicine_check(client, owner, **body)
    finally:
        event.remove(engine, "before_cursor_execute", before)
    return count


async def test_t44_the_checks_statements_do_not_grow_with_the_pen(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    small = await goats(client, owner, "TA-44S", 2)
    large = await goats(client, owner, "TA-44L", 12, bucket="RESTING")
    base = {"scope": "bucket", **PEN_TREATMENT}
    assert await _selects(client, owner, {**base, "bucket": "FOUNDATION", "animal_ids": small}) == (
        await _selects(client, owner, {**base, "bucket": "RESTING", "animal_ids": large})
    )
    oxy = {"scope": "bucket", "type": "TREATMENT", "product_name": "Enrofloxacin", "route": "IM"}
    assert await _selects(client, owner, {**oxy, "bucket": "FOUNDATION", "animal_ids": small}) == (
        await _selects(client, owner, {**oxy, "bucket": "RESTING", "animal_ids": large})
    )
    async with get_sessionmaker()() as db:
        assert (
            list((await db.execute(select(Task).where(Task.title_key == "tick_recheck"))).scalars())
            == []
        )
