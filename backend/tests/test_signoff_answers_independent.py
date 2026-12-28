"""signoff-answers, independent tester (round 1, revised in round 2).

The cluster records the owner's research-backed decisions of 18 December 2026:
every Answer line of docs/clinical-signoff.md quotes the register, and the
register is kept in the repo as docs/clinical-decisions-2026-12.md.

These tests read the pages against three things the implementer's own tests do
not use: the register rows as the cluster's SPEC states them (each row's values,
confidence, first-affected date and building clusters), the code the pages say
they describe, and the register's own decision rules.

Round 1 also checked the field guide's interim owner actions (steps worked by
hand until each building cluster ships) against those rules. The owner then
noted that the farm has no goats yet and the app is being built new, so the
interim actions were removed instead of corrected. The tests that read them
now pin that each one is gone and that the decision it stood for is on the
decision record; the API tests keep the app behaviour they pinned.

A failing test here is a defect in the pages, not in this file: the register
(clinical-decisions-2026-12.md) wins.
"""

import re
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from app.models import TaskStatus
from app.models.helpers import _QUARANTINE_PROTOCOL
from app.models.species import GOAT_PROFILE
from app.seed import VACCINE_TEMPLATES
from app.services.cadence import (
    _CALENDAR_CHECKS,
    _CALENDAR_ROUNDS,
    _INTERVAL_ROUNDS,
    CADENCE_HERD_ROUND_KEYS,
    FAMACHA_ALL_PENS_DRY_SEASON_DAYS,
    FAMACHA_ROUND_DAYS,
    FAMACHA_ROUND_KEY,
    FAMACHA_WET_SEASON_MONTHS,
    RETIRED_HERD_ROUND_KEYS,
    _famacha_title,
    calendar_round_day,
)
from app.services.dashboard import BAKRID_ADVICE_MAX_AGE_MONTHS, next_bakrid_date
from app.services.health import (
    PRE_KIDDING_ET_TEMPLATE,
    PRE_KIDDING_VACCINE_TITLE,
)
from app.services.health_rounds import NO_ALBENDAZOLE_BEFORE_GESTATION_DAY
from app.services.kidding import KID_COCCIDIOSIS_CHECK_DAY
from app.services.young_stock import VALID_DOSE_EARLY_DAYS, YOUNG_STOCK_COURSE_PROGRAMMES
from app.simulation.assumptions import QURBANI_MIN_AGE_MONTHS
from app.utils import today

from .conftest import owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    round_target_ids,
    run_ensure,
)
from .test_e2e_lifecycle_audit import change_status, health_event
from .test_e2e_lifecycle_audit import make_animal as make_sale_animal
from .test_kidding_husbandry import breed, breeding_tasks, confirm_pregnancy, confirmed_pregnancy
from .test_kidding_husbandry import make_animal as make_breeding_animal
from .test_young_stock_course import (
    FIRST_DOSE,
    components_of,
    farm_with_kids,
    record_round_component,
    seed_dose,
)
from .type_helpers import json_int

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs"
SIGNOFF = DOCS / "clinical-signoff.md"
REGISTER = DOCS / "clinical-decisions-2026-12.md"
FIELD_GUIDE = DOCS / "field-workflows.md"
EN_CATALOG = REPO_ROOT / "frontend" / "src" / "lib" / "i18n" / "en.ts"

DECIDED = "Decided 2026-12-18: "
FURTHER_HEADING = "## Further decisions of 18 December 2026"
INTERIM_HEADING = "## Interim owner actions (decisions of 18 December 2026)"
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

# ---------------------------------------------------------------------------
# The register rows as the cluster's SPEC states them (authoritative values).
# ---------------------------------------------------------------------------
# id -> (value, where, current, decided): the row's "App values" line.
SPEC_VALUES: dict[str, tuple[str, str, str, str]] = {
    "Q1": (
        "PRECREDIT_REPEAT_FRACTION",
        "services/health_rounds.py",
        "0.5 for every programme",
        "no credit for Deworming once its repeat is none (health-07); deleted by "
        "health-08-worm-checks",
    ),
    "Q2": (
        "Booster cohort (_booster_due)",
        "services/young_stock.py",
        "exactly one valid dose; any later dose at any gap ends it",
        "unboosted course via shared course_boosted() (BOOSTER_COUNT_MIN_DAYS 14, merge under "
        "14 days); FMD, ET, HS if enabled",
    ),
    "Q3": (
        "Goat Pox booster_weeks / first_dose_age_months",
        "seed.py + health-07 migration",
        "3.5 / 3",
        "None / 4",
    ),
    "Q4": (
        "PRE_KIDDING_VACCINE_LEAD_DAYS / PRE_KIDDING_BOOSTER_LEAD_DAYS",
        "services/breeding.py",
        "40 / 25, both doses every pregnancy",
        "removed; planner with PRE_KIDDING_WINDOW_START_LEAD_DAYS 44, VACCINATION_SESSION_DAYS "
        "(1, 15), window end 14",
    ),
    "Q5": (
        "_CALENDAR_ROUNDS ccpp_round",
        "services/cadence.py",
        "month 1, all ages",
        "removed; key kept in CADENCE_HERD_ROUND_KEYS; month 5 only if enabled",
    ),
    "Q6": (
        "Templates (first age / booster weeks / repeat)",
        "seed.py + health-07 migration",
        "FMD 3/3.5/6; PPR 3/-/12; Goat Pox 3/3.5/12; ET 4/3.5/12",
        "FMD 4/4/6; PPR 4/-/36; Goat Pox 4/-/36; ET 2/4/12",
    ),
    "Q7": (
        "quarantine_hs_vaccine (new, conditional)",
        "models/helpers.py; protocol builder",
        "none",
        "v2 days 18 and 40 where HS is enabled",
    ),
    "Q8": (
        "Deworming round age gate",
        "health_rounds.round_cohort_for_task",
        "none (newborns listed)",
        "2 months via the Deworming template",
    ),
    "Q9": (
        "ACIDIFIER_CAUTION_BUCKETS",
        "models/feed_rules.py; services/feeding.py; server-error-phrases.ts; en/te",
        "8 buckets (no FEMALE_KIDS)",
        "every Bucket except MALE_KIDS",
    ),
    "Q10": (
        "Fixed-ration meaning",
        "services/feeding.py feeding_plan_with_rations",
        "same kg as fed on every non-creep line",
        "kg of the main ration; other lines at equal dry matter",
    ),
    "Q11": (
        "MAINTENANCE_75_25 mineral mix / limestone / maize",
        "seed.py + guarded migration",
        "2.0 / none / 7.5",
        "0.5 / 1.0 / 8.0 (Ca:P 2.15)",
    ),
    "Q12": (
        "LACTATING_60_40 mineral mix / limestone / maize",
        "seed.py + guarded migration; RECIPE_MIN_CA_P",
        "1.2 / 1.0 / 14 (1.82)",
        "0.8 / 1.3 / 14.1 (2.11)",
    ),
    "Q13": (
        "BUCKET_DMI_PCT_BW[PREGNANCY_EARLY]; MAIDEN_DMI_PCT_BW (MAIDEN_MAX_AGE_DAYS 540)",
        "models/feed_rules.py",
        "3.0; none",
        "2.5 below day 100; 3.0",
    ),
    "Q14": (
        "LATE_PREGNANCY_PURCHASE_WARNING_GESTATION_DAY",
        "breeding.record_unrecorded_service_pregnancy",
        "none",
        "113",
    ),
    "Q15": (
        "pregnancy_check_after_service_days; EARLIEST_POSITIVE_SCAN_GESTATION_DAY",
        "models/species.py; breeding.py; frontend pregnancy-recheck.ts",
        "32; the planned check",
        "45; 30",
    ),
    "Q16": (
        "MALE_KIDS_STEP_UP_DAYS; FIRST_STEP_DAYS / RECIPE",
        "models/feed_rules.py + SQL twin",
        "14; none",
        "21; 7 days of FLUSH_70_30 after quarantine release",
    ),
    "Q17": ("PPR repeat / first age", "seed.py + health-07 migration", "12 / 3", "36 / 4"),
    "Q18": (
        "Quarantine drench duty after an earlier drench",
        "health_rounds.batch_duty_programmes / batch_duty_doses",
        "goat left out",
        "kept and marked",
    ),
    "KNOWN-GAP": (
        "ET_FINISHER_FIRST_REPEAT_MONTHS / ET_FINISHER_REPEAT_MONTHS / ET_GROWER_REPEAT_MONTHS",
        "services/health.py record prefill; young_stock.py",
        "none",
        "3 / 4 / 4",
    ),
    "LITTER-CHECKS": (
        "KID_COCCIDIOSIS_CHECK_DAY; scours age; KID_OPG_RECHECK; KID_WEANING_EPG_TREAT_ALL",
        "services/kidding.py",
        "28; none; none; none",
        "28; 21 days-6 months; 5000; 400",
    ),
    "H06-PARTIAL": (
        "Partial record on a combined duty",
        "api/health.py; services/health.py",
        "refused (422)",
        "accepted with one component + follow-up duty",
    ),
    "H07-TIERS": (
        "ProgrammeTier",
        "models/health.py; schemas ScheduleRowOut (waiver)",
        "planned CORE/CONDITIONAL/ADVISORY (HS, CCPP, Deworming CORE)",
        "CORE/CONDITIONAL/TRIGGERED/ADVISORY as listed",
    ),
    "H07-VALUES": (
        "VALID_DOSE_EARLY_DAYS / _LIVE; BOOSTER_COUNT_MIN_DAYS",
        "young_stock.py; health.schedule_standing; repair_round_quarantine_targets.py",
        "14 for all; any second dose",
        "14 / 7; 14 (near-duplicates merged)",
    ),
    "H08-QUARANTINE": (
        "purchase_batches.quarantine_protocol_version",
        "models/purchases.py + migration",
        "none",
        "2 for new batches; existing 1",
    ),
    "H08-GAP": (
        "DEWORM_VACCINE_WARN_DAYS; DEWORM_TO_VACCINE_PLAN_DAYS",
        "health_rounds.py; api/health.py _bulk_target_snapshot; health page dialog",
        "none (health-08 proposed 15, one direction)",
        "7 either order; 15 for planning only",
    ),
    "CAL-FMD": (
        "FMD rounds; template; age gate",
        "cadence.py; seed.py; round_cohort_for_task",
        "3 and 9 on the 1st; 3/3.5/6; 3 months",
        "3 and 9 on the 1st via WHOLE_HERD_SERIES; 4/4/6; 4 months",
    ),
    "CAL-ET-HS": (
        "May round",
        "cadence.py; health.py",
        "ET + HS, gate 4 months",
        "ET only, gate 2 months, new title",
    ),
    "CAL-GOAT-POX": (
        "Goat Pox repeat / first age / booster",
        "seed.py + health-07 migration",
        "12 / 3 / 3.5",
        "36 / 4 / none",
    ),
    "CAL-CCPP": (
        "ccpp_round",
        "services/cadence.py",
        "month 1, all ages",
        "removed; 'ccpp_round' added to CADENCE_HERD_ROUND_KEYS explicitly",
    ),
    "CAL-DEWORMING": (
        "deworming_round months; prekidding_worm_check",
        "cadence.py; round_cohort_for_task",
        "1, 6; none",
        "6, 8, 10; month 2 with the five pens",
    ),
    "CAL-FAMACHA": (
        "famacha_round",
        "cadence.py _INTERVAL_ROUNDS; tst-scores",
        "30-day lookback, all goats, 'treat 4-5'",
        "14-day lookback with seasonal pen targets, age gate 1/2 months, new drench rule",
    ),
    "CAL-ECTOPARASITE": (
        "ectoparasite round",
        "cadence.py",
        "182-day interval",
        "calendar months 2 and 10, effective 2027-01-01, new title",
    ),
    "CAL-BAKRID": (
        "BAKRID_NO_VACCINE_DAYS / _NO_FMD_DAYS / _LAST_ROUTINE_SCORING_DAYS / _CATCH_UP_DAYS",
        "services/bakrid_guard.py",
        "none",
        "28 / 60 / 28 / 7",
    ),
}
# id -> (confidence, first affected): the row's header line.
SPEC_HEADER: dict[str, tuple[str, str]] = {
    "Q1": (
        "medium (rule); high (build order)",
        "1 Jan 2027 worm round (no credit); next anniversary PPR round; 1 Mar 2027 FMD. "
        "Doc: 1 Jan/1 Mar/1 May 2027 + next PPR round.",
    ),
    "Q2": (
        "high",
        "Jan 2027 booster rounds; 1 Apr 2027 FMD boosters. Doc: deployment day; 1 Apr 2027.",
    ),
    "Q3": ("high", "1 Jan 2027 Goat Pox booster round. Doc: deployment day."),
    "Q4": (
        "medium",
        "A does at day 100 from 27 Dec 2026 (interim); B priming 16 Jan 2027; planner by "
        "26 Apr 2027. Doc: deployment day; 1 May 2027.",
    ),
    "Q5": (
        "low (HS default-off); high (CCPP removal, age gates)",
        "1 Jan 2027 (CCPP); 1 May 2027 (ET-only). Doc: same.",
    ),
    "Q6": (
        "medium",
        "1 Feb 2027 kids' round (C kids would get 3-month doses). Doc: deployment day.",
    ),
    "Q7": ("medium", "1 Jan 2027; 1 May 2027. Doc: same."),
    "Q8": ("medium", "1 Jan 2027 (no drench); 1 Feb 2027 first worm check. Doc: 1 Jan 2027."),
    "Q9": (
        "medium (high for FEMALE_KIDS)",
        "Next finisher batch; calibration with A males from ~25 May 2027. Doc: none.",
    ),
    "Q10": ("high", "Next plan of a pen with a fixed ration. Doc: none."),
    "Q11": ("high", "Next mixed batch (target 15 Apr 2027). Doc: none."),
    "Q12": ("high", "Next Lactating batch. Doc: none."),
    "Q13": (
        "medium",
        "Every automatic ration (after 24 Feb 2027); Flush step 26 Apr 2027. Doc: none.",
    ),
    "Q14": ("medium", "Next pregnant purchase (by hand until built). Doc: first such doe."),
    "Q15": (
        "medium",
        "B services from 16 Jan 2027; visits ~26 Mar and ~16 Apr 2027. Doc: first 'not sure' scan.",
    ),
    "Q16": (
        "medium",
        "Next batch release; A 2027 males from ~25 May 2027. Doc: next male release.",
    ),
    "Q17": (
        "medium",
        "Dec 2026 owner list; next anniversary PPR round; 15 Dec 2027. Doc: next PPR round.",
    ),
    "Q18": ("medium", "Day 4 of the next batch. Doc: same."),
    "KNOWN-GAP": (
        "medium",
        "2027 Bakrid lot before 19 Apr 2027; first dated repeat. Doc: first such date.",
    ),
    "LITTER-CHECKS": (
        "medium (low for the 42-day manure horizon)",
        "A litters from 15 Mar 2027. Doc: none.",
    ),
    "H06-PARTIAL": ("medium", "First vaccine shortage; A pre-kidding doses Jan-Feb 2027 by hand."),
    "H07-TIERS": ("medium", "health-07 deployment (before 1 Feb 2027)."),
    "H07-VALUES": ("medium", "health-07 deployment (before 1 Feb 2027)."),
    "H08-QUARANTINE": (
        "medium (high for screening and the batch hold; medium for hold lengths)",
        "Next purchase batch (by hand until built, target 15 Mar 2027).",
    ),
    "H08-GAP": ("medium", "1 Feb 2027 worm check; kids' steps from 10 Feb."),
    "CAL-FMD": ("medium", "1 Mar 2027 (manual exclusion list if needed)."),
    "CAL-ET-HS": ("medium", "1 May 2027; catch-up 24 May 2027."),
    "CAL-GOAT-POX": (
        "medium (low for the 36-month interval)",
        "Dec 2026 owner list; 1 Jan 2027 boosters gone; 15 Dec 2027.",
    ),
    "CAL-CCPP": ("high", "1 Jan 2027."),
    "CAL-DEWORMING": ("medium", "1 Jan 2027; 1 Feb 2027; drench test 1 Aug 2027."),
    "CAL-FAMACHA": ("high", "Feb 2027 (14-day pens); 1 Jun 2027 season."),
    "CAL-ECTOPARASITE": ("low", "1 Feb 2027 if built; else the interval round continues."),
    "CAL-BAKRID": (
        "medium (high for the 28-day default and prohibited list)",
        "1 Mar, 22 Mar, 19 Apr, 24 May 2027.",
    ),
}
# id -> the clusters that build it ("Build:" in the SPEC row).
SPEC_BUILD: dict[str, frozenset[str]] = {
    key: frozenset(value.split())
    for key, value in {
        "Q1": "health-07 hfu-08 health-08-worm-checks herd-vaccines-01-cadence signoff-answers",
        "Q2": "health-07 hfu-08 herd-round-deferrals-and-spacing "
        "dated-repeats-and-young-stock-guards",
        "Q3": "health-07 signoff-answers",
        "Q4": "hfu-08 pregnancy-et-planner ration-steps-and-et-gates "
        "kidding-litter-and-colostrum signoff-answers",
        "Q5": "cadence-jan27 health-07 herd-vaccines-01-cadence herd-vaccines-02-conditional",
        "Q6": "health-07 hfu-08 dated-repeats-and-young-stock-guards health-08-worm-checks "
        "kidding-litter-and-colostrum",
        "Q7": "herd-vaccines-02-conditional quarantine-v2 signoff-answers",
        "Q8": "cadence-jan27 health-07 health-08-worm-checks tst-scores",
        "Q9": "minerals-recipes minerals-finisher-steps",
        "Q10": "rations-amounts",
        "Q11": "minerals-recipes minerals-lab-and-water",
        "Q12": "minerals-recipes",
        "Q13": "rations-amounts ration-steps-and-et-gates",
        "Q14": "quarantine-v2 pregnancy-et-planner ration-steps-and-et-gates "
        "herd-round-deferrals-and-spacing kidding-litter-and-colostrum medicine-register",
        "Q15": "q15-scan-day45",
        "Q16": "ration-steps-and-et-gates minerals-recipes",
        "Q17": "health-07 hfu-08 herd-round-deferrals-and-spacing "
        "dated-repeats-and-young-stock-guards herd-vaccines-01-cadence "
        "herd-vaccines-02-conditional tst-scores",
        "Q18": "quarantine-v2 medicine-register",
        "KNOWN-GAP": "dated-repeats-and-young-stock-guards",
        "LITTER-CHECKS": "kidding-litter-and-colostrum medicine-register health-08-worm-checks",
        "H06-PARTIAL": "pregnancy-et-planner quarantine-v2 herd-round-deferrals-and-spacing "
        "kidding-litter-and-colostrum",
        "H07-TIERS": "health-07 herd-vaccines-02-conditional",
        "H07-VALUES": "health-07 hfu-08 medicine-register",
        "H08-QUARANTINE": "quarantine-v2 herd-vaccines-02-conditional",
        "H08-GAP": "health-08-worm-checks dated-repeats-and-young-stock-guards",
        "CAL-FMD": "health-07 hfu-08 herd-round-deferrals-and-spacing herd-vaccines-01-cadence "
        "medicine-register",
        "CAL-ET-HS": "herd-vaccines-01-cadence dated-repeats-and-young-stock-guards "
        "herd-round-deferrals-and-spacing pregnancy-et-planner",
        "CAL-GOAT-POX": "health-07 herd-round-deferrals-and-spacing "
        "dated-repeats-and-young-stock-guards quarantine-v2 herd-vaccines-01-cadence "
        "herd-vaccines-02-conditional",
        "CAL-CCPP": "cadence-jan27",
        "CAL-DEWORMING": "cadence-jan27 health-08-worm-checks tst-scores medicine-register",
        "CAL-FAMACHA": "health-08-worm-checks tst-scores",
        "CAL-ECTOPARASITE": "health-08-worm-checks medicine-register",
        "CAL-BAKRID": "bakrid-guard-core medicine-register herd-round-deferrals-and-spacing "
        "dated-repeats-and-young-stock-guards herd-vaccines-01-cadence",
    }.items()
}
# The page's decisions by register id (the page calls KNOWN-GAP "Known gap").
PAGE_IDS: dict[str, str] = {
    **{f"Q{number}": f"Q{number}" for number in range(1, 19)},
    "KNOWN-GAP": "Known gap",
}
FURTHER_IDS = tuple(key for key in SPEC_VALUES if key not in PAGE_IDS)

# CAL-BAKRID (gap-fill, decision B): the goat reference table, days.
GOAT_MEAT_WITHDRAWAL_DAYS: dict[str, int] = {
    "closantel": 56,
    "fenbendazole": 16,
    "albendazole": 14,
    "levamisole": 4,
    "oral ivermectin": 14,
    "injected ivermectin": 28,
    "moxidectin": 17,
    "triclabendazole": 84,
    "oxyclozanide": 28,
    "toltrazuril": 116,
    "amprolium": 28,
    "cypermethrin": 3,
    "oxytetracycline": 28,
    "tylosin injection": 42,
    "enrofloxacin injection": 14,
    "meloxicam": 28,
    "flunixin": 28,
}
# CAL-BAKRID (gap-fill, decision C, and its FSSAI 2024 evidence): the
# substances the register refuses for a goat, by class where it names one.
FSSAI_PROHIBITED = (
    "nitrofuran",
    "nitroimidazole",
    "glycopeptide",
    "chloramphenicol",
    "colistin",
    "streptomycin",
    "dihydrostreptomycin",
    "sulphamethoxazole",
    "carbadox",
)


# ---------------------------------------------------------------------------
# Page readers
# ---------------------------------------------------------------------------
def read(path: Path) -> str:
    assert path.is_file(), f"{path.relative_to(REPO_ROOT)} is missing"
    return path.read_text(encoding="utf-8")


def squash(text: str) -> str:
    lines = (re.sub(r"^\s*>\s?", "", line) for line in text.splitlines())
    return " ".join(" ".join(lines).split())


def slug(heading: str) -> str:
    """GitHub's heading anchor."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def heading_slugs(text: str) -> set[str]:
    return {slug(heading) for heading in re.findall(r"^#{1,6} (.+)$", text, re.M)}


def register_sections() -> dict[str, str]:
    """``### <id>`` chunks under the register's "## Decisions"."""
    decisions = read(REGISTER).split("\n## Decisions\n", 1)[1].split("\n## ", 1)[0]
    return {
        chunk.split("\n", 1)[0].strip(): chunk
        for chunk in re.split(r"^### ", decisions, flags=re.M)[1:]
    }


def register_table_rows(section: str) -> list[list[str]]:
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in section.splitlines()
        if line.startswith("|") and not line.startswith("|---")
    ]
    assert rows and rows[0][:4] == ["Value", "Where", "Current", "Decided"], rows
    return rows[1:]


def page_answer(register_id: str) -> str:
    """The squashed Answer of a decision on the sign-off page, by register id."""
    text = read(SIGNOFF)
    heading = PAGE_IDS.get(register_id, register_id)
    match = re.search(rf"^### {re.escape(heading)}\.(.*?)(?=^#{{2,3}} |\Z)", text, re.M | re.S)
    assert match is not None, f"no '### {heading}.' section"
    section = squash(match.group(1))
    assert section.count("**Answer.**") == 1, heading
    return section.split("**Answer.**", 1)[1].strip()


def page_section(register_id: str) -> str:
    text = read(SIGNOFF)
    heading = PAGE_IDS.get(register_id, register_id)
    match = re.search(rf"^### {re.escape(heading)}\.(.*?)(?=^#{{2,3}} |\Z)", text, re.M | re.S)
    assert match is not None, f"no '### {heading}.' section"
    return squash(match.group(1))


def current_behaviour(register_id: str) -> str:
    section = page_section(register_id)
    match = re.search(r"\*\*Current behaviour\.\*\*(.*?)\*\*Answer\.\*\*", section)
    assert match is not None, f"{register_id}: no Current behaviour"
    return match.group(1).strip()


def summary_answer_cell(register_id: str) -> str:
    text = read(SIGNOFF)
    prefix = f"| [{PAGE_IDS.get(register_id, register_id)}](#"
    (row,) = [line for line in text.splitlines() if line.startswith(prefix)]
    return [cell.strip() for cell in row.strip().strip("|").split("|")][-1]


def long_date(day: date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def en_string(key: str) -> str:
    catalog = read(EN_CATALOG)
    match = re.search(rf'"{re.escape(key)}":\s*"((?:[^"\\]|\\.)*)"', catalog)
    assert match is not None, key
    return match.group(1)


def numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


# ---------------------------------------------------------------------------
# The register copy and the sign-off page against the SPEC
# ---------------------------------------------------------------------------
def test_the_repo_register_rows_carry_the_specs_values_confidence_and_dates() -> None:
    """docs/clinical-decisions-2026-12.md is the durable record every later
    cluster builds from. Its rows must carry the SPEC's values word for word:
    the implementer's tests compare the sign-off page with this file, so a
    drifted copy would carry the page with it unnoticed."""
    sections = register_sections()
    assert set(sections) == set(SPEC_VALUES), set(sections) ^ set(SPEC_VALUES)
    for register_id, (value, where, current, decided) in SPEC_VALUES.items():
        section = sections[register_id]
        rows = register_table_rows(section)
        assert len(rows) == 1, (register_id, rows)
        assert rows[0][:4] == [value, where, current, decided], (register_id, rows[0])
        confidence, first_affected = SPEC_HEADER[register_id]
        assert f"\n- Confidence: {confidence}\n" in section, register_id
        assert f"\n- First affected: {first_affected}\n" in section, register_id
        build = section.split("Build:", 1)[1]
        assert frozenset(re.findall(r"^- (\S+)\s*$", build, re.M)) == SPEC_BUILD[register_id], (
            register_id
        )


def test_the_repo_register_points_at_nothing_outside_the_repo() -> None:
    """The register was copied from the research scratch area; no local path
    or file:// link may survive in any page this cluster wrote."""
    for page in (REGISTER, SIGNOFF, FIELD_GUIDE, DOCS / "domain.md", DOCS / "README.md"):
        text = read(page)
        for marker in ("/private/tmp", "scratchpad", "file://", "/Users/"):
            assert marker not in text, f"{page.name}: {marker}"


def test_each_answer_names_exactly_the_registers_building_clusters() -> None:
    """The implementer's test checks that every building cluster is named; a
    cluster the register does not list would pass it. Each Answer's "Building
    clusters" list (with "recorded here by signoff-answers" for its own part)
    is the register's list, no more and no fewer."""
    for register_id, build in SPEC_BUILD.items():
        answer = page_answer(register_id)
        assert answer.startswith(DECIDED), register_id
        assert answer.count("Building clusters:") == 1, register_id
        listed = answer.split("Building clusters:", 1)[1].split("Confidence:", 1)[0]
        named = frozenset(re.findall(r"\b[a-z0-9]+(?:-[a-z0-9]+)+\b", listed))
        assert named == build, (register_id, sorted(named ^ build))
        confidence = SPEC_HEADER[register_id][0]
        assert f"Confidence: {confidence}." in answer, register_id
        assert f"](clinical-decisions-2026-12.md#{slug(register_id)})" in answer, register_id


def test_summary_answers_state_only_numbers_their_register_row_states() -> None:
    """Each summary row paraphrases its decision in a few words. A paraphrase
    can drift from the register's values where a quotation cannot (Q11's 2.15
    read as 2.51 would pass the implementer's tests): every number in the cell
    must be one the register's row states."""
    sections = register_sections()
    for register_id in SPEC_VALUES:
        cell = summary_answer_cell(register_id)
        assert cell.startswith(DECIDED), (register_id, cell)
        stated = numbers(cell.removeprefix(DECIDED))
        allowed = numbers(sections[register_id])
        assert stated <= allowed, (register_id, sorted(stated - allowed), cell)


# Round 2: four first-affected dates name a step by hand, which the owner's
# update of 18 December 2026 dropped (the farm has no goats yet); the page
# gives each of those dates without it.
FIRST_AFFECTED_STEPS_DROPPED: dict[str, str] = {
    "H06-PARTIAL": "; A pre-kidding doses Jan-Feb 2027 by hand",
    "H08-QUARANTINE": "by hand until built, ",
    "CAL-FMD": " (manual exclusion list if needed)",
    "CAL-GOAT-POX": "Dec 2026 owner list; ",
}


def test_further_first_affected_cells_are_the_registers() -> None:
    text = read(SIGNOFF)
    further = text.split(f"\n{FURTHER_HEADING}\n", 1)[1].split("\n## ", 1)[0]
    for register_id in FURTHER_IDS:
        (row,) = [line for line in further.splitlines() if line.startswith(f"| [{register_id}](")]
        cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
        expected = SPEC_HEADER[register_id][1].split(" Doc:", 1)[0].rstrip(".")
        dropped = FIRST_AFFECTED_STEPS_DROPPED.get(register_id)
        if dropped is not None:
            assert expected.count(dropped) == 1, (register_id, dropped)
            expected = expected.replace(dropped, "", 1)
        assert cells[1] == expected, (register_id, cells[1])


def test_every_link_the_cluster_added_lands_on_a_heading() -> None:
    """The register page, the interim section and every Answer link to
    headings by anchor; one that does not resolve drops the owner at the top
    of a 1,000-line page instead of on the decision."""
    guide = read(FIELD_GUIDE)
    interim = guide.split(f"\n{INTERIM_HEADING}\n", 1)[1] if INTERIM_HEADING in guide else ""
    pages = {
        REGISTER: read(REGISTER),
        SIGNOFF: read(SIGNOFF),
        FIELD_GUIDE: interim.split("\n## ", 1)[0],
        DOCS / "domain.md": read(DOCS / "domain.md"),
    }
    checked = 0
    for page, text in pages.items():
        for link in re.findall(r"\]\(([^)\s]+)\)", text):
            if "://" in link:
                continue
            target, _hash, anchor = link.partition("#")
            resolved = page if target == "" else (page.parent / target).resolve()
            assert resolved.is_file(), f"{page.name}: {link}"
            if anchor and resolved.suffix == ".md":
                assert anchor in heading_slugs(read(resolved)), f"{page.name}: {link}"
                checked += 1
    assert checked >= 40, checked


# ---------------------------------------------------------------------------
# The further decisions' "Current behaviour" is the code as it is
# ---------------------------------------------------------------------------
def test_further_decisions_state_the_codes_values_today() -> None:
    """The page's contract: until a cluster ships, Current behaviour says what
    the code does. The fourteen new sections state constants, template values
    and round days that no checked table compares with the code; each one is
    compared here, so the cluster that changes it must update the page."""
    templates = {
        name: (first, booster, repeat) for name, first, booster, repeat, _note in VACCINE_TEMPLATES
    }
    calendar_months: dict[str, set[int]] = {}
    for month, _category, title_key, _title in _CALENDAR_ROUNDS:
        calendar_months.setdefault(title_key, set()).add(month)
    intervals = {title_key: (days, title) for _c, days, title_key, title in _INTERVAL_ROUNDS}
    protocol = {key: offset for offset, _c, key, _title in _QUARANTINE_PROTOCOL}

    litter = current_behaviour("LITTER-CHECKS")
    assert (
        f"`KID_COCCIDIOSIS_CHECK_DAY` in `backend/app/services/kidding.py`, "
        f"{KID_COCCIDIOSIS_CHECK_DAY} days"
    ) in litter

    tiers = current_behaviour("H07-TIERS")
    assert set(YOUNG_STOCK_COURSE_PROGRAMMES) == {"FMD", "PPR", "Goat Pox", "Enterotoxaemia (ET)"}
    assert "(FMD, PPR, Goat Pox and ET)" in tiers

    values = current_behaviour("H07-VALUES")
    assert f"`VALID_DOSE_EARLY_DAYS` ({VALID_DOSE_EARLY_DAYS}) days before" in values
    # health-07 built these (register H07-VALUES): the values below are the
    # register's, and the page states them.
    assert templates["Deworming"][0] == 2 and templates["Deworming"][2] is None
    assert "The Deworming template starts at 2 months with no repeat" in values
    assert templates["Haemorrhagic Septicaemia (HS)"][1] == 4
    assert "HS's booster is 4 weeks" in values
    assert (
        templates["Anti-coccidial drench"][0] == 1 and templates["Anti-coccidial drench"][2] is None
    )
    assert "the Anti-coccidial drench is a TREATMENT for 1 to 6 months" in values
    assert (
        "`NO_ALBENDAZOLE_BEFORE_GESTATION_DAY` in `backend/app/services/health_rounds.py`, "
        f"{NO_ALBENDAZOLE_BEFORE_GESTATION_DAY})"
    ) in values

    quarantine = current_behaviour("H08-QUARANTINE")
    # quarantine-v2 round A, repair 1 (S10): protocol v2's step days.
    for phrase, key in (
        ("and ET + TT dose 1 on day", "quarantine_et_dose1"),
        ("PPR, Goat Pox and FMD dose 1 on day", "quarantine_ppr_vaccine"),
        ("each drenched goat's own dung count on day", "quarantine_dung_counts"),
        ("the ET + TT booster on day", "quarantine_et_booster"),
        ("a vet visit on day", "quarantine_vet_visit"),
        ("the FMD booster on day", "quarantine_fmd_booster"),
    ):
        assert f"{phrase} {protocol[key]}" in quarantine, (phrase, protocol[key])
    assert (
        protocol["quarantine_ppr_vaccine"]
        == protocol["quarantine_goat_pox_vaccine"]
        == protocol["quarantine_fmd_vaccine"]
    )
    assert protocol["quarantine_deworm"] == protocol["quarantine_et_dose1"]
    assert f"the release of the whole batch on day {max(protocol.values())}" in quarantine

    fmd = current_behaviour("CAL-FMD")
    assert calendar_months["fmd_vaccination_round"] == {3, 9}
    assert "FMD rounds come on 1 March and 1 September" in fmd
    first, booster, repeat = templates["FMD"]
    assert first is not None and booster is not None and repeat is not None
    assert f"the FMD template is {first:g} / {booster:g} / {repeat:g}" in fmd
    assert f"for animals from {first:g} months" in fmd

    et_hs = current_behaviour("CAL-ET-HS")
    assert calendar_months["et_hs_premonsoon_round"] == {5}
    assert "comes on 1 May" in et_hs
    # health-07: the round is gated by each programme's first-dose age.
    # herd-vaccines-01-cadence re-baseline: it asks ET only, so ET's 2 months.
    et_first = templates["Enterotoxaemia (ET)"][0]
    assert et_first is not None
    assert "asks ET only" in et_hs
    assert f"lists animals from ET's {et_first:g} months" in et_hs

    pox = current_behaviour("CAL-GOAT-POX")
    # herd-vaccines-01-cadence re-baseline: the 15 December round, with PPR.
    assert calendar_months["goat_pox_round"] == {12}
    assert calendar_round_day("goat_pox_round", 12) == 15
    assert "the Goat Pox round comes on 15 December" in pox
    first, booster, repeat = templates["Goat Pox"]
    # health-07 (register Q3): live Goat Pox has no booster.
    assert first is not None and booster is None and repeat is not None
    assert f"the template is {first:g} / none / {repeat:g}" in pox
    assert "no booster" in pox
    # quarantine-v2 round A, repair 1 (S10): Goat Pox with PPR on the day-11
    # step, for the goats the one deferral rule leaves on its list.
    assert (
        f"the quarantine protocol gives Goat Pox on day "
        f"{protocol['quarantine_goat_pox_vaccine']}, with PPR, to every bought goat the one "
        "deferral rule leaves on its list"
    ) in pox

    # cadence-jan27 removed the January CCPP and deworming rounds; the key
    # ccpp_round is kept for history (RETIRED_HERD_ROUND_KEYS).
    ccpp = current_behaviour("CAL-CCPP")
    assert "ccpp_round" not in calendar_months
    assert "ccpp_round" in RETIRED_HERD_ROUND_KEYS <= CADENCE_HERD_ROUND_KEYS
    assert "No CCPP round comes." in ccpp
    assert "`ccpp_round`, stays a herd round series (`RETIRED_HERD_ROUND_KEYS`" in ccpp

    # health-08-worm-checks re-baseline: the June round became one of the
    # worm checks (1 February for the five pre-kidding pens, 1 June, 1 August
    # and 1 October for every pen), the 30-day FAMACHA round the seasonal
    # 14-day one, and the 182-day spray round the February and October
    # external-parasite check. The page states the new values.
    deworming = current_behaviour("CAL-DEWORMING")
    assert calendar_months["deworming_round"] == {6, 8, 10}
    assert calendar_months["prekidding_worm_check"] == {2}
    assert (
        "Worm checks come on 1 February for the late-pregnant, kidding, nursing and kid pens "
        "and on 1 June, 1 August and 1 October for every pen"
    ) in deworming
    assert "There is no January round" in deworming
    deworming_first, _booster, deworming_repeat = templates["Deworming"]
    assert deworming_first is not None and deworming_repeat is None
    assert f"goats from {deworming_first:g} months with no earlier drench credited" in deworming
    assert "each issued in its own month only" in deworming

    assert not {"famacha_round", "ectoparasite_spray_round"} & set(intervals)
    famacha = current_behaviour("CAL-FAMACHA")
    assert f"every `FAMACHA_ROUND_DAYS` ({FAMACHA_ROUND_DAYS}) days" in famacha
    assert (
        f"`FAMACHA_ALL_PENS_DRY_SEASON_DAYS` ({FAMACHA_ALL_PENS_DRY_SEASON_DAYS}) days"
    ) in famacha
    assert frozenset(range(6, 11)) == FAMACHA_WET_SEASON_MONTHS
    assert "from 1 June to 31 October for every goat from 1 month" in famacha
    assert "deworm 4-5" in _famacha_title(FAMACHA_ROUND_KEY)

    spray = current_behaviour("CAL-ECTOPARASITE")
    assert {month for month, *_rest in _CALENDAR_CHECKS} == {2, 10}
    assert "an external-parasite check comes on 1 February and 1 October" in spray
    (spray_title,) = {title for *_rest, title in _CALENDAR_CHECKS}
    assert "pyrethroid" in spray_title and "pyrethroid" in spray
    assert "late-pregnant does: spot only" in spray_title and "spot-treated only" in spray


# ---------------------------------------------------------------------------
# The interim owner actions were dropped (owner, 18 December 2026)
# ---------------------------------------------------------------------------
# Round 1 checked the field guide's interim owner actions (steps worked by
# hand until each cluster ships) against the register's decisions, and five
# tests here failed. The owner then noted that the farm has no goats yet and
# the app is being built new: nobody works a decided rule by hand before its
# cluster ships, so the interim actions were removed instead of corrected.
# Each test below keeps its round-1 subject. It pins that the hand-worked
# version is gone and that the decision it stood in for is on the decision
# record (the register, and its Answer on the sign-off page) with the
# cluster that builds it.
FMD_ROUND = date(2027, 3, 1)
# The pregnancy programme: no herd- or booster-round vaccine from service to
# day 41; owed from day 42 (CAL-FMD decision (1): "until day 42").
FIRST_HERD_VACCINE_GESTATION_DAY = 42
# CAL-FMD decision (3): no FMD for an animal given or listed for an
# ET-containing dose within 7 days.
FMD_ET_GAP_DAYS = 7
# The bold leads round 1's tests looked the interim items up by.
DROPPED_INTERIM_LEADS = (
    "the FMD exclusion",
    "the A does' pre-kidding ET + TT",
    "Until medicine-register ships",
    "the kids of an unprotected dam",
    "Each joining: two scan visits",
    "protocol v2 by hand",
    "no CCPP round, and the deworming round",
    "ET + TT priming at the B joining",
    "the May round gives ET only",
)


def field_guide() -> str:
    """The field guide, squashed: it holds no interim owner actions."""
    guide = read(FIELD_GUIDE)
    assert INTERIM_HEADING not in guide, INTERIM_HEADING
    return squash(guide)


def register_part(heading: str) -> str:
    """The register's ``## <heading>`` part, squashed."""
    text = read(REGISTER)
    assert f"\n## {heading}\n" in text, heading
    return squash(text.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0])


def test_the_field_guide_has_no_interim_owner_actions() -> None:
    """No item round 1's tests looked up is left, and no page links the
    removed section."""
    guide = field_guide()
    for lead in DROPPED_INTERIM_LEADS:
        assert lead not in guide, lead
    for page in (SIGNOFF, DOCS / "domain.md", DOCS / "deployment.md", DOCS / "README.md"):
        assert "#interim-owner-actions" not in read(page), page.name


def test_a_served_does_fmd_wait_is_decided_not_listed_by_hand() -> None:
    """Was: the interim FMD list owes a served doe her dose only from day 42.
    The list is gone. The 42-day wait is the pregnancy programme's rule and
    CAL-FMD's (early pregnancy left out with an owed dose), and
    herd-round-deferrals-and-spacing builds it."""
    guide = field_guide()
    served_from = FMD_ROUND - timedelta(days=FIRST_HERD_VACCINE_GESTATION_DAY - 1)
    assert f"served on or after {long_date(served_from)}" not in guide
    assert "15 March or 1 April 2027" not in guide
    pregnancy = register_part("Pregnancy programme")
    assert (
        f"| Service to day {FIRST_HERD_VACCINE_GESTATION_DAY - 1} | No herd- or booster-round "
        f"vaccine (FMD, ET, PPR); owed from day {FIRST_HERD_VACCINE_GESTATION_DAY}."
    ) in pregnancy
    answer = page_answer("CAL-FMD")
    assert "left out with owed doses: early pregnancy" in answer
    assert "herd-round-deferrals-and-spacing" in answer


def test_fmds_spacing_from_et_is_decided_not_listed_by_hand() -> None:
    """Was: the interim FMD list leaves out a goat due ET in the week after
    the round. CAL-FMD leaves out of FMD a goat with an ET-containing dose
    within 7 days, and herd-round-deferrals-and-spacing builds it."""
    guide = field_guide()
    assert f"since {long_date(FMD_ROUND - timedelta(days=FMD_ET_GAP_DAYS))}" not in guide
    answer = page_answer("CAL-FMD")
    assert f"ET within {FMD_ET_GAP_DAYS} days" in answer
    assert "herd-round-deferrals-and-spacing" in answer


def test_withdrawals_on_every_product_record_are_decided_not_typed_by_hand() -> None:
    """Was: the interim withdrawals cover every record kind the register
    names (the vitamin records). CAL-BAKRID gives every product-named record
    a server-filled withdrawal, which medicine-register builds; no page tells
    the owner to type one meanwhile."""
    guide = field_guide()
    assert "Until medicine-register ships" not in guide
    answer = page_answer("CAL-BAKRID")
    assert "Every product-named record gets a server-filled withdrawal" in answer
    assert "medicine-register" in answer


def test_the_goat_withdrawal_table_is_left_to_the_medicine_register() -> None:
    """Was: the interim withdrawal table is the register's goat table. The
    field guide gives no withdrawal days of its own: CAL-BAKRID's rule (the
    label's goat value, the goat table, or max(28, 1.5 x longest label))
    stands on its Answer line."""
    guide = field_guide()
    for name, days in GOAT_MEAT_WITHDRAWAL_DAYS.items():
        assert re.search(rf"\b{re.escape(name)} {days}(?: days)?(?=[,)])", guide) is None, name
    answer = page_answer("CAL-BAKRID")
    assert "label goat value, the goat table, or max(28, 1.5 x longest label)" in answer


def test_the_refused_medicines_are_decided_not_listed_by_hand() -> None:
    """Was: the interim prohibited list names every class the register
    refuses. CAL-BAKRID refuses the FSSAI-prohibited drugs, and
    medicine-register builds the refusal; the field guide keeps no list of
    its own that could read as complete."""
    guide = field_guide().lower()
    assert "never give a goat" not in guide
    named = [name for name in FSSAI_PROHIBITED if name in guide]
    assert named == [], named
    answer = page_answer("CAL-BAKRID")
    assert "FSSAI-prohibited drugs refused" in answer
    assert "medicine-register" in answer


def test_the_unprotected_dam_kids_et_is_decided_not_worked_by_hand() -> None:
    """Was: the interim keeps an unprotected dam's kid its dated ET repeat.
    The kid programme gives such a kid ET at day 7 with a dated booster 28
    days later, skipping only the 2-month ET step, then dated repeats 3
    months (meat males) or 4 months (FEMALE_KIDS, FOUNDATION) after the
    course; kidding-litter-and-colostrum and
    dated-repeats-and-young-stock-guards build them."""
    guide = field_guide()
    assert "If a kids' ET round later lists it, exclude it" not in guide
    assert "at 7 days old and again 28 days later (day 35)" not in guide
    kids = register_part("Kid programme")
    for phrase in (
        "| Day 7 (dam unprotected) | ET (ET+TT vial) from a litter duty, dated booster 28 days "
        "later",
        "skips the 2-month ET step",
        "| Course + 3 months, then every 4 | Dated ET+TT repeats on the booster-and-repeat round: "
        "meat males 3 months after the course then every 4; FEMALE_KIDS and FOUNDATION every 4 "
        "months until BREEDING",
    ):
        assert phrase in kids, phrase
    assert "kidding-litter-and-colostrum" in page_answer("Q6")
    assert "dated-repeats-and-young-stock-guards" in page_answer("KNOWN-GAP")


def test_the_scan_visits_and_the_qurbani_lot_are_on_the_record_without_one_off_dates() -> None:
    """Was: the interim dates follow from the calendar and the code. The scan
    visits are a recurring owner action at joining start + 69 and + 90 days,
    with no dates of one joining. The A does' day-100 interim and the
    interim's 2027 Qurbani lot are gone; the register's Qurbani lot is the
    dashboard's ages."""
    guide = field_guide()
    assert "Each joining: two scan visits" not in guide
    assert "the A does' pre-kidding ET + TT" not in guide
    bakrid = next_bakrid_date(date(2026, 12, 18))
    assert bakrid is not None
    assert f"on Bakrid day ({long_date(bakrid)})" not in guide
    text = read(REGISTER)
    heading = "\n## Owner actions (setup and recurring)\n"
    assert heading in text, heading
    owner = text.split(heading, 1)[1].split("\n## ", 1)[0]
    (joining,) = [line for line in owner.splitlines() if line.startswith("- **Each joining**")]
    assert "two transabdominal scan visits at joining start + 69 and + 90 days" in joining
    assert re.search(r"\b20\d\d\b", joining) is None, joining
    assert QURBANI_MIN_AGE_MONTHS == 12 and BAKRID_ADVICE_MAX_AGE_MONTHS == 24
    kids = register_part("Kid programme")
    assert (
        f"| {QURBANI_MIN_AGE_MONTHS}-{BAKRID_ADVICE_MAX_AGE_MONTHS} months on Bakrid day | "
        "Qurbani lot:"
    ) in kids


def test_the_labels_the_dropped_items_quoted_are_gone_or_still_the_apps() -> None:
    """Was: the interim actions name the duties, templates and labels the
    app shows. The A-doe and protocol v2 items that quoted the pre-kidding
    duty and "Close this duty" are gone; the go-live checklist still quotes
    the seller's-record tick as the app shows it."""
    guide = field_guide()
    assert f'Skip her "{PRE_KIDDING_VACCINE_TITLE}" duty' not in guide
    assert f'closes with "{en_string("health.form.closeDutyAlreadyDosed")}"' not in guide
    assert f'tick "{en_string("health.form.givenBeforePurchase")}"' in guide


# ---------------------------------------------------------------------------
# The interim procedures work in the app
# ---------------------------------------------------------------------------
# The interim steps these tests backed were dropped with the rest of the
# interim owner actions (owner, 18 December 2026). Each test keeps the app
# behaviour it pinned; the lines that read the removed field-guide items are
# gone.
async def test_q4_interim_day_100_dose_skip_and_late_move_work_through_the_api(
    client: httpx.AsyncClient,
) -> None:
    """The A-doe interim: ET + TT at EKD-56 recorded on her page with the
    pre-kidding template, her pre-kidding duty (not due yet) refusing that
    record and then skipped with the register's reason, the overdue day-100
    move left open with the doe still in PREGNANCY_EARLY, and completed 14
    days after the dose (gestation day 108) moving her to PREGNANCY_LATE."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    gestation_today = 108
    doe, _buck, detail = await confirmed_pregnancy(
        client, headers, tag="SAI-Q4", bred_days_ago=gestation_today
    )
    ekd = date.fromisoformat(str(detail["expected_kidding_date"]))
    assert (ekd - today()).days == GOAT_PROFILE.gestation_days - gestation_today
    dose_day = today() - timedelta(days=14)
    assert (ekd - dose_day).days == 56
    tasks = {task.title_key: task for task in await breeding_tasks(farm_id, json_int(detail["id"]))}
    if "pre_kidding_vaccine" not in tasks:
        pytest.skip("the pre-kidding duties were replaced (pregnancy-et-planner): no interim")
    pre_kidding = tasks["pre_kidding_vaccine"]
    assert pre_kidding.title == f"{PRE_KIDDING_VACCINE_TITLE}: SAI-Q4-F"
    assert pre_kidding.due_date > today()
    booster = next(
        task
        for key, task in tasks.items()
        if key is not None
        and key != "pre_kidding_vaccine"
        and task.title.startswith(PRE_KIDDING_VACCINE_TITLE)
    )
    move = tasks["move_to_pregnancy_late"]
    assert move.due_date < today()

    animal = (await client.get(f"/api/animals/{doe['id']}", headers=headers)).json()["animal"]
    assert animal["current_bucket"] == "PREGNANCY_EARLY"

    linked = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": doe["id"],
            "date": dose_day.isoformat(),
            "type": "VACCINE",
            "disease_target": "ET + TT",
            "task_id": pre_kidding.id,
        },
        headers=headers,
    )
    assert linked.status_code in (409, 422), linked.text
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": doe["id"],
            "date": dose_day.isoformat(),
            "type": "VACCINE",
            "disease_target": "ET + TT",
            "schedule_template_name": PRE_KIDDING_ET_TEMPLATE,
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    assert recorded.json()[0]["schedule_template_name"] == PRE_KIDDING_ET_TEMPLATE
    # hfu-08 (register Q4): a pre-kidding dose counts as ET and TT
    # everywhere, so her yearly ET row shows it.
    schedule = (await client.get(f"/api/health/schedule/{doe['id']}", headers=headers)).json()
    et_row = next(row for row in schedule["rows"] if row["template_name"] == "Enterotoxaemia (ET)")
    assert et_row["last_done"] == dose_day.isoformat(), et_row

    skipped = await client.post(
        f"/api/tasks/{pre_kidding.id}/skip",
        json={"reason": "given at the day-100 move (register Q4)"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == TaskStatus.SKIPPED.value

    animal = (await client.get(f"/api/animals/{doe['id']}", headers=headers)).json()["animal"]
    assert animal["current_bucket"] == "PREGNANCY_EARLY"
    moved = await client.post(f"/api/tasks/{move.id}/complete", headers=headers)
    assert moved.status_code == 200, moved.text
    animal = (await client.get(f"/api/animals/{doe['id']}", headers=headers)).json()["animal"]
    assert animal["current_bucket"] == "PREGNANCY_LATE"

    booster_skip = await client.post(
        f"/api/tasks/{booster.id}/skip",
        json={"reason": "given at the day-100 move (register Q4)"},
        headers=headers,
    )
    assert booster_skip.status_code == 200, booster_skip.text


async def test_interim_skips_of_the_january_ccpp_round_work(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The interim's 1 January action skipped the CCPP round with the
    register's reason. cadence-jan27 re-baseline: the round is gone (register
    CAL-CCPP), so there is nothing to skip: on 1 January 2027 the sweep puts
    no CCPP round on the board. (The skip path itself was the generic
    POST /api/tasks/{id}/skip, which other suites cover.)"""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "SAI-CCPP", date_of_birth="2025-01-10")
    freeze_business_date(monkeypatch, date(2027, 1, 1))
    await age_farm_creation(farm_id, date(2025, 1, 1))
    await age_animal_introduction(farm_id, date(2025, 2, 1))
    await run_ensure(farm_id)
    assert await herd_rounds(farm_id, "ccpp_round") == []


async def test_interim_priming_record_counts_as_et_and_tt_on_the_schedule(
    client: httpx.AsyncClient,
) -> None:
    """The B-joining interim records the priming dose "with the disease target
    'ET + TT'" and no template: the app counts that unlinked record for both
    schedule programmes, so the priming dose is her ET (and TT) dose for the
    schedule and the rounds, unlike a dose filed under the pre-kidding course."""
    headers = await owner_with_farm(client)
    doe = await make_animal(client, headers, "SAI-PRIME", date_of_birth="2025-01-10")
    given = today() - timedelta(days=3)
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": doe["id"],
            "date": given.isoformat(),
            "type": "VACCINE",
            "disease_target": "ET + TT",
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    schedule = (await client.get(f"/api/health/schedule/{doe['id']}", headers=headers)).json()
    rows = {row["template_name"]: row for row in schedule["rows"]}
    assert rows["Enterotoxaemia (ET)"]["last_done"] == given.isoformat(), rows[
        "Enterotoxaemia (ET)"
    ]
    assert rows["Tetanus (TT)"]["last_done"] == given.isoformat(), rows["Tetanus (TT)"]


async def test_a_kid_given_et_at_day_7_and_day_35_is_asked_again_by_every_kids_et_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mechanism behind the unprotected-dam item: the day-7 and day-35
    doses fall below the kids' course window, so the kids' ET round lists the
    kid at its ET age (4 months while ET is seeded at 4) and, once it is
    excluded as the interim says, lists it again the next month. Following
    the item, the owner excludes every one of those rounds: the kid's ET after
    day 35 is whatever the next May round gives it."""
    et = "Enterotoxaemia (ET)"
    born = date(2026, 8, 1)
    headers, farm_id, buckling, doeling = await farm_with_kids(client, born)
    buckling_id, doeling_id = json_int(buckling["id"]), json_int(doeling["id"])
    for day in (7, 35):
        await seed_dose(farm_id, buckling_id, et, born + timedelta(days=day))
    for kid in (buckling_id, doeling_id):
        for name in ("FMD", "PPR", "Goat Pox"):
            await seed_dose(farm_id, kid, name, date(2026, 11, 1))

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    (december,) = [
        task for task in await herd_rounds(farm_id, FIRST_DOSE) if components_of(task) == [et]
    ]
    assert buckling_id in await round_target_ids(december.id)
    assert doeling_id in await round_target_ids(december.id)
    excluded = await client.post(
        f"/api/health/rounds/{december.id}/exclusions",
        json={"animal_ids": [buckling_id], "reason": "ET at day 7 and day 35 (register Q6)"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text

    freeze_business_date(monkeypatch, date(2027, 1, 1))
    await run_ensure(farm_id)
    january = [
        task
        for task in await herd_rounds(farm_id, FIRST_DOSE)
        if components_of(task) == [et] and task.id != december.id
    ]
    assert len(january) == 1, january
    assert buckling_id in await round_target_ids(january[0].id)


async def test_interim_may_round_closes_once_et_is_recorded_and_every_goat_excluded_from_hs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 1 May interim gives ET only: record ET through the ET + HS round,
    then exclude every listed goat for HS "so the round closes". A round's
    exclusion is per animal, not per vaccine; recorded first, the ET dose
    stays on the goat and the exclusion finishes the round."""
    reason = "HS not given: off by default (register Q5)"
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal(client, headers, "SAI-MAY", date_of_birth="2024-01-10")
    doe_id = json_int(doe["id"])
    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await age_farm_creation(farm_id, date(2025, 1, 1))
    await age_animal_introduction(farm_id, date(2025, 2, 1))
    await run_ensure(farm_id)
    rounds = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    if len(rounds) != 1 or "HS" not in str(rounds[0].title):
        pytest.skip("the May round no longer asks for HS (herd-vaccines-01-cadence): moot")
    (may,) = rounds
    assert doe_id in await round_target_ids(may.id)
    et = "Enterotoxaemia (ET)"
    recorded = await record_round_component(
        client, headers, may.id, bucket="FOUNDATION", component=et, on=date(2026, 5, 1)
    )
    assert recorded.status_code == 201, recorded.text
    (still_open,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert still_open.status == TaskStatus.PENDING.value
    excluded = await client.post(
        f"/api/health/rounds/{may.id}/exclusions",
        json={"animal_ids": [doe_id], "reason": reason},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text
    (closed,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert closed.status == TaskStatus.DONE.value
    schedule = (await client.get(f"/api/health/schedule/{doe_id}", headers=headers)).json()
    et_row = next(row for row in schedule["rows"] if row["template_name"] == et)
    assert et_row["last_done"] == "2026-05-01", et_row


# ---------------------------------------------------------------------------
# Round 2: the owner's update of 18 December 2026 (no goats on the farm yet)
# ---------------------------------------------------------------------------
# The farm had no goats when the decisions were made and the app is being
# built new, so round 1's interim owner actions were removed rather than
# corrected, and the register's owner actions became the owner's setup and
# recurring ones. The implementer's tests pin round 1's own phrases as gone.
# These read every page for the whole class (a dated step after the
# decisions; a step held until a cluster ships), check the owner actions
# against the register's own reasons, check each decided value the cluster
# restated outside the Answer lines, and check through the API that what the
# sign-off page now says the app does in the round-1 scenarios is what it
# does, in both directions: a cluster that changes the app must change the
# page with it.
DECISION_DAY = date(2026, 12, 18)
SHORT_MONTHS = tuple(month[:3] for month in MONTHS)
# Words of a step held until a cluster ships, or of round 1's one-off steps.
INTERIM_MARKERS = (
    "if not built",
    "until built",
    "until it is built",
    "until it ships",
    "until they ship",
    "if it is late",
    "if late",
    "by hand until",
    "owner's manual list",
    "manual exclusion list",
    "interim step",
    "interim action",
    "interim owner",
    "interim rule",
    "contingency round",
    "december 2026 only",
    "2027 interim",
    "owner rule meanwhile",
    "work the drench round as a check",
)
# The owner's eight setup and recurring actions (update of 18 December 2026),
# each with the reason the research register gave it.
OWNER_ACTION_REASONS: tuple[tuple[str, str], ...] = (
    ("Each January and June", "Local dates and lists cannot be researched."),
    ("Before the first day-30 quarantine visit", "Lab capacity is local."),
    ("Each joining", "Counts drive the single-kid ration."),
    ("Before the first monsoon with goats", "Cards go only to trained users."),
    (
        "At the August worm check of the first year with goats",
        "Only a farm test shows which drugs work here.",
    ),
    ("With the first batches", "Book values need local confirmation."),
    ("For each product bought", "Real labels override defaults; shortages cause partial doses."),
    ("Each year", "Dates, licences and wording change."),
)
# An owner action is setup or a recurring errand, never a dose worked by hand.
DOSING_VERBS = frozenset(
    {"give", "dose", "skip", "exclude", "drench", "follow", "type", "treat", "vaccinate", "work"}
)
# What round 1's interim owner actions held, and the old list's items the
# owner's update left out.
INTERIM_OWNER_WORDS = (
    "Qurbani",
    "A does",
    "B does",
    "B joining",
    "exclusion list",
    "withdrawal_until",
    "metronidazole",
    "goat pox round",
    "PPR round",
    "CCPP round",
    "by hand",
    "until",
    "interim",
    "2026",
    "2027",
    "moxidectin",
    "monepantel",
    "yearly PPR",
)
# Each decided value the cluster restated outside the Answer lines: (page,
# where it starts, where it ends, the decisions it restates).
RESTATED_DECISIONS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("domain.md", "The dates were decided on 18 December 2026 (Q14 in", "change them.", ("Q14",)),
    ("domain.md", "were decided on 18 December 2026 (Q15 in", "changes them.", ("Q15",)),
    (
        "domain.md",
        "Both clinical defaults here were decided on 18 December 2026",
        "a single Goat Pox dose.",
        ("Q1", "Q3"),
    ),
    ("domain.md", "On 18 December 2026 they were decided as", "changes them.", ("Q6",)),
    (
        "domain.md",
        "The intake percentages and the reference weights were decided",
        "changes them.",
        ("Q13",),
    ),
    ("domain.md", "both were decided on 18 December 2026 (Ca:P", "changes them.", ("Q11", "Q12")),
    # hfu-08 built Q4's counting: the field guide's "it will count as ET and
    # TT everywhere once that is built" now says what the code does.
    (
        "field-workflows.md",
        "her schedule shows it as ET and Tetanus given: it is her yearly ET and Tetanus dose",
        "Q4)",
        ("Q4",),
    ),
    (
        "field-workflows.md",
        "Q16 of [Clinical sign-off](clinical-signoff.md), decided on 18 December 2026",
        "ET course qualifies.",
        ("Q16",),
    ),
    (
        "clinical-signoff.md",
        "The decision itself is [Q5](#q5-hs-and-ccpp-for-kids), decided on 18 December 2026",
        "4 weeks later.",
        ("Q5",),
    ),
)


def build_plan_clusters() -> tuple[str, ...]:
    """The clusters of the register's build plan."""
    plan = read(REGISTER).split("\n## Build plan\n", 1)[1]
    return tuple(re.findall(r"^### (\S+) — ", plan, re.M))


def dates_after(text: str, day: date) -> list[str]:
    """The dates in ``text`` after ``day``: "31 December 2026", "1 Mar 2027",
    "2027-03-01", or a month alone ("March 2027", from its 1st)."""
    names = "|".join((*MONTHS, *SHORT_MONTHS))
    later: list[str] = []
    for match in re.finditer(rf"\b(\d{{1,2}}) ({names})\.? (20\d\d)\b", text):
        number, name, year = match.groups()
        month = (MONTHS.index(name) if name in MONTHS else SHORT_MONTHS.index(name)) + 1
        if date(int(year), month, int(number)) > day:
            later.append(match.group(0))
    for match in re.finditer(rf"(?<!\d )\b({'|'.join(MONTHS)}) (20\d\d)\b", text):
        name, year = match.groups()
        if date(int(year), MONTHS.index(name) + 1, 1) > day:
            later.append(match.group(0))
    for match in re.finditer(r"\b(20\d\d)-(\d\d)-(\d\d)\b", text):
        year, month, number = (int(part) for part in match.groups())
        if (year, month, number) > (day.year, day.month, day.day):
            later.append(match.group(0))
    return later


def signoff_prose() -> dict[str, str]:
    """The sign-off page's own words outside its Answer lines (which quote the
    register) and its first-affected cells (the register's dates): the intro,
    the lead of the checked tables, the further decisions' intro and Current
    behaviour, and the two hand-off notes this cluster rewrote."""
    blocks = [squash(block) for block in read(SIGNOFF).split("\n\n")]

    def block(prefix: str) -> str:
        (found,) = [text for text in blocks if text.startswith(prefix)]
        return found

    litter = re.search(
        r"- The litter checks: .*?\(#litter-checks-kids-litter-checks\)\.", squash(read(SIGNOFF))
    )
    assert litter is not None
    prose = {
        "intro": block("The app turns a set of clinical and ration defaults"),
        "checked tables": block("These are the code's values until"),
        "further decisions": block("The register also settled questions"),
        # health-07 rewrote the note for the gates it built.
        "Q5 hand-off": block("Since health-07 a whole-herd round is age-gated by"),
        "litter hand-off": litter.group(0),
    }
    for register_id in FURTHER_IDS:
        prose[f"{register_id} current behaviour"] = current_behaviour(register_id)
    return prose


def test_r2_the_date_reader_finds_round_ones_steps_and_spares_the_record() -> None:
    """The reader the next test relies on: it finds the dated steps round 1
    wrote and passes the dates the pages keep on purpose."""
    assert dates_after(
        "By 31 Dec 2026 finish the list; on 1 March 2027 leave out", DECISION_DAY
    ) == [
        "31 Dec 2026",
        "1 March 2027",
    ]
    assert dates_after("from January 2027, and the 2027-03-01 round", DECISION_DAY) == [
        "January 2027",
        "2027-03-01",
    ]
    kept = "decided on 18 December 2026 (December 2026), 29 Nov 2026, 2026-11-13, September 2026"
    assert dates_after(kept, DECISION_DAY) == []


def test_r2_no_page_gives_a_dated_step_after_the_decisions() -> None:
    """The farm had no goats on 18 December 2026, so no page this cluster
    wrote in hands anyone a dated step after that day (round 1's interim
    actions ran from 27 December 2026 into mid-2027): the field guide, the
    domain model, the deployment guide (round 1's plan sent its repair notes
    there) and the docs index. The register keeps its record as written. On
    the sign-off page the later dates are first-affected cells and Answer
    lines quoting the register, so its own prose is read. (Other pages give
    later dates as worked examples, such as data-retention.md's September
    2027 round.)"""
    pages = (FIELD_GUIDE, DOCS / "domain.md", DOCS / "deployment.md", DOCS / "README.md")
    for page in pages:
        assert dates_after(read(page), DECISION_DAY) == [], page.name
    prose = signoff_prose()
    assert len(prose) == 5 + len(FURTHER_IDS)
    for part, text in prose.items():
        assert dates_after(text, DECISION_DAY) == [], part


def test_r2_no_page_holds_a_step_until_a_cluster_ships() -> None:
    """No page outside the register keeps a step for the time before a
    cluster ships, in any wording: a qualifier (until, before, unless, while,
    if) with a build-plan cluster and its shipping ("until medicine-register
    ships", "if pregnancy-et-planner is not live", "before quarantine-v2
    lands"), or round 1's other interim words. A page may still say what a
    cluster will change ("replaces these steps once ... ships")."""
    clusters = build_plan_clusters()
    assert len(clusters) >= 20 and {"medicine-register", "quarantine-v2"} <= set(clusters)
    names = "|".join(re.escape(cluster) for cluster in clusters)
    held = re.compile(
        r"\b(?:until|till|before|unless|pending|while|if)\b[^.;:!?]{0,100}?"
        rf"(?<![\w-])(?:{names})(?![\w-])[^.;:!?]{{0,60}}?"
        r"\b(?:ships?|shipped|is (?:not )?(?:live|built|deployed|out)|goes live|lands|slips"
        r"|is late|runs late)\b",
        re.I,
    )
    round_one = (
        "Until herd-round-deferrals-and-spacing and dated-repeats-and-young-stock-guards ship, "
        "leave out a doe served less than 42 days ago"
    )
    assert held.search(round_one) is not None
    assert held.search("Q16 replaces these steps once ration-steps-and-et-gates ships") is None
    pages = sorted(path for path in DOCS.glob("*.md") if path != REGISTER)
    for page in pages:
        flat = squash(read(page))
        found = [match.group(0) for match in held.finditer(flat)]
        assert found == [], (page.name, found)
        lowered = flat.casefold()
        for marker in INTERIM_MARKERS:
            assert re.search(rf"\b{re.escape(marker)}\b", lowered) is None, (page.name, marker)


def test_r2_the_owner_actions_keep_the_registers_reasons_and_no_interim_step() -> None:
    """The register's owner actions are the owner's eight, in order, each with
    the reason the research register gave it (no reason invented or lost);
    none is a dose, drench or skip worked by hand, none names round 1's
    one-off steps or the old items the owner left out, and the sentence
    before them names places in the register that do hold an interim note."""
    text = read(REGISTER)
    heading = "\n## Owner actions (setup and recurring)\n"
    assert heading in text, heading
    section = text.split(heading, 1)[1].split("\n## ", 1)[0]
    bullets = [line for line in section.splitlines() if line.startswith("- ")]
    assert len(bullets) == len(OWNER_ACTION_REASONS), bullets
    for line, (lead, reason) in zip(bullets, OWNER_ACTION_REASONS, strict=True):
        assert line.startswith(f"- **{lead}** — "), line
        assert line.endswith(f" *(Why: {reason})*"), line
        assert re.search(r"\b20\d\d\b", lead) is None, lead
        assert re.search(rf"\b\d{{1,2}} (?:{'|'.join(MONTHS)})", lead) is None, lead
        action = line.split(" — ", 1)[1].rsplit(" *(Why:", 1)[0]
        assert action.split()[0].casefold() not in DOSING_VERBS, line
        for word in INTERIM_OWNER_WORDS:
            assert word.casefold() not in action.casefold(), (lead, word)
    intro = section.strip().split("\n\n", 1)[0]
    for place in ("the summary's last line", "'December 2026 only'", "'2027 interim'"):
        assert place in intro, place
    assert intro.endswith("it does not apply."), intro
    summary = text.split("\n## Summary\n", 1)[1].split("\n## ", 1)[0].strip()
    assert summary.splitlines()[-1].startswith("Before 1 January:"), summary.splitlines()[-1]
    calendar = text.split("\n## Farm health calendar\n", 1)[1].split("\n## ", 1)[0]
    assert "- December 2026 only:" in calendar
    assert "(2027 interim:" in calendar


def register_decision(register_id: str) -> str:
    """The decision paragraph of a register row, squashed."""
    paragraphs = [part.strip() for part in register_sections()[register_id].split("\n\n")[1:]]
    (decision,) = [
        part
        for part in paragraphs
        if part and not part.startswith(("- ", "|", "Key sources:", "Build:"))
    ]
    return squash(decision)


def quantities(text: str) -> set[tuple[str, str]]:
    """The values in ``text`` with their unit: ("21", "day") for "day 21",
    "day-21" or "21 days"; ("45-59", "day") for "day 45-59"; ("14+", "day")
    for "14+ days"; ("4", "week") for "4-week"; ("70:30", "ratio");
    ("2.15", "number"). A bare count is left out: it says nothing alone."""
    units = {"day": "day", "days": "day", "month": "month", "months": "month"}
    units |= {"week": "week", "weeks": "week"}
    found: set[tuple[str, str]] = set()

    def take(pattern: str, value: str, unit: str | None = None) -> None:
        nonlocal text
        for match in re.finditer(pattern, text):
            named = unit or units[match.group("unit")]
            found.add((match.expand(value), named))
        text = re.sub(pattern, " ", text)

    unit = r"(?P<unit>days?|months?|weeks?)"
    take(rf"\b(\d+)-(\d+)[- ]{unit}\b", r"\1-\2")
    take(r"\bday[- ](\d+)-(\d+)\b", r"\1-\2", "day")
    take(rf"\b(\d+)\+ ?{unit}\b", r"\1+")
    take(r"\bday[- ](\d+)\b", r"\1", "day")
    take(rf"\b(\d+)[- ]{unit}\b", r"\1")
    take(r"\b(\d+:\d+)\b", r"\1", "ratio")
    take(r"\b(\d+\.\d+)\b", r"\1", "number")
    return found


def test_r2_the_quantity_reader_keeps_each_value_with_its_unit() -> None:
    """The reader the next test relies on."""
    assert quantities("not sure day 45-59, recheck 21 days later, cap day 85") == {
        ("45-59", "day"),
        ("21", "day"),
        ("85", "day"),
    }
    assert quantities("two doses 14+ days apart, latest 14-120 days old; 60:40 to day 21") == {
        ("14+", "day"),
        ("14-120", "day"),
        ("60:40", "ratio"),
        ("21", "day"),
    }
    assert quantities("day-7 ET; 4 months + 4-week booster; Ca:P 2.15") == {
        ("7", "day"),
        ("4", "month"),
        ("4", "week"),
        ("2.15", "number"),
    }


def test_r2_decided_values_restated_outside_the_answer_lines_are_the_registers() -> None:
    """The cluster restated decided values in the domain model, the field
    guide and the sign-off page's hand-off note, outside the Answer lines the
    implementer's tests compare word for word. A restatement can drift (Q15's
    day 85 read as day 60, or Q16's 60:40 to day 21 read as day 14, would pass
    them): every value it gives, with its unit, is one the decisions it cites
    give, and every cluster it names builds one of them."""
    clusters = build_plan_clusters()
    names = "|".join(re.escape(cluster) for cluster in clusters)
    for page_name, start, end, register_ids in RESTATED_DECISIONS:
        flat = squash(read(DOCS / page_name))
        assert flat.count(start) == 1, (page_name, start)
        begin = flat.index(start)
        text = flat[begin : flat.index(end, begin) + len(end)]
        for register_id in register_ids:
            assert re.search(rf"\b{register_id}\b", text), (start, register_id)
        named = set(re.findall(rf"(?<![\w-])(?:{names})(?![\w-])", text))
        built_by = set().union(*(SPEC_BUILD[register_id] for register_id in register_ids))
        assert named <= built_by, (start, sorted(named - built_by))
        bare = text.replace("18 December 2026", "")
        bare = re.sub(r"\]\([^)]*\)", "]", bare)
        bare = re.sub(rf"(?<![\w-])(?:{names})(?![\w-])", "", bare)
        decided = set().union(
            *(quantities(register_decision(register_id)) for register_id in register_ids)
        )
        assert quantities(bare) <= decided, (start, sorted(quantities(bare) - decided))


def latest_first_of(months: tuple[int, ...], before: date) -> date:
    """The latest 1st of one of ``months`` strictly before ``before``."""
    return max(
        day
        for day in (
            date(year, month, 1) for year in (before.year - 1, before.year) for month in months
        )
        if day < before
    )


async def herd_for_a_round_on(
    client: httpx.AsyncClient, round_day: date
) -> tuple[dict[str, str], int, dict[str, int]]:
    """A herd as it stood on ``round_day``: a doe served 9 days before it
    (gestation day 9, inside the register's 42-day herd-round wait), a doe
    expected to kid 10 days after it (inside EKD-14 to kidding + 14), a doe
    given ET 4 days before it (inside CAL-FMD's 7-day ET spacing) and the
    buck. Every record goes through the API except the ET dose (a camp dose,
    seeded as recorded)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    served = await make_breeding_animal(client, headers, "SAI2-SERVED", sex="F")
    near_kidding = await make_breeding_animal(client, headers, "SAI2-NEAR", sex="F")
    et_dosed = await make_breeding_animal(client, headers, "SAI2-ET", sex="F")
    buck = await make_breeding_animal(client, headers, "SAI2-BUCK", sex="M")
    await breed(client, headers, served["id"], buck["id"], round_day - timedelta(days=9))
    record = await breed(
        client, headers, near_kidding["id"], buck["id"], round_day - timedelta(days=140)
    )
    detail = await confirm_pregnancy(client, headers, json_int(record["id"]))
    expected = date.fromisoformat(str(detail["expected_kidding_date"]))
    assert abs((expected - round_day).days) <= 14, (expected, round_day)
    await seed_dose(
        farm_id, json_int(et_dosed["id"]), "Enterotoxaemia (ET)", round_day - timedelta(days=4)
    )
    await age_farm_creation(farm_id, round_day - timedelta(days=730))
    await age_animal_introduction(farm_id, round_day - timedelta(days=365))
    animals = {
        "served": json_int(served["id"]),
        "near_kidding": json_int(near_kidding["id"]),
        "et_dosed": json_int(et_dosed["id"]),
    }
    return headers, farm_id, animals


async def asked_by_round(
    client: httpx.AsyncClient, headers: dict[str, str], task_id: int, animal_id: int, component: str
) -> bool:
    """Whether the round still asks the animal for ``component``: listed, not
    excluded, not covered and (herd-round-deferrals-and-spacing) not left out
    of it by the one deferral rule (the target's deferrals)."""
    progress = await client.get(
        f"/api/health/rounds/{task_id}", params={"limit": 200}, headers=headers
    )
    assert progress.status_code == 200, progress.text
    for target in progress.json()["targets"]:
        if target["animal_id"] == animal_id:
            deferred = any(
                deferral["programme"] == component for deferral in target.get("deferrals", [])
            )
            return (
                target["exclusion_reason"] is None
                and component not in target["covered_components"]
                and not deferred
            )
    return False


async def test_r2_the_fmd_round_and_the_cal_fmd_current_behaviour_agree(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 1's FMD scenario, now that no page lists the goats to leave out
    by hand: the page's CAL-FMD Current behaviour says which of early
    pregnancy, the days around kidding and a recent ET dose the FMD round
    leaves out today, and the round does exactly that. Today it leaves none
    of them out, as the page says; herd-round-deferrals-and-spacing must
    change the page when it changes the round."""
    round_day = latest_first_of((3, 9), today())
    headers, farm_id, animals = await herd_for_a_round_on(client, round_day)
    freeze_business_date(monkeypatch, round_day)
    await run_ensure(farm_id)
    # The sweep also backfills the series' missed occurrence, due at its
    # month's end: the round of the day is the one due that day.
    (fmd,) = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.due_date == round_day
    ]
    clause = re.search(r"No animal is left out for ([^;.]*)", current_behaviour("CAL-FMD"))
    reasons = clause.group(1) if clause is not None else ""
    for key, reason in (
        ("served", "early pregnancy"),
        ("near_kidding", "the days around kidding"),
        ("et_dosed", "a recent ET dose"),
    ):
        asked = await asked_by_round(client, headers, fmd.id, animals[key], "FMD")
        assert asked == (reason in reasons), (key, asked, reasons)


async def test_r2_the_goat_pox_round_and_the_cal_goat_pox_current_behaviour_agree(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CAL-GOAT-POX: no goat pox in any possible pregnancy. The page's Current
    behaviour says no round leaves out a doe that may be pregnant; the
    November round asks both a doe served 9 days before it and one due to
    kid 10 days after it, so the page is right today, and must change with
    the round. herd-vaccines-01-cadence re-baseline: the Goat Pox round
    comes on 15 December (no November round)."""
    before = today()
    round_day = max(
        day for day in (date(before.year - 1, 12, 15), date(before.year, 12, 15)) if day < before
    )
    headers, farm_id, animals = await herd_for_a_round_on(client, round_day)
    freeze_business_date(monkeypatch, round_day)
    await run_ensure(farm_id)
    (pox,) = [
        task for task in await herd_rounds(farm_id, "goat_pox_round") if task.due_date == round_day
    ]
    says_listed = "No round or duty leaves out a doe that may be pregnant" in current_behaviour(
        "CAL-GOAT-POX"
    )
    for key in ("served", "near_kidding"):
        asked = await asked_by_round(client, headers, pox.id, animals[key], "Goat Pox")
        assert asked == says_listed, (key, asked, says_listed)


async def test_r2_the_sale_fence_and_the_cal_bakrid_current_behaviour_agree(
    client: httpx.AsyncClient,
) -> None:
    """Round 1's withdrawal and banned-drug scenarios, now that no page tells
    the owner to type withdrawals or avoid drugs by hand: the page's
    CAL-BAKRID Current behaviour says no medicine is refused and a withdrawal
    holds a sale only when typed. Through the API: a chloramphenicol
    treatment is saved, a vitamin AD3E record gets no withdrawal, and the
    male is sold the same day. medicine-register must change the page when
    it changes any of the three."""
    headers = await owner_with_farm(client)
    banned = await make_sale_animal(
        client, headers, "SAI2-BAN", sex="M", bucket="MALE_KIDS", weight_kg=30.0
    )
    vitamin = await make_sale_animal(
        client, headers, "SAI2-VIT", sex="M", bucket="MALE_KIDS", weight_kg=30.0
    )
    treated = await health_event(
        client,
        headers,
        scope="animal",
        animal_id=banned["id"],
        type="TREATMENT",
        product_name="Chloramphenicol",
    )
    given = await health_event(
        client,
        headers,
        scope="animal",
        animal_id=vitamin["id"],
        type="VITAMIN",
        product_name="Vitamin AD3E",
    )
    assert given.status_code == 201, given.text
    current = current_behaviour("CAL-BAKRID")
    refused = treated.status_code != 201
    assert refused != ("no medicine is refused" in current), (treated.status_code, current)
    withdrawal = given.json()[0]["withdrawal_until"]
    typed_only = "A meat withdrawal holds a sale only when someone types its date" in current
    assert (withdrawal is None) == typed_only, (withdrawal, current)
    sold = await change_status(
        client, headers, vitamin["id"], "SOLD", sale_price=4000, buyer_name="Buyer"
    )
    assert sold.status_code == (200 if withdrawal is None else 409), sold.text
