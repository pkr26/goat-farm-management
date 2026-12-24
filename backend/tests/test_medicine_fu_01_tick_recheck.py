"""medicine-fu-01: the tick recheck and its follow-ups (test matrix T34, T35,
T42).

Principles audit pa-27 part 2 and OD-7: 5 to 7 days after a pen's treatment
the recheck duty counts the marked goats again. The verdict is judged on live
adult ticks (WAAVP 2022: 90%); FAILED needs at least 20 ticks counted before,
a confirmation of the counts and of the label application, and a COUNTED
check. A FAILED recheck re-treats the pen now with the next drug, and the
owner buys amitraz when the farm has none.
"""

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import text

from app.db import get_sessionmaker
from app.models import MAX_TASK_TITLE_LENGTH
from app.utils import today

from .conftest import owner_with_farm, provisioned_worker_login
from .medicine_fu_01_helpers import (
    CYPERMETHRIN,
    board,
    counted_pen,
    cypermethrin_product,
    farm_checks,
    farm_tasks,
    goats,
    pen_record,
    recheck,
)
from .medicine_register_helpers import days_ago, reason, record, register_product, sell
from .role_change_helpers import worker

TREATED = 6  # days ago: the window [treated + 5, treated + 7] holds today


async def _check_id(farm_id: int) -> int:
    checks = await farm_checks(farm_id)
    return checks[-1].id


async def _custom_worker(
    client: httpx.AsyncClient, owner: dict[str, str], email: str, permissions: list[str]
) -> dict[str, str]:
    role = await client.post(
        "/api/team/roles",
        json={"name": email.split("@")[0], "permissions": permissions},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Suresh",
            "email": email,
            "password": "workerpass123!",
            "role_id": role.json()["id"],
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    headers, _ = await provisioned_worker_login(client, email, "workerpass123!")
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}


# ---------------------------------------------------------------------------
# T34: the recheck's window, access and verdicts
# ---------------------------------------------------------------------------
async def test_t34_the_window_and_the_page_states(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids, _row = await counted_pen(client, owner, "RC-34W", treated=days_ago(TREATED))
    check_id = await _check_id(farm_id)
    goats_counts = [(animal_id, 1) for animal_id in ids]
    early = await recheck(
        client, owner, check_id, goats_counts, counted_on=days_ago(TREATED - 4), expect=422
    )
    assert reason(early) == "TICK_RECHECK_WINDOW"
    future = await recheck(
        client, owner, check_id, goats_counts, counted_on=today() + timedelta(days=1), expect=422
    )
    assert reason(future) == "TICK_RECHECK_WINDOW"
    detail = (await client.get(f"/api/health/tick-checks/{check_id}", headers=owner)).json()
    assert detail["window"] == "OPEN" and detail["can_recheck"] is True
    fresh, _ = await counted_pen(client, owner, "RC-34N", treated=today(), bucket="RESTING")
    fresh_id = await _check_id(farm_id)
    not_yet = (await client.get(f"/api/health/tick-checks/{fresh_id}", headers=owner)).json()
    assert not_yet["window"] == "NOT_YET" and not_yet["can_recheck"] is False
    refused = await recheck(client, owner, fresh_id, [(a, 0) for a in fresh], expect=422)
    assert reason(refused) == "TICK_RECHECK_WINDOW"
    # A closed window takes only a count made inside it, entered late (three
    # days pass: the check's dates move back, as the farm day moves on).
    late, _ = await counted_pen(
        client, owner, "RC-34C", treated=days_ago(TREATED), bucket="MALE_KIDS", sex="M"
    )
    late_id = await _check_id(farm_id)
    async with get_sessionmaker()() as db:
        await db.execute(
            text(
                "UPDATE tick_checks SET treated_on = treated_on - 3, "
                "recheck_from = recheck_from - 3, recheck_to = recheck_to - 3 WHERE id = :id"
            ),
            {"id": late_id},
        )
        await db.commit()
    closed = (await client.get(f"/api/health/tick-checks/{late_id}", headers=owner)).json()
    assert closed["window"] == "CLOSED" and closed["can_recheck"] is True
    late_counts = [(animal_id, 0) for animal_id in late]
    after = await recheck(client, owner, late_id, late_counts, expect=422)
    assert reason(after) == "TICK_RECHECK_WINDOW"
    inside = await recheck(client, owner, late_id, late_counts, counted_on=days_ago(2))
    assert inside.json()["result"] == "WORKED"


async def test_t34_access_follows_the_duty(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids, _row = await counted_pen(client, owner, "RC-34A", treated=days_ago(TREATED))
    check_id = await _check_id(farm_id)
    counts = [(animal_id, 0) for animal_id in ids]
    outsider = await _custom_worker(
        client, owner, "rc34-manage@example.com", ["health.view", "health.manage", "tasks.view"]
    )
    assert (await recheck(client, outsider, check_id, counts, expect=403)).status_code == 403
    viewer = await _custom_worker(client, owner, "rc34-view@example.com", ["health.view"])
    assert (await recheck(client, viewer, check_id, counts, expect=403)).status_code == 403
    other_owner = await owner_with_farm(client, email="rc34-other@farm.in", farm_name="Other")
    assert (await recheck(client, other_owner, check_id, counts, expect=404)).status_code == 404
    manager = await worker(client, owner, "MANAGER", "rc34-manager@example.com")
    done = await recheck(client, manager, check_id, counts)
    assert done.json()["result"] == "WORKED"
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    assert duty.status == "DONE"


async def test_t34_a_replay_returns_the_same_body_and_a_skipped_duty_refuses(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids, _row = await counted_pen(client, owner, "RC-34R", treated=days_ago(TREATED))
    check_id = await _check_id(farm_id)
    body = {"goats": [{"animal_id": animal_id, "ticks": 0} for animal_id in ids]}
    headers = {**owner, "Idempotency-Key": "rc-34-replay"}
    first = await client.post(
        f"/api/health/tick-checks/{check_id}/recheck", json=body, headers=headers
    )
    again = await client.post(
        f"/api/health/tick-checks/{check_id}/recheck", json=body, headers=headers
    )
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()
    other, _ = await counted_pen(
        client, owner, "RC-34S", treated=days_ago(TREATED), bucket="RESTING"
    )
    other_id = await _check_id(farm_id)
    duty = (await farm_tasks(farm_id, "tick_recheck"))[-1]
    skipped = await client.post(
        f"/api/tasks/{duty.id}/skip", json={"reason": "Window missed"}, headers=owner
    )
    assert skipped.status_code == 200, skipped.text
    refused = await recheck(client, owner, other_id, [(a, 0) for a in other], expect=409)
    assert refused.status_code == 409


async def test_t34_departed_uncounted_and_retreated_goats(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    product = await cypermethrin_product(client, owner)
    ids, _row = await counted_pen(
        client, owner, "RC-34D", treated=days_ago(TREATED), product_ids=[product]
    )
    check_id = await _check_id(farm_id)
    # Sold on day 4 (cypermethrin holds 3 days), before the recount.
    sold = await sell(client, owner, ids[0], days_ago(TREATED - 4))
    assert sold.status_code == 200, sold.text
    with_count = await recheck(client, owner, check_id, [(a, 0) for a in ids], expect=422)
    assert reason(with_count) == "TICK_CHECK_GOATS"
    assert with_count.json()["params"]["problem"] == "DEPARTED"
    detail = (await client.get(f"/api/health/tick-checks/{check_id}", headers=owner)).json()
    assert detail["goats"][0]["status"] == "SOLD"
    missing = await recheck(
        client, owner, check_id, [(ids[0], None), (ids[1], None), *[(a, 0) for a in ids[2:]]]
    )
    assert (missing.json()["result"], missing.json()["unclear_reason"]) == (
        "UNCLEAR",
        "GOAT_NOT_COUNTED",
    )


async def test_t34_every_goat_gone_and_a_retreatment(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    product = await cypermethrin_product(client, owner)
    ids, _row = await counted_pen(
        client, owner, "RC-34G", treated=days_ago(TREATED), counts=(10, 12), product_ids=[product]
    )
    check_id = await _check_id(farm_id)
    for animal_id in ids:
        assert (await sell(client, owner, animal_id, days_ago(1))).status_code == 200
    gone = await recheck(client, owner, check_id, [(a, None) for a in ids])
    assert (gone.json()["result"], gone.json()["unclear_reason"]) == ("UNCLEAR", "NONE_LEFT")
    again, _ = await counted_pen(
        client, owner, "RC-34T", treated=days_ago(TREATED), bucket="RESTING", counts=(10, 12)
    )
    again_id = await _check_id(farm_id)
    await record(
        client,
        owner,
        animal_id=again[0],
        type="TREATMENT",
        product_name=CYPERMETHRIN,
        route="TOPICAL",
        date=days_ago(TREATED - 4),
    )
    retreated = await recheck(client, owner, again_id, [(a, 9) for a in again])
    assert (retreated.json()["result"], retreated.json()["unclear_reason"]) == (
        "UNCLEAR",
        "RETREATED",
    )


async def test_t34_the_verdicts(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])

    async def judged(
        prefix: str,
        bucket: str,
        counts: tuple[int, ...],
        after: list[int],
        *,
        acks: bool = False,
        sex: str = "F",
        **body: Any,
    ) -> httpx.Response:
        ids, _ = await counted_pen(
            client,
            owner,
            prefix,
            treated=days_ago(TREATED),
            counts=counts,
            bucket=bucket,
            sex=sex,
            acks=[{"kind": "ACARICIDE_FAILED", "animal_id": None}] if acks else None,
        )
        check_id = await _check_id(farm_id)
        return await recheck(
            client, owner, check_id, list(zip(ids, after, strict=True)), expect=None, **body
        )

    worked = await judged("RC-34V1", "FOUNDATION", (10, 8, 6, 9, 7), [1, 1, 1, 1, 0])
    assert worked.status_code == 200
    assert (worked.json()["result"], worked.json()["efficacy_percent"]) == ("WORKED", 90.0)
    ask = await judged("RC-34V2", "RESTING", (10, 8, 6, 9, 7), [1, 1, 1, 1, 1])
    assert ask.status_code == 409 and reason(ask) == "TICK_FAILURE_CONFIRM"
    assert ask.json()["params"] == {"efficacy_percent": 87.5, "ticks_before": 40, "ticks_after": 5}
    check_id = await _check_id(farm_id)
    detail = (await client.get(f"/api/health/tick-checks/{check_id}", headers=owner)).json()
    marked = [goat["animal_id"] for goat in detail["goats"]]
    poorly = await recheck(
        client,
        owner,
        check_id,
        list(zip(marked, [1, 1, 1, 1, 1], strict=True)),
        failure_confirmed=True,
        application_ok=False,
    )
    assert (poorly.json()["result"], poorly.json()["unclear_reason"]) == ("UNCLEAR", "APPLICATION")
    failed = await judged(
        "RC-34V3",
        "MALE_KIDS",
        (10, 8, 6, 9, 7),
        [1, 1, 1, 1, 1],
        sex="M",
        failure_confirmed=True,
        application_ok=True,
    )
    assert (failed.json()["result"], failed.json()["efficacy_percent"]) == ("FAILED", 87.5)
    few = await judged("RC-34V4", "FEMALE_KIDS", (3, 3, 3, 3), [1, 1, 0, 1], acks=True)
    assert (few.json()["result"], few.json()["unclear_reason"]) == ("UNCLEAR", "FEW_TICKS")
    # After the failure above the farm's drug is amitraz: a cypermethrin pen
    # is cautioned, so this one is treated with amitraz.
    ids, _ = await counted_pen(
        client,
        owner,
        "RC-34V5",
        treated=days_ago(TREATED),
        counts=(3, 3, 3, 3),
        bucket="RESTING",
        product_name="Amitraz 12.5%",
        extra_goats=0,
    )
    small = await recheck(
        client, owner, await _check_id(farm_id), list(zip(ids, [0, 0, 0, 1], strict=True))
    )
    assert small.json()["result"] == "WORKED"


async def test_t34_a_recheck_counted_only_after_never_fails(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    for prefix, bucket, after, result in (
        ("RC-34U1", "FOUNDATION", [0, 0, 0], ("WORKED", None)),
        ("RC-34U2", "RESTING", [0, 2, 0], ("UNCLEAR", "NO_BEFORE_COUNT")),
    ):
        ids = await goats(client, owner, prefix, 4, bucket=bucket)
        await pen_record(
            client,
            owner,
            ids,
            bucket=bucket,
            type="TREATMENT",
            product_name=CYPERMETHRIN,
            route="TOPICAL",
            date=days_ago(TREATED),
            tick_check={"answer": "NOT_COUNTED"},
        )
        check_id = await _check_id(farm_id)
        detail = (await client.get(f"/api/health/tick-checks/{check_id}", headers=owner)).json()
        assert sorted(item["animal_id"] for item in detail["pickable"]) == ids
        resp = await recheck(
            client,
            owner,
            check_id,
            list(zip(ids[:3], after, strict=True)),
            failure_confirmed=True,
            application_ok=True,
        )
        assert (resp.json()["result"], resp.json()["unclear_reason"]) == result


# ---------------------------------------------------------------------------
# T35: what a FAILED recheck leaves on the board
# ---------------------------------------------------------------------------
async def _failed(
    client: httpx.AsyncClient, owner: dict[str, str], prefix: str, bucket: str
) -> int:
    farm_id = int(owner["X-Farm-Id"])
    ids, _ = await counted_pen(
        client, owner, prefix, treated=days_ago(TREATED), counts=(10, 10, 10, 10), bucket=bucket
    )
    check_id = await _check_id(farm_id)
    resp = await recheck(
        client, owner, check_id, [(a, 2) for a in ids], failure_confirmed=True, application_ok=True
    )
    assert resp.json()["result"] == "FAILED"
    return check_id


async def test_t35_a_failure_re_treats_the_pen_and_the_owner_buys_amitraz(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    check_id = await _failed(client, owner, "RC-35A", "FOUNDATION")
    (retreat,) = await farm_tasks(farm_id, "tick_retreat")
    assert retreat.category == "SPRAYING" and retreat.due_date == today()
    assert retreat.title_args["next"] == "AMITRAZ"
    assert retreat.title_args["check_id"] == check_id
    assert len(retreat.title) <= MAX_TASK_TITLE_LENGTH
    (buy,) = await farm_tasks(farm_id, "buy_tick_drug")
    assert buy.category == "OTHER" and buy.assigned_role_id is None
    out = next(item for item in await board(client, owner) if item["id"] == retreat.id)
    assert out["treatment_record_url"] == "/health/new?create=1&type=TREATMENT"
    assert out["requires_form"] is False
    detail = (await client.get(f"/api/health/tick-checks/{check_id}", headers=owner)).json()
    assert sorted(detail["follow_up_task_ids"]) == sorted([retreat.id, buy.id])


async def test_t35_no_buy_duty_with_amitraz_on_the_list_and_none_for_worked(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await register_product(
        client,
        owner,
        "Amitraz 12.5% EC",
        route="TOPICAL",
        composition="Amitraz 12.5% w/v",
        ingredients=[("amitraz", 125)],
    )
    await _failed(client, owner, "RC-35B", "FOUNDATION")
    assert len(await farm_tasks(farm_id, "tick_retreat")) == 1
    assert await farm_tasks(farm_id, "buy_tick_drug") == []
    ids, _ = await counted_pen(
        client,
        owner,
        "RC-35W",
        treated=days_ago(TREATED),
        bucket="RESTING",
        product_name="Amitraz 12.5%",
    )
    check_id = await _check_id(farm_id)
    await recheck(client, owner, check_id, [(a, 0) for a in ids])
    assert len(await farm_tasks(farm_id, "tick_retreat")) == 1


# ---------------------------------------------------------------------------
# T42: the list and the detail
# ---------------------------------------------------------------------------
async def test_t42_the_list_and_detail(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await counted_pen(client, owner, "RC-42A", treated=days_ago(3))
    await counted_pen(client, owner, "RC-42B", treated=days_ago(1), bucket="RESTING")
    listed = (await client.get("/api/health/tick-checks", headers=owner)).json()
    assert listed["total"] == 2
    assert [item["treated_on"] for item in listed["checks"]] == [
        days_ago(1).isoformat(),
        days_ago(3).isoformat(),
    ]
    check_id = await _check_id(farm_id)
    detail = (await client.get(f"/api/health/tick-checks/{check_id}", headers=owner)).json()
    assert len(detail["goats"]) == 5
    assert detail["goats"][0]["animal_tag"].startswith("RC-42B")
    assert detail["tick_drug"] == {"drug": "PYRETHROID", "failures": []}
    assert detail["task_status"] == "PENDING"
    other = await owner_with_farm(client, email="rc42-other@farm.in", farm_name="Other")
    assert (
        await client.get(f"/api/health/tick-checks/{check_id}", headers=other)
    ).status_code == 404
    assert (await client.get("/api/health/tick-checks", headers=other)).json()["total"] == 0
