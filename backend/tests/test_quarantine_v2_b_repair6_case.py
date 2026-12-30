"""Repair 6 of quarantine-v2 round B: the second blood test of a swollen
testicle, and the home herd's test on a farm with nobody to bleed.

R43: a buck with a swollen testicle whose first RBPT is negative is bled again
30 days later, RBPT and iELISA or CFT on the same serum. One of the two
confirmation tests is required, blood at the laboratory is waited for, and
saving what the form sends asks nothing a second time.
"""

from __future__ import annotations

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal
from app.services.test_results import BRUCELLOSIS_HOME_HERD_TEST_KEY

from .quarantine_v2_b_helpers import goat_row, lab, sample_of, samples_of
from .quarantine_v2_b_world import World
from .quarantine_v2_helpers import listed_on
from .type_helpers import JsonObject

RBPT = "quarantine_brucellosis_rbpt"
CONFIRM = "quarantine_brucellosis_confirm"
RESAMPLE = "quarantine_resample"
HERD = "herd_test_sample"
CASE_ASKS = (RBPT, CONFIRM, "quarantine_brucellosis_reconfirm", RESAMPLE, HERD)
SAMPLES = "/api/health/test-results/samples"


async def _second_blood(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, day: int = 31
) -> tuple[World, int]:
    """A buck bought for breeding with a swollen testicle: RBPT negative on day 1,
    his second blood due on day 31."""
    w = await World.start(client, monkeypatch)
    _batch, (buck, mate) = await w.buy(2, "M", 20, purpose="BREEDING_SIRE")
    await w.arrival([goat_row(buck, findings=["ORCHITIS"]), goat_row(mate)])
    await w.sampled(RBPT, buck, "SERUM", lab("RBPT", "NEGATIVE"))
    assert await w.asked(*CASE_ASKS) == [(RBPT, 31)]
    await w.sweep(day)
    return w, buck


async def test_the_second_blood_of_a_swollen_testicle_requires_its_confirmation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-21 (blocking issue 4): the form is told that one of iELISA and CFT is
    needed, blood sent for the RBPT alone is refused with what to do, and the
    buck keeps his one duty."""
    w, buck = await _second_blood(client, monkeypatch)
    duty = await w.one(RBPT)
    (ask,) = (await w.page(duty.id))["asks"]
    assert (ask["tests"], ask["choices"], ask["optional"]) == (
        ["RBPT"],
        ["IELISA", "CFT"],
        [],
    )
    body: JsonObject = {
        "task_id": duty.id,
        "sampled_on": w.day.isoformat(),
        "rows": [{"animal_id": buck, "kind": "SERUM", "tests": ["RBPT"], "results": []}],
    }
    refused = await client.post(SAMPLES, json=body, headers=w.headers)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "Name the confirmation test: iELISA or CFT"
    assert len(await samples_of(buck)) == 1
    assert await w.asked(*CASE_ASKS) == [(RBPT, 31)]


@pytest.mark.parametrize("confirmation", [None, "IELISA", "CFT"])
async def test_the_second_blood_is_taken_once_and_waited_for(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, confirmation: str | None
) -> None:
    """RB6-21: saved as the form comes (None: a client that names no test), the
    duty closes and nothing asks him again while the blood is at the laboratory;
    both negative clear him."""
    w, buck = await _second_blood(client, monkeypatch)
    duty = await w.one(RBPT)
    row: JsonObject = {"animal_id": buck, "kind": "SERUM", "results": []}
    if confirmation is not None:
        row["tests"] = ["RBPT", confirmation]
    taken = sample_of(await w.samples(duty.id, [row]), buck, "SERUM")
    sent = confirmation or "IELISA"
    assert taken["tests_requested"] == ["RBPT", sent]
    for day in (31, 32, 45):
        await w.sweep(day)
        assert await w.asked(*CASE_ASKS) == [], day
    assert await w.cases(buck) == [("ORCHITIS", "OPEN")]
    await w.results(int(taken["id"]), [lab("RBPT", "NEGATIVE"), lab(sent, "NEGATIVE")])
    assert await w.cases(buck) == [("ORCHITIS", "NEGATIVE")]
    await w.sweep(46)
    assert await w.asked(*CASE_ASKS) == []


async def test_an_rbpt_read_beside_the_pen_asks_the_confirmation_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-21: the RBPT read with its row stands alone; what is still missing, the
    iELISA or CFT, is the case's one next ask, never the RBPT again."""
    w, buck = await _second_blood(client, monkeypatch)
    await w.sampled(RBPT, buck, "SERUM", lab("RBPT", "NEGATIVE"))
    assert await w.asked(*CASE_ASKS) == [(CONFIRM, 31)]
    await w.sweep(32)
    assert await w.asked(*CASE_ASKS) == [(CONFIRM, 31)]
    await w.confirm(buck, "NEGATIVE")
    assert await w.asked(*CASE_ASKS) == []
    assert await w.cases(buck) == [("ORCHITIS", "NEGATIVE")]


@pytest.mark.parametrize(
    ("read", "asked"),
    [
        ("NEGATIVE", [(CONFIRM, 34)]),
        ("POSITIVE", [(CONFIRM, 34)]),
        # A tube that could not be read is no negative: both tests again, the
        # day after the laboratory said so.
        ("SAMPLE_FAILED", [(RBPT, 35)]),
    ],
)
async def test_blood_of_the_vets_visit_still_at_the_laboratory_is_waited_for(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    read: str,
    asked: list[tuple[str, int]],
) -> None:
    """RB6-22: the day-30 visit comes late, on day 32, and takes his blood for
    the RBPT. His own second blood is not taken beside it: the case waits for
    the laboratory, and then asks what the result leaves open."""
    w, buck = await _second_blood(client, monkeypatch, 32)
    seen = await w.visit(rbpt={buck: None})
    taken = sample_of(seen, buck, "SERUM")
    for day in (32, 33):
        await w.sweep(day)
        assert await w.asked(*CASE_ASKS) == [], day
    w.at(34)
    await w.results(int(taken["id"]), [lab("RBPT", read)])
    await w.sweep(34)
    assert await w.asked(*CASE_ASKS) == asked


@pytest.mark.parametrize(
    ("rbpt", "ielisa", "case", "asked"),
    [
        # One of the two still at the laboratory: waited for, unless the iELISA,
        # which decides, is already read.
        ("SAMPLE_FAILED", None, "OPEN", []),
        (None, "SAMPLE_FAILED", "OPEN", []),
        (None, "NEGATIVE", "NEGATIVE", []),
        # No answer from the iELISA: that test alone, again.
        ("NEGATIVE", "SAMPLE_FAILED", "OPEN", [(CONFIRM, 34)]),
        ("NEGATIVE", "INCONCLUSIVE", "OPEN", [(CONFIRM, 33)]),
    ],
)
async def test_each_pair_of_answers_asks_at_most_one_next_test(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    rbpt: str | None,
    ielisa: str | None,
    case: str,
    asked: list[tuple[str, int]],
) -> None:
    """RB6-22: and no sweep asks it a second time."""
    w, buck = await _second_blood(client, monkeypatch)
    duty = await w.one(RBPT)
    row: JsonObject = {"animal_id": buck, "kind": "SERUM", "results": []}
    taken = sample_of(await w.samples(duty.id, [row]), buck, "SERUM")
    w.at(33)
    read = [lab(test, x) for test, x in (("RBPT", rbpt), ("IELISA", ielisa)) if x is not None]
    await w.results(int(taken["id"]), read)
    for day in (33, 34, 40):
        await w.sweep(day)
        assert await w.asked(*CASE_ASKS) == asked, day
    assert await w.cases(buck) == [("ORCHITIS", case)]
    for key, _due in asked:
        await w.samples((await w.one(key)).id, [row])
        await w.sweep(41)
        assert await w.asked(*CASE_ASKS) == []


async def test_a_buck_moved_out_of_the_shed_is_asked_both_tests_on_his_own_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-21: his case follows him to the herd: the farm's own duty names the
    RBPT and a confirmation, and its form requires one."""
    w, buck = await _second_blood(client, monkeypatch, 30)
    async with get_sessionmaker()() as db:
        goat = await db.get(Animal, buck)
        assert goat is not None
        goat.current_bucket = "BREEDING"
        await db.commit()
    await w.sweep(31)
    duty = await w.one(HERD)
    assert duty.animal_id == buck and "RBPT, IELISA" in duty.title
    (ask,) = (await w.page(duty.id))["asks"]
    assert (ask["tests"], ask["choices"]) == (["RBPT"], ["IELISA", "CFT"])
    await w.samples(duty.id, [{"animal_id": buck, "kind": "SERUM", "results": []}])
    await w.sweep(32)
    assert await w.asked(*CASE_ASKS) == []


# ---------------------------------------------------------------------------
# The home herd's one test, on a farm with nobody to bleed (IR22)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("positives", [1, 2, 3])
async def test_a_farm_with_nobody_to_bleed_comes_to_rest_whatever_its_positives(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, positives: int
) -> None:
    """RB6-23: two or three confirmed positives of one load, on a farm with no
    herd yet. One sweep closes the duty for all of them; no sweep makes another."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(4, "F", 24)
    await w.sweep(30)
    found = goats[:positives]
    await w.visit(rbpt=dict.fromkeys(found, "POSITIVE"))
    for goat in found:
        await w.confirm(goat, "POSITIVE")
    await w.settle_now()
    assert await w.settle_now() == 0
    for day in (30, 31, 32):
        await w.sweep(day)
        assert await w.settle_now() == 0, day
        assert await w.tasks(BRUCELLOSIS_HOME_HERD_TEST_KEY) == [], day
    (closed,) = await w.tasks(BRUCELLOSIS_HOME_HERD_TEST_KEY, status=None)
    assert (closed.status, closed.skip_reason) == (
        "SKIPPED",
        "No goat of the home herd is left to test",
    )
    assert (closed.title_args or {})["sources"] == [f"case:{goat}" for goat in found]
    assert listed_on(closed) == []
