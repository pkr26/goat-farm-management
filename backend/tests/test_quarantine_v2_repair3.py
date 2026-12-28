"""quarantine-v2 round A, repair 3: a one-vaccine ET + TT record counts for
the vaccine its ticks confirm and for no other (verification round 3).

Register H06-PARTIAL ('a dose counts for what it contained'; 'TT only: it
counts only as tetanus') and R24 (1) of the approved plan: a quarantine
ET + TT step (dose 1 on day 4, the day-25 booster and their catch-ups) takes
a record of one of its two vaccines, ticked in ``schedule_components``. Every
dose reader credits a record with what record_programme_names reads in its
link, its product and its target, so a one-vaccine record whose product
gives or names the other vaccine (the combined ET + TT vial), or whose target
names it, is refused (422) before any write
(services/health.one_vaccine_record_refusal): the crew ticks both (the vial
gave both) or records the product of the one vaccine given. Nothing is
rewritten to fit the ticks, since the product is what the medicine register,
the lot and the withdrawal read.

Before the repair such a tetanus-only record counted as ET dose 1: the ET
follow-up closed itself 'given since', the day-25 booster listed the goats,
and the course completed with one real ET dose (ET is the release
condition). The tester's three cases stay in test_quarantine_v2_independent
(test_a_one_vaccine_record_counts_only_the_vaccine_its_ticks_confirm).

Every date is pinned (quarantine_v2_helpers.pin); records go through the API.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import HealthEvent, Task, live_health_event
from app.services.health import (
    SCHEDULE_COMPONENTS_PRODUCT_DETAIL,
    SCHEDULE_COMPONENTS_TARGET_DETAIL,
    SEEDED_PROGRAMMES,
    one_vaccine_record_refusal,
)

from .medicine_register_helpers import register_product
from .quarantine_v2_helpers import (
    buy,
    day_of,
    drench_all,
    farm,
    goat_steps,
    listed_on,
    pin,
    record,
    review,
    step,
)
from .test_quarantine_v2_independent import _credited, _work
from .type_helpers import Headers

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
PRE_KIDDING = "ET + TT pre-kidding"
# A batch bought on a Monday in August 2026: every date stays in the past and
# far from the 2027 Bakrid guard.
BOUGHT = date(2026, 8, 3)
# Byte-pinned: services/health.py SCHEDULE_COMPONENTS_PRODUCT_DETAIL, which
# lib/server-error-phrases.ts maps to serverErrors.oneVaccineProduct.
PRODUCT_DETAIL = (
    "The vaccine product gives other vaccines than schedule_components: confirm every vaccine "
    "it gives (the combined ET + TT vial gives both), or record the product of the one vaccine "
    "given"
)
TARGET_DETAIL = "The disease target names other vaccines than schedule_components"
SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _day_4(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[Headers, int, int, list[int], Task, date]:
    """Two males bought on BOUGHT, the day-4 drench recorded on day 4.
    Returns (headers, farm, batch, goats, the day-4 ET + TT step, day 4)."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day4)
    et_step = await step(batch_id, "quarantine_et_dose1")
    reviewed = await review(client, headers, batch_id, et_step, event_date=day4.isoformat())
    assert reviewed["target_animal_ids"] == goats
    return headers, farm_id, batch_id, goats, et_step, day4


async def _vaccine(
    client: httpx.AsyncClient, headers: Headers, name: str, programmes: list[str]
) -> int:
    """A vaccine on the farm's medicine list declaring ``programmes``."""
    made = await register_product(
        client, headers, name, kind="VACCINE", route="SC", programmes=programmes
    )
    return int(made["id"])


async def _vaccine_records(goats: list[int]) -> int:
    """The goats' live vaccination records."""
    async with get_sessionmaker()() as db:
        count = (
            await db.execute(
                select(func.count())
                .select_from(HealthEvent)
                .where(
                    HealthEvent.animal_id.in_(goats),
                    HealthEvent.type == "VACCINE",
                    live_health_event(),
                )
            )
        ).scalar_one()
    return int(count)


async def _status(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task.status


async def _refused_and_nothing_written(
    response: httpx.Response,
    detail: str,
    *,
    batch_id: int,
    goats: list[int],
    task: Task,
) -> None:
    """The record was refused with ``detail`` before any write: no vaccination
    record, the step still PENDING, and no follow-up for either vaccine."""
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == detail
    assert await _vaccine_records(goats) == 0
    assert await _status(task.id) == "PENDING"
    for key in ("quarantine_et_follow_up", "quarantine_tt_follow_up"):
        assert await goat_steps(batch_id, key) == [], key


# ---------------------------------------------------------------------------
# The rule (pure)
# ---------------------------------------------------------------------------
def test_the_details_are_pinned_for_the_health_page() -> None:
    """The refusal's wording is byte-pinned: the health page maps the product
    refusal (its form meets it when the combined vial is picked with one
    vaccine ticked) to its own sentence in the crew's language."""
    assert SCHEDULE_COMPONENTS_PRODUCT_DETAIL == PRODUCT_DETAIL
    assert SCHEDULE_COMPONENTS_TARGET_DETAIL == TARGET_DETAIL
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    assert f'"{PRODUCT_DETAIL}"' in SERVER_ERROR_PHRASES_TS.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("component", "target", "product", "declared", "expected"),
    [
        # The health page's own payloads: the ticked vaccine as the target.
        pytest.param(TT, TT, None, (), None, id="tt-alone"),
        pytest.param(ET, ET, "Raksha ET", (ET,), None, id="et-with-its-own-vaccine"),
        pytest.param(TT, TT, "Tetvac", (TT,), None, id="tt-with-its-own-vaccine"),
        pytest.param(TT, "", "Protocol dose", (), None, id="a-product-naming-no-vaccine"),
        # A target the app cannot read is filled from the tick by the route.
        pytest.param(TT, "ధనుర్వాతం", None, (), None, id="a-telugu-target"),
        # The product gives or names the other vaccine.
        pytest.param(TT, TT, "Raksha ET + TT", (ET, TT), PRODUCT_DETAIL, id="tt-combined-vial"),
        pytest.param(ET, ET, "Raksha ET + TT", (ET, TT), PRODUCT_DETAIL, id="et-combined-vial"),
        pytest.param(TT, TT, "ET+TT vial", (), PRODUCT_DETAIL, id="a-typed-combined-name"),
        pytest.param(TT, TT, "Raksha-ET", (), PRODUCT_DETAIL, id="an-et-brand-name"),
        pytest.param(
            TT, TT, "Clostrivax", (ET, TT), PRODUCT_DETAIL, id="declared-both-named-neither"
        ),
        pytest.param(
            TT, TT, "Pre-kidding vial", (PRE_KIDDING,), PRODUCT_DETAIL, id="a-pre-kidding-vial"
        ),
        # The target names another vaccine.
        pytest.param(
            TT,
            "Enterotoxaemia (ET) + Tetanus (TT)",
            None,
            (),
            TARGET_DETAIL,
            id="the-steps-canonical-target",
        ),
        pytest.param(ET, "ET + TT", None, (), TARGET_DETAIL, id="a-typed-et-tt"),
        pytest.param(TT, "TT + PPR", None, (), TARGET_DETAIL, id="another-disease-too"),
        # Both: the product is judged first, so a target the product filled
        # (a blank target takes a registered vaccine's programmes) is never
        # blamed on the crew.
        pytest.param(
            TT,
            "Enterotoxaemia (ET) + Tetanus (TT)",
            "Clostrivax",
            (ET, TT),
            PRODUCT_DETAIL,
            id="a-target-the-product-filled",
        ),
    ],
)
def test_a_one_vaccine_record_may_give_or_name_no_other_vaccine(
    component: str,
    target: str,
    product: str | None,
    declared: tuple[str, ...],
    expected: str | None,
) -> None:
    """one_vaccine_record_refusal: the product (a registered vaccine's
    declared programmes, or a product name naming a vaccine) and then the
    target may give or name no vaccine but the one ticked."""
    assert (
        one_vaccine_record_refusal(
            component,
            disease_target=target,
            product_name=product,
            product_programmes=declared,
            programmes=SEEDED_PROGRAMMES,
        )
        == expected
    )


# ---------------------------------------------------------------------------
# The record route (day 4)
# ---------------------------------------------------------------------------
async def test_tetanus_alone_with_the_combined_vial_is_refused_then_saved_with_its_own_vaccine(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The health page's payload with the combined ET + TT vial picked and only
    tetanus ticked (the ticked vaccine as the target) is refused with the
    product sentence, and nothing is written. Recorded again with the
    tetanus vaccine of the farm's list, it saves, counts for tetanus alone,
    and the ET follow-up lists both goats for tomorrow: their ET dose 1 is
    still owed."""
    headers, farm_id, batch_id, goats, et_step, day4 = await _day_4(client, monkeypatch)
    combined = await _vaccine(client, headers, "Raksha ET + TT", [ET, TT])
    tetanus = await _vaccine(client, headers, "Tetvac", [TT])

    refused = await record(
        client,
        headers,
        batch_id,
        et_step,
        goats,
        on=day4,
        product_ids=[combined],
        disease_target=TT,
        schedule_components=[TT],
    )
    await _refused_and_nothing_written(
        refused, PRODUCT_DETAIL, batch_id=batch_id, goats=goats, task=et_step
    )
    # A blank target takes the vial's programmes: still the product's refusal.
    refused = await record(
        client,
        headers,
        batch_id,
        et_step,
        goats,
        on=day4,
        product_ids=[combined],
        schedule_components=[TT],
    )
    await _refused_and_nothing_written(
        refused, PRODUCT_DETAIL, batch_id=batch_id, goats=goats, task=et_step
    )
    # The same name typed, not picked from the list.
    refused = await record(
        client,
        headers,
        batch_id,
        et_step,
        goats,
        on=day4,
        product_name="ET + TT vial",
        disease_target=TT,
        schedule_components=[TT],
    )
    await _refused_and_nothing_written(
        refused, PRODUCT_DETAIL, batch_id=batch_id, goats=goats, task=et_step
    )

    saved = await record(
        client,
        headers,
        batch_id,
        et_step,
        goats,
        on=day4,
        product_ids=[tetanus],
        disease_target=TT,
        schedule_components=[TT],
    )
    assert saved.status_code == 201, saved.text
    assert {(row["schedule_template_name"], row["disease_target"]) for row in saved.json()} == {
        (TT, TT)
    }
    assert await _status(et_step.id) == "DONE"
    assert await _credited(farm_id, goats) == {goat: {TT} for goat in goats}
    [follow_up] = await goat_steps(batch_id, "quarantine_et_follow_up")
    assert (follow_up.due_date, listed_on(follow_up)) == (day_of(BOUGHT, 5), goats)


async def test_both_vaccines_ticked_with_the_combined_vial_still_records_the_whole_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: the combined vial with both vaccines ticked (the farm's policy
    vial) is the whole dose: saved, counted for ET and tetanus, no
    follow-up."""
    headers, farm_id, batch_id, goats, et_step, day4 = await _day_4(client, monkeypatch)
    combined = await _vaccine(client, headers, "Raksha ET + TT", [ET, TT])
    saved = await record(
        client,
        headers,
        batch_id,
        et_step,
        goats,
        on=day4,
        product_ids=[combined],
        schedule_components=[ET, TT],
    )
    assert saved.status_code == 201, saved.text
    assert await _status(et_step.id) == "DONE"
    assert await _credited(farm_id, goats) == {goat: {ET, TT} for goat in goats}
    for key in ("quarantine_et_follow_up", "quarantine_tt_follow_up"):
        assert await goat_steps(batch_id, key) == [], key


@pytest.mark.parametrize(
    ("given", "target"),
    [
        pytest.param(TT, "Enterotoxaemia (ET) + Tetanus (TT)", id="tt-the-steps-own-target"),
        pytest.param(ET, "ET + TT", id="et-a-typed-et-tt"),
        pytest.param(TT, "Tetanus (TT) + PPR", id="tt-and-another-disease"),
    ],
)
async def test_a_one_vaccine_record_whose_target_names_another_vaccine_is_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, given: str, target: str
) -> None:
    """Through the API: the target names a vaccine the ticks leave out. The
    target sentence the herd rounds already give (SCHEDULE_COMPONENTS_TARGET),
    and nothing is written."""
    headers, _farm_id, batch_id, goats, et_step, day4 = await _day_4(client, monkeypatch)
    refused = await record(
        client,
        headers,
        batch_id,
        et_step,
        goats,
        on=day4,
        disease_target=target,
        schedule_components=[given],
    )
    await _refused_and_nothing_written(
        refused, TARGET_DETAIL, batch_id=batch_id, goats=goats, task=et_step
    )


async def test_a_telugu_target_with_one_vaccine_ticked_records_that_vaccine_alone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: a target the app cannot read names nothing (target_is_blank),
    so the tick decides: the record stores the ticked vaccine as its target,
    keeps the typed words in its notes, and counts for ET alone; the tetanus
    follow-up lists both goats."""
    headers, farm_id, batch_id, goats, et_step, day4 = await _day_4(client, monkeypatch)
    saved = await record(
        client,
        headers,
        batch_id,
        et_step,
        goats,
        on=day4,
        disease_target="చిటుకు రోగం",
        schedule_components=[ET],
    )
    assert saved.status_code == 201, saved.text
    assert {row["disease_target"] for row in saved.json()} == {ET}
    assert all("చిటుకు రోగం" in (row["notes"] or "") for row in saved.json())
    assert await _credited(farm_id, goats) == {goat: {ET} for goat in goats}
    [follow_up] = await goat_steps(batch_id, "quarantine_tt_follow_up")
    assert listed_on(follow_up) == goats


async def test_the_et_follow_up_takes_the_combined_vial_and_counts_its_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal is only for a one-vaccine record of an ET + TT step. The ET
    follow-up of a tetanus-only day 4 is a dose of ET: the combined vial the
    farm stocks for every ET dose (H06-PARTIAL farm policy) records it and
    counts for ET (and the tetanus it also gave)."""
    headers, farm_id, batch_id, goats, et_step, day4 = await _day_4(client, monkeypatch)
    combined = await _vaccine(client, headers, "Raksha ET + TT", [ET, TT])
    tetanus = await _vaccine(client, headers, "Tetvac", [TT])
    saved = await record(
        client,
        headers,
        batch_id,
        et_step,
        goats,
        on=day4,
        product_ids=[tetanus],
        disease_target=TT,
        schedule_components=[TT],
    )
    assert saved.status_code == 201, saved.text
    [follow_up] = await goat_steps(batch_id, "quarantine_et_follow_up")
    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    body = await review(client, headers, batch_id, follow_up, event_date=day5.isoformat())
    assert body["target_animal_ids"] == goats
    given = await record(
        client, headers, batch_id, follow_up, goats, on=day5, product_ids=[combined]
    )
    assert given.status_code == 201, given.text
    assert await _status(follow_up.id) == "DONE"
    assert await _credited(farm_id, goats) == {goat: {ET, TT} for goat in goats}


# ---------------------------------------------------------------------------
# The record route (the day-25 booster)
# ---------------------------------------------------------------------------
async def test_the_booster_refuses_the_combined_vial_with_one_vaccine_and_takes_et_alone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The day-25 ET + TT booster, a second step the one-vaccine record is
    allowed on: tetanus ticked with the combined vial is refused and nothing
    is written; ET ticked with the ET vaccine of the farm's list saves, the
    booster counts for ET alone, and the tetanus follow-up lists both goats."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    combined = await _vaccine(client, headers, "Raksha ET + TT", [ET, TT])
    et_only = await _vaccine(client, headers, "Raksha ET", [ET])
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 24))
    day25 = pin(monkeypatch, day_of(BOUGHT, 25))
    booster = await step(batch_id, "quarantine_et_booster")
    body = await review(client, headers, batch_id, booster, event_date=day25.isoformat())
    assert body["target_animal_ids"] == goats
    before = await _vaccine_records(goats)

    refused = await record(
        client,
        headers,
        batch_id,
        booster,
        goats,
        on=day25,
        product_ids=[combined],
        disease_target=TT,
        schedule_components=[TT],
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == PRODUCT_DETAIL
    assert await _vaccine_records(goats) == before
    assert await _status(booster.id) == "PENDING"
    assert await goat_steps(batch_id, "quarantine_et_follow_up") == []

    saved = await record(
        client,
        headers,
        batch_id,
        booster,
        goats,
        on=day25,
        product_ids=[et_only],
        disease_target=ET,
        schedule_components=[ET],
    )
    assert saved.status_code == 201, saved.text
    assert {row["schedule_template_name"] for row in saved.json()} == {ET}
    assert await _status(booster.id) == "DONE"
    async with get_sessionmaker()() as db:
        today_ids = list(
            (
                await db.execute(
                    select(HealthEvent.id).where(
                        HealthEvent.animal_id.in_(goats),
                        HealthEvent.type == "VACCINE",
                        HealthEvent.date == day25,
                        live_health_event(),
                    )
                )
            ).scalars()
        )
    assert len(today_ids) == len(goats)
    booster_credit = await _credited_since(farm_id, goats, day25)
    assert booster_credit == {goat: {ET} for goat in goats}
    [follow_up] = await goat_steps(batch_id, "quarantine_tt_follow_up")
    assert (follow_up.due_date, listed_on(follow_up)) == (day_of(BOUGHT, 26), goats)


# ---------------------------------------------------------------------------
# The docs
# ---------------------------------------------------------------------------
DOCS = Path(__file__).resolve().parent.parent.parent / "docs"


def _squashed(name: str) -> str:
    return " ".join((DOCS / name).read_text(encoding="utf-8").split())


def test_the_docs_say_a_one_vaccine_record_counts_for_that_vaccine_alone() -> None:
    """The field guide tells the crew to choose the vial of the vaccine given
    (the combined vial with one tick is not saved); domain.md and the
    sign-off sheet's H06-PARTIAL state the refusal and name its rule."""
    if not DOCS.exists():  # backend-only checkout
        pytest.skip("docs/ not present")
    guide = _squashed("field-workflows.md")
    assert (
        "Choose the vial of the vaccine given: a record of one vaccine with the combined ET + TT "
        "vial chosen (it gives both: if it was given, tick both), or with a disease target "
        "naming both vaccines, is not saved."
    ) in guide
    domain = _squashed("domain.md")
    assert (
        "It counts for that vaccine and no other, so its product and target may give or name "
        "no other vaccine"
    ) in domain
    assert "(`one_vaccine_record_refusal`, quarantine-v2 round A, repair 3)" in domain
    signoff = _squashed("clinical-signoff.md")
    start = signoff.index("### H06-PARTIAL. One vaccine of a combined ET and TT dose")
    current = signoff[start : signoff.index("**Answer.**", start)]
    assert (
        "a record of one vaccine whose product gives or names the other (the combined ET + TT "
        "vial) or whose disease target names it is refused before any write "
        "(`one_vaccine_record_refusal` in `backend/app/services/health.py`), so a tetanus-only "
        "dose never counts as ET dose 1 and never closes the ET follow-up."
    ) in current


async def _credited_since(farm_id: int, goats: list[int], since: date) -> dict[int, set[str]]:
    """The programmes the dose-evidence reader credits each goat with for her
    records dated ``since`` or later."""
    from app.services.health_rounds import vaccine_dose_lines

    async with get_sessionmaker()() as db:
        lines = await vaccine_dose_lines(db, farm_id, goats, since=since)
    credited: dict[int, set[str]] = {goat: set() for goat in goats}
    for line in lines:
        credited.setdefault(line.animal_id, set()).update(line.programmes)
    return credited
