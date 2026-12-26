"""hfu-11 independent verification: Q6 of docs/clinical-signoff.md states
what the kids' course windows do to dose timing, and the code does it.

The spec: a month's kids' rounds take animals due up to the 1st plus
COHORT_LEAD_DAYS, so (a) a booster comes as early as 21 days after the first
dose (the seeded 28-day interval less the 7-day lead, health-07) while the
schedule page shows the 28-day date, (b) a first dose comes up to 7 days
before its age, and (c) a dose due after the 8th waits for the next month's
1st, up to about 3 weeks late. The vet decides between keeping that, boosters with lead 0, a
mid-month booster round or a vet-set minimum gap.

These tests check the page another way than test_clinical_signoff_doc.py:

* the page's bounds hold in every month (not only December 2026), and every
  worked date it gives is parsed back out of the page and re-derived from
  the code;
* the timing runs end to end through the API in October 2025 (a past month,
  so the doses can be recorded against the rounds): the booster recorded 21
  days after the first dose completes the course for the rounds and on the
  schedule page; a first dose recorded 7 days before the age counts as the
  first dose; animals due on the 9th are asked on 1 November, 23 days late;
* sweeps later in the month (the 9th, the 15th, the 31st) never pull an
  animal due after the 8th into the month's rounds, and a release first
  deployed mid-month declares its rounds with the same window;
* ET boosters, the 2-month ET round and a vet-set next-due date get the
  same lead and the same wait; Goat Pox has no booster since health-07.
"""

import re
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from app.seed import VACCINE_TEMPLATES
from app.services.health import _booster_interval
from app.services.vaccine_course import BOOSTER_COUNT_MIN_DAYS
from app.services.young_stock import (
    COHORT_CATCH_UP_DAYS,
    COHORT_LEAD_DAYS,
    MONTH_NAMES,
    VALID_DOSE_EARLY_DAYS,
    YOUNG_STOCK_COURSE_PROGRAMMES,
    cohort_window,
)
from app.utils import add_months

from .conftest import owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    round_coverage,
    round_target_ids,
    run_ensure,
)
from .test_young_stock_course import (
    BOOSTER,
    ET,
    FIRST_DOSE,
    components_of,
    make_kid,
    record_round_component,
    seed_dose,
    task_by_id,
)
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

REPO_ROOT = Path(__file__).resolve().parents[2]
SIGNOFF = REPO_ROOT / "docs" / "clinical-signoff.md"
DOMAIN = REPO_ROOT / "docs" / "domain.md"

MONTHS = {name: number for number, name in enumerate(MONTH_NAMES, start=1)}
DATE_RE = r"(\d{1,2}) (" + "|".join(MONTH_NAMES) + r")(?: (\d{4}))?"


# ---------------------------------------------------------------------------
# Page helpers (independent of test_clinical_signoff_doc.py's)
# ---------------------------------------------------------------------------
def page() -> str:
    return SIGNOFF.read_text(encoding="utf-8")


def flat(text: str) -> str:
    return " ".join(text.split())


def q6_text() -> str:
    match = re.search(r"^### Q6\. .*?(?=^### )", page(), re.M | re.S)
    assert match is not None, "no Q6 section"
    return flat(match.group(0))


def q6_summary_row() -> str:
    (row,) = [line for line in page().splitlines() if line.startswith("| [Q6](")]
    return row


def parse_day(text: str, default_year: int) -> date:
    match = re.fullmatch(DATE_RE, text)
    assert match is not None, text
    year = int(match.group(3)) if match.group(3) else default_year
    return date(year, MONTHS[match.group(2)], int(match.group(1)))


def ordinal(number: int) -> str:
    if 10 <= number % 100 <= 20:
        return f"{number}th"
    return f"{number}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th') }"


def course_booster_days() -> int:
    """The one booster interval, in days, of every boosted course programme."""
    days = {
        _booster_interval(float(weeks)).days
        for name, _age, weeks, _repeat, _note in VACCINE_TEMPLATES
        if name in YOUNG_STOCK_COURSE_PROGRAMMES and weeks
    }
    (interval,) = days
    return interval


def first_dose_age(name: str) -> int:
    ages = {name: age for name, age, _weeks, _repeat, _note in VACCINE_TEMPLATES}
    age = ages[name]
    assert age is not None
    return int(age)


# ---------------------------------------------------------------------------
# The page's bounds and worked dates, re-derived from the code
# ---------------------------------------------------------------------------
def test_q6_bounds_hold_in_every_month_and_the_page_states_them() -> None:
    """Over three years of anchors (a leap February included): the window
    always ends on the 8th; the earliest booster is always the interval less
    the lead after the first dose; a first dose is at most the lead early;
    a dose due on the 9th waits at most 23 days (about 3 weeks), and under
    option (ii) a booster date on the 2nd waits at most 30 days. The summary
    row, Q6 and the domain model's Timing bullet state those numbers."""
    interval = course_booster_days()
    window_end_days: set[int] = set()
    gaps: set[int] = set()
    leads: set[int] = set()
    late: list[int] = []
    lead_zero_late: list[int] = []
    for year in (2026, 2027, 2028):
        for month in range(1, 13):
            anchor = date(year, month, 1)
            start, end = cohort_window(anchor)
            assert (anchor - start).days == COHORT_CATCH_UP_DAYS
            following = add_months(anchor, 1)
            window_end_days.add(end.day)
            gaps.add((anchor - (end - timedelta(days=interval))).days)
            leads.add((end - anchor).days)
            late.append((following - (end + timedelta(days=1))).days)
            lead_zero_late.append((following - (anchor + timedelta(days=1))).days)
    (window_end_day,) = window_end_days
    (gap,) = gaps
    (lead,) = leads
    assert gap == interval - COHORT_LEAD_DAYS and lead == COHORT_LEAD_DAYS
    worst, worst_lead_zero = max(late), max(lead_zero_late)
    weeks = round(worst / 7)

    summary = flat(q6_summary_row())
    assert f"as early as {gap} days after the first dose" in summary, summary
    assert f"first doses up to {lead} days early" in summary, summary
    assert f"after the {ordinal(window_end_day)} up to about {weeks} weeks late" in summary

    q6 = q6_text()
    assert f"animals due up to the {ordinal(window_end_day)}" in q6
    assert f"as early as {gap} days after the first dose" in q6
    assert f"the {interval}-day booster interval less the {lead}-day lead" in q6
    assert f"up to {lead} days before the first-dose age" in q6
    assert f"due after the {ordinal(window_end_day)} waits for next month's round" in q6
    assert f"up to about {weeks} weeks late" in q6
    assert f"{worst} days late" in q6, "the worked late date is not the worst case"
    assert f"up to about {worst_lead_zero} days late" in q6
    assert f"at least {interval} days" in q6
    # The other two constants keep their values in Q6's prose (since
    # health-07 VALID_DOSE_EARLY_DAYS lives in the shared counting rule,
    # services/vaccine_course.py, which young_stock re-exports).
    for name, value, module in (
        ("COHORT_CATCH_UP_DAYS", COHORT_CATCH_UP_DAYS, "young_stock"),
        ("VALID_DOSE_EARLY_DAYS", VALID_DOSE_EARLY_DAYS, "vaccine_course"),
    ):
        assert f"`{name}` in `backend/app/services/{module}.py` ({value})" in q6, name
    # No other "as early as N days" or "N days early" figure contradicts it.
    assert set(re.findall(r"as early as (\d+) days", q6)) == {str(gap)}
    assert set(re.findall(r"up to (\d+) days (?:early|before)", q6)) == {str(lead)}

    # The domain model states the same timing (docs/domain.md, Timing).
    domain = flat(DOMAIN.read_text(encoding="utf-8"))
    assert f"{gap} days after a dose rather than {interval}" in domain
    assert f"up to {lead} days before its age" in domain
    assert f"up to about {weeks} weeks late" in domain


def test_q6_worked_dates_are_consistent_with_the_code() -> None:
    """Every date Q6 gives, parsed from the page, re-derived from the code."""
    q6 = q6_text()
    interval = timedelta(days=course_booster_days())

    # (a) The earliest booster.
    match = re.search(
        rf"A first FMD dose on (?P<dose>{DATE_RE}) has its booster date on "
        rf"(?P<booster>{DATE_RE}), the last day of (?P<month>\w+)'s window, so the "
        rf"(?P<anchor>{DATE_RE}) booster round asks for it on (?P<asked>{DATE_RE}), "
        rf"(?P<gap>\d+) days after the first dose",
        q6,
    )
    assert match is not None, "Q6 lacks the worked earliest-booster dates"
    dose = parse_day(match.group("dose"), 0)
    booster = parse_day(match.group("booster"), dose.year)
    if booster < dose:
        booster = booster.replace(year=dose.year + 1)
    anchor = parse_day(match.group("anchor"), booster.year)
    asked = parse_day(match.group("asked"), booster.year)
    assert dose + interval == booster
    assert anchor.day == 1 and anchor == asked
    assert MONTH_NAMES[anchor.month - 1] == match.group("month")
    assert cohort_window(anchor)[1] == booster, "the booster date is not the window's last day"
    assert (asked - dose).days == int(match.group("gap"))
    shows = re.search(rf"shows the booster due on (?P<on>{DATE_RE})", q6)
    assert shows is not None and parse_day(shows.group("on"), booster.year) == booster

    # The vet-set next-due date gets the same lead.
    vet = re.search(
        rf"a dose on (?P<dose>{DATE_RE}) with the vet's date of (?P<due>{DATE_RE}) is listed "
        rf"on (?P<listed>{DATE_RE}), (?P<before>\d+) days before the vet's date and "
        rf"(?P<after>\d+) days after the dose",
        q6,
    )
    assert vet is not None, "Q6 lacks the vet-date example"
    vet_dose = parse_day(vet.group("dose"), dose.year)
    vet_due = parse_day(vet.group("due"), booster.year)
    listed = parse_day(vet.group("listed"), booster.year)
    assert listed == anchor and vet_due == cohort_window(anchor)[1]
    assert (vet_due - listed).days == int(vet.group("before")) == COHORT_LEAD_DAYS
    assert (listed - vet_dose).days == int(vet.group("after"))

    # (b) The early first dose.
    kid = re.search(
        rf"A kid reaching (?P<age>\d+) months on (?P<reaches>{DATE_RE}) \(born "
        rf"(?P<born>{DATE_RE})\) is in the (?P<anchor>{DATE_RE}) first-dose round, so it "
        rf"gets FMD, PPR and Goat Pox (?P<early>\d+) days before its first-dose age",
        q6,
    )
    assert kid is not None, "Q6 lacks the early first-dose example"
    age = int(kid.group("age"))
    assert age == first_dose_age("FMD") == first_dose_age("PPR") == first_dose_age("Goat Pox")
    born = parse_day(kid.group("born"), 0)
    reaches = parse_day(kid.group("reaches"), born.year)
    kid_anchor = parse_day(kid.group("anchor"), reaches.year)
    assert add_months(born, age) == reaches == cohort_window(kid_anchor)[1]
    assert (reaches - kid_anchor).days == int(kid.group("early")) == COHORT_LEAD_DAYS
    # Those doses count as first doses: within VALID_DOSE_EARLY_DAYS of the age.
    assert (reaches - kid_anchor).days <= VALID_DOSE_EARLY_DAYS
    assert "The 2-month ET round works the same way" in q6
    assert first_dose_age(ET) == 2

    # (c) The late dose.
    late = re.search(
        rf"one due on (?P<due>{DATE_RE}) is first asked on (?P<asked>{DATE_RE}), "
        rf"(?P<days>\d+) days late",
        q6,
    )
    assert late is not None, "Q6 lacks the late example"
    late_due = parse_day(late.group("due"), anchor.year)
    late_asked = parse_day(late.group("asked"), late_due.year)
    assert late_due == cohort_window(anchor)[1] + timedelta(days=1)
    assert late_asked == add_months(anchor, 1)
    assert (late_asked - late_due).days == int(late.group("days"))

    # Option (ii): a booster date on the 2nd, and the earliest-booster dose.
    lead_zero = re.search(
        rf"a booster date of (?P<due>{DATE_RE}) is asked on (?P<asked>{DATE_RE}), and the "
        rf"(?P<dose>{DATE_RE}) dose is boosted from (?P<from>{DATE_RE}), (?P<days>\d+) days "
        rf"after it",
        q6,
    )
    assert lead_zero is not None, "Q6 option (ii) lacks its worked dates"
    lz_due = parse_day(lead_zero.group("due"), anchor.year)
    lz_asked = parse_day(lead_zero.group("asked"), lz_due.year)
    assert lz_due == anchor + timedelta(days=1) and lz_asked == add_months(anchor, 1)
    lz_dose = parse_day(lead_zero.group("dose"), dose.year)
    lz_from = parse_day(lead_zero.group("from"), lz_asked.year)
    assert lz_dose == dose
    # Under lead 0 the dose's booster date (anchor + 7) is after the 1st, so
    # the next month's round is the first to ask.
    assert lz_dose + interval > anchor and lz_from == add_months(anchor, 1)
    assert (lz_from - lz_dose).days == int(lead_zero.group("days"))


def heading_slug(heading: str) -> str:
    """GitHub's anchor for a Markdown heading."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def test_summary_rows_keep_four_cells_and_resolvable_anchors() -> None:
    """The lengthened Q6 row stays one table row of four cells, and every
    summary link still lands on its decision's heading."""
    text = page()
    slugs = {heading_slug(line.lstrip("#")) for line in text.splitlines() if line.startswith("#")}
    rows = [line for line in text.splitlines() if re.match(r"^\| \[(Q\d+|Known gap)\]\(#", line)]
    # Q1-Q18 and the known gap (hfu-18 added the ration decisions Q11-Q13,
    # breeding-01 the pregnant-arrival decision Q14, breeding-04 the pregnancy
    # recheck Q15, decision-7-extras the bought males' step-up Q16,
    # signoff-fu-01 the PPR repeat interval Q17 and the quarantine protocol's
    # duties after a dose given since arrival Q18).
    assert len(rows) == 19, len(rows)
    for row in rows:
        cells = row.strip().strip("|").split("|")
        assert len(cells) == 4, row
        anchor = re.match(r"^\| \[[^\]]+\]\(#([^)]+)\)", row)
        assert anchor is not None and anchor.group(1) in slugs, row


def test_q6_lists_the_four_options_and_a_deadline_at_the_next_booster_round() -> None:
    q6 = q6_text()
    block = re.search(r"^### Q6\..*?\*\*Options\.\*\*(.*?)\*\*Deadline\.\*\*", page(), re.M | re.S)
    assert block is not None, "Q6: no Options field"
    options: list[tuple[str, str]] = []
    for bullet in re.split(r"^- ", block.group(1), flags=re.M)[1:]:
        labelled = re.match(r"\((i|ii|iii|iv)\) (.*)", flat(bullet))
        if labelled is not None:
            options.append((labelled.group(1), labelled.group(2)))
    labels = [label for label, _body in options]
    assert labels == ["i", "ii", "iii", "iv"], labels
    bodies = dict(options)
    assert bodies["i"].startswith("Keep the 7-day lead")
    assert "lead 0" in bodies["ii"] and "First doses keep their 7-day lead" in q6
    assert "mid-month booster round" in bodies["iii"]
    assert "minimum booster gap" in bodies["iv"] and "vet sets" in bodies["iv"]
    deadline = re.search(r"\*\*Deadline\.\*\* (.*?) \*\*Who decides\.\*\*", q6)
    assert deadline is not None
    assert "the first monthly booster round after this page reaches the vet" in deadline.group(1)
    assert "**Who decides.** The farm vet." in q6
    # signoff-answers: decided on 18 December 2026; hfu-08 builds the windows.
    assert re.search(r"\*\*Answer\.\*\* Decided 2026-12-18: .*hfu-08", q6, re.S)


# ---------------------------------------------------------------------------
# End to end through the API, October -> November 2025
# ---------------------------------------------------------------------------
OCT = date(2025, 10, 1)
NOV = date(2025, 11, 1)
DEC = date(2025, 12, 1)


async def schedule_row(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, template: str
) -> JsonObject:
    resp = await client.get(f"/api/health/schedule/{animal_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    (row,) = [
        row
        for row in json_objects(json_object(resp.json())["rows"])
        if row["template_name"] == template
    ]
    return row


async def rounds_for(
    farm_id: int, title_key: str, components: list[str], anchor: date
) -> list[int]:
    """Task ids of the young-stock rounds of ``anchor``'s month with these components."""
    return [
        task.id
        for task in await herd_rounds(farm_id, title_key)
        if components_of(task) == components
        and task.title_args.get("month") == MONTH_NAMES[anchor.month - 1]
        and task.title_args.get("year") == anchor.year
    ]


async def one_round(farm_id: int, title_key: str, components: list[str], anchor: date) -> int:
    ids = await rounds_for(farm_id, title_key, components, anchor)
    assert len(ids) == 1, (title_key, components, anchor, ids)
    return ids[0]


async def test_q6_timing_end_to_end_through_the_api(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """October 2025, the shape of Q6's December 2026 dates (health-07: the
    28-day booster, ET at 2 months, FMD, PPR and Goat Pox at 4).

    * BOOST-10: lone FMD dose on 10 Sep (booster date 8 Oct). October's FMD
      booster round asks for it on 1 Oct; the schedule page shows 8 Oct.
      Recorded through the round on 1 Oct, 21 days after the first dose, it
      completes the course: the schedule moves to the 6-month repeat and no
      later booster round asks again.
    * BOOST-11: lone FMD dose on 11 Sep (booster 9 Oct): first asked on
      1 Nov, 23 days late.
    * AGE-08 reaches 4 months on 8 Oct: in October's first-dose round,
      recorded on 1 Oct (7 days early). Those doses count: November's FMD
      booster round asks for its booster (29 Oct).
    * AGE-09 reaches 4 months on 9 Oct: November's round, 23 days late.
    * ET-08 / ET-09 reach 2 months on 8 / 9 Oct: the same for the ET round.
    Sweeps on 9, 15 and 31 October add nobody to October's rounds.

    dated-repeats-and-young-stock-guards re-baseline (H08-GAP): October is a
    worm-check month, whose FMD, PPR and Goat Pox rounds are given from the
    10th, so the scenario moves two months on, to December 2025 (every date
    below two months later: November and December have September's and
    October's lengths, so every gap is unchanged), where the rounds keep
    Q6's 1st and its 7-day lead. The names keep their October months. The
    last sweep, on 1 February 2026, a worm-check month, issues no FMD
    booster round on the 1st. The boosted kids' ET courses carry the vet's
    yearly date, so no farm-protocol ET repeat lists them (and holds their
    FMD to the next month, register Q6) while only FMD is owed."""
    OCT, NOV, DEC = date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, OCT)
    interval = timedelta(days=course_booster_days())

    async def kid(tag: str, *, sex: str, born: date) -> int:
        return json_int((await make_kid(client, headers, tag, sex=sex, born=born))["id"])

    primed_born = date(2025, 7, 1)  # every September dose below is a valid course dose
    boost_10 = await kid("BOOST-10", sex="F", born=primed_born)
    boost_11 = await kid("BOOST-11", sex="F", born=primed_born)
    for animal, dosed in ((boost_10, date(2025, 11, 10)), (boost_11, date(2025, 11, 11))):
        await seed_dose(farm_id, animal, "FMD", dosed)
        await seed_dose(farm_id, animal, "PPR", dosed)
        # Goat Pox (no booster) and ET already complete, so only FMD is owed.
        await seed_dose(farm_id, animal, "Goat Pox", date(2025, 11, 1))
        await seed_dose(farm_id, animal, ET, date(2025, 9, 1))
        await seed_dose(farm_id, animal, ET, date(2025, 9, 29), next_due=date(2026, 9, 29))
    age_08 = await kid("AGE-08", sex="F", born=date(2025, 8, 8))
    age_09 = await kid("AGE-09", sex="F", born=date(2025, 8, 9))
    for animal in (age_08, age_09):
        # The 2-month ET course complete: only the 4-month doses are owed.
        await seed_dose(farm_id, animal, ET, date(2025, 10, 9))
        await seed_dose(farm_id, animal, ET, date(2025, 11, 6))
    et_08 = await kid("ET-08", sex="M", born=date(2025, 10, 8))
    et_09 = await kid("ET-09", sex="M", born=date(2025, 10, 9))
    await age_animal_introduction(farm_id, OCT)

    freeze_business_date(monkeypatch, OCT)
    await run_ensure(farm_id)
    fmd_booster_oct = await one_round(farm_id, BOOSTER, ["FMD"], OCT)
    first_oct = await one_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], OCT)
    et_oct = await one_round(farm_id, FIRST_DOSE, [ET], OCT)
    assert (await task_by_id(fmd_booster_oct)).due_date == OCT
    assert await round_target_ids(fmd_booster_oct) == [boost_10]
    assert await round_target_ids(first_oct) == [age_08]
    assert await round_target_ids(et_oct) == [et_08]

    # The schedule page shows the 28-day booster date while the round asks on the 1st.
    row = await schedule_row(client, headers, boost_10, "FMD")
    booster_date = date(2025, 11, 10) + interval
    assert booster_date == cohort_window(OCT)[1]
    assert (row["booster_due"], row["next_due"]) == (booster_date.isoformat(),) * 2
    assert (OCT - date(2025, 11, 10)).days == interval.days - COHORT_LEAD_DAYS

    # Later sweeps in October add nobody due after the 8th.
    for day in (date(2025, 12, 9), date(2025, 12, 15), date(2025, 12, 31)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
        assert await rounds_for(farm_id, BOOSTER, ["FMD"], OCT) == [fmd_booster_oct]
        assert await round_target_ids(fmd_booster_oct) == [boost_10], day
        assert await round_target_ids(first_oct) == [age_08], day
        assert await round_target_ids(et_oct) == [et_08], day

    # The booster, 21 days after the first dose, recorded through the round.
    boosted = await record_round_component(
        client, headers, fmd_booster_oct, bucket="FEMALE_KIDS", component="FMD", on=OCT
    )
    assert boosted.status_code == 201, boosted.text
    assert (await task_by_id(fmd_booster_oct)).status == "DONE"
    row = await schedule_row(client, headers, boost_10, "FMD")
    assert row["booster_due"] == booster_date.isoformat()
    assert row["last_done"] == OCT.isoformat()
    assert row["next_due"] == add_months(OCT, 6).isoformat()

    # AGE-08's first doses, 7 days before its 4-month age, recorded through the round.
    for component in ("FMD", "PPR", "Goat Pox"):
        recorded = await record_round_component(
            client, headers, first_oct, bucket="FEMALE_KIDS", component=component, on=OCT
        )
        assert recorded.status_code == 201, (component, recorded.text)
    assert (await task_by_id(first_oct)).status == "DONE"
    row = await schedule_row(client, headers, age_08, "FMD")
    assert row["first_due"] == date(2025, 12, 8).isoformat()
    assert row["booster_due"] == (OCT + interval).isoformat()

    freeze_business_date(monkeypatch, NOV)
    await run_ensure(farm_id)
    fmd_booster_nov = await one_round(farm_id, BOOSTER, ["FMD"], NOV)
    # BOOST-11 (booster 9 Oct, 23 days late) and AGE-08 (its 7-days-early
    # dose counted as the first dose); never BOOST-10, whose course is done.
    assert await round_target_ids(fmd_booster_nov) == sorted([boost_11, age_08])
    assert (NOV - (date(2025, 11, 11) + interval)).days == 23
    first_nov = await one_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], NOV)
    assert await round_target_ids(first_nov) == [age_09]
    assert (NOV - add_months(date(2025, 8, 9), 4)).days == 23
    et_nov = await one_round(farm_id, FIRST_DOSE, [ET], NOV)
    # ET-09 (2 months on 9 Oct) 23 days late; ET-08 stays with October's
    # open ET round.
    assert await round_target_ids(et_nov) == [et_09]
    assert (NOV - add_months(date(2025, 10, 9), 2)).days == 23

    freeze_business_date(monkeypatch, DEC)
    await run_ensure(farm_id)
    for task_id in await rounds_for(farm_id, BOOSTER, ["FMD"], DEC):
        assert boost_10 not in await round_target_ids(task_id)
    row = await schedule_row(client, headers, boost_10, "FMD")
    assert row["next_due"] == add_months(OCT, 6).isoformat()


async def test_a_release_first_deployed_mid_month_keeps_the_window_to_the_8th(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q6: a month's round takes animals due up to the 8th "also when it is
    declared later in the month (on the deployment day)". A first sweep on
    15 October declares October's 4-month round, due that day, for the kid
    that reached 4 months on 8 Oct; the one that reached it on 9 Oct, already
    6 days past its age, waits for 1 November."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, OCT)
    on_8th = json_int(
        (await make_kid(client, headers, "DEP-08", sex="M", born=date(2025, 6, 8)))["id"]
    )
    on_9th = json_int(
        (await make_kid(client, headers, "DEP-09", sex="M", born=date(2025, 6, 9)))["id"]
    )
    # herd-round-deferrals-and-spacing re-baseline: their ET courses are on
    # record, so no kids' ET round asks their ET while a 4-month round asks
    # their FMD (the one deferral rule holds FMD 7 days after an ET ask, and
    # the next 4-month round would ask a deferred FMD again).
    for kid, born_on in ((on_8th, date(2025, 6, 8)), (on_9th, date(2025, 6, 9))):
        await seed_dose(farm_id, kid, ET, born_on + timedelta(days=60))
        await seed_dose(farm_id, kid, ET, born_on + timedelta(days=88))
    await age_animal_introduction(farm_id, OCT)

    deployed = freeze_business_date(monkeypatch, date(2025, 10, 15))
    await run_ensure(farm_id)
    first_oct = await one_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], OCT)
    assert (await task_by_id(first_oct)).due_date == deployed
    assert await round_target_ids(first_oct) == [on_8th]

    freeze_business_date(monkeypatch, NOV)
    await run_ensure(farm_id)
    first_nov = await one_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], NOV)
    assert await round_target_ids(first_nov) == [on_9th]


async def test_et_and_vet_dated_boosters_get_the_same_lead_and_wait(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q6: "ET boosters work the same way", and a vet-set next-due date gets
    the same lead. December 2025 (no whole-herd ET or FMD round in December
    or January): lone ET doses of 10 Nov are boosted on 1 Dec, 21 days
    later; those of 11 Nov on 1 Jan, 23 days after their booster date. Goat
    Pox has no booster since health-07: no booster round asks a lone Goat
    Pox dose. A lone FMD dose of 17 Nov with the vet's date of 8 Dec is in
    December's round; one with the vet's date of 9 Dec waits for January's.

    hfu-08 re-baseline (register Q2 and Q6: a dated booster is asked from
    day 14, BOOSTER_COUNT_MIN_DAYS): before, the vet-dated doses were of
    24 Nov, and the one dated 8 Dec was in December's round 7 days after
    the dose, when a second dose would not count as its booster. Now a
    dose of 24 Nov with the vet's date of 8 Dec waits for January's round
    too."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, DEC)
    jan = date(2026, 1, 1)
    born = date(2025, 6, 1)  # 4 months on 1 Oct: every November dose is valid

    async def kid(tag: str) -> int:
        return json_int((await make_kid(client, headers, tag, sex="F", born=born))["id"])

    lone: dict[tuple[str, int], int] = {}
    for programme in ("Goat Pox", ET):
        for day in (10, 11):
            animal = await kid(f"{programme[:3].upper()}-{day}")
            await seed_dose(farm_id, animal, programme, date(2025, 11, day))
            lone[(programme, day)] = animal
    vet_8th = await kid("VET-08")
    vet_9th = await kid("VET-09")
    vet_recent = await kid("VET-24")
    # herd-round-deferrals-and-spacing re-baseline: the vet-dated kids' ET
    # courses are on record, so no kids' ET round asks their ET while a
    # booster round asks their FMD (the one deferral rule holds FMD 7 days
    # after an ET ask, and the next month's round would ask it again).
    # dated-repeats-and-young-stock-guards re-baseline: each course's second
    # dose carries the vet's yearly date. Without it these young females'
    # farm-protocol ET repeat (4 months on: 1 December, register KNOWN-GAP)
    # joins December's ET booster-and-repeat round, which this test reads as
    # the lone ET doses' boosters only.
    for animal in (vet_8th, vet_9th, vet_recent):
        await seed_dose(farm_id, animal, ET, born + timedelta(days=60))
        await seed_dose(
            farm_id, animal, ET, born + timedelta(days=88), next_due=born + timedelta(days=88 + 365)
        )
    await seed_dose(farm_id, vet_8th, "FMD", date(2025, 11, 17), next_due=date(2025, 12, 8))
    await seed_dose(farm_id, vet_9th, "FMD", date(2025, 11, 17), next_due=date(2025, 12, 9))
    await seed_dose(farm_id, vet_recent, "FMD", date(2025, 11, 24), next_due=date(2025, 12, 8))
    await age_animal_introduction(farm_id, DEC)

    freeze_business_date(monkeypatch, DEC)
    await run_ensure(farm_id)
    december = await one_round(farm_id, BOOSTER, [ET], DEC)
    assert (await task_by_id(december)).due_date == DEC
    assert await round_target_ids(december) == [lone[(ET, 10)]]
    assert (DEC - date(2025, 11, 10)).days == course_booster_days() - COHORT_LEAD_DAYS
    assert await rounds_for(farm_id, BOOSTER, ["Goat Pox"], DEC) == []
    fmd_december = await one_round(farm_id, BOOSTER, ["FMD"], DEC)
    assert await round_target_ids(fmd_december) == [vet_8th]
    assert (DEC - date(2025, 11, 17)).days == BOOSTER_COUNT_MIN_DAYS

    freeze_business_date(monkeypatch, jan)
    await run_ensure(farm_id)
    january = await one_round(farm_id, BOOSTER, [ET], jan)
    assert await round_target_ids(january) == [lone[(ET, 11)]]
    booster_date = date(2025, 11, 11) + timedelta(days=course_booster_days())
    assert (jan - booster_date).days == 23
    assert await rounds_for(farm_id, BOOSTER, ["Goat Pox"], jan) == []
    fmd_january = await one_round(farm_id, BOOSTER, ["FMD"], jan)
    assert await round_target_ids(fmd_january) == sorted([vet_9th, vet_recent])


async def test_an_animal_added_to_an_open_booster_round_mid_month_gets_the_same_lead(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q6's floor of 21 days also holds for the round cohort editor: an
    animal added to October's open FMD booster round on 10 October is asked
    for its booster only if its booster date is no more than the 7-day lead
    away. A lone dose of 19 Sep (booster 17 Oct) is asked on 10 Oct, 21 days
    after it; one of 20 Sep (booster 18 Oct, 20 days after the dose) is
    credited, so nobody is boosted earlier than Q6 states.

    dated-repeats-and-young-stock-guards re-baseline (H08-GAP): October is a
    worm-check month, whose FMD rounds are given from the 10th, so the
    scenario moves two months on, to December 2025 (every date below two
    months later, the gaps unchanged), where the round keeps Q6's 1st."""
    OCT = date(2025, 12, 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, OCT)

    async def kid_with_fmd(tag: str, dosed: date) -> int:
        animal = json_int(
            (await make_kid(client, headers, tag, sex="F", born=date(2025, 7, 1)))["id"]
        )
        await seed_dose(farm_id, animal, "FMD", dosed)
        # herd-round-deferrals-and-spacing re-baseline: and her ET course, so
        # no kids' ET round asks her ET while the booster round asks her FMD
        # (the one deferral rule holds FMD 7 days after an ET ask, and a round
        # whose every unit it defers closes at once).
        await seed_dose(farm_id, animal, ET, date(2025, 8, 30))
        await seed_dose(farm_id, animal, ET, date(2025, 9, 28))
        return animal

    member = await kid_with_fmd("MEMBER", date(2025, 11, 10))
    asked = await kid_with_fmd("ADD-19", date(2025, 11, 19))
    credited = await kid_with_fmd("ADD-20", date(2025, 11, 20))
    await age_animal_introduction(farm_id, OCT)

    freeze_business_date(monkeypatch, OCT)
    await run_ensure(farm_id)
    october = await one_round(farm_id, BOOSTER, ["FMD"], OCT)
    assert await round_target_ids(october) == [member]

    added_on = date(2025, 12, 10)
    monkeypatch.setattr("app.api.health.today", lambda _tz=None: added_on)
    added = await client.post(
        f"/api/health/rounds/{october}/targets",
        json={"animal_ids": [asked, credited], "reason": "Checked by the vet"},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    assert await round_target_ids(october) == sorted([member, asked, credited])
    covered = {row.animal_id for row in await round_coverage(october) if row.component == "FMD"}
    assert credited in covered, "asked for a booster 20 days after the first dose"
    assert asked not in covered and member not in covered
    assert (added_on - date(2025, 11, 19)).days == course_booster_days() - COHORT_LEAD_DAYS
