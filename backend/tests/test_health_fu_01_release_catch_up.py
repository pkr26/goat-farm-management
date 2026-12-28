"""health-fu-01: a release always issues the CCPP/HS catch-up for a batch that
missed a closed herd round.

hfu-13's D4 rule left a component to an open whole-herd round that asked
every released animal for it, and issued no catch-up round for it. Nothing
tied that open round to the closed source round's cycle: last January's CCPP
round stays PENDING for good when one adult, excluded from this January's
round but not from last year's, is never dosed (the cadence declares one
round per title, month and year, and a round closes only when every listed
animal is covered). The release then listed the batch on that year-old,
overdue duty only, and a skip, which asks nothing again
(services/tasks.skip_task only sets SKIPPED), left no PENDING duty asking the
batch for CCPP until the next January.

Now the release issues the catch-up as it did before hfu-13. When an open
round also lists the batch, both duties ask: a dose recorded in either counts
in the other (credit_open_rounds), and each round's row names the other
(``also_asked_by``, hfu-04), so the dose is given once.

The scenario is test_hfu_13_release_catch_up.last_years_ccpp_round_still_open:
the 1 January 2026 CCPP round still PENDING (one adult never dosed), the
1 January 2027 round with that adult excluded and DONE on 10 January, and a
batch bought on 20 December 2026 (before this year's round) or on 5 January
2027 (while it was open), released on day 45.
"""

from __future__ import annotations

import sys
from datetime import date, timedelta

import httpx
import pytest

from app import utils as app_utils

from .test_cadence import farm_tasks
from .test_hfu_02_release_rounds import (
    catch_up_rounds,
    counts,
    coverage,
    release_reason,
    required_components,
    targets,
    task_row,
)
from .test_hfu_13_release_catch_up import (
    BOUGHT,
    DECLARED,
    FarmCalendar,
    TwoSeasons,
    dose_listed,
    last_years_ccpp_round_still_open,
    progress,
    release_batch,
)
from .type_helpers import JsonObject, json_int, json_objects

# The spec's scenario: bought on 20 December 2026, released on day 45,
# 2 February 2027; and the hfu-13 case of a batch bought while this year's
# round was open (5 January 2027, released 18 February).
BOUGHT_BEFORE = date(2026, 12, 20)
_REAL_TODAY = app_utils.today
SEASONS = pytest.mark.parametrize(
    "bought",
    [BOUGHT_BEFORE, BOUGHT],
    ids=["bought-before-this-years-round", "bought-while-this-years-round-was-open"],
)


@pytest.fixture(name="calendar")
def farm_calendar(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> FarmCalendar:
    """Pin ``today`` in every loaded app module (``client`` builds the app),
    as test_hfu_13_release_catch_up's fixture does."""
    del client
    pinned = FarmCalendar(DECLARED)
    for name, module in list(sys.modules.items()):
        if name != "app" and not name.startswith("app."):
            continue
        if getattr(module, "today", None) is _REAL_TODAY:
            monkeypatch.setattr(module, "today", pinned.today)
    return pinned


def release_day(bought: date) -> date:
    """Day 45 of the batch's quarantine: the day its release falls due."""
    return bought + timedelta(days=44)


async def released(client: httpx.AsyncClient, calendar: FarmCalendar, bought: date) -> TwoSeasons:
    seasons = await last_years_ccpp_round_still_open(client, calendar, bought)
    await release_batch(
        client,
        seasons.headers,
        calendar,
        seasons.farm_id,
        seasons.batch_id,
        release_day(bought),
    )
    return seasons


async def pending_ccpp_duties(farm_id: int) -> list[int]:
    """Every PENDING herd-level VACCINE duty that declares CCPP."""
    return [
        task.id
        for task in await farm_tasks(farm_id)
        if task.status == "PENDING"
        and task.category == "VACCINE"
        and task.animal_id is None
        and task.purchase_batch_id is None
        and "CCPP" in await required_components(task.id)
    ]


def asks_by_animal(body: JsonObject) -> dict[int, list[tuple[int, str, str]]]:
    """Each panel row's also-asked-by markers as (duty, component, kind)."""
    return {
        json_int(row["animal_id"]): [
            (json_int(ask["task_id"]), str(ask["component"]), str(ask["kind"]))
            for ask in json_objects(row["also_asked_by"])
        ]
        for row in json_objects(body["targets"])
    }


async def asked_in_pen(
    client: httpx.AsyncClient, seasons: TwoSeasons, task_id: int, component: str
) -> list[int]:
    """The animals the round's pen review still asks for ``component``."""
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": component,
        },
        headers=seasons.headers,
    )
    if review.status_code == 400:  # nobody in the pen still needs it
        return []
    assert review.status_code == 200, review.text
    return sorted(int(item) for item in review.json()["target_animal_ids"])


@SEASONS
async def test_the_release_issues_the_ccpp_catch_up_although_last_years_round_lists_the_batch(
    client: httpx.AsyncClient, calendar: FarmCalendar, bought: date
) -> None:
    """Test 1: one CCPP catch-up round lists every arrival, last year's open
    round lists them too, and each names the other on the arrivals' rows."""
    seasons = await released(client, calendar, bought)
    day = release_day(bought)

    (catch_up,) = await catch_up_rounds(seasons.farm_id)
    assert catch_up.status == "PENDING"
    assert catch_up.due_date == day
    assert catch_up.title_args == {
        "batch_id": seasons.batch_id,
        "components": ["CCPP"],
        # health-07: CCPP's own first-dose age (its placeholder 3 months).
        "min_age_months": 3,
        "source_task_ids": [seasons.this_year],
        "due_date": day.isoformat(),
    }
    assert await required_components(catch_up.id) == ["CCPP"]
    assert set(await targets(catch_up.id)) == set(seasons.arrivals)
    assert await counts(catch_up.id) == (3, 0, 0, 3)

    joined = await targets(seasons.last_year)
    assert set(seasons.arrivals) <= set(joined)
    for animal_id in seasons.arrivals:
        assert joined[animal_id].inclusion_reason == release_reason(seasons.batch_id)
    assert (await task_row(seasons.last_year)).status == "PENDING"
    # This year's round is history: neither reopened nor re-listed.
    assert (await task_row(seasons.this_year)).status == "DONE"
    assert not set(seasons.arrivals) & set(await targets(seasons.this_year))
    assert await pending_ccpp_duties(seasons.farm_id) == sorted([seasons.last_year, catch_up.id])

    # hfu-04's markers: until one of them records it, each duty's row names
    # the other, so the dose is given once.
    catch_up_asks = asks_by_animal(await progress(client, seasons.headers, catch_up.id))
    last_year_asks = asks_by_animal(await progress(client, seasons.headers, seasons.last_year))
    for animal_id in seasons.arrivals:
        assert catch_up_asks[animal_id] == [(seasons.last_year, "CCPP", "round")]
        assert last_year_asks[animal_id] == [(catch_up.id, "CCPP", "round")]


@SEASONS
async def test_skipping_last_years_round_leaves_the_catch_up_asking_every_arrival(
    client: httpx.AsyncClient, calendar: FarmCalendar, bought: date
) -> None:
    """Test 2: the owner skips the year-old overdue round as board clean-up.
    The catch-up round is still PENDING and still asks every arrival for
    CCPP, so the batch is not left unasked until next January."""
    seasons = await released(client, calendar, bought)
    (catch_up,) = await catch_up_rounds(seasons.farm_id)

    calendar.day = release_day(bought) + timedelta(days=1)
    skipped = await client.post(
        f"/api/tasks/{seasons.last_year}/skip",
        json={"reason": "Last year's round, clearing the board"},
        headers=seasons.headers,
    )
    assert skipped.status_code == 200, skipped.text
    assert (await task_row(seasons.last_year)).status == "SKIPPED"

    assert (await task_row(catch_up.id)).status == "PENDING"
    assert set(await targets(catch_up.id)) == set(seasons.arrivals)
    assert await coverage(catch_up.id) == {}
    assert await counts(catch_up.id) == (3, 0, 0, 3)
    assert await asked_in_pen(client, seasons, catch_up.id, "CCPP") == sorted(seasons.arrivals)
    assert await pending_ccpp_duties(seasons.farm_id) == [catch_up.id]
    # The skipped round asks nothing any more, so no row names it.
    panel = asks_by_animal(await progress(client, seasons.headers, catch_up.id))
    assert all(panel[animal_id] == [] for animal_id in seasons.arrivals)


@pytest.mark.parametrize("through", ["catch_up", "last_year"])
@SEASONS
async def test_a_dose_through_either_duty_counts_in_both(
    client: httpx.AsyncClient, calendar: FarmCalendar, bought: date, through: str
) -> None:
    """Test 3: the arrivals' CCPP recorded through one duty covers them on
    the other with the same health events, so nobody is asked again for a
    dose already given. The catch-up round closes; last year's round still
    asks only its own straggler."""
    seasons = await released(client, calendar, bought)
    (catch_up,) = await catch_up_rounds(seasons.farm_id)
    # quarantine-v2 round A, repair 1 re-baseline (S8, amendment A1): no
    # vaccine on the release day; both duties ask the arrivals from the next.
    calendar.day = release_day(bought) + timedelta(days=1)
    dosed_last_year = await coverage(seasons.last_year)
    (straggler,) = [
        animal_id
        for animal_id in await targets(seasons.last_year)
        if animal_id not in seasons.arrivals and (animal_id, "CCPP") not in dosed_last_year
    ]
    assert await asked_in_pen(client, seasons, seasons.last_year, "CCPP") == sorted(
        [straggler, *seasons.arrivals]
    )

    day = release_day(bought) + timedelta(days=1)
    recorded_on = catch_up.id if through == "catch_up" else seasons.last_year
    await dose_listed(client, seasons.headers, recorded_on, seasons.arrivals, "CCPP", day)

    caught_up = await coverage(catch_up.id)
    last_years = await coverage(seasons.last_year)
    assert set(caught_up) == {(animal_id, "CCPP") for animal_id in seasons.arrivals}
    events = {caught_up[(animal_id, "CCPP")] for animal_id in seasons.arrivals}
    assert len(events) == len(seasons.arrivals)
    for animal_id in seasons.arrivals:
        assert last_years[(animal_id, "CCPP")] == caught_up[(animal_id, "CCPP")]
    assert (await task_row(catch_up.id)).status == "DONE"
    assert await counts(catch_up.id) == (3, 0, 3, 0)
    assert (await task_row(seasons.last_year)).status == "PENDING"
    assert await asked_in_pen(client, seasons, seasons.last_year, "CCPP") == [straggler]
    assert await pending_ccpp_duties(seasons.farm_id) == [seasons.last_year]
