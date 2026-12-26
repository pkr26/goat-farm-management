"""health-08-worm-checks, verification round 1 repair (the owner's research
register of 18 December 2026: Q8, CAL-DEWORMING, CAL-FAMACHA,
CAL-ECTOPARASITE, LITTER-CHECKS).

A register rule for a sub-group of goats, or a safety caution, must reach every
surface where the crew works the duty, and the duty a check stands in for:

* Every FAMACHA title keeps the nose rule (a runny nose with fever is possible
  PPR, a scheduled disease reported the same day): isolate and report. The
  does' pens' title adds the register's 'no levamisole near kidding'.
* From June to October a worm check is also that fortnight's FAMACHA scoring,
  so it scores every goat from 1 month (the kids under 2 months and the goats
  in purchase-batch quarantine it does not list too), while it lists and
  pen-drenches goats from 2 months. No goat aged 1 to 2 months waits more than
  14 days between scorings.
* A skipped worm check scored nobody: it is no FAMACHA scoring.
* The kid-pen count reads the worm checks due up to the sweep's day, so a new
  farm's first worm check and a kid-pen count never ask for two pooled kid-pen
  samples the same week.
* The external-parasite check keeps the pyrethroid label's cautions: 9-11 am,
  never on a sick or thirsty goat.
* The round panel's worm-check notes rest on two server facts: the August
  check counts the kids under its 2-month gate, and a released batch joins an
  open check with no earlier drench credited.
* Round 2: wherever a June-October check sends the crew to the quarantine pen
  (the batch's goats, and a kid born there, which the check counts with its
  young kids), the guide, the panel and the docs keep the batch's arrival-duty
  rule: that pen last, after all the other pens, with its own boots and tools.
* Round 4: a pen's drench is decided by its egg count, which comes back from
  the lab after the check day, while an exclusion is final and the check
  closes once nothing is left. So the docs keep a pen's goats on the check
  until its count is back, a goat drenched at once on the check day is
  recorded on the goat alone, and that order takes the 1 February pre-kidding
  check to its pen drench when the late-pregnant pen comes back over its limit.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from itertools import pairwise

import httpx
from sqlalchemy import update

from app.db import get_sessionmaker
from app.models import MAX_TASK_TITLE_LENGTH, Animal, AnimalSource, Task, TaskStatus
from app.services import cadence as cadence_service
from app.services.cadence import (
    _CALENDAR_CHECKS,
    _CALENDAR_ROUNDS,
    _ECTOPARASITE_CHECK_TITLE,
    _MONTH_NAMES,
    _PREKIDDING_WORM_CHECK_TITLE,
    _WORM_CHECK_TITLE,
    FAMACHA_DOE_PENS_ROUND_KEY,
    FAMACHA_ROUND_KEY,
    FAMACHA_WET_SEASON_MONTHS,
    FAMACHA_WET_SEASON_ROUND_KEY,
    _famacha_title,
)
from app.services.health import template_names_for_task
from app.services.health_rounds import (
    KID_PEN_WORM_COUNT_KEY,
    PREKIDDING_WORM_CHECK_KEY,
    WORM_CHECK_ROUND_KEY,
    WORM_CHECK_ROUND_KEYS,
)

from .conftest import owner_with_farm
from .test_animals_extended import role_id
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    herd_rounds,
    make_animal,
    purchase_batch,
    round_target_ids,
    run_ensure,
    seed_history_task,
)
from .test_clinical_signoff_doc import FIELD_WORKFLOWS, decision_section, signoff_text, squash
from .test_health_08_worm_checks import _english_catalog, _guide_table
from .test_health_08_worm_checks_independent import (
    CHECKED,
    covered,
    days_from,
    deworming_records,
    exclude,
    goat,
    herd_check,
    json_objects_ids,
    pen_review,
    pinned_clock,  # noqa: F401 - imported fixture ("clock")
    record_alone,
    record_pen,
    set_status,
    stocked_farm,
    sweep,
    task_row,
)
from .test_hfu_02_release_rounds import batch_animals, coverage
from .test_hfu_13_release_catch_up import FarmCalendar, release_batch
from .type_helpers import Headers, json_int

FAMACHA_KEYS = (FAMACHA_ROUND_KEY, FAMACHA_WET_SEASON_ROUND_KEY, FAMACHA_DOE_PENS_ROUND_KEY)
LEVAMISOLE_BAN = "no levamisole near kidding"


def nose_rule() -> str:
    """cadence.FAMACHA_NOSE_RULE, read when a test runs (a test-first run on a
    tree without it fails that test, not the module)."""
    rule = cadence_service.FAMACHA_NOSE_RULE
    assert isinstance(rule, str)
    return rule


async def famacha(farm_id: int) -> list[tuple[str | None, date]]:
    return sorted(
        ((task.title_key, task.due_date) for task in await farm_tasks(farm_id, "FAMACHA")),
        key=lambda row: row[1],
    )


# ---------------------------------------------------------------------------
# T1-T5, T25: the titles every duty card shows (CAL-FAMACHA, Q8, CAL-ECTOPARASITE)
# ---------------------------------------------------------------------------
def test_every_famacha_title_keeps_the_nose_rule_and_the_doe_pens_ban_levamisole() -> None:
    """T1. A FAMACHA duty's title is the only text the scorer sees on the
    tablet, so it carries the register's nose rule; it never names PPR (the
    title would then map the duty to the PPR programme)."""
    rule = nose_rule()
    assert rule == "runny nose + fever: isolate, report"
    for key in FAMACHA_KEYS:
        title = _famacha_title(key)
        assert title.startswith("FAMACHA and Five Point Check"), key
        assert title.endswith(rule), key
        assert len(title) <= MAX_TASK_TITLE_LENGTH, (key, len(title))
        assert _english_catalog(key) == title, key
        assert template_names_for_task(title, "FAMACHA") == (), key
    doe_pens = _famacha_title(FAMACHA_DOE_PENS_ROUND_KEY)
    assert LEVAMISOLE_BAN in doe_pens
    assert doe_pens.index(LEVAMISOLE_BAN) < doe_pens.index(rule)
    # The every-pen rounds name no drug: the scorer takes it from the guide.
    assert "levamisole" not in _famacha_title(FAMACHA_ROUND_KEY)
    assert "levamisole" not in _famacha_title(FAMACHA_WET_SEASON_ROUND_KEY)


async def test_the_stored_famacha_titles_keep_the_nose_rule_and_go_to_the_vet(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """T2. The writer path: the wet-season round on 15 July, every pen on
    1 November and the does' pens on 15 November, each stored with the nose
    rule, within the title column, for the VET preset."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 1))
    await goat(client, headers, "NOSE-ADULT", "FOUNDATION")
    await goat(client, headers, "NOSE-LATE", "PREGNANCY_LATE")
    await age_animal_introduction(farm_id, date(2027, 7, 1))
    await sweep(farm_id, clock, date(2027, 7, 15), date(2027, 11, 1), date(2027, 11, 15))
    assert await famacha(farm_id) == [
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 7, 15)),
        (FAMACHA_ROUND_KEY, date(2027, 11, 1)),
        (FAMACHA_DOE_PENS_ROUND_KEY, date(2027, 11, 15)),
    ]
    vet = await role_id(client, headers, "VET")
    for task in await farm_tasks(farm_id, "FAMACHA"):
        assert task.title_key is not None
        assert task.title == _famacha_title(task.title_key)
        assert nose_rule() in task.title, task.title
        assert len(task.title) <= MAX_TASK_TITLE_LENGTH
        assert task.assigned_role_id == vet, task.title_key
        if task.title_key == FAMACHA_DOE_PENS_ROUND_KEY:
            assert LEVAMISOLE_BAN in task.title


def test_the_wet_season_title_gives_the_young_kids_rule_before_the_2_month_rules() -> None:
    """T3. A kid from 1 month is drenched at 4-5 or bottle jaw; body score and
    score 3 apply from 2 months only, so they come after the first '2 months'."""
    title = _famacha_title(FAMACHA_WET_SEASON_ROUND_KEY)
    two_months = title.index("2 months")
    assert title.index("deworm 4-5") < two_months
    assert title.index("bottle jaw") < two_months
    assert title.index("body score") > two_months
    assert title.index("3 if") > two_months


def test_the_worm_check_title_scores_from_1_month_and_fits_every_month_name() -> None:
    """T4. The June, August and October check scores every goat from 1 month
    (its list starts at 2 months) and fits the title column for every month
    name, so no future check month can overflow it and roll back the sweep."""
    longest = max(len(_WORM_CHECK_TITLE.format(month=name, year=2027)) for name in _MONTH_NAMES)
    assert longest <= MAX_TASK_TITLE_LENGTH, longest
    for clause in (
        "every goat from 1 month (list: 2 months+)",
        "one pooled dung sample per pen",
        "deworm only by the rules",
        "kid pens by the 3rd, all by the 5th",
    ):
        assert clause in _WORM_CHECK_TITLE, clause
    checks = [
        (month, title) for month, _c, key, title in _CALENDAR_ROUNDS if key == WORM_CHECK_ROUND_KEY
    ]
    assert sorted(month for month, _title in checks) == [6, 8, 10]
    for month, title in checks:
        assert title == _WORM_CHECK_TITLE
        assert month in FAMACHA_WET_SEASON_MONTHS, month
    # The February pre-kidding check is no wet-season scoring.
    assert "1 month" not in _PREKIDDING_WORM_CHECK_TITLE


def test_the_guides_wet_season_worm_checks_are_the_servers() -> None:
    """T5. The frontend's WET_SEASON_WORM_CHECK_KEYS (the guide's and the round
    panel's June-October lines) are the worm-check keys issued only in
    FAMACHA_WET_SEASON_MONTHS."""
    keys = re.findall(r'"(\w+)"', _guide_table("WET_SEASON_WORM_CHECK_KEYS", "new Set([", "]);"))
    months: dict[str, set[int]] = {}
    for month, _category, key, _title in _CALENDAR_ROUNDS:
        if key in WORM_CHECK_ROUND_KEYS:
            months.setdefault(key, set()).add(month)
    wet = {key for key, issued in months.items() if issued <= FAMACHA_WET_SEASON_MONTHS}
    assert len(keys) == len(set(keys))
    assert set(keys) == wet == {WORM_CHECK_ROUND_KEY}


def test_the_external_parasite_title_keeps_the_label_cautions_and_fits() -> None:
    """T25. The sprayer's only surface on a plain SPRAYING duty: the label's
    9-11 am and 'not on sick or thirsty goats' (ICAR-CIRG; IIL Tikkil)."""
    for clause in (
        "ticks, lice and mange",
        "pyrethroid only on infested goats + pen-mates",
        "dry mild 9-11 am",
        "not sick/thirsty",
        "late-pregnant does: spot only",
    ):
        assert clause in _ECTOPARASITE_CHECK_TITLE, clause
    lengths = {
        name: len(_ECTOPARASITE_CHECK_TITLE.format(month=name, year=2027)) for name in _MONTH_NAMES
    }
    assert max(lengths.values()) <= MAX_TASK_TITLE_LENGTH, lengths
    assert lengths["February"] == 198
    assert {month for month, *_rest in _CALENDAR_CHECKS} == {2, 10}
    assert _english_catalog("ectoparasite_check_round") == _ECTOPARASITE_CHECK_TITLE


# ---------------------------------------------------------------------------
# T6-T7: June to October, no goat from 1 month waits over 14 days (CAL-FAMACHA)
# ---------------------------------------------------------------------------
async def test_the_august_check_is_the_young_kids_scoring_though_it_does_not_list_them(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """T6 (the reviewer's case). A kid born 10 June is 7 weeks old on 1 August:
    not on the check's list, but scored at it, as its stored title says."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 18))
    await goat(client, headers, "M1-DAM", "RECOVERY")
    kid = await goat(client, headers, "M1-KID", "RECOVERY", born=date(2027, 6, 10))
    await age_animal_introduction(farm_id, date(2027, 7, 18))
    await sweep(
        farm_id, clock, date(2027, 7, 18), date(2027, 8, 1), date(2027, 8, 14), date(2027, 8, 15)
    )
    assert await famacha(farm_id) == [
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 7, 18)),
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 8, 15)),
    ]
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")
    assert kid not in await round_target_ids(august.id)
    assert "every goat from 1 month" in august.title


def _scores(task: Task, kid: int, listed: set[int]) -> bool:
    """Whether a duty scores the kid: a wet-season round every goat from
    1 month, a worm check whose title says so, any other duty its list."""
    if task.title_key == FAMACHA_WET_SEASON_ROUND_KEY:
        return True
    if task.title_key == WORM_CHECK_ROUND_KEY and "every goat from 1 month" in task.title:
        return True
    return kid in listed


async def test_no_kid_aged_1_to_2_months_waits_over_14_days_between_scorings(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """T7. Daily sweeps around the 1 August and 1 October checks. Kids born
    25 June, 10 July and (recorded after the August window) 25 August: each
    is scored at most 14 days apart from 1 month to 2 months of age; no
    FAMACHA duty doubles a check's day; no check lists a kid under 2 months."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 20))
    await goat(client, headers, "M5-ADULT", "FOUNDATION")
    await goat(client, headers, "M5-DAM", "RECOVERY")
    kids: dict[int, date] = {}
    for tag, born in (("M5-KID-A", date(2027, 6, 25)), ("M5-KID-B", date(2027, 7, 10))):
        kids[await goat(client, headers, tag, "RECOVERY", born=born)] = born
    await age_animal_introduction(farm_id, date(2027, 7, 20))
    windows = ((date(2027, 7, 20), date(2027, 8, 20)), (date(2027, 9, 20), date(2027, 10, 25)))
    await sweep(farm_id, clock, *days_from(*windows[0]))
    born_c = date(2027, 8, 25)
    kids[await goat(client, headers, "M5-KID-C", "RECOVERY", born=born_c)] = born_c
    await sweep(farm_id, clock, *days_from(*windows[1]))

    famacha_days = {due for _key, due in await famacha(farm_id)}
    assert date(2027, 8, 1) not in famacha_days
    assert date(2027, 10, 1) not in famacha_days
    checks = await herd_rounds(farm_id, WORM_CHECK_ROUND_KEY)
    assert sorted(check.due_date for check in checks) == [date(2027, 8, 1), date(2027, 10, 1)]
    duties = [*await farm_tasks(farm_id, "FAMACHA"), *checks]
    listed = {task.id: set(await round_target_ids(task.id)) for task in checks}
    for check in checks:
        for kid, born in kids.items():
            if (check.due_date - born).days < 59:  # under 2 months on the check's day
                assert kid not in listed[check.id], (check.due_date, born)

    worst: dict[date, int] = {}
    for kid, born in kids.items():
        one_month, two_months = born + timedelta(days=30), born + timedelta(days=61)
        gaps: list[int] = []
        for start, end in windows:
            low, high = max(start, one_month), min(end, two_months)
            if low > high:
                continue
            scored = sorted(
                task.due_date
                for task in duties
                if low <= task.due_date <= high and _scores(task, kid, listed.get(task.id, set()))
            )
            points = [low, *scored, high]
            gaps += [(later - earlier).days for earlier, later in pairwise(points)]
        worst[born] = max(gaps)
    assert all(gap <= 14 for gap in worst.values()), worst


# ---------------------------------------------------------------------------
# T8-T9: a skipped worm check scored nobody
# ---------------------------------------------------------------------------
async def test_a_skipped_worm_check_is_no_famacha_scoring(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """T8. The 1 August check skipped: the wet-season round comes that day."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 18))
    await goat(client, headers, "M2-ADULT", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 7, 18))
    await sweep(farm_id, clock, date(2027, 7, 18), date(2027, 8, 1))
    assert await famacha(farm_id) == [(FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 7, 18))]
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")
    await set_status(august.id, TaskStatus.SKIPPED.value)
    await sweep(farm_id, clock, date(2027, 8, 1), date(2027, 8, 2))
    assert await famacha(farm_id) == [
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 7, 18)),
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 8, 1)),
    ]


async def test_a_skipped_pre_kidding_check_is_no_doe_pen_scoring(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """T9. Every pen last scored 18 January. The 1 February pre-kidding check
    stands for the does' pens until it is skipped; then their round comes
    that day, and no every-pen round (14 of its 28 days)."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    await goat(client, headers, "M3-ADULT", "FOUNDATION")
    await goat(client, headers, "M3-LATE", "PREGNANCY_LATE")
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    await seed_history_task(
        farm_id,
        category="FAMACHA",
        title="FAMACHA (history)",
        due_date=date(2027, 1, 18),
        title_key=FAMACHA_ROUND_KEY,
    )
    await sweep(farm_id, clock, date(2027, 2, 1))
    assert [row for row in await famacha(farm_id) if row[1] >= date(2027, 2, 1)] == []
    check = await herd_check(farm_id, PREKIDDING_WORM_CHECK_KEY, "February")
    await set_status(check.id, TaskStatus.SKIPPED.value)
    await sweep(farm_id, clock, date(2027, 2, 1))
    assert [row for row in await famacha(farm_id) if row[1] >= date(2027, 2, 1)] == [
        (FAMACHA_DOE_PENS_ROUND_KEY, date(2027, 2, 1))
    ]


# ---------------------------------------------------------------------------
# T10: the kid-pen count reads the checks up to the sweep's day (LITTER-CHECKS)
# ---------------------------------------------------------------------------
async def test_a_new_farms_first_worm_check_is_its_kid_pen_count_that_month(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """T10. A farm stocked 20 August with a 4-month male kid: the August check
    of 20 August counts the kid pens, so no kid-pen count asks for a second
    pooled sample from the same pens."""
    headers, farm_id = await stocked_farm(client, date(2027, 8, 20))
    await goat(client, headers, "M4-KID", "MALE_KIDS", sex="M", born=date(2027, 4, 20))
    await goat(client, headers, "M4-ADULT", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 8, 20))
    await sweep(farm_id, clock, date(2027, 8, 20), date(2027, 8, 25))
    (august,) = await herd_rounds(farm_id, WORM_CHECK_ROUND_KEY)
    assert august.due_date == date(2027, 8, 20)
    assert await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY) == []


# ---------------------------------------------------------------------------
# T26-T27: the server facts the round panel's worm-check notes state
# ---------------------------------------------------------------------------
async def test_the_august_check_reports_its_young_kids_to_the_round_panel(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """T26. The panel's June-October young-kid note reads these fields: the
    kid under the check's 2-month gate is counted, not listed."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 18))
    await goat(client, headers, "F4-ADULT", "FOUNDATION")
    await goat(client, headers, "F4-DAM", "RECOVERY")
    kid = await goat(client, headers, "F4-KID", "RECOVERY", born=date(2027, 6, 20))
    await age_animal_introduction(farm_id, date(2027, 7, 18))
    await sweep(farm_id, clock, date(2027, 7, 18), date(2027, 8, 1))
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")
    assert august.title_key == WORM_CHECK_ROUND_KEY
    response = await client.get(f"/api/health/rounds/{august.id}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert kid not in await round_target_ids(august.id)
    assert body["young_stock_animals"] == 1
    assert body["young_stock_gap_components"] == body["required_components"] == ["Deworming"]
    assert body["young_stock_min_age_months"] == 2


async def test_a_batch_released_into_the_open_august_check_joins_it_uncredited(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """T27. A batch bought 10 July is in quarantine over the 1 August check:
    the panel counts it and says it joins on release; released on day 45
    (23 August) while the check is open, it joins, and its day-4 quarantine
    drench is not credited there (the panel's 'does not count' note)."""
    bought = date(2027, 7, 10)
    clock.day = bought
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "AUG-HERD-1")
    await age_farm_creation(farm_id, date(2027, 6, 1))
    await age_animal_introduction(farm_id, date(2027, 6, 1))
    batch_id = await purchase_batch(client, headers, bought)
    arrivals = await batch_animals(batch_id)
    assert len(arrivals) == 3
    await sweep(farm_id, clock, bought, date(2027, 7, 15), date(2027, 8, 1))
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")
    assert not set(arrivals) & set(await round_target_ids(august.id))
    response = await client.get(f"/api/health/rounds/{august.id}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["quarantine_animals"] == len(arrivals)
    assert body["quarantine_joins_on_release"] is True
    assert body["task_status"] == "PENDING"
    await release_batch(client, headers, clock, farm_id, batch_id, bought + timedelta(days=44))
    await run_ensure(farm_id)
    assert set(arrivals) <= set(await round_target_ids(august.id))
    covered = await coverage(august.id)
    assert not [animal for animal, _component in covered if animal in arrivals], covered


async def test_a_kid_born_in_quarantine_is_one_of_the_august_checks_young_kids(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """T31 (round 2). A kid born in quarantine to a batch doe belongs to no
    batch (breeding-01), so the open August check counts it with the young
    kids it does not list (young_stock_animals), not with the batch
    (quarantine_animals). The young-stock note, not only the batch note, must
    therefore send the crew to the quarantine pen last, with that pen's own
    boots and tools."""
    bought = date(2027, 6, 20)
    clock.day = bought
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "QK-HERD-1")
    await age_farm_creation(farm_id, date(2027, 6, 1))
    await age_animal_introduction(farm_id, date(2027, 6, 1))
    batch_id = await purchase_batch(client, headers, bought)
    arrivals = await batch_animals(batch_id)
    await sweep(farm_id, clock, bought)
    # Born on the batch's day 3, so 40 days old (1 month or older) at the
    # 1 August check, with the batch's release (day 45) still to come.
    born = bought + timedelta(days=2)
    clock.day = born
    kid = await goat(client, headers, "QK-KID", "QUARANTINE", born=born)
    async with get_sessionmaker()() as db:
        # As kidding.record_kidding writes a kid born to a doe in quarantine:
        # farm-born, its dam's pen, no purchase batch.
        await db.execute(
            update(Animal)
            .where(Animal.id == kid)
            .values(dam_id=arrivals[0], source=AnimalSource.BORN.value, purchase_batch_id=None)
        )
        await db.commit()
    await sweep(farm_id, clock, date(2027, 7, 15), date(2027, 8, 1))
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")
    assert kid not in await round_target_ids(august.id)
    response = await client.get(f"/api/health/rounds/{august.id}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["task_status"] == "PENDING"
    assert body["quarantine_animals"] == len(arrivals)
    assert body["young_stock_animals"] == 1
    assert body["young_stock_gap_components"] == ["Deworming"]
    assert body["young_stock_min_age_months"] == 2


# ---------------------------------------------------------------------------
# T13: the docs say what the duties now say
# ---------------------------------------------------------------------------
def _current_behaviour(decision: str) -> str:
    return decision_section(signoff_text(), decision).split("**Answer.**", 1)[0]


def _field_bullet(lead: str) -> str:
    """The squashed field-guide bullet whose bold lead is ``lead``."""
    text = FIELD_WORKFLOWS.read_text(encoding="utf-8")
    start = text.index(f"- **{lead}**")
    end = text.find("\n- **", start + 1)
    return squash(text[start : end if end != -1 else len(text)])


def test_the_docs_state_the_nose_rule_the_young_kids_and_the_bakrid_lot() -> None:
    """T13. The sign-off sheet's Current behaviour and the crew's field guide
    follow the duties: the nose rule, the does' pens' levamisole ban, the
    skipped check, the June-October scoring of the goats a check does not
    list, the young kid's own drug pair, the Bakrid lot's hold and the
    external-parasite label caution."""
    famacha = _current_behaviour("CAL-FAMACHA")
    for phrase in (
        "runny nose with fever",
        "possible PPR",
        "not skipped",
        "no levamisole near kidding",
    ):
        assert phrase in famacha, phrase
    deworming = _current_behaviour("CAL-DEWORMING")
    for phrase in (
        "the kids from 1 month it does not list",
        "on its own, with fenbendazole then levamisole by its own weight",
        "until a week after it",
        "Bakrid lot: no routine check",
        "goats in purchase-batch quarantine",
    ):
        assert phrase in deworming, phrase
    assert "never on a sick or thirsty goat" in _current_behaviour("CAL-ECTOPARASITE")
    worm_checks = _field_bullet("Worm checks, not calendar drenches.")
    for phrase in (
        "kids from 1 month",
        "goats in purchase-batch quarantine",
        "until a week after it",
        "Bakrid lot: no routine check",
        "fenbendazole then levamisole",
    ):
        assert phrase in worm_checks, phrase
    assert "that was not skipped" in _field_bullet("FAMACHA and the Five Point Check")


def test_the_docs_keep_the_quarantine_rule_where_they_send_the_crew_to_the_batch() -> None:
    """T32 (round 2). Wherever the sign-off sheet and the field guide send the
    crew to the quarantine pen at a worm check, a FAMACHA scoring or an
    external-parasite check, they keep the batch's arrival-duty rule (handle
    quarantine animals LAST, with dedicated boots and tools), never mixing the
    batch with the herd."""
    rule = "quarantine pen last, after all the other pens, with that pen's own boots and tools"
    deworming = _current_behaviour("CAL-DEWORMING")
    assert "goats in purchase-batch quarantine" in deworming
    assert rule in deworming
    assert "never to drench a batch goat from the round" in deworming
    worm_checks = _field_bullet("Worm checks, not calendar drenches.")
    assert f"Score the {rule}, then wash your hands with soap" in worm_checks
    assert "do not drench it from the round" in worm_checks
    famacha = _field_bullet("FAMACHA and the Five Point Check")
    assert "Score the goats in the quarantine pen last, after all the other pens" in famacha
    assert "with that pen's own boots and tools" in famacha
    external = _field_bullet("External parasites.")
    assert "Look over the quarantine pen last, after all the other pens" in external
    assert "with that pen's own boots and tools" in external
    for text in (deworming, worm_checks, famacha, external):
        assert "with the rest" not in text


# ---------------------------------------------------------------------------
# Round 3: how a check is recorded. A pen's record through the round writes a
# drench for every goat its review lists, so the goats checked and not
# drenched are excluded first (Q8: only the goats the rules pick).
# ---------------------------------------------------------------------------
def test_the_docs_put_the_exclusions_before_a_pens_record() -> None:
    """T34 (round 3). The sign-off sheet's CAL-DEWORMING Current behaviour
    states the order and why, and the field guide's closing sentence of the
    worm-check bullet excludes first and records the pen only then; neither
    tells the crew to record first."""
    deworming = _current_behaviour("CAL-DEWORMING")
    assert "The goats checked and not drenched are excluded before their pen is recorded" in (
        deworming
    )
    assert "a pen's record through the round writes a drench for every goat its review" in (
        deworming
    )
    worm_checks = _field_bullet("Worm checks, not calendar drenches.")
    closing = (
        'First exclude each listed goat you checked and will not drench, with the reason "Checked'
        " — no drench needed\", and only then record each pen's drench on the round: a pen's"
        " record writes a drench for every goat its review still lists."
    )
    assert closing in worm_checks
    for text in (deworming, worm_checks):
        assert "Record each drench on the round" not in text
        assert "Record each deworming on this round" not in text


# ---------------------------------------------------------------------------
# Round 4: when a check's goats are excluded. A pen's drench is decided by its
# pooled egg count, which comes back from the lab after the check day (kid pens
# by the 3rd, every pen by the 5th: CAL-DEWORMING), while an exclusion is final
# and the check closes once every listed goat is drenched or excluded.
# ---------------------------------------------------------------------------
def test_the_docs_keep_a_pens_goats_on_the_check_until_its_egg_count_is_back() -> None:
    """T35 (round 4). The sign-off sheet's CAL-DEWORMING Current behaviour and
    the field guide's worm-check bullet say the exclusions wait for the pen's
    egg count from the lab, why (an exclusion is final and the check closes),
    and that a goat drenched at once on the check day is recorded on the goat
    alone; round 3's order (the exclusions before the pen's record) stands."""
    deworming = _current_behaviour("CAL-DEWORMING")
    for phrase in (
        "and only once their pen's egg count is back from the lab",
        "an exclusion cannot be undone and a check closes once every listed goat is drenched or"
        " excluded",
        "A goat drenched at once on the check day is recorded on the goat alone",
        "the round panel's explainer and its note beside Exclude, the scope hint",
    ):
        assert phrase in deworming, phrase
    worm_checks = _field_bullet("Worm checks, not calendar drenches.")
    for phrase in (
        "On the check day, record each goat drenched at once on the goat alone",
        "leave the pen's other goats on the check until its egg count is back from the lab",
        "an exclusion cannot be undone",
        "When a pen's count is back, work it in this order. First exclude each listed goat",
    ):
        assert phrase in worm_checks, phrase
    sentences = re.split(r"(?<=\.)\s+", worm_checks)
    wait = next(at for at, part in enumerate(sentences) if "egg count is back from the lab" in part)
    exclusions = next(at for at, part in enumerate(sentences) if "no drench needed" in part)
    assert wait < exclusions
    for text in (deworming, worm_checks):
        assert "on the check day, exclude" not in text.lower()


async def test_the_guides_order_takes_the_pre_kidding_check_to_its_pen_drench(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """T36 (round 4). The 1 February 2027 pre-kidding check of three
    late-pregnant does, worked in the guide's order on two farms. On 1 February
    one doe scores 4: she is dewormed at once and recorded on her own (no
    linked duty), which counts for the open check; the other two stay listed
    while the pen's sample is at the lab, and the check stays open.

    * Farm 'over': on 3 February the count is back at or over the pen's 200
      limit. The late-pregnant pen spares no doe, so nobody is excluded: the
      pen's review lists the two others, their record closes the check, and
      every doe is dewormed once.
    * Farm 'under': the count is back under the limit, so the two others are
      excluded with 'Checked — no drench needed': the check closes with only
      the picked doe dewormed."""
    farms: dict[str, tuple[Headers, int, list[int]]] = {}
    for name in ("over", "under"):
        headers, farm_id = await stocked_farm(
            client, date(2027, 1, 1), email=f"prekid-{name}@farm.in"
        )
        does = [
            await goat(
                client, headers, f"PK-{name}-{index}", "PREGNANCY_LATE", born=date(2024, 2, 1)
            )
            for index in range(3)
        ]
        await age_animal_introduction(farm_id, date(2027, 1, 1))
        farms[name] = (headers, farm_id, does)
    checks: dict[str, Task] = {}
    for name, (_headers, farm_id, does) in farms.items():
        await sweep(farm_id, clock, date(2027, 2, 1))
        checks[name] = await herd_check(farm_id, PREKIDDING_WORM_CHECK_KEY, "February")
        assert set(await round_target_ids(checks[name].id)) == set(does)

    # 1 February, both farms: the picked doe on her own; the pen waits.
    clock.day = date(2027, 2, 1)
    for name, (headers, _farm_id, does) in farms.items():
        await record_alone(client, headers, does[0], clock.day, product_name="Fenbendazole")
        assert await covered(checks[name].id) == {does[0]}
        assert set(await round_target_ids(checks[name].id)) == set(does)
        assert (await task_row(checks[name].id)).status == TaskStatus.PENDING.value

    clock.day = date(2027, 2, 3)
    # Farm 'over': the whole pen is dewormed, nobody spared.
    headers, farm_id, does = farms["over"]
    reviewed = await pen_review(
        client,
        headers,
        task_id=checks["over"].id,
        bucket="PREGNANCY_LATE",
        component="Deworming",
        on=clock.day,
    )
    listed = [json_int(animal) for animal in json_objects_ids(reviewed)]
    assert sorted(listed) == sorted(does[1:])
    await record_pen(
        client,
        headers,
        task_id=checks["over"].id,
        bucket="PREGNANCY_LATE",
        on=clock.day,
        listed=listed,
    )
    assert (await task_row(checks["over"].id)).status == TaskStatus.DONE.value
    assert sorted(await deworming_records(farm_id)) == sorted(
        [(does[0], date(2027, 2, 1)), (does[1], clock.day), (does[2], clock.day)]
    )

    # Farm 'under': the two others are checked and not dewormed.
    headers, farm_id, does = farms["under"]
    await exclude(client, headers, checks["under"].id, does[1:], CHECKED)
    assert (await task_row(checks["under"].id)).status == TaskStatus.DONE.value
    assert await deworming_records(farm_id) == [(does[0], date(2027, 2, 1))]
