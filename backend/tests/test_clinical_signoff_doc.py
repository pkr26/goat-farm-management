"""hfu-01: docs/clinical-signoff.md states the clinical defaults the code applies.

The farm vet and the owner sign the open clinical and ration decisions in that
document. The only list before it, the health-03 hand-off, described herd-round
age gates the code never had: it put the ET + HS round's gate at HS's seeded
first-dose age and gave the CCPP round CCPP's, while round_cohort_for_task gates
a whole-herd round only by its *course* programmes (ET + HS at ET's 4 months,
CCPP and deworming not at all). A vet signing that list would have accepted "no
CCPP for young kids" while the app doses newborns.

These tests keep every value the document states equal to the code: the credit
and course-window constants, the seeded template ages and intervals, each
whole-herd round's age gate, computed by round_cohort_for_task itself on unsaved
Task rows carrying the cadence's own titles, and the pre-kidding duties a
confirmed pregnancy schedules (with the dose count Q4's example rests on). A
change to any of them now fails here until the document (and so the sign-off)
is updated with it.

hfu-11: Q6 named the course-window constants but not what they do to dose
timing, so the vet deciding the timing never saw that a month's booster
round asks for a booster as early as 18 days after the first dose (the
25-day interval less COHORT_LEAD_DAYS) while the schedule page shows the
25-day date, that a first dose comes up to 7 days before its age, or that a
dose due on the 9th waits 23 days for the next month's round. The Q6 tests
compute those worked dates from the code and run them through the sweep.

hfu-18: Q4 was dated from 1 May 2027 although the monthly ET booster round
(young_stock._booster_due, over every round-eligible animal, pregnant does
included) asks a doe whose only ET dose is recent for a booster from the
first sweep after deployment, after her pre-kidding doses; and the page
claimed to hold every open ration decision while the MAINTENANCE_75_25
limestone, the 61-90-day male ration's Ca:P and the intake percentages and
reference weights behind every automatic ration were missing. The Q4,
Q11-Q13, Ca:P and intake tests compare those statements with the code, and
the rider tests the smaller statements the verifiers found wrong.

signoff-fu-01: two live decisions had no row. The annual PPR round (a fixed
12 months in cadence._ensure_ppr_round, the template's 12-month repeat on
the schedule page) was named only in the checked templates table, and the
quarantine protocol's single-programme duties leave out an animal with any
dose of their programme since the purchase day (health_rounds.
batch_duty_doses), so one albendazole dose to a sick arrival on day 2 costs
her the day-4 combination drench. Q17 and Q18 state both, computed from the
sweep, the protocol and the record route; the hfu-11/16/18 riders state the
next-due confirmation floor, the late-registration wait and the ration
wording the triage found loose.

signoff-answers: on 17 December 2026 the owner ruled that clinical and
husbandry questions are decided by research for this farm, not left to a
vet, and the register of 18 December 2026 decided every question on the
page. The register is kept in the repo as docs/clinical-decisions-2026-12.md.
Each Answer line records its decision as the register words it, with the
register's key sources (URLs), the clusters that build it, its confidence
and a link to its section there, and the summary table says it is decided;
the register's other rows (the litter checks, the health-06/07/08 values,
the farm calendar) get a section each. The checked tables keep the code's
values until each build ships, so the tests above still compare them with
the code; the assertions that pinned "Open" now pin the decision.

signoff-answers round 2: the farm had no goats when the decisions were made
and the app is being built new (owner, 18 December 2026), so no page keeps
an interim step worked by hand until a cluster ships. Round 1's interim
owner actions in the field guide were removed rather than corrected, and
the register's owner actions are the owner's setup and recurring ones only;
outside that section the register is the research run's copy, byte for
byte. The tests at the end pin all three.
"""

import hashlib
import importlib
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.db import get_sessionmaker
from app.models import (
    Animal,
    BucketDefinition,
    HealthEvent,
    HealthRoundCoverage,
    PurchaseBatch,
    Task,
    TaskCategory,
    VaccineTemplate,
)
from app.models.enums import Bucket
from app.models.feed_rules import (
    AMOUNT_CLASS_DELIVERY_GESTATION_DAY,
    BUCK_BREEDING_SUPPLEMENT_KG,
    BUCKET_DMI_PCT_BW,
    BUCKET_PRIMARY_RECIPE,
    BUCKET_REFERENCE_WEIGHT_KG,
    DRY_ROUGHAGE,
    GOAT_BUCKET_KG_PER_HEAD,
    INGREDIENT_BOOK_VALUES,
    LIMESTONE_INGREDIENT,
    MALE_KIDS_STEP_UP_DAYS,
    MIN_CA_P_MALE_RATION,
    MIN_CA_P_RATION,
    MINERAL_MIX_INGREDIENT,
    RECIPE_MIN_CA_P,
    SEEDED_RECIPE_DM_FRACTION,
    IngredientBookValues,
    amount_class_for,
    as_fed_at_equal_dm,
    dm_scaled_as_fed_kg,
    recipe_for_context,
    recipe_minerals,
    seeded_flat_kg,
)
from app.models.helpers import _QUARANTINE_PROTOCOL, quarantine_schedule
from app.models.species import GOAT_PROFILE
from app.schemas.health import GIVEN_BEFORE_PURCHASE_DATE_DETAIL
from app.seed import FEED_RECIPES, VACCINE_TEMPLATE_METADATA, VACCINE_TEMPLATES
from app.services.cadence import (
    _CALENDAR_ROUNDS,
    _FIRST_ROUND_TITLES,
    _PPR_TITLE_KEY,
    CADENCE_HERD_ROUND_KEYS,
    RETIRED_HERD_ROUND_KEYS,
    _kid_pen_worm_count_title,
    calendar_round_args,
    calendar_round_day,
)
from app.services.health import (
    OWED_DOSE_SESSION_ROUND_KEY,
    QUARANTINE_CATCH_UP_ROUND_KEY,
    VOID_CATCH_UP_ROUND_KEY,
    YOUNG_STOCK_ROUND_KEYS,
    _booster_interval,
    template_names_for_task,
    vaccination_schedule_for_animal,
)
from app.services.health_rounds import (
    _RELEASE_IGNORES_ROUND_KEYS,
    KID_PEN_WORM_COUNT_KEY,
    PRECREDIT_REACH_TOLERANCE_DAYS,
    WORM_CHECK_PEN_EPG_LIMITS,
    WORM_CHECK_REFUGIA_PENS,
    batch_duty_programmes,
    earliest_reaching_dose_day,
    reach_threshold,
    round_cohort_for_task,
)
from app.services.herd_series import FIRST_ROUND_KEYS, WHOLE_HERD_SERIES
from app.services.vaccine_course import BOOSTER_COUNT_MIN_DAYS
from app.services.vaccine_deferrals import DEFERRAL_RULES
from app.services.young_stock import (
    COHORT_LEAD_DAYS,
    MONTH_NAMES,
    NEXT_DUE_SHORT_GAP_FLOOR_DAYS,
    YOUNG_STOCK_COURSE_PROGRAMMES,
    cohort_window,
    next_due_short_gap_days,
)
from app.utils import add_months, today

from .conftest import owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    herd_rounds,
    make_animal,
    purchase_batch,
    round_target_ids,
    run_ensure,
)
from .test_kidding_husbandry import breeding_tasks, confirmed_pregnancy
from .test_young_stock_course import (
    BOOSTER,
    FIRST_DOSE,
    components_of,
    fmd_booster_round,
    kid_with_lone_fmd_dose,
    make_kid,
    seed_dose,
)
from .type_helpers import json_int

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs"
SIGNOFF = DOCS / "clinical-signoff.md"

# The programmes whose seeded first-dose age and booster interval the
# sign-off must state (the course, plus HS, whose round they gate or not).
REQUIRED_TEMPLATES = frozenset(
    {
        "FMD",
        "PPR",
        "Goat Pox",
        "Enterotoxaemia (ET)",
        "Haemorrhagic Septicaemia (HS)",
        "CCPP",
        "Deworming",
    }
)
REQUIRED_CONSTANTS = frozenset(
    {
        # hfu-08: the reach rule's tolerance and its juvenile ages (Q1), and
        # the booster rounds' quiet period around kidding (Q2, Q4).
        "PRECREDIT_REACH_TOLERANCE_DAYS",
        "JUVENILE_DOSE_MAX_AGE_MONTHS",
        "JUVENILE_CREDIT_MAX_AGE_MONTHS",
        "NEAR_TERM_VACCINE_QUIET_DAYS",
        "POSTPARTUM_VACCINE_DELAY_DAYS",
        "COHORT_LEAD_DAYS",
        "COHORT_CATCH_UP_DAYS",
        "VALID_DOSE_EARLY_DAYS",
        "YOUNG_STOCK_COURSE_PROGRAMMES",
        "PREGNANT_OR_LACTATING_DOE_BUCKETS",
        # hfu-18: the two Ca:P floors Q11 and Q12 weigh the rations against.
        "MIN_CA_P_MALE_RATION",
        "MIN_CA_P_RATION",
        # breeding-04: Q15's recheck interval and its gestation-day cap.
        "RECHECK_DEFAULT_DAYS",
        "RECHECK_LATEST_GESTATION_DAY",
        # decision-7-extras: Q16's step-up of a male moved into MALE_KIDS.
        "MALE_KIDS_STEP_UP_DAYS",
        # signoff-fu-01 (hfu-16 rider): Q6's least next-due confirmation gap.
        "NEXT_DUE_SHORT_GAP_FLOOR_DAYS",
        # bakrid-guard-core: the Bakrid guard's four constants (CAL-BAKRID).
        "BAKRID_NO_VACCINE_DAYS",
        "BAKRID_NO_FMD_DAYS",
        "BAKRID_LAST_ROUTINE_SCORING_DAYS",
        "BAKRID_CATCH_UP_DAYS",
        # health-08-worm-checks: the drench-vaccine spacing (H08-GAP), the
        # worm checks' drench-by days (CAL-DEWORMING), the kid-pen count
        # (LITTER-CHECKS) and the FAMACHA intervals (CAL-FAMACHA). It deleted
        # PRECREDIT_REPEAT_FRACTION (Q1).
        "DEWORM_VACCINE_WARN_DAYS",
        "DEWORM_TO_VACCINE_PLAN_DAYS",
        "DEWORM_GAP_PROGRAMMES",
        "WORM_CHECK_DRENCH_BY_DAY",
        "KID_PEN_DRENCH_BY_DAY",
        "KID_PEN_COUNT_DAY",
        "KID_PEN_COUNT_MAX_AGE_DAYS",
        "FAMACHA_ROUND_DAYS",
        "FAMACHA_ALL_PENS_DRY_SEASON_DAYS",
        # kidding-litter-and-colostrum: the litter checks' rules and the
        # coccidiosis problem window (LITTER-CHECKS), a kid's early ET and its
        # dated booster (Q6), the drying-off udder checks (Q14) and the
        # pre-kidding window and priming horizon of the dam's status (Q4).
        "KID_SCOURS_COCCIDIOSTAT_MIN_AGE_DAYS",
        "KID_SCOURS_COCCIDIOSTAT_MAX_AGE_MONTHS",
        "KID_OPG_RECHECK",
        "KID_OPG_RECOUNT_DAYS",
        "KID_WEANING_EPG_TREAT_ALL",
        "COCCIDIOSIS_PROBLEM_WINDOW_DAYS",
        # The verification round 1 repair: toltrazuril only up to 6 weeks and
        # 20 kg (LITTER-CHECKS), the problem window's age guard.
        "TOLTRAZURIL_MAX_AGE_DAYS",
        "TOLTRAZURIL_MAX_WEIGHT_KG",
        "KID_ET_UNPROTECTED_DAM_DAY",
        "KID_EARLY_ET_BOOSTER_DAYS",
        "DRY_OFF_UDDER_CHECK_DAYS",
        "PRE_KIDDING_WINDOW_START_LEAD_DAYS",
        "PRE_KIDDING_WINDOW_END_LEAD_DAYS",
        "PRIMED_LAST_DOSE_MAX_AGE_DAYS",
        # medicine-register: the medicine reference's rules (CAL-BAKRID B-D,
        # CAL-DEWORMING, LITTER-CHECKS, Q14, Q18, CAL-ECTOPARASITE, CAL-FMD).
        "DEFAULT_MEAT_WITHDRAWAL_DAYS",
        "OFF_LABEL_WITHDRAWAL_FACTOR",
        "UNREGISTERED_MIN_WITHDRAWAL_DAYS",
        "ANTI_COCCIDIAL_UNKNOWN_HOLD_DAYS",
        "PROHIBITED_GIVEN_HOLD_DAYS",
        "PROHIBITED_FOOD_ANIMAL_SUBSTANCES",
        "FMD_BLEMISH_SALE_CAUTION_DAYS",
        "SALICYLANILIDES",
        "SALICYLANILIDE_REPEAT_MIN_DAYS",
        "CLOSANTEL_MAX_DOSES_PER_GOAT_PER_YEAR",
        "CLOSANTEL_DOSE_WINDOW_DAYS",
        "NO_ALBENDAZOLE_FEMALES_FROM_MONTHS",
        "NO_LEVAMISOLE_FROM_GESTATION_DAY",
        "NO_LEVAMISOLE_BUCKETS",
        "TOLTRAZURIL_MANURE_SEPARATE_DAYS",
        "TOLTRAZURIL_MANURE_SAME_PLOT_YEARS",
        "DRENCH_WEIGHT_BAND_KG",
        "YOUNG_KID_OWN_WEIGHT_MAX_AGE_MONTHS",
        "KID_MAX_AGE_MONTHS",
        "ROUTINE_PAIR_SALE_WITHIN_DAYS",
        "TEST_DIP_MIN_GOATS",
        "TEST_DIP_MAX_GOATS",
        "MAX_COURSE_DAYS",
        "DOSED_ON_MAX_LAG_DAYS",
        "MAX_PRODUCTS_PER_RECORD",
        # medicine-fu-01: the tick count and its recheck (CAL-ECTOPARASITE)
        # and the reserve antibiotics' Bakrid window (CAL-BAKRID).
        "TICK_CHECK_GOATS",
        "TICK_RECHECK_FROM_DAYS",
        "TICK_RECHECK_TO_DAYS",
        "ACARICIDE_MIN_EFFICACY_PERCENT",
        "TICK_CHECK_MIN_TICKS_BEFORE",
        "TICK_CHECK_RECENT_TREATMENT_DAYS",
        "TICK_CHECK_SAME_TREATMENT_DAYS",
        # herd-round-deferrals-and-spacing: the one deferral rule's constants
        # (Q14, Q17, CAL-GOAT-POX, CAL-FMD).
        "POSSIBLE_PREGNANCY_MIN_AGE_MONTHS",
        "POSSIBLE_PREGNANCY_BUCKETS",
        "POSSIBLE_PREGNANCY_LIVE_PROGRAMMES",
        "POSSIBLE_PREGNANCY_BOUND_DAYS",
        "PURCHASE_OPEN_SCAN_MIN_DAY",
        "HERD_VACCINE_EARLY_PREGNANCY_DAYS",
        "LIVE_VACCINE_LATEST_GESTATION_DAY",
        "FMD_CLOSTRIDIAL_SPACING_DAYS",
        "FMD_CLOSTRIDIAL_PROGRAMMES",
        "FEVER_THRESHOLD_C",
        "FITNESS_FAMACHA_MIN",
        "FITNESS_BCS_MIN",
        "FITNESS_RECHECK_MIN_DAYS",
        "BATCH_FEVER_RECHECK_DAYS",
        "FITNESS_MAX_RECHECKS",
        "FITNESS_KILLED_PROGRAMMES",
        "MARKET_READY_FMD_OWED_AFTER_DAYS",
        "SPOT_TREAT_ONLY_BUCKETS",
        "SPOT_TREAT_ONLY_FROM_GESTATION_DAY",
        "RESERVE_BAKRID_WINDOW_DAYS",
        "TICK_COUNT_MAX",
        # dated-repeats-and-young-stock-guards: the farm protocol's dated ET
        # repeats and their early-course rule (KNOWN-GAP, Q6), the dated
        # repeats' day-15 floor (Q2, CAL-ET-HS), the kids' rounds' give-from
        # day after a worm check (H08-GAP) and the kids' second PPR and Goat
        # Pox dose (Q17).
        "ET_FINISHER_FIRST_REPEAT_MONTHS",
        "ET_FINISHER_REPEAT_MONTHS",
        "ET_GROWER_REPEAT_MONTHS",
        "ET_EARLY_COURSE_RESTARTS_PROTOCOL",
        "DATED_REPEAT_MIN_DAYS",
        "KIDS_ROUND_GIVE_FROM_DAY",
        "KIDS_ROUND_GIVE_FROM_MONTHS",
        "JUVENILE_SECOND_DOSE_AGE_MONTHS",
        "JUVENILE_SECOND_DOSE_BLOCKED_MONTHS",
        "JUVENILE_SECOND_DOSE_MIN_GAP_DAYS",
        # The quiet period's bound for an open pregnancy with no kidding
        # recorded (EKD + 18, owner research item R27).
        "KIDDING_LATEST_AFTER_EKD_DAYS",
    }
)
# The half-interval credit Q17's options weighed (PRECREDIT_REPEAT_FRACTION
# before hfu-08; health-08-worm-checks deleted it, register Q1).
HALF_INTERVAL_BEFORE_HFU_08 = 0.5
# hfu-18 added Q11 (MAINTENANCE_75_25 limestone), Q12 (the 61-90-day male
# ration's Ca:P) and Q13 (intake percentages and reference weights).
# breeding-01 added Q14 (does bought in kid: pre-kidding dates, the quarantine
# protocol's doses and ration). breeding-04 added Q15 (the pregnancy recheck
# after a scan that could not tell). decision-7-extras added Q16 (the bought
# males' step-up into Male kids). signoff-fu-01 added Q17 (the PPR repeat
# interval) and Q18 (the quarantine protocol's duties after a dose given
# since arrival).
DECISIONS = (*(f"Q{number}" for number in range(1, 19)), "Known gap")
DECISION_FIELDS = ("Current behaviour", "Options", "Deadline", "Who decides", "Answer")
# signoff-answers: how every Answer line, and every summary row's answer, starts.
DECIDED = "Decided 2026-12-18"

# The sign-off item that replaces items 5 and 6 of the health-03 hand-off.
REPLACEMENT = (
    "Herd-round age gates: FMD, PPR and Goat Pox rounds leave out kids under 3 months, "
    "and the ET + HS round leaves out kids under 4 months (ET's age). CCPP and deworming "
    "rounds keep every age, so they still dose newborns. A kid under 4 months on 1 May "
    "gets ET from the kids' rounds but no HS until the next May. Decide whether health-07 "
    "adds HS, and CCPP with a minimum age, to the course."
)
# What the stale hand-off claimed, in its own words and in the triage's.
STALE_CLAIMS = (
    r"gated at 6 months",
    r"CCPP at 3\b",
    r"6 months for ET\s*\+\s*HS",
    r"3 months for FMD, PPR, Goat Pox and CCPP",
    r"left out of ET\s*\+\s*HS to avoid a double ET dose",
)


def signoff_text() -> str:
    assert SIGNOFF.is_file(), f"{SIGNOFF.relative_to(REPO_ROOT)} is missing"
    return SIGNOFF.read_text(encoding="utf-8")


def squash(text: str) -> str:
    """Whitespace-normalized text without blockquote markers: Markdown may
    wrap a sentence anywhere, including inside a quotation."""
    lines = (re.sub(r"^\s*>\s?", "", line) for line in text.splitlines())
    return " ".join(" ".join(lines).split())


def checked_rows(name: str) -> list[list[str]]:
    """Body rows of the table inside ``<!-- checked:name -->`` markers.

    Cells are stripped of surrounding spaces and backticks; the header row
    and the separator row are dropped.
    """
    text = signoff_text()
    match = re.search(
        rf"<!-- checked:{re.escape(name)} -->(.*?)<!-- /checked:{re.escape(name)} -->",
        text,
        re.DOTALL,
    )
    assert match is not None, f"the {name!r} table is missing its <!-- checked --> markers"
    table = [line.strip() for line in match.group(1).splitlines() if line.strip().startswith("|")]
    assert len(table) > 2, f"the {name!r} table has no rows"
    rows: list[list[str]] = []
    for line in table[2:]:
        assert not re.fullmatch(r"\|[\s:|-]+\|", line), line
        rows.append([cell.strip().strip("`").strip() for cell in line.strip("|").split("|")])
    return rows


def optional_number(cell: str) -> float | None:
    return None if cell.casefold() == "none" else float(cell)


def module_for(path: str) -> str:
    """``backend/app/services/x.py`` -> ``app.services.x``."""
    assert path.startswith("backend/app/") and path.endswith(".py"), path
    return path.removeprefix("backend/").removesuffix(".py").replace("/", ".")


def test_stated_medicine_values_equal_the_reference() -> None:
    """medicine-register: the checked medicines table is the goat table
    (MEDICINE_MEAT_WITHDRAWAL_DAYS, by route class), each substance's classes,
    its goat dose by mouth and how a goat is weighed for it, row for row."""
    from app.models import medicine_reference as ref

    weighed = {
        "BAND": "5-kg band, top weight",
        "NEVER_ABOVE": "own weight, never above",
        "OWN": "own weight",
    }

    def weighing(code: str) -> str:
        if code in ref.DRENCH_BAND_SUBSTANCES:
            return weighed["BAND"]
        if code in ref.NEVER_ABOVE_SUBSTANCES:
            return weighed["NEVER_ABOVE"]
        return weighed["OWN"]

    expected: list[list[str]] = []
    for (code, route), days in ref.MEDICINE_MEAT_WITHDRAWAL_DAYS.items():
        rate = ref.dose_rate(code)
        by_mouth = route in (None, "ORAL") and rate is not None
        expected.append(
            [
                code,
                ", ".join(ref.SUBSTANCE_BY_CODE[code].classes),
                route or "any",
                str(days),
                f"{rate.normalize():f}" if by_mouth and rate is not None else "none",
                weighing(code) if by_mouth else "none",
            ]
        )
    assert checked_rows("medicines") == expected


def test_stated_withdrawal_floors_equal_the_reference() -> None:
    """medicine-fu-01: the checked withdrawal-floors table is
    GOAT_WITHDRAWAL_FLOOR_DAYS with each floor's basis, row for row."""
    from app.models import medicine_reference as ref

    expected = [
        [
            code,
            ", ".join(ref.SUBSTANCE_BY_CODE[code].classes),
            route or "any",
            str(days),
            ref.FLOOR_BASIS[(code, route)],
        ]
        for (code, route), days in ref.GOAT_WITHDRAWAL_FLOOR_DAYS.items()
    ]
    assert checked_rows("withdrawal-floors") == expected


def test_stated_prescriptions_equal_the_reference() -> None:
    """medicine-fu-01: the checked prescriptions table lists every medicine a
    record may give that needs the vet's prescription (an antibiotic, a pain
    and fever medicine, a tick fever medicine; the refused drugs are on the
    constants table), its AMEG category and what the record needs."""
    from app.models import medicine_reference as ref

    expected = []
    for code in ref.PAPERWORK_SUBSTANCES:
        if code in ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES:
            continue
        importance = ref.importance_of(code)
        reserve = importance in ("A", "B")
        assert reserve == (code in ref.RESERVE_CODES), code
        expected.append(
            [
                code,
                ", ".join(ref.SUBSTANCE_BY_CODE[code].classes),
                importance or "none",
                "the vet, the prescription and a culture result or the vet's written reason"
                if reserve
                else "the vet and the prescription",
            ]
        )
    assert checked_rows("prescriptions") == expected


def test_signoff_is_linked_from_the_docs_index_and_the_domain_model() -> None:
    for page in ("README.md", "domain.md"):
        text = (DOCS / page).read_text(encoding="utf-8")
        assert "](clinical-signoff.md" in text, f"docs/{page} does not link the sign-off"


def test_stated_constants_equal_the_code() -> None:
    rows = checked_rows("constants")
    stated = {row[0] for row in rows}
    assert stated >= REQUIRED_CONSTANTS, REQUIRED_CONSTANTS - stated
    for name, value, path, *_rest in rows:
        source = (REPO_ROOT / path).read_text(encoding="utf-8")
        assert re.search(rf"^{re.escape(name)}\b[^=\n]*=", source, re.MULTILINE), (
            f"{name} is not defined in {path}"
        )
        actual = getattr(importlib.import_module(module_for(path)), name)
        if isinstance(actual, tuple):
            assert tuple(item.strip() for item in value.split(",")) == actual, name
        elif (
            isinstance(actual, frozenset)
            and actual
            and all(isinstance(member, int) for member in actual)
        ):
            # dated-repeats-and-young-stock-guards: a set of months is stated
            # as its month numbers.
            assert frozenset(int(item) for item in value.split(",")) == actual, name
        elif isinstance(actual, frozenset):
            assert frozenset(item.strip() for item in value.split(",")) == actual, name
        elif isinstance(actual, bool):
            # dated-repeats-and-young-stock-guards: a switch is stated as
            # True or False (checked before int: a bool is an int).
            assert value == str(actual), f"{name}: doc {value}, code {actual}"
        elif isinstance(actual, Decimal):
            assert Decimal(value) == actual, f"{name}: doc {value}, code {actual}"
        else:
            assert isinstance(actual, int | float), name
            assert float(value) == float(actual), f"{name}: doc {value}, code {actual}"


async def test_stated_template_values_equal_the_seeded_templates() -> None:
    rows = checked_rows("templates")
    stated = {row[0]: row[1:] for row in rows}
    assert stated.keys() >= REQUIRED_TEMPLATES, REQUIRED_TEMPLATES - stated.keys()
    seeded = {
        name: (age, booster, repeat) for name, age, booster, repeat, _note in VACCINE_TEMPLATES
    }
    async with get_sessionmaker()() as db:
        stored = {
            row.name: (row.first_dose_age_months, row.booster_weeks, row.repeat_months)
            for row in (
                await db.execute(
                    select(
                        VaccineTemplate.name,
                        VaccineTemplate.first_dose_age_months,
                        VaccineTemplate.booster_weeks,
                        VaccineTemplate.repeat_months,
                    )
                )
            ).all()
        }
        tiers = {
            row.name: row.programme_tier
            for row in (
                await db.execute(select(VaccineTemplate.name, VaccineTemplate.programme_tier))
            ).all()
        }
        rules = {
            row.name: row.precredit_rule
            for row in (
                await db.execute(select(VaccineTemplate.name, VaccineTemplate.precredit_rule))
            ).all()
        }
    # health-07: the table states every seeded programme, with its tier.
    assert stated.keys() == seeded.keys(), stated.keys() ^ seeded.keys()
    for name, (
        tier_cell,
        age_cell,
        weeks_cell,
        days_cell,
        repeat_cell,
        credit_cell,
        series_cell,
    ) in stated.items():
        age, weeks, repeat = seeded[name]
        assert stored[name] == (age, weeks, repeat), f"{name}: the database differs from seed.py"
        assert tier_cell == tiers[name] == VACCINE_TEMPLATE_METADATA[name].programme_tier, name
        assert optional_number(age_cell) == age, f"{name} first-dose age"
        assert optional_number(weeks_cell) == weeks, f"{name} booster weeks"
        booster_days = _booster_interval(float(weeks)).days if weeks else None
        assert optional_number(days_cell) == booster_days, f"{name} booster days"
        assert optional_number(repeat_cell) == repeat, f"{name} repeat months"
        # hfu-08: the herd round's credit rule (precredit_recent_coverage)
        # and the whole-herd series its reach rule looks to.
        rule = VACCINE_TEMPLATE_METADATA[name].precredit_rule
        assert credit_cell == (rule or "no rule") == (rules[name] or "no rule"), name
        series = WHOLE_HERD_SERIES.get(name)
        expected_series = (
            ", ".join(f"{day} {MONTH_NAMES[month - 1]}" for month, day in series.dates)
            + (", where enabled" if series.conditional else "")
            if series is not None
            else "none"
        )
        assert series_cell == expected_series, f"{name} whole-herd series"


def herd_round_tasks() -> dict[str, Task]:
    """One unsaved whole-herd round per series, titled and argued exactly as
    the cadence issues it (herd-vaccines-01-cadence: calendar_round_args, and
    a farm's first PPR and Goat Pox rounds with their session)."""
    tasks: dict[str, Task] = {}
    for month, category, title_key, template in _CALENDAR_ROUNDS:
        occurrence = date(2027, month, calendar_round_day(title_key, month))
        tasks.setdefault(
            title_key,
            Task(
                farm_id=1,
                title=template.format(month=MONTH_NAMES[month - 1], year=2027),
                category=category.value,
                title_key=title_key,
                title_args=calendar_round_args(title_key, occurrence, occurrence),
                due_date=occurrence,
            ),
        )
    for programme, title_key in FIRST_ROUND_KEYS.items():
        tasks[title_key] = Task(
            farm_id=1,
            title=_FIRST_ROUND_TITLES[title_key].format(session="2027-03-15"),
            category=TaskCategory.VACCINE.value,
            title_key=title_key,
            title_args={
                "session": "2027-03-15",
                "due_date": "2027-03-15",
                "components": [programme],
            },
            due_date=date(2027, 3, 15),
        )
    # health-08-worm-checks: the kid-pen count, issued on the 15th by its
    # own rule (cadence._ensure_kid_pen_worm_count), not by the calendar.
    tasks[KID_PEN_WORM_COUNT_KEY] = Task(
        farm_id=1,
        title=_kid_pen_worm_count_title("January", 2027),
        category=TaskCategory.DEWORMING.value,
        title_key=KID_PEN_WORM_COUNT_KEY,
        title_args={"month": "January", "year": 2027},
        due_date=date(2027, 1, 15),
    )
    return tasks


async def test_stated_herd_round_gates_equal_round_cohort_for_task() -> None:
    rows = {row[1]: row for row in checked_rows("gates")}
    tasks = herd_round_tasks()
    # Every seasonal and annual series the cadence issues has a row (the
    # young-stock course's rounds and a released batch's catch-up round are
    # not age-gated this way). hfu-18: the check used to be
    # set(tasks) <= CADENCE_HERD_ROUND_KEYS - YOUNG_STOCK_ROUND_KEYS, true by
    # construction, so a new whole-herd series could join the cadence
    # without a row on the page. cadence-jan27: a series the cadence no
    # longer issues (RETIRED_HERD_ROUND_KEYS: the January CCPP round) is
    # kept for retention only and has no row, as the register says.
    # herd-round-deferrals-and-spacing: the owed-dose rounds list only the
    # goats a session found owed (server-owned, never age-gated), like the
    # catch-ups.
    whole_herd_series = (
        CADENCE_HERD_ROUND_KEYS
        - YOUNG_STOCK_ROUND_KEYS
        - {QUARANTINE_CATCH_UP_ROUND_KEY, VOID_CATCH_UP_ROUND_KEY, OWED_DOSE_SESSION_ROUND_KEY}
        - RETIRED_HERD_ROUND_KEYS
    )
    assert whole_herd_series <= rows.keys(), whole_herd_series - rows.keys()
    assert rows.keys() == tasks.keys(), rows.keys() ^ tasks.keys()
    assert not RETIRED_HERD_ROUND_KEYS & rows.keys(), RETIRED_HERD_ROUND_KEYS & rows.keys()
    # The gate the stale hand-off misstated must stay on the page; the CCPP
    # round's row went with the round (cadence-jan27, register CAL-CCPP), and
    # the page says so under the table.
    assert "et_hs_premonsoon_round" in rows
    after_table = squash(
        signoff_text().split("<!-- /checked:gates -->", 1)[1].split("\n\n**", 1)[0]
    )
    for key in RETIRED_HERD_ROUND_KEYS:
        assert f"`{key}`" in after_table, key
    assert "No seasonal round comes in January." in after_table
    async with get_sessionmaker()() as db:
        for title_key, task in tasks.items():
            _round, _key, programmes, gate, pens, leaves_to_course = rows[title_key]
            cohort = await round_cohort_for_task(db, task)
            assert cohort.young_stock is None, title_key
            assert tuple(item.strip() for item in programmes.split(",")) == cohort.components, (
                title_key
            )
            assert optional_number(gate) == cohort.min_age_months, (
                f"{title_key}: doc gate {gate}, code {cohort.min_age_months}"
            )
            # health-08-worm-checks: the pens a worm check lists (every pen
            # unless WORM_CHECK_PENS names them).
            expected_pens = ", ".join(cohort.buckets) if cohort.buckets else "every pen"
            assert pens == expected_pens, f"{title_key}: doc pens {pens}, code {expected_pens}"
            assert leaves_to_course in ("yes", "no"), title_key
            assert (leaves_to_course == "yes") == bool(cohort.course_programmes), title_key


def test_stated_deferrals_equal_the_rule() -> None:
    """herd-round-deferrals-and-spacing (R17): the deferrals table is
    DEFERRAL_RULES, row for row and in its order: each reason's vaccines,
    lists and owed-from day as the rule's own docs fields state them."""
    rows = checked_rows("deferrals")
    assert rows == [
        [rule.reason.value, rule.docs_vaccines, rule.docs_lists, rule.docs_owed_from]
        for rule in DEFERRAL_RULES
    ]


def test_stated_worm_check_limits_equal_the_code() -> None:
    """health-08-worm-checks (CAL-DEWORMING): the pen egg limits and the pens
    where a pen over its limit spares its refugia goats, as the herd-round
    panel's worm-check guide states them to the crew."""
    rows = checked_rows("worm-checks")
    stated = {pen: (int(limit), spared) for pen, limit, spared in rows}
    assert stated == {
        pen: (limit, "yes" if pen in WORM_CHECK_REFUGIA_PENS else "no")
        for pen, limit in WORM_CHECK_PEN_EPG_LIMITS.items()
    }
    en = (REPO_ROOT / "frontend" / "src" / "lib" / "i18n" / "en.ts").read_text(encoding="utf-8")
    guide = re.search(r'"health\.wormCheck\.limits":\s*"((?:[^"\\]|\\.)*)"', en)
    assert guide is not None, "the worm-check guide's limits line is missing"
    for limit in {limit for limit, _spared in stated.values()}:
        assert f"{limit} " in guide.group(1), limit


COUNT_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    # medicine-fu-01: the withdrawal-floors and prescriptions tables.
    "nine": 9,
    "ten": 10,
    # herd-round-deferrals-and-spacing: the deferrals table.
    "eleven": 11,
}


def decision_section(text: str, decision: str) -> str:
    """The squashed body of ``### <decision>. ...`` up to the next heading."""
    match = re.search(rf"^### {re.escape(decision)}\.(.*?)(?=^#{{2,3}} |\Z)", text, re.M | re.S)
    assert match is not None, f"no '### {decision}' section"
    return squash(match.group(1))


async def test_stated_pre_kidding_duties_equal_a_confirmed_pregnancy(
    client: httpx.AsyncClient,
) -> None:
    """Q4 weighs the ET-containing doses given around kidding, so the page
    must state every pre-kidding duty a confirmed pregnancy really schedules:
    its title, its offset from the expected kidding date and the template it
    is recorded against (never the ET template the rounds credit)."""
    rows = checked_rows("pre-kidding")
    stated = {key: (duty, int(days), template) for duty, key, days, template in rows}
    assert len(stated) == len(rows), "a pre-kidding title key is listed twice"

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, _buck, detail = await confirmed_pregnancy(client, headers, tag="SIGNOFF", bred_days_ago=40)
    tag = str(doe["tag_number"])
    kidding = date.fromisoformat(str(detail["expected_kidding_date"]))
    actual: dict[str, tuple[str, int, str]] = {}
    for task in await breeding_tasks(farm_id, json_int(detail["id"])):
        if task.category != TaskCategory.VACCINE.value:
            continue
        assert task.title_key is not None, task.title
        templates = template_names_for_task(task.title, task.category)
        assert len(templates) == 1, (task.title, templates)
        actual[task.title_key] = (
            task.title.removesuffix(f": {tag}"),
            (kidding - task.due_date).days,
            templates[0],
        )
    assert stated == actual

    # Q4's prose names each duty's offset, and its worked example counts the
    # pre-kidding doses. hfu-08 re-baseline (register Q4: they are her ET
    # doses, so the May round credits her and no June booster follows): the
    # count is the pre-kidding doses alone; the page keeps the count before
    # hfu-08, with the May round's ET and the June ET booster (two more).
    q4 = decision_section(signoff_text(), "Q4")
    for _duty, days, _template in actual.values():
        assert re.search(rf"\b{days} days before\b", q4), f"Q4 does not state the {days}-day duty"
    duties = re.findall(r"\b(\w+) pre-kidding duties\b", q4)
    assert duties, "Q4 does not say how many pre-kidding duties a pregnancy gets"
    for word in duties:
        assert COUNT_WORDS.get(word.lower()) == len(actual), f"Q4: {word} pre-kidding duties"
    counts = re.findall(r"\b(\w+) ET-containing doses\b", q4)
    assert counts, "Q4 does not count the ET-containing doses"
    for word in counts:
        assert COUNT_WORDS.get(word.lower()) in (len(actual), len(actual) + 2), (
            f"Q4: {word} ET-containing doses"
        )
    assert len(actual) in {COUNT_WORDS.get(word.lower()) for word in counts}


def test_the_stale_hand_off_items_are_replaced() -> None:
    text = signoff_text()
    assert REPLACEMENT in squash(text)
    for claim in STALE_CLAIMS:
        assert re.search(claim, squash(text), re.IGNORECASE) is None, claim


def test_every_decision_states_its_behaviour_options_deadline_and_owner() -> None:
    text = signoff_text()
    sections = re.split(r"^### ", text, flags=re.MULTILINE)[1:]
    by_id = {section.split(".", 1)[0].split("\n", 1)[0].strip(): section for section in sections}
    for decision in DECISIONS:
        assert decision in by_id, f"no '### {decision}' section"
        for field in DECISION_FIELDS:
            assert re.search(rf"\*\*{field}\.?\*\*", by_id[decision]), f"{decision}: no {field}"


def test_code_references_resolve() -> None:
    """Every "`symbol` in `backend/…py`" the document cites exists in that file."""
    text = squash(signoff_text())
    references = re.findall(r"`(\w+)` in `(backend/[\w/]+\.py)`", text)
    assert len(references) >= 10, references
    for symbol, path in references:
        source = (REPO_ROOT / path).read_text(encoding="utf-8")
        assert re.search(rf"^\s*(?:async def |def |class )?{re.escape(symbol)}\b", source, re.M), (
            f"{symbol} not found in {path}"
        )
    for path in set(re.findall(r"`(backend/[\w/]+\.py)`", text)):
        assert (REPO_ROOT / path).is_file(), path


def summary_cells(text: str, decision: str) -> list[str]:
    """The summary table's cells for ``decision``: name, first round, who, answer."""
    rows = [line for line in text.splitlines() if line.startswith(f"| [{decision}](#")]
    assert len(rows) == 1, f"{len(rows)} summary rows for {decision}"
    return [cell.strip() for cell in rows[0].strip().strip("|").split("|")]


DEPLOYMENT_DAY = "The day the release is deployed"


async def test_the_first_sweep_after_a_deployment_issues_the_months_rounds_that_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page's deadline note, and the Q2, Q3, Q4 and Q6 deadlines built on it.

    The cadence sweep runs every cadence_materialization_interval_seconds,
    and its first visit after a deployment issues the current month's kids'
    rounds at once, due that day, with the cohort window counted from the
    month's 1st (cadence._ensure_young_stock_rounds); on a farm with no PPR
    round yet it issues the annual PPR round too. A release landing on
    15 December 2026 therefore puts December's FMD booster round, and
    the PPR round, on the board on 15 December, not on the next 1st: the
    vet answers Q2, Q3, Q4 and Q6 before the release goes out. Before
    verification round 2 the page moved those deadlines to "the 1st of the
    month after it is deployed". hfu-18: Q4 was still dated 1 May 2027,
    although the same monthly ET booster round asks a pregnant doe with one
    recent ET dose for a booster after her pre-kidding doses.
    """
    text = signoff_text()
    intro = squash(text.split("\n## ", 1)[0])
    interval = Settings.model_fields["cadence_materialization_interval_seconds"].default
    assert f"runs every {interval} seconds by default" in intro
    assert "the `cadence_materialization_interval_seconds` setting" in intro
    assert "on the deployment day itself" in intro
    assert "the 1st of the month after it is deployed" not in intro
    assert '"the day the release is deployed" (Q2, Q3, Q4 and Q6)' in intro
    for decision in ("Q2", "Q3", "Q4", "Q6"):
        assert summary_cells(text, decision)[1].startswith(DEPLOYMENT_DAY), decision
        deadline = re.search(
            r"\*\*Deadline\.\*\* (.*?) \*\*Who decides\.\*\*", decision_section(text, decision)
        )
        assert deadline is not None, decision
        assert deadline.group(1).startswith(DEPLOYMENT_DAY), decision
    assert "annual PPR round" in summary_cells(text, "Q1")[1]

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2026, 12, 1))
    # Lone FMD doses: booster dates 8 and 9 December, either side of
    # December's window end (the 1st plus COHORT_LEAD_DAYS). health-07: the
    # example was Goat Pox's booster round until Goat Pox lost its booster
    # (register Q3); FMD's 4-week booster round works the same way.
    async with get_sessionmaker()() as db:
        fmd = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == "FMD"))
        ).scalar_one()
    assert fmd.booster_weeks is not None
    window_end = cohort_window(date(2026, 12, 1))[1]
    first = window_end - _booster_interval(float(fmd.booster_weeks))
    lone = {
        on: json_int((await make_animal(client, headers, f"DEPLOY-{on:%d%b}"))["id"])
        for on in (first, first + timedelta(days=1))
    }
    async with get_sessionmaker()() as db:
        for on, animal_id in lone.items():
            db.add(
                HealthEvent(
                    farm_id=farm_id,
                    animal_id=animal_id,
                    date=on,
                    type="VACCINE",
                    disease_target=fmd.name,
                    schedule_template_name=fmd.name,
                    schedule_template_id=fmd.id,
                )
            )
        await db.commit()
    await age_animal_introduction(farm_id, date(2026, 12, 1))
    deployed = freeze_business_date(monkeypatch, date(2026, 12, 15))
    await run_ensure(farm_id)

    boosters = [
        task for task in await herd_rounds(farm_id, BOOSTER) if components_of(task) == ["FMD"]
    ]
    assert [(task.due_date, task.title_args["month"]) for task in boosters] == [
        (deployed, "December")
    ]
    assert await round_target_ids(boosters[0].id) == [lone[first]]
    ppr_rounds = await herd_rounds(farm_id, _PPR_TITLE_KEY)
    assert [task.due_date for task in ppr_rounds] == [deployed]
    assert await round_target_ids(ppr_rounds[0].id) == sorted(lone.values())


# ---------------------------------------------------------------------------
# hfu-11: Q6 states what the course windows do to dose timing
# ---------------------------------------------------------------------------
# December 2026's kids' rounds, the month Q6's worked dates are set in.
Q6_ANCHOR = date(2026, 12, 1)
Q6_OPTIONS = ("i", "ii", "iii", "iv")


def day_month(day: date) -> str:
    """``13 November``: the page's date style (month names in English)."""
    return f"{day.day} {MONTH_NAMES[day.month - 1]}"


ORDINAL_SUFFIXES = {1: "st", 2: "nd", 3: "rd"}


def ordinal(number: int) -> str:
    """``8th``, ``1st``: the page's day-of-month style."""
    if 10 <= number % 100 <= 20:
        return f"{number}th"
    return f"{number}{ORDINAL_SUFFIXES.get(number % 10, 'th')}"


@dataclass(frozen=True)
class CourseWindowCase:
    """Q6's worked dates, every one derived from the code and the seed."""

    booster_days: int  # the seeded 3.5 weeks through _booster_interval
    lead_days: int  # COHORT_LEAD_DAYS
    earliest_booster_days: int  # the 1st less a first dose whose booster ends the window
    first_dose: date  # that first dose
    booster_date: date  # its booster date: the window's last day, the schedule's booster due
    vet_dose: date  # a dose listed on the 1st by a vet's date on the window's last day
    # hfu-08: a dose later than vet_dose with the same vet's date, under 14
    # days before the 1st, which waits for next month's round.
    vet_dose_too_recent: date
    first_dose_age_months: int
    born: date  # a kid reaching the first-dose age on the window's last day
    late_due: date  # the day after the window
    next_anchor: date  # the next month's 1st, when late_due is first asked
    late_days: int
    lead_zero_late_days: int  # option (ii): a booster date on the 2nd waits to the next 1st
    lead_zero_first_ask_days: int  # option (ii): first_dose to the round that then asks
    # signoff-fu-01: a kid due on the 2nd, entered after the 1st's round.
    late_entry_due: date  # it reaches the first-dose age on the anchor's 2nd
    late_entry_born: date
    late_entry_on: date  # registered after the anchor's round was declared
    late_entry_days: int  # late_entry_due to the next month's 1st


def course_window_case() -> CourseWindowCase:
    seeded = {name: (age, weeks) for name, age, weeks, _repeat, _note in VACCINE_TEMPLATES}
    age, weeks = seeded["FMD"]
    assert age is not None and weeks is not None
    booster_days = _booster_interval(float(weeks)).days
    # Q6 states one booster interval for every boosted course programme.
    assert {
        _booster_interval(float(boosted)).days
        for name in YOUNG_STOCK_COURSE_PROGRAMMES
        if (boosted := seeded[name][1])
    } == {booster_days}
    window_start, window_end = cohort_window(Q6_ANCHOR)
    assert window_end == Q6_ANCHOR + timedelta(days=COHORT_LEAD_DAYS)
    first_dose = window_end - timedelta(days=booster_days)
    next_anchor = add_months(Q6_ANCHOR, 1)
    late_due = window_end + timedelta(days=1)
    late_entry_due = Q6_ANCHOR + timedelta(days=1)
    case = CourseWindowCase(
        booster_days=booster_days,
        lead_days=COHORT_LEAD_DAYS,
        earliest_booster_days=(Q6_ANCHOR - first_dose).days,
        first_dose=first_dose,
        booster_date=window_end,
        # hfu-08 (register Q2): a booster on a vet's date is never asked
        # before BOOSTER_COUNT_MIN_DAYS after the dose.
        vet_dose=Q6_ANCHOR - timedelta(days=BOOSTER_COUNT_MIN_DAYS),
        vet_dose_too_recent=Q6_ANCHOR - timedelta(days=COHORT_LEAD_DAYS),
        first_dose_age_months=int(age),
        born=add_months(window_end, -int(age)),
        late_due=late_due,
        next_anchor=next_anchor,
        late_days=(next_anchor - late_due).days,
        lead_zero_late_days=(next_anchor - (Q6_ANCHOR + timedelta(days=1))).days,
        lead_zero_first_ask_days=(next_anchor - first_dose).days,
        late_entry_due=late_entry_due,
        late_entry_born=add_months(late_entry_due, -int(age)),
        late_entry_on=Q6_ANCHOR + timedelta(days=4),
        late_entry_days=(next_anchor - late_entry_due).days,
    )
    # The spec's arithmetic: the 25-day interval less the 7-day lead.
    assert case.earliest_booster_days == booster_days - COHORT_LEAD_DAYS
    assert add_months(case.born, case.first_dose_age_months) == window_end
    assert add_months(case.late_entry_born, case.first_dose_age_months) == late_entry_due
    # Inside this month's window, and still inside next month's.
    assert window_start <= late_entry_due <= window_end
    assert cohort_window(next_anchor)[0] <= late_entry_due
    return case


def q6_fields() -> dict[str, str]:
    """Q6's five fields, squashed, keyed by field name."""
    q6 = decision_section(signoff_text(), "Q6")
    fields: dict[str, str] = {}
    for name, following in zip(DECISION_FIELDS, (*DECISION_FIELDS[1:], None), strict=True):
        end = rf"\*\*{following}\.\*\*" if following else r"\Z"
        match = re.search(rf"\*\*{name}\.\*\*(.*?){end}", q6)
        assert match is not None, f"Q6: no {name} field"
        fields[name] = match.group(1).strip()
    return fields


def q6_labelled_options() -> dict[str, str]:
    """Q6's options labelled (i) to (iv), each bullet squashed, in page order."""
    match = re.search(
        r"^### Q6\..*?\*\*Options\.\*\*(.*?)\*\*Deadline\.\*\*", signoff_text(), re.M | re.S
    )
    assert match is not None, "Q6: no Options field"
    options: dict[str, str] = {}
    for bullet in re.split(r"^- ", match.group(1), flags=re.M)[1:]:
        labelled = re.fullmatch(r"\((i|ii|iii|iv)\) (.*)", squash(bullet))
        if labelled is not None:
            assert labelled.group(1) not in options, f"Q6: option ({labelled.group(1)}) twice"
            options[labelled.group(1)] = labelled.group(2)
    return options


def test_q6_states_what_the_course_windows_do_to_dose_timing() -> None:
    """hfu-11. Q6 named COHORT_LEAD_DAYS, COHORT_CATCH_UP_DAYS and
    VALID_DOSE_EARLY_DAYS but not their consequences, so the vet deciding
    dose timing never saw them: (a) a first FMD dose on 13 Nov has its
    booster date on 8 Dec, inside December's window, so the 1 Dec booster
    round asks for it 18 days after the first dose while the schedule page
    shows 8 Dec; the lead also applies to a vet's date; (b) a kid reaching
    3 months on 8 Dec is in the 1 Dec first-dose round, 7 days early; (c) a
    dose due on the 9th waits 23 days for the next month's 1st. The summary
    row and Q6 state them with these dates, the options (i) to (iv) and a
    deadline at the first booster round after the page reaches the vet."""
    case = course_window_case()
    gap, lead = case.earliest_booster_days, case.lead_days
    weeks_late = round(case.late_days / 7)
    anchor = day_month(Q6_ANCHOR)
    month = MONTH_NAMES[Q6_ANCHOR.month - 1]

    summary = summary_cells(signoff_text(), "Q6")[0]
    for phrase in (
        f"a booster as early as {gap} days after the first dose",
        f"first doses up to {lead} days early",
        f"doses due after the {ordinal(case.booster_date.day)} up to about {weeks_late} weeks late",
    ):
        assert phrase in summary, f"Q6 summary row lacks {phrase!r}"

    fields = q6_fields()
    current = fields["Current behaviour"]
    for phrase in (
        f"`COHORT_LEAD_DAYS` in `backend/app/services/young_stock.py` ({lead})",
        f"animals due up to the {ordinal(case.booster_date.day)}",
        f"as early as {gap} days after the first dose: the {case.booster_days}-day booster "
        f"interval less the {lead}-day lead",
        f"A first FMD dose on {day_month(case.first_dose)} {case.first_dose.year} has its "
        f"booster date on {day_month(case.booster_date)}, the last day of {month}'s window",
        f"the {anchor} booster round asks for it on {anchor}, {gap} days after the first dose",
        f"shows the booster due on {day_month(case.booster_date)}",
        f"a dose on {day_month(case.vet_dose)} with the vet's date of "
        f"{day_month(case.booster_date)} is listed on {anchor}, "
        f"{(case.booster_date - Q6_ANCHOR).days} days before the vet's date and "
        f"{(Q6_ANCHOR - case.vet_dose).days} days after the dose",
        # hfu-08: never before day 14 after the dose.
        f"never asked before `BOOSTER_COUNT_MIN_DAYS` ({BOOSTER_COUNT_MIN_DAYS}) after the "
        "first dose",
        f"one on {day_month(case.vet_dose_too_recent)} with the same date waits for "
        f"{MONTH_NAMES[case.next_anchor.month - 1]}'s round",
        f"A first dose comes up to {lead} days before the first-dose age",
        f"A kid reaching {case.first_dose_age_months} months on "
        f"{day_month(case.booster_date)} (born {day_month(case.born)} {case.born.year}) "
        f"is in the {anchor} first-dose round",
        f"up to about {weeks_late} weeks late: one due on {day_month(case.late_due)} is first "
        f"asked on {day_month(case.next_anchor)} {case.next_anchor.year}, "
        f"{case.late_days} days late",
        # signoff-fu-01 (hfu-11 rider): a round keeps the list it was declared
        # with, so an animal entered after it waits for next month's round.
        "An animal registered, or a lone dose recorded, after the month's round was declared "
        "waits for next month's round, up to about a month late",
        "[Young-stock course](domain.md#young-stock-course)",
        f"A kid reaching {case.first_dose_age_months} months on "
        f"{day_month(case.late_entry_due)} and entered on {day_month(case.late_entry_on)}, "
        f"after the {anchor} round, is first asked on {day_month(case.next_anchor)} "
        f"{case.next_anchor.year}, {case.late_entry_days} days late",
    ):
        assert phrase in current, f"Q6 Current behaviour lacks {phrase!r}"

    options = q6_labelled_options()
    assert tuple(options) == Q6_OPTIONS, tuple(options)
    assert options["i"].startswith(f"Keep the {lead}-day lead"), options["i"]
    lead_zero = options["ii"]
    assert lead_zero.startswith("Boosters use lead 0"), lead_zero
    for phrase in (
        f"at least {case.booster_days} days",
        # signoff-fu-01 (hfu-11 rider): a vet's date is the booster date the
        # round reads, so lead 0 bounds only a computed booster.
        f"so, for a dose without a vet's date, the gap is at least {case.booster_days} days "
        "(a vet's date gives the vet's own gap)",
        f"up to about {case.lead_zero_late_days} days late: a booster date of "
        f"{day_month(Q6_ANCHOR + timedelta(days=1))} is asked on "
        f"{day_month(case.next_anchor)} {case.next_anchor.year}",
        f"the {day_month(case.first_dose)} dose is boosted from "
        f"{day_month(case.next_anchor)}, {case.lead_zero_first_ask_days} days after it",
    ):
        assert phrase in lead_zero, f"Q6 option (ii) lacks {phrase!r}"
    assert options["iii"].startswith("A second, mid-month booster round"), options["iii"]
    assert options["iv"].startswith("A minimum booster gap in days that the vet sets"), options[
        "iv"
    ]

    assert fields["Deadline"].startswith(DEPLOYMENT_DAY), fields["Deadline"]
    # The booster lead matters from the first booster round the vet can still change.
    assert (
        "the first monthly booster round after this page reaches the vet" in (fields["Deadline"])
    ), fields["Deadline"]
    assert fields["Who decides"] == "The farm vet.", fields["Who decides"]
    # signoff-answers: decided on 18 December 2026; hfu-08 builds the windows.
    assert fields["Answer"].startswith(f"{DECIDED}: "), fields["Answer"]
    assert "hfu-08" in fields["Answer"], fields["Answer"]


async def test_q6_worked_dates_are_what_the_sweep_and_the_schedule_page_do(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q6's worked dates through the real cadence sweep on 1 December 2026
    and 1 January 2027, and the schedule page.

    December's FMD booster round lists the kid first dosed on 10 Nov
    (booster date 8 Dec) on 1 Dec, 21 days after that dose, while its
    schedule page shows the booster due on 8 Dec; it also lists the dose of
    17 Nov carrying the vet's date of 8 Dec, 14 days after it, but not the
    dose of 24 Nov with the same date: since hfu-08 a booster on a vet's
    date is never asked before day 14 (register Q2), so January's round
    lists that one. A dose a day later than the first (booster 9 Dec) is
    first asked by January's round, 23 days late.
    December's 3-month round lists the kid reaching 3 months on 8 Dec, 7
    days early, and January's the one reaching it on 9 Dec. A second FMD dose
    given on 1 Dec completes the course: the schedule moves to the 6-month
    repeat.

    signoff-fu-01: each round asks (no coverage row for the listed kids on
    its day), and a kid reaching 3 months on 2 Dec but entered on 5 Dec,
    after December's round was declared, waits for January's, 30 days
    late."""
    case = course_window_case()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, Q6_ANCHOR)
    # Kids old enough that each recorded dose below is a valid course dose.
    primed_born = add_months(Q6_ANCHOR, -(case.first_dose_age_months + 1))
    early = await kid_with_lone_fmd_dose(
        client, headers, "Q6-EARLY", born=primed_born, dosed=case.first_dose, vet_next_due=None
    )
    next_day = case.first_dose + timedelta(days=1)
    assert next_day + timedelta(days=case.booster_days) == case.late_due
    late = await kid_with_lone_fmd_dose(
        client, headers, "Q6-LATE", born=primed_born, dosed=next_day, vet_next_due=None
    )
    vet = await kid_with_lone_fmd_dose(
        client,
        headers,
        "Q6-VET",
        born=primed_born,
        dosed=case.vet_dose,
        vet_next_due=case.booster_date,
    )
    # hfu-08: the same vet's date on a dose under 14 days before the 1st.
    vet_recent = await kid_with_lone_fmd_dose(
        client,
        headers,
        "Q6-VET-RECENT",
        born=primed_born,
        dosed=case.vet_dose_too_recent,
        vet_next_due=case.booster_date,
    )
    at_age = json_int((await make_kid(client, headers, "Q6-AT-AGE", sex="M", born=case.born))["id"])
    day_after = case.born + timedelta(days=1)
    after = json_int((await make_kid(client, headers, "Q6-AFTER", sex="M", born=day_after))["id"])
    await age_animal_introduction(farm_id, Q6_ANCHOR)

    async def et_course(animal_id: int, born: date) -> None:
        """herd-round-deferrals-and-spacing re-baseline: the kid's ET course
        (2 months and 28 days later) is on record, so no kids' ET round asks
        its ET while a 4-month round asks its FMD: the one deferral rule
        holds FMD 7 days after an ET ask (register CAL-FMD)."""
        await seed_dose(farm_id, animal_id, ET, born + timedelta(days=60))
        await seed_dose(farm_id, animal_id, ET, born + timedelta(days=88))

    await et_course(at_age, case.born)
    await et_course(after, day_after)

    def first_dose_round(tasks: list[Task], month: str) -> Task:
        (round_,) = [
            task
            for task in tasks
            if components_of(task) == ["FMD", "PPR", "Goat Pox"]
            and task.title_args.get("month") == month
        ]
        return round_

    async def fmd_schedule(animal_id: int) -> tuple[date, date]:
        """(booster due, next due) of FMD on the animal's schedule page."""
        async with get_sessionmaker()() as db:
            animal = await db.get(Animal, animal_id)
            assert animal is not None
            (row,) = [
                row
                for row in await vaccination_schedule_for_animal(db, animal)
                if row["template"].name == "FMD"
            ]
        booster_due: date = row["booster_due"]
        next_due: date = row["next_due"]
        return booster_due, next_due

    async def fmd_coverage(task_id: int, animal_ids: list[int]) -> list[int]:
        """The animals ``task_id`` already counts as given FMD."""
        async with get_sessionmaker()() as db:
            return list(
                (
                    await db.execute(
                        select(HealthRoundCoverage.animal_id).where(
                            HealthRoundCoverage.task_id == task_id,
                            HealthRoundCoverage.animal_id.in_(animal_ids),
                            HealthRoundCoverage.component == "FMD",
                        )
                    )
                ).scalars()
            )

    freeze_business_date(monkeypatch, Q6_ANCHOR)
    await run_ensure(farm_id)
    december = await fmd_booster_round(farm_id, MONTH_NAMES[Q6_ANCHOR.month - 1], Q6_ANCHOR.year)
    assert december is not None and december.due_date == Q6_ANCHOR
    assert await round_target_ids(december.id) == sorted([early, vet])
    # signoff-fu-01 (hfu-11 rider): listed and still asked, not pre-credited
    # with the first dose, so the round really asks for the booster that day.
    assert await fmd_coverage(december.id, [early, vet]) == []
    assert (december.due_date - case.first_dose).days == case.earliest_booster_days
    assert (december.due_date - case.vet_dose).days == BOOSTER_COUNT_MIN_DAYS
    assert await fmd_schedule(early) == (case.booster_date, case.booster_date)
    # Given on the round's day, 18 days after the first dose, that dose is the
    # booster: the course is complete and the schedule moves to the repeat.
    await seed_dose(farm_id, early, "FMD", Q6_ANCHOR)
    fmd_repeat_months = {name: repeat for name, _a, _b, repeat, _n in VACCINE_TEMPLATES}["FMD"]
    assert fmd_repeat_months is not None
    assert await fmd_schedule(early) == (
        case.booster_date,
        add_months(Q6_ANCHOR, fmd_repeat_months),
    )
    december_first = first_dose_round(
        await herd_rounds(farm_id, FIRST_DOSE), MONTH_NAMES[Q6_ANCHOR.month - 1]
    )
    assert december_first.due_date == Q6_ANCHOR
    assert await round_target_ids(december_first.id) == [at_age]
    reaches_age = add_months(case.born, case.first_dose_age_months)
    assert (reaches_age - december_first.due_date).days == case.lead_days

    # signoff-fu-01 (hfu-11 rider): a kid due on 2 Dec entered on 5 Dec,
    # after the 1 Dec round was declared, is not added to it by a later sweep
    # that month, and no second December round is declared for it.
    freeze_business_date(monkeypatch, case.late_entry_on)
    entered = json_int(
        (await make_kid(client, headers, "Q6-ENTERED", sex="M", born=case.late_entry_born))["id"]
    )
    await et_course(entered, case.late_entry_born)
    await run_ensure(farm_id)
    december_rounds = [
        task
        for task in await herd_rounds(farm_id, FIRST_DOSE)
        if components_of(task) == ["FMD", "PPR", "Goat Pox"]
        and task.title_args.get("month") == MONTH_NAMES[Q6_ANCHOR.month - 1]
    ]
    assert [task.id for task in december_rounds] == [december_first.id]
    assert await round_target_ids(december_first.id) == [at_age]

    freeze_business_date(monkeypatch, case.next_anchor)
    await run_ensure(farm_id)
    next_month = MONTH_NAMES[case.next_anchor.month - 1]
    january = await fmd_booster_round(farm_id, next_month, case.next_anchor.year)
    assert january is not None and january.due_date == case.next_anchor
    # The first-dose and vet-dated kids stay with December's open round; the
    # vet-dated dose under 14 days before 1 December is January's (hfu-08).
    assert await round_target_ids(january.id) == sorted([late, vet_recent])
    assert await fmd_coverage(january.id, [late, vet_recent]) == []
    assert (january.due_date - case.late_due).days == case.late_days
    january_first = first_dose_round(await herd_rounds(farm_id, FIRST_DOSE), next_month)
    assert await round_target_ids(january_first.id) == sorted([after, entered])
    assert (january_first.due_date - (reaches_age + timedelta(days=1))).days == case.late_days
    assert (january_first.due_date - case.late_entry_due).days == case.late_entry_days


HEALTH_PAGE = REPO_ROOT / "frontend" / "src" / "app" / "(app)" / "health" / "page.tsx"
# How Q6 names the seeded programmes whose next-due threshold is the booster
# interval less the lead.
# health-07 (register Q3): Goat Pox has no booster interval.
PROGRAMME_LABELS = {
    "FMD": "FMD",
    "Enterotoxaemia (ET)": "ET",
    "Haemorrhagic Septicaemia (HS)": "HS",
}


def test_q6_states_the_vet_next_due_confirmation_threshold() -> None:
    """signoff-fu-01 (hfu-16 rider). The record route refuses a vaccine or
    deworming next-due date closer to its dose than next_due_short_gap_days
    unless next_due_short_acknowledged: the booster interval less
    COHORT_LEAD_DAYS (18 days as seeded, for every programme with a booster
    interval, HS included although no round boosts it), never less than
    NEXT_DUE_SHORT_GAP_FLOOR_DAYS, which a programme with no booster interval
    takes. The health page keeps a twin of the floor for a programme list
    without the server's figure. Q6 states both, and that the threshold
    follows the booster lead it asks about."""
    seeded = {name: weeks for name, _age, weeks, _repeat, _note in VACCINE_TEMPLATES}
    thresholds = {name: next_due_short_gap_days(weeks) for name, weeks in seeded.items()}
    above_floor = {
        name for name, days in thresholds.items() if days != NEXT_DUE_SHORT_GAP_FLOOR_DAYS
    }
    assert above_floor == PROGRAMME_LABELS.keys(), above_floor
    (gap,) = {thresholds[name] for name in above_floor}
    booster_days = course_window_case().booster_days
    assert gap == booster_days - COHORT_LEAD_DAYS > NEXT_DUE_SHORT_GAP_FLOOR_DAYS
    for name in ("PPR", "Goat Pox", "CCPP", "Deworming", "ET + TT pre-kidding"):
        assert seeded[name] is None, name
        assert thresholds[name] == NEXT_DUE_SHORT_GAP_FLOOR_DAYS, name
    twin = re.search(
        r"^const NEXT_DUE_SHORT_GAP_FLOOR_DAYS = (\d+);$",
        HEALTH_PAGE.read_text(encoding="utf-8"),
        re.M,
    )
    assert twin is not None, "health/page.tsx lost its NEXT_DUE_SHORT_GAP_FLOOR_DAYS twin"
    assert int(twin.group(1)) == NEXT_DUE_SHORT_GAP_FLOOR_DAYS

    current = q6_fields()["Current behaviour"]
    *first_labels, last_label = PROGRAMME_LABELS.values()
    labels = f"{', '.join(first_labels)} and {last_label}"
    for phrase in (
        "`next_due_short_gap_days` in `backend/app/services/young_stock.py`",
        f"fewer days after the dose than the programme's booster interval less "
        f"`COHORT_LEAD_DAYS` ({gap} days for {labels} as seeded",
        "`next_due_short_acknowledged`",
        "A programme with no booster interval (PPR, Goat Pox, CCPP, deworming and the "
        f"pre-kidding ET + TT, as seeded) takes `NEXT_DUE_SHORT_GAP_FLOOR_DAYS` "
        f"({NEXT_DUE_SHORT_GAP_FLOOR_DAYS}), which is also the least the threshold ever is",
        "`NEXT_DUE_SHORT_GAP_FLOOR_DAYS` in `frontend/src/app/(app)/health/page.tsx`",
        "so it follows the booster lead the vet chooses below",
    ):
        assert phrase in current, f"Q6 Current behaviour lacks {phrase!r}"


# ---------------------------------------------------------------------------
# hfu-18: Q4's deadline, the ration decisions Q11-Q13 and the riders
# ---------------------------------------------------------------------------
ET = "Enterotoxaemia (ET)"
BUCKET_CODES = frozenset(bucket.value for bucket in Bucket)
RECIPE_LINES: dict[str, list[tuple[str, Decimal]]] = {
    code: [(ingredient, Decimal(str(kg))) for ingredient, kg, _category in lines]
    for code, _name, _description, lines in FEED_RECIPES
}
NUMBER_WORDS = {number: word for word, number in COUNT_WORDS.items()}
# Q4's booster example: a doe due to kid on 20 December 2026 whose only ET
# dose is a camp dose on 1 November, and December 2026's ET booster round.
Q4_KIDDING = date(2026, 12, 20)
Q4_ET_DOSE = date(2026, 11, 1)
Q4_ROUND = date(2026, 12, 1)
Q4_DEADLINE = (
    "The day the release is deployed (its first sweep): the monthly ET booster round lists a "
    "doe whose only ET dose is recent (a camp dose, or her quarantine day-20 ET + TT, "
    "recorded as ET) even after her pre-kidding doses; 1 May 2027 (ET + HS), then "
    "1 June 2027"
)
GO_LIVE_LINK = "(field-workflows.md#going-live-with-health-records)"


def decision_fields(decision: str) -> dict[str, str]:
    """A decision's five fields, squashed, keyed by field name."""
    section = decision_section(signoff_text(), decision)
    fields: dict[str, str] = {}
    for name, following in zip(DECISION_FIELDS, (*DECISION_FIELDS[1:], None), strict=True):
        end = rf"\*\*{following}\.\*\*" if following else r"\Z"
        match = re.search(rf"\*\*{name}\.\*\*(.*?){end}", section)
        assert match is not None, f"{decision}: no {name} field"
        fields[name] = match.group(1).strip()
    return fields


def test_q4_is_due_from_the_deployment_day_and_states_the_booster_rounds_example() -> None:
    """hfu-18 D1 (review r1 #4, r3 #19). Q4 was dated 1 May 2027 (the ET +
    HS round), then 1 June 2027. But _booster_due lists every round-eligible
    animal with exactly one valid ET-template dose whose booster date is in
    the month's window, pregnant does included (round_eligibility_clause has
    no pregnancy rule), and the pre-kidding doses are another template. So
    from the first sweep after deployment the monthly ET booster round asks
    a doe whose only ET dose is recent for a booster after her pre-kidding
    doses: ET on 1 Nov, pre-kidding on 10 and 25 Nov, the 1 Dec 2026 round
    lists her, four ET-containing doses in 30 days, 19 days before kidding.
    Every date below is derived from the code (the end-to-end run is in
    test_hfu_01_independent.py)."""
    text = signoff_text()
    assert summary_cells(text, "Q4")[1] == Q4_DEADLINE
    fields = decision_fields("Q4")
    assert fields["Deadline"].startswith(Q4_DEADLINE), fields["Deadline"]

    # "her quarantine day-20 ET + TT, recorded as ET"
    day_20 = [
        template_names_for_task(title, category.value)
        for offset, category, _key, title in _QUARANTINE_PROTOCOL
        if offset == 20 and category == TaskCategory.VACCINE
    ]
    assert day_20 == [(ET,)], day_20

    # The pre-kidding offsets are the checked table's (compared with a
    # confirmed pregnancy above); the booster date is ET's seeded interval.
    offsets = sorted((int(row[2]) for row in checked_rows("pre-kidding")), reverse=True)
    pre_kidding = [Q4_KIDDING - timedelta(days=days) for days in offsets]
    weeks = {name: weeks for name, _age, weeks, _repeat, _note in VACCINE_TEMPLATES}[ET]
    assert weeks is not None
    booster = Q4_ET_DOSE + _booster_interval(float(weeks))
    window_start, window_end = cohort_window(Q4_ROUND)
    assert window_start <= booster <= window_end, booster
    assert all(Q4_ET_DOSE < day < Q4_ROUND for day in pre_kidding), pre_kidding
    assert len({day.month for day in pre_kidding}) == 1
    doses = 1 + len(pre_kidding) + 1

    current = fields["Current behaviour"]
    for phrase in (
        "`_booster_due` in `backend/app/services/young_stock.py`",
        "`round_eligibility_clause` in `backend/app/services/health_rounds.py` has no "
        "pregnancy rule",
        f"a doe due to kid on {day_month(Q4_KIDDING)} {Q4_KIDDING.year} whose only ET dose "
        f"is a camp dose on {day_month(Q4_ET_DOSE)}",
        "gets her pre-kidding doses on "
        + " and ".join(str(day.day) for day in pre_kidding[:-1])
        + f" and {day_month(pre_kidding[-1])}",
        # hfu-08: the pre-kidding doses count as ET, so they complete her
        # course, and the round leaves out a doe in her quiet period.
        f"the {day_month(Q4_ROUND)} {Q4_ROUND.year} ET booster round does not list her",
        "Before hfu-08 that round listed her: "
        f"{NUMBER_WORDS[doses]} ET-containing doses in {(Q4_ROUND - Q4_ET_DOSE).days} days",
        f"the last {(Q4_KIDDING - Q4_ROUND).days} days before kidding",
        f"her quiet period starts on {day_month(Q4_KIDDING - timedelta(days=13))}",
    ):
        assert phrase in current, f"Q4 Current behaviour lacks {phrase!r}"


def test_the_intro_counts_the_checked_tables() -> None:
    """hfu-18 added the Ca:P and intake tables; the intro's count follows."""
    text = signoff_text()
    names = re.findall(r"<!-- checked:([\w-]+) -->", text)
    assert len(names) == len(set(names)), names
    assert {"ca-p", "intake"} <= set(names)
    intro = squash(text.split("\n## ", 1)[0])
    match = re.search(r"The values in the (\w+) checked tables", intro)
    assert match is not None, intro
    assert COUNT_WORDS[match.group(1)] == len(names), (match.group(1), names)


def buckets_fed_each_recipe() -> dict[str, frozenset[str]]:
    """Every bucket recipe_for_context feeds each recipe to, over the days in
    the bucket, a male kid's age either side of day 90, an unknown age, a
    kid still with its dam and (breeding-01) a doe late in pregnancy or
    nursing in quarantine."""
    reference = date(2027, 1, 1)
    fed: dict[str, set[str]] = {}
    ages = (None, GOAT_PROFILE.weaning_days + 1, 90, 91, 400)
    for bucket in Bucket:
        for bucket_days in range(0, 40):
            for age_days in ages:
                born = None if age_days is None else reference - timedelta(days=age_days)
                for dependent in (False, True):
                    for late_or_nursing in (False, True):
                        recipe = recipe_for_context(
                            bucket.value,
                            born,
                            reference,
                            bucket_days,
                            is_dependent_kid=dependent,
                            late_pregnant_or_nursing=late_or_nursing,
                        )
                        fed.setdefault(recipe, set()).add(bucket.value)
    return {recipe: frozenset(buckets) for recipe, buckets in fed.items()}


def named_buckets(text: str) -> list[str]:
    """The bucket codes ``text`` names, in order."""
    return [word for word in re.findall(r"\b[A-Z][A-Z_]*[A-Z]\b", text) if word in BUCKET_CODES]


def ca_p(lines: list[tuple[str, Decimal]]) -> Decimal:
    minerals = recipe_minerals(lines)
    assert minerals is not None
    return minerals.ca_p_ratio


def page_ca_p(ratio: Decimal) -> str:
    """Ca:P as the recipes page shows it: two decimals, never rounded up."""
    return str(ratio.quantize(Decimal("0.01"), rounding=ROUND_DOWN))


def about_ca_p(ratio: Decimal) -> str:
    """Ca:P as the page's prose rounds it: two decimals, half up."""
    return str(ratio.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def limestone_kg(code: str) -> Decimal:
    return sum(
        (kg for ingredient, kg in RECIPE_LINES[code] if ingredient == LIMESTONE_INGREDIENT),
        Decimal(0),
    )


def with_limestone(code: str, kg: Decimal) -> Decimal:
    """Book-value Ca:P of a seeded recipe carrying ``kg`` of limestone per
    100 kg as fed, the change taken from its crushed maize."""
    change = kg - limestone_kg(code)
    lines = [
        (ingredient, quantity - change if ingredient == "Crushed maize" else quantity)
        for ingredient, quantity in RECIPE_LINES[code]
        if ingredient != LIMESTONE_INGREDIENT
    ]
    return ca_p([*lines, (LIMESTONE_INGREDIENT, kg)])


def least_limestone(code: str, floor: Decimal) -> Decimal:
    """The least limestone, in 0.1 kg steps per 100 kg as fed, for ``floor``."""
    kg = Decimal(0)
    while with_limestone(code, kg) < floor:
        kg += Decimal("0.1")
        assert kg <= 5, code
    return kg


def test_stated_ca_p_values_equal_the_seeded_recipes() -> None:
    """hfu-18 (Q11, Q12). Every seeded recipe's book-value Ca:P as the
    recipes page shows it, its floor in RECIPE_MIN_CA_P, its limestone and
    the buckets the plan feeds it to."""
    rows = checked_rows("ca-p")
    stated = {row[0]: row[1:] for row in rows}
    assert len(stated) == len(rows), "a recipe is listed twice"
    assert stated.keys() == RECIPE_LINES.keys(), stated.keys() ^ RECIPE_LINES.keys()
    fed = buckets_fed_each_recipe()
    for code, (ratio, floor, limestone, fed_to) in stated.items():
        assert ratio == page_ca_p(ca_p(RECIPE_LINES[code])), code
        assert (None if floor == "none" else Decimal(floor)) == RECIPE_MIN_CA_P.get(code), code
        expected_limestone = limestone_kg(code) or None
        assert (None if limestone == "none" else Decimal(limestone)) == expected_limestone, code
        assert frozenset(named_buckets(fed_to)) == fed[code], (code, fed_to)


def test_q11_states_the_maintenance_rations_ca_p_and_who_eats_it_bucks_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """hfu-18 D2. MAINTENANCE_75_25 has no limestone and no floor (Ca:P
    about 1.2:1), and it is the BREEDING ration: the bucks, intact males,
    eat it every day with their supplement, and QUARANTINE (from day 3),
    PREGNANCY_EARLY and RESTING (before the flush) are fed it too."""
    code = "MAINTENANCE_75_25"
    assert code not in RECIPE_MIN_CA_P
    assert limestone_kg(code) == 0
    fields = decision_fields("Q11")
    current = fields["Current behaviour"]
    ratio = ca_p(RECIPE_LINES[code])
    assert f"about {ratio.quantize(Decimal('0.1'))}:1" in current, current
    assert f"the recipes page shows {page_ca_p(ratio)}" in current, current
    # "about 2.3:1 with a high-calcium Ca 32 / P 6 mix" (the feed_rules comment).
    mix = INGREDIENT_BOOK_VALUES[MINERAL_MIX_INGREDIENT]
    monkeypatch.setitem(
        INGREDIENT_BOOK_VALUES,
        MINERAL_MIX_INGREDIENT,
        IngredientBookValues(mix.dm_pct, Decimal("32"), Decimal("6"), mix.cp_pct),
    )
    high_calcium = ca_p(RECIPE_LINES[code]).quantize(Decimal("0.1"))
    monkeypatch.undo()
    assert f"about {high_calcium}:1 with a high-calcium Ca 32 / P 6 mix" in current, current
    assert "`RECIPE_MIN_CA_P` in `backend/app/models/feed_rules.py`" in current
    assert f"{MIN_CA_P_MALE_RATION}:1 for the male finisher" in current
    assert f"{MIN_CA_P_RATION}:1 for the rest" in current
    # The buckets, the bucks first.
    named = named_buckets(current)
    assert named[0] == Bucket.BREEDING.value, named
    assert set(named) >= buckets_fed_each_recipe()[code], named
    breeding_kg = Decimal(str(GOAT_BUCKET_KG_PER_HEAD[Bucket.BREEDING.value]))
    supplement = Decimal(str(BUCK_BREEDING_SUPPLEMENT_KG))
    assert (
        f"BREEDING: the bucks, intact males that live there for their whole working life, "
        f"eat it and nothing else: {breeding_kg:.2f} kg a head unweighed plus the "
        f"{BUCK_BREEDING_SUPPLEMENT_KG:g} kg breeding-season supplement of the same ration "
        f"({breeding_kg + supplement:.2f} kg)"
    ) in current, current

    options = fields["Options"]
    to_does = least_limestone(code, MIN_CA_P_RATION)
    to_bucks = least_limestone(code, MIN_CA_P_MALE_RATION)
    assert (
        f"{to_does} kg of limestone per 100 kg as fed, in place of the same weight of crushed "
        f"maize, brings it to about {about_ca_p(with_limestone(code, to_does))}:1, and "
        f"{to_bucks} kg to about {about_ca_p(with_limestone(code, to_bucks))}:1"
    ) in options, options
    for phrase in (
        f"at least {MIN_CA_P_RATION}:1",
        f"{MIN_CA_P_MALE_RATION}:1 because the bucks eat it",
        "Give the bucks their own ration",
        "Keep it",
    ):
        assert phrase in options, f"Q11 Options lack {phrase!r}"


def test_q12_states_the_male_grower_rations_ca_p_against_the_male_floor() -> None:
    """hfu-18 D2. Intact male kids eat LACTATING_60_40 from weaning to day
    90, about 1.8:1, above its 1.5 floor but below the 2.0:1 the code asks of
    a ration fed to intact males (only the finisher, at 2.2:1, is held to
    it). decision-7-extras: the scan starts at the weaning day itself (the
    rule is age <= 90, so an early-weaned kid too), and a male over 90 days
    moved into MALE_KIDS eats it for his first MALE_KIDS_STEP_UP_DAYS days."""
    code = "LACTATING_60_40"
    reference = date(2027, 1, 1)
    male_kids = Bucket.MALE_KIDS.value
    weaning = GOAT_PROFILE.weaning_days
    on_lactating = [
        age
        for age in range(weaning, 200)
        if recipe_for_context(male_kids, reference - timedelta(days=age), reference, 30) == code
    ]
    last = max(on_lactating)
    assert on_lactating == list(range(weaning, last + 1)), on_lactating
    finisher = recipe_for_context(male_kids, reference - timedelta(days=last + 1), reference, 30)
    assert RECIPE_MIN_CA_P[finisher] == MIN_CA_P_MALE_RATION
    ratio = ca_p(RECIPE_LINES[code])
    assert MIN_CA_P_RATION <= ratio < MIN_CA_P_MALE_RATION
    assert RECIPE_MIN_CA_P[code] == MIN_CA_P_RATION
    finisher_ratio = ca_p(RECIPE_LINES[finisher]).quantize(Decimal("0.1"))
    # A stepped-up male: 8 months old, moved in, on 60:40 for his first days.
    bought = add_months(reference, -8)
    for days_in_pen in range(MALE_KIDS_STEP_UP_DAYS):
        assert recipe_for_context(male_kids, bought, reference, days_in_pen) == code
    assert recipe_for_context(male_kids, bought, reference, MALE_KIDS_STEP_UP_DAYS) == finisher

    name = re.sub(r"^\[[^\]]+\]\([^)]*\)\s*", "", summary_cells(signoff_text(), "Q12")[0])
    from_weaning = f"from weaning (day {weaning}, or earlier for an early-weaned kid) to day {last}"
    assert name.startswith(f"Male kids {from_weaning}"), name
    assert f"a moved-in male's first {MALE_KIDS_STEP_UP_DAYS} days" in name, name
    fields = decision_fields("Q12")
    current = fields["Current behaviour"]
    for phrase in (
        from_weaning,
        f"{finisher} from day {last + 1}",
        f"also eats it for his first {MALE_KIDS_STEP_UP_DAYS} days there (Q16)",
        f"the finisher is {finisher_ratio}:1 (floor {MIN_CA_P_MALE_RATION}:1)",
        "FOUNDATION (released females)",
        f"about {ratio.quantize(Decimal('0.1'))}:1 (the recipes page shows {page_ca_p(ratio)})",
        f"its own floor of {MIN_CA_P_RATION}:1",
        f"the {MIN_CA_P_MALE_RATION}:1 the code asks of a ration fed to intact males",
        "`MIN_CA_P_MALE_RATION` in `backend/app/models/feed_rules.py`",
    ):
        assert phrase in current, f"Q12 Current behaviour lacks {phrase!r}"
    assert set(named_buckets(current)) >= buckets_fed_each_recipe()[code], current

    assert "males among them" not in current, current
    rows = {row[0]: row[4] for row in checked_rows("ca-p")}
    assert f"MALE_KIDS {from_weaning}" in rows[code], rows[code]

    options = fields["Options"]
    raised = least_limestone(code, MIN_CA_P_MALE_RATION)
    assert (
        f"raising its limestone from {limestone_kg(code)} to {raised} kg per 100 kg as fed, in "
        f"place of crushed maize, brings it to about {about_ca_p(with_limestone(code, raised))}:1"
    ) in options, options
    assert f"before the finisher's {finisher_ratio}:1 (floor {MIN_CA_P_MALE_RATION}:1)" in options
    # signoff-fu-01 (hfu-18 rider): the raised ration also reaches the does
    # late in pregnancy, so the option names the trade-off.
    assert (
        "the late-pregnant and nursing does included (weigh the higher pre-kidding calcium "
        "against the risk of milk fever around kidding)"
    ) in options, options


def _concentrate_share(code: str) -> Decimal:
    """kg of concentrate per kg of a seeded recipe as fed."""
    (lines,) = [lines for recipe, _name, _description, lines in FEED_RECIPES if recipe == code]
    total = sum((Decimal(str(kg)) for _ingredient, kg, _category in lines), Decimal(0))
    concentrate = sum(
        (Decimal(str(kg)) for _ingredient, kg, category in lines if category == "CONCENTRATE"),
        Decimal(0),
    )
    return concentrate / total


def _concentrate_kg(weight_kg: int, bucket: str, recipe: str) -> str:
    """kg of concentrate a head from the dry matter (weight x the bucket's
    intake / the recipe's dry matter, before the plan's 0.05 kg grid)."""
    dry_matter = Decimal(weight_kg) * Decimal(str(BUCKET_DMI_PCT_BW[bucket])) / 100
    as_fed = dry_matter / SEEDED_RECIPE_DM_FRACTION[recipe]
    return str((as_fed * _concentrate_share(recipe)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def test_q16_states_the_bought_males_step_up_and_its_questions() -> None:
    """decision-7-extras (UI decision 7). A male over 90 days old moved into
    MALE_KIDS eats LACTATING_60_40 for MALE_KIDS_STEP_UP_DAYS days, then the
    finisher. The page's concentrate figures for a 25 kg male are the code's
    intake and dry-matter tables over the seeded recipes."""
    reference = date(2027, 1, 1)
    bought = add_months(reference, -8)
    male_kids = Bucket.MALE_KIDS.value
    assert MALE_KIDS_STEP_UP_DAYS == 14
    assert recipe_for_context(male_kids, bought, reference, 13) == "LACTATING_60_40"
    assert recipe_for_context(male_kids, bought, reference, 14) == "FATTENING_50_50"
    assert recipe_for_context(male_kids, bought, reference, 0, moved_in=False) == (
        "FATTENING_50_50"
    )
    quarantine = _concentrate_kg(25, Bucket.QUARANTINE.value, "MAINTENANCE_75_25")
    step_up = _concentrate_kg(25, male_kids, "LACTATING_60_40")
    finisher = _concentrate_kg(25, male_kids, "FATTENING_50_50")
    foundation = _concentrate_kg(25, Bucket.FOUNDATION.value, "LACTATING_60_40")
    assert (quarantine, step_up, finisher, foundation) == ("0.31", "0.53", "0.62", "0.53")

    fields = decision_fields("Q16")
    current = fields["Current behaviour"]
    for phrase in (
        "`MALE_KIDS_STEP_UP_DAYS` and `male_kids_step_up` in `backend/app/models/feed_rules.py`",
        "`quarantine_release_bucket` in `backend/app/models/helpers.py`",
        f"eats LACTATING_60_40 for his first {MALE_KIDS_STEP_UP_DAYS} days there",
        f"about {quarantine} kg a head (the quarantine 75:25 at "
        f"{BUCKET_DMI_PCT_BW[Bucket.QUARANTINE.value]}% dry-matter intake)",
        f"about {step_up} kg (60:40 at {BUCKET_DMI_PCT_BW[male_kids]}%) on release day",
        f"about {finisher} kg (50:50 at {BUCKET_DMI_PCT_BW[male_kids]}%) on his "
        f"{MALE_KIDS_STEP_UP_DAYS + 1}th day",
        "segment STEP_UP",
        "is on the finisher from his first day",
        "Weigh each male at release",
    ):
        assert phrase in current, f"Q16 Current behaviour lacks {phrase!r}"
    options = fields["Options"]
    for phrase in (
        f"(a) Is {MALE_KIDS_STEP_UP_DAYS} days right",
        "Gradual ration step-ups, held until the ET course is complete",
        "(b) A male kept for breeding eats the finisher, with ammonium chloride",
        f"(c) A female released to Foundation goes from 75:25 at 3.0% to 60:40 at 3.5% "
        f"overnight, about {quarantine} to {foundation} kg of concentrate for a 25 kg doe",
    ):
        assert phrase in options, f"Q16 Options lack {phrase!r}"
    assert fields["Deadline"].startswith("The next male batch's release")
    assert "the next female batch's release" in fields["Deadline"]
    assert fields["Who decides"].startswith("The farm vet, with a nutritionist")
    # signoff-answers: decided on 18 December 2026.
    assert fields["Answer"].startswith(f"{DECIDED}: ")
    cells = summary_cells(signoff_text(), "Q16")
    assert cells[2] == "Vet, nutritionist", cells
    assert cells[3].startswith(f"{DECIDED}: "), cells


async def test_stated_intake_values_equal_the_code() -> None:
    """hfu-18 D2 (Q13). BUCKET_DMI_PCT_BW and BUCKET_REFERENCE_WEIGHT_KG
    ("Values await nutritionist sign-off") set every automatic feed amount:
    a weighed line's dry matter is its mean weight x the intake %, and an
    unweighed line's seeded default is the reference weight x the intake %
    as fed of the bucket's primary recipe. The table states both, and the
    default each gives (the seeded bucket definitions hold it)."""
    rows = checked_rows("intake")
    stated = {row[0]: row[1:] for row in rows}
    assert len(stated) == len(rows), "a bucket is listed twice"
    assert stated.keys() == BUCKET_DMI_PCT_BW.keys() == BUCKET_REFERENCE_WEIGHT_KG.keys()
    async with get_sessionmaker()() as db:
        defined: dict[str, float] = {
            row.code: row.daily_kg_per_head
            for row in (
                await db.execute(select(BucketDefinition.code, BucketDefinition.daily_kg_per_head))
            ).all()
        }
    for bucket, (dmi, weight, recipe, dry_matter, default) in stated.items():
        assert Decimal(dmi) == Decimal(str(BUCKET_DMI_PCT_BW[bucket])), bucket
        assert Decimal(weight) == Decimal(str(BUCKET_REFERENCE_WEIGHT_KG[bucket])), bucket
        assert recipe == BUCKET_PRIMARY_RECIPE[bucket], bucket
        assert Decimal(dry_matter) == Decimal(weight) * Decimal(dmi) / 100, bucket
        assert float(default) == GOAT_BUCKET_KG_PER_HEAD[bucket] == defined[bucket], bucket
        sized = dm_scaled_as_fed_kg(
            float(weight), float(dmi), SEEDED_RECIPE_DM_FRACTION[recipe], float(default)
        )
        assert sized == float(default), (bucket, sized)

    fields = decision_fields("Q13")
    for phrase in (
        "`BUCKET_DMI_PCT_BW` in `backend/app/models/feed_rules.py`",
        "`BUCKET_REFERENCE_WEIGHT_KG` in `backend/app/models/feed_rules.py`",
        "`dm_scaled_as_fed_kg` in `backend/app/models/feed_rules.py`",
        "clamped to 0.5–2× the seeded default",
    ):
        assert phrase in fields["Current behaviour"], f"Q13 lacks {phrase!r}"
    # signoff-fu-01 (hfu-18 rider): the tables size every ration of a weaned
    # animal (MALE_KIDS and FEMALE_KIDS are in them), not the creep ramp, and
    # not the bucks' supplement.
    assert stated.keys() >= {Bucket.MALE_KIDS.value, Bucket.FEMALE_KIDS.value}
    assert fields["Current behaviour"].startswith(
        "Every automatic ration of a weaned animal, adults and growers alike (not the kids' "
        "creep ramp; the bucks' supplement is added on top), comes from two tables"
    ), fields["Current behaviour"]
    assert "Every automatic feed amount" not in fields["Current behaviour"]


def test_q11_to_q13_are_ration_decisions_on_the_summary_table() -> None:
    """hfu-18 D2: domain.md sends the reader to this page for the clinical and
    ration decisions; the three the code marks as awaiting sign-off are on it.
    signoff-answers: all three were decided on 18 December 2026, and domain.md
    says the decisions are settled (was: "The open clinical and ration
    decisions ... are listed in")."""
    text = signoff_text()
    expected = {
        "Q11": ("No date: the daily ration", "Vet", "The farm vet"),
        "Q12": ("No date: the daily ration", "Vet", "The farm vet"),
        # signoff-fu-01 (hfu-18 rider): Q13's "Who decides" names the owner too.
        "Q13": ("No date: every automatic ration", "Nutritionist, owner", "A nutritionist"),
    }
    for decision, (first_affected, who, decides) in expected.items():
        cells = summary_cells(text, decision)
        assert len(cells) == 4, cells
        assert cells[1:3] == [first_affected, who], cells
        assert cells[3].startswith(f"{DECIDED}: "), cells
        fields = decision_fields(decision)
        assert fields["Deadline"].startswith("None on the calendar"), fields["Deadline"]
        assert fields["Who decides"].startswith(decides), fields["Who decides"]
        assert fields["Answer"].startswith(f"{DECIDED}: "), fields["Answer"]
    assert decision_fields("Q13")["Who decides"] == "A nutritionist, with the owner."
    # signoff-fu-01 (hfu-18 rider): the summary cells give each ration's
    # Ca:P as the decision's own prose rounds it.
    for decision, code in (("Q11", "MAINTENANCE_75_25"), ("Q12", "LACTATING_60_40")):
        ratio = ca_p(RECIPE_LINES[code]).quantize(Decimal("0.1"))
        assert f"about {ratio}:1" in summary_cells(text, decision)[0], decision
        assert f"about {ratio}:1" in decision_fields(decision)["Current behaviour"], decision
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    assert DOMAIN_DECISIONS_SENTENCE in domain
    assert "The open clinical and ration decisions" not in domain


def test_q1_states_the_schedule_pages_overdue_day_and_what_keeping_the_window_means() -> None:
    """hfu-18 R1, R2. The schedule page shows DONE while next_due is today
    or later (vaccination_schedule_for_animal), so a repeat due on 2 Nov 2026
    is OVERDUE from 3 Nov, not 2 Nov. And keeping the half-interval window
    does not keep every round dose half an interval from the last one: a
    lone first dose is boosted on its booster date, and a vet's date ends
    the credit on that date."""
    fields = decision_fields("Q1")
    current = fields["Current behaviour"]
    repeats = {name: repeat for name, _age, _weeks, repeat, _note in VACCINE_TEMPLATES}
    for template, label, dose in (
        (ET, "ET", date(2025, 11, 2)),
        ("FMD", "FMD", date(2026, 12, 29)),
    ):
        repeat = repeats[template]
        assert repeat is not None
        due = add_months(dose, int(repeat))
        overdue = due + timedelta(days=1)
        phrase = (
            f"{label} due on {day_month(due)} {due.year} and OVERDUE from "
            f"{day_month(overdue)} {overdue.year}"
        )
        assert phrase in current, f"Q1 lacks {phrase!r}"
        assert f"OVERDUE from {day_month(due)} {due.year}" not in current
    assert "OVERDUE from 3 November 2026" in current
    # hfu-08: the reach rule's worked dates, from the code's own threshold
    # (the next whole-herd round less PRECREDIT_REACH_TOLERANCE_DAYS).
    et_reach = reach_threshold(ET, date(2026, 5, 1), repeats[ET])
    assert et_reach == date(2027, 5, 1) - timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS)
    fmd_reach = reach_threshold("FMD", date(2027, 3, 1), repeats["FMD"])
    assert fmd_reach is not None and repeats["FMD"] is not None
    ppr_reach = reach_threshold("PPR", date(2027, 12, 15), repeats["PPR"])
    assert ppr_reach is not None and repeats["PPR"] is not None
    for phrase in (
        "its repeat date, 2 November 2026, falls short of "
        f"{day_month(et_reach)} {et_reach.year} (the 1 May 2027 round less "
        f"{PRECREDIT_REACH_TOLERANCE_DAYS} days)",
        f"its repeat date, 29 June 2027, falls short of {day_month(fmd_reach)} "
        f"{fmd_reach.year} (1 September less {PRECREDIT_REACH_TOLERANCE_DAYS} days); a dose "
        f"from {day_month(earliest_reaching_dose_day(fmd_reach, repeats['FMD']))} 2027 is",
        "a round declared on 15 December 2027 credits adult doses from "
        f"{day_month(earliest_reaching_dose_day(ppr_reach, repeats['PPR']))} 2025 (their "
        f"36-month repeat date reaches {day_month(ppr_reach)} {ppr_reach.year}",
    ):
        assert phrase in current, f"Q1 lacks {phrase!r}"
    keep = fields["Options"]
    # signoff-fu-01 (hfu-18 rider): "on its date" is the booster round's
    # date less its lead, which Q6 states.
    assert (
        "No round repeats a completed course or a yearly or 6-monthly repeat within half an "
        "interval of it (a lone first dose is still boosted on its date (see Q6 for the "
        f"{COHORT_LEAD_DAYS}-day lead), and a vet-set date still applies)"
    ) in keep, keep
    assert "No round dose ever comes within half an interval" not in keep


def test_riders_q5_q9_q10_state_what_the_code_does() -> None:
    """hfu-18 R3, R4, R5. Q10: a fixed ration reaches the BREEDING buck line
    with the supplement on top (feeding_plan_with_rations). Q9: adding
    FEMALE_KIDS to the caution set would show the doeling pen the shared
    warning about pregnant or nursing does. Q5: the maternal-antibody reason
    is a code comment on the seeded HS template, not its note."""
    q10 = decision_fields("Q10")["Current behaviour"]
    assert (
        f"(the BREEDING bucks get it plus their {BUCK_BREEDING_SUPPLEMENT_KG:g} kg "
        "breeding-season supplement)"
    ) in q10, q10

    en = (REPO_ROOT / "frontend" / "src" / "lib" / "i18n" / "en.ts").read_text(encoding="utf-8")
    assert "can hold pregnant or nursing does" in en
    q9 = decision_fields("Q9")["Options"]
    assert "the warning then needs its own doeling wording (en and te)" in q9, q9

    # The seed's comments, one line: a comment may wrap anywhere.
    seed = " ".join(
        (REPO_ROOT / "backend" / "app" / "seed.py")
        .read_text(encoding="utf-8")
        .replace("#", " ")
        .split()
    )
    hs_note = {name: note for name, _age, _weeks, _repeat, note in VACCINE_TEMPLATES}[
        "Haemorrhagic Septicaemia (HS)"
    ]
    assert "maternal antibody" not in hs_note.lower()
    # health-07: HS's age is the register's 4 months (Q5), and the seed's
    # comment says why; Q5 keeps the earlier comment's reason as history.
    assert "Conditional (register Q5)" in seed
    q5 = decision_fields("Q5")["Current behaviour"]
    assert "the comment on the seeded HS template" in q5, q5
    assert "the seed's note" not in q5


def test_the_intro_and_carried_over_state_when_rounds_come_and_what_the_repair_settles() -> None:
    """hfu-18 R6, R10. A month's young-stock round can come on a later sweep
    that month (the first that finds somebody due). The hfu-05 repair
    settles each pre-fix round with the code's rules on the day it runs:
    Q1's credit window (precredit_round_coverage) and the Q5 / Q6 age gates.
    Its coverage, exclusions and completions are permanent, so a later answer
    does not reopen what it settled."""
    text = signoff_text()
    intro = squash(text.split("\n## ", 1)[0])
    assert (
        "From then on each month's rounds come on its 1st, or on the first later sweep that "
        "month that finds somebody due."
    ) in intro
    script = (REPO_ROOT / "backend" / "scripts" / "repair_round_quarantine_targets.py").read_text(
        encoding="utf-8"
    )
    assert "precredit_round_coverage" in script and "AGE_GATE_REASON" in script
    carried = squash(text.split("\n## Carried over from the earlier hand-offs\n", 1)[1])
    for phrase in (
        "`backend/scripts/repair_round_quarantine_targets.py --apply`",
        # health-fu-05: the note also names the since-due credit and the title pass.
        "The repair settles each pre-fix round with the rules the code holds on the day it "
        "runs: Q1's credit window, credit_open_rounds' rule for each dose given on or after a "
        "round's due date, and the Q5 and Q6 age gates; open rounds also get the fixed code's "
        "title.",
        "A later answer does not reopen a round the repair settled",
    ):
        assert phrase in carried, f"Carried over lacks {phrase!r}"


def test_the_go_live_checklist_is_linked_from_q2_and_the_docs_index() -> None:
    """hfu-18 R11. Q2's third option is go-live backdating, which the
    checklist in field-workflows.md walks through."""
    workflows = (DOCS / "field-workflows.md").read_text(encoding="utf-8")
    assert re.search(r"^## Going live with health records$", workflows, re.M)
    q2 = decision_fields("Q2")["Answer"]
    assert f"[go-live checklist]{GO_LIVE_LINK}" in q2, q2
    index = (DOCS / "README.md").read_text(encoding="utf-8")
    (row,) = [line for line in index.splitlines() if line.startswith("| [Field workflows](")]
    assert GO_LIVE_LINK in row, row


def test_the_domain_models_core_vaccines_state_the_et_hs_rounds_age_gate() -> None:
    """hfu-18 R7. domain.md's 'HS (first dose 6 months)' read as if no kid
    under 6 months got HS. health-07: HS's first dose is the register's 4
    months (Q5). herd-vaccines-01-cadence re-baseline: the May round asks ET
    only, gated at ET's age (the checked gates table), and no round asks for
    HS, as domain.md's core vaccines say."""
    gate = {row[1]: row[3] for row in checked_rows("gates")}["et_hs_premonsoon_round"]
    ages = {name: age for name, age, _weeks, _repeat, _note in VACCINE_TEMPLATES}
    hs_age = ages["Haemorrhagic Septicaemia (HS)"]
    assert hs_age is not None and float(gate) == ages["Enterotoxaemia (ET)"]
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    assert (
        f"HS (first dose {hs_age:g} months) only on a farm that enables it: no round asks for "
        "HS by default (see [Clinical sign-off](clinical-signoff.md#q5-hs-and-ccpp-for-kids) Q5)"
    ) in domain
    assert "ET (annual, the 1 May round, ET only from 2 months)" in domain


def test_q14_states_the_pregnant_arrival_rules_the_code_applies() -> None:
    """breeding-01. Q14's numbers are the constants the late-recorded
    pregnancy's duty dates use, and its one-dose threshold is what those
    constants give. feeding-fu-05: its quarantine ration amounts are the
    amount classes' seeded amounts and intakes, the stover days' amount is
    the seeded stover amount, and the options name what is still asked."""
    from app.services.breeding import (
        MIN_CONFIRMATION_GESTATION_DAYS,
        PRE_KIDDING_BOOSTER_GAP_DAYS,
        PRE_KIDDING_BOOSTER_LEAD_DAYS,
        PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS,
        PRE_KIDDING_VACCINE_LEAD_DAYS,
    )

    current = squash(decision_fields("Q14")["Current behaviour"])
    for phrase in (
        f"due {PRE_KIDDING_VACCINE_LEAD_DAYS} days before the expected kidding",
        f"due {PRE_KIDDING_BOOSTER_LEAD_DAYS} days before the expected kidding",
        f"no sooner than {PRE_KIDDING_BOOSTER_GAP_DAYS} days after the first dose",
        f"inside the last {PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS} days before the expected kidding",
        f"at least {MIN_CONFIRMATION_GESTATION_DAYS} days after the estimated service",
        "LACTATING_60_40 after the dry-stover days 1–3",
    ):
        assert phrase in current, f"Q14 lacks {phrase!r}"
    # The first gestation day at which the booster no longer fits.
    gestation = GOAT_PROFILE.gestation_days
    one_dose_from = next(
        day
        for day in range(gestation)
        if max(
            gestation - PRE_KIDDING_BOOSTER_LEAD_DAYS - day,
            max(gestation - PRE_KIDDING_VACCINE_LEAD_DAYS - day, 0) + PRE_KIDDING_BOOSTER_GAP_DAYS,
        )
        > gestation - PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS - day
    )
    assert f"recorded at gestation day {one_dose_from} or later gets one dose" in current
    fed = buckets_fed_each_recipe()
    assert Bucket.QUARANTINE.value in fed["LACTATING_60_40"]
    assert Bucket.QUARANTINE.value in fed["CREEP"]

    # feeding-fu-05: the quarantine 60:40 lines are fed their amount class's
    # amount and intake, and the stover days are unchanged (the vet's call).
    quarantine = Bucket.QUARANTINE.value
    nursing = amount_class_for(quarantine, nursing=True, gestation_day=None)
    near = amount_class_for(
        quarantine, nursing=False, gestation_day=AMOUNT_CLASS_DELIVERY_GESTATION_DAY
    )
    late = amount_class_for(
        quarantine, nursing=False, gestation_day=GOAT_PROFILE.pregnancy_late_day
    )
    assert (nursing, near, late) == ("RECOVERY", "DELIVERY", "PREGNANCY_LATE")
    assert nursing is not None and near is not None and late is not None
    lactating = SEEDED_RECIPE_DM_FRACTION["LACTATING_60_40"]
    maintenance = SEEDED_RECIPE_DM_FRACTION[BUCKET_PRIMARY_RECIPE[quarantine]]
    old_amount = as_fed_at_equal_dm(GOAT_BUCKET_KG_PER_HEAD[quarantine], maintenance, lactating)
    stover = seeded_flat_kg(quarantine, DRY_ROUGHAGE)
    for phrase in (
        "The quarantine LACTATING_60_40 lines use the RECOVERY, PREGNANCY_LATE or DELIVERY amount",
        f"the RECOVERY amount, {GOAT_BUCKET_KG_PER_HEAD[nursing]:g} kg "
        f"({BUCKET_DMI_PCT_BW[nursing]:.1f}% of body weight when weighed)",
        f"a doe from gestation day {AMOUNT_CLASS_DELIVERY_GESTATION_DAY} of her open pregnancy: "
        f"the DELIVERY amount, {GOAT_BUCKET_KG_PER_HEAD[near]:g} kg "
        f"({BUCKET_DMI_PCT_BW[near]:.1f}%)",
        f"a doe from gestation day {GOAT_PROFILE.pregnancy_late_day}: the PREGNANCY_LATE "
        f"amount, {GOAT_BUCKET_KG_PER_HEAD[late]:g} kg ({BUCKET_DMI_PCT_BW[late]:.1f}%)",
        "Each line follows that pen's fixed farm ration, never the quarantine pen's.",
        f"{GOAT_BUCKET_KG_PER_HEAD[quarantine]:g} kg of MAINTENANCE_75_25 "
        f"({BUCKET_DMI_PCT_BW[quarantine]:.1f}%), about {old_amount:g} kg of LACTATING_60_40",
        f"dry stover only on days 1–3, at the quarantine pen's {stover:g} kg",
        "`note_late_pregnant_arrival` in `backend/app/services/breeding.py`",
    ):
        assert phrase in current, f"Q14 lacks {phrase!r}"
    options = squash(decision_fields("Q14")["Options"])
    for phrase in (
        "go back to the quarantine amount",
        f"A doe at gestation day {GOAT_PROFILE.pregnancy_late_day} or more on arrival gets dry "
        f"stover only on days 1-3, at QUARANTINE's {stover:g} kg: give her concentrate during "
        "the rest days?",
        "a quarantined dam whose kids were all stillborn or died is fed the quarantine "
        "maintenance ration (she is not nursing), while RECOVERY would keep her on 60:40: "
        "confirm",
    ):
        assert phrase in options, f"Q14 options lack {phrase!r}"
    # The option it replaced is now the current behaviour.
    assert "the PREGNANCY_LATE or RECOVERY amount rather than" not in options
    # The day-4 step from the zero-grain rest to the class amount.
    (tmr,) = [lines for code, _n, _d, lines in FEED_RECIPES if code == "LACTATING_60_40"]
    concentrate = sum((Decimal(str(kg)) for _i, kg, cat in tmr if cat == "CONCENTRATE"), Decimal(0))
    share = concentrate / sum((Decimal(str(kg)) for _i, kg, _cat in tmr), Decimal(0))
    classes = [GOAT_BUCKET_KG_PER_HEAD[c] for c in (nursing, near, late)]
    low = (Decimal(str(min(classes))) * share).quantize(Decimal("0.01"))
    high = (Decimal(str(max(classes))) * share).quantize(Decimal("0.01"))
    before = (Decimal(str(old_amount)) * share).quantize(Decimal("0.01"))
    assert (
        f"{low}–{high} kg of concentrate a day ({share * 100:.0f}% of the 60:40 as fed), where "
        f"the quarantine amount gave {before} kg, after three days without grain"
    ) in options
    assert stover == 0.85 and old_amount == 1.15


def test_q7_says_an_open_round_and_the_catch_up_both_ask_and_what_closed_means() -> None:
    """health-fu-01. hfu-13's D4 rule left a vaccine to an open whole-herd
    round that asked every released animal for it, with no catch-up round;
    when that round was last year's, still open for one straggler, a skip
    left the batch unasked until the next cycle. The release now issues the
    catch-up all the same, so Q7 and domain.md say both duties ask and one
    dose counts for both. The source rule reads the day the round closed in
    the app, so both say a round dosed before the arrival but recorded after
    it counts as open on the arrival day."""
    current = decision_fields("Q7")["Current behaviour"]
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    for page, text in (("Q7", current), ("domain.md", domain)):
        assert "is left to that round instead of a" not in text, page
        assert "already asks every released animal for" not in text, page
    assert (
        "If an open whole-herd round (for example last year's, still open) also lists the "
        "batch, both duties ask, and a dose recorded in either counts for both."
    ) in current
    closed_means = (
        "so a round dosed before the arrival but recorded after it counts as open on the "
        "arrival day: an early ask, never a missed one."
    )
    assert "Closed means the day the round's last dose was recorded in the app" in current
    assert closed_means in current
    assert "also lists the batch, both duties ask, and a dose recorded in either" in domain
    assert "the day the round's last dose was recorded in the app" in domain
    assert closed_means in domain


# ---------------------------------------------------------------------------
# signoff-fu-01: Q17 (the PPR repeat interval) and Q18 (the quarantine
# protocol's duties after a dose given since arrival)
# ---------------------------------------------------------------------------
Q17_FIRST_ROUND = date(2026, 12, 15)
# The research reviewed for this app gives adult PPR every 3 years.
Q17_THREE_YEARS = 36
# The months the recorded Q17 question (its summary cells and options, as
# signoff-fu-01 wrote them) gave the anniversary round. herd-vaccines-01-cadence
# deleted that round: the PPR round is the 15 December series round, a year
# apart because the series is yearly.
Q17_ROUND_MONTHS = 12


async def test_q17_states_the_ppr_rounds_interval_and_what_the_template_sets(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """signoff-fu-01 D1. domain.md sends the vet to this page for the open
    clinical decisions and calls the annual PPR round an app default to
    confirm before deployment, but no decision asked about it. The
    template's repeat_months sets the schedule page's next date and Q1's
    credit window, not the round. health-07 set the template to the
    register's 36 months (Q17). herd-vaccines-01-cadence re-baseline: the
    PPR round is the 15 December series round (no anniversary round):
    measured here on the sweep, one on 15 December 2026, none on
    14 December 2027 nor at a mid-year session, one on 15 December 2027.
    The question's summary cells, options and deadline stay as recorded."""
    seeded = {name: (weeks, repeat) for name, _age, weeks, repeat, _note in VACCINE_TEMPLATES}
    weeks, repeat = seeded["PPR"]
    assert weeks is None and repeat is not None
    template_months = int(repeat)
    assert template_months == Q17_THREE_YEARS
    months = Q17_ROUND_MONTHS

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "Q17-PPR")

    async def ppr_due_dates() -> list[date]:
        return [task.due_date for task in await herd_rounds(farm_id, _PPR_TITLE_KEY)]

    freeze_business_date(monkeypatch, Q17_FIRST_ROUND)
    await run_ensure(farm_id)
    assert await ppr_due_dates() == [Q17_FIRST_ROUND]
    anniversary = add_months(Q17_FIRST_ROUND, months)
    for quiet in (date(2027, 6, 15), anniversary - timedelta(days=1)):
        freeze_business_date(monkeypatch, quiet)
        await run_ensure(farm_id)
        assert await ppr_due_dates() == [Q17_FIRST_ROUND], quiet
        assert await herd_rounds(farm_id, FIRST_ROUND_KEYS["PPR"]) == [], quiet
    freeze_business_date(monkeypatch, anniversary)
    await run_ensure(farm_id)
    assert await ppr_due_dates() == [Q17_FIRST_ROUND, anniversary]
    assert anniversary == date(2027, 12, 15)

    retention = Settings.model_fields["retention_cadence_round_days"].default
    assert retention >= (add_months(anniversary, Q17_THREE_YEARS) - anniversary).days

    text = signoff_text()
    cells = summary_cells(text, "Q17")
    assert cells[0].endswith(
        f"PPR repeat interval: every {months} months, from the farm's last PPR round"
    ), cells
    assert cells[1:3] == [
        "The farm's next annual PPR round; the day the release is deployed on a farm with no "
        "PPR round yet",
        "Vet, with the DVO",
    ], cells
    # signoff-answers: decided on 18 December 2026.
    assert cells[3].startswith(f"{DECIDED}: "), cells
    fields = decision_fields("Q17")
    current = fields["Current behaviour"]
    for phrase in (
        f"The PPR template's `repeat_months` is {template_months} (`VACCINE_TEMPLATES` in "
        "`backend/app/seed.py`",
        f"the schedule page's next PPR date, {template_months} months after the last dose "
        "(`vaccination_schedule_for_animal` in `backend/app/services/health.py`)",
        # hfu-08: Q1's reach rule (the coming 15 December less 28 days).
        f"through Q1's reach rule (hfu-08), how far back a round credits an adult dose: while "
        f"its {template_months}-month repeat date reaches the coming 15 December less "
        f"{PRECREDIT_REACH_TOLERANCE_DAYS} days, about the last two years and "
        f"{PRECREDIT_REACH_TOLERANCE_DAYS} days",
        # herd-vaccines-01-cadence re-baseline: the 15 December round.
        "The PPR round comes once a year on 15 December, with the Goat Pox round "
        "(`_CALENDAR_ROUNDS` in `backend/app/services/cadence.py`, from `WHOLE_HERD_SERIES` "
        "in `backend/app/services/herd_series.py`; herd-vaccines-01-cadence deleted the "
        "anniversary round)",
        "the day-10 dose of the quarantine protocol",
        "PPR is a live vaccine with no booster",
    ):
        assert phrase in current, f"Q17 Current behaviour lacks {phrase!r}"
    # The round's age gate and its leaving kids to the kids' rounds, as the
    # checked gates table (compared with round_cohort_for_task) states them.
    # health-08-worm-checks added the Pens column.
    _round, _key, _programmes, gate, _pens, leaves_to_course = {
        row[1]: row for row in checked_rows("gates")
    }[_PPR_TITLE_KEY]
    assert leaves_to_course == "yes"
    assert (
        f"leaves out kids under {gate} months and kids the kids' rounds will dose (the checked "
        "gates table)"
    ) in current, current
    options = fields["Options"]
    for phrase in (
        "Keep annual",
        "Every 3 years, per the vaccine label or the national PPR programme",
        f"a template data migration (`repeat_months` {Q17_THREE_YEARS}) and "
        f"`_ensure_ppr_round` reading the template, which holds its own {months} months today",
        f"a {Q17_THREE_YEARS}-month repeat would credit a dose up to "
        f"{int(Q17_THREE_YEARS * HALF_INTERVAL_BEFORE_HFU_08)} months back, and a gap could "
        f"reach {int(Q17_THREE_YEARS * (1 + HALF_INTERVAL_BEFORE_HFU_08))} months",
        f"Herd rounds are kept for {retention} days (`retention_cadence_round_days`)",
        "Follow the state's PPR camps and record their doses, with Q1's credit",
    ):
        assert phrase in options, f"Q17 Options lack {phrase!r}"
    assert fields["Deadline"].startswith(
        f"The farm's next annual PPR round: {months} months after the due date of its last one "
        "or, on a farm with no PPR round yet, the day the release is deployed"
    ), fields["Deadline"]
    assert fields["Who decides"].startswith("The farm vet, with the district veterinary officer"), (
        fields["Who decides"]
    )
    assert fields["Answer"].startswith(f"{DECIDED}: "), fields["Answer"]
    assert "hfu-08" in fields["Answer"] and "health-07" in fields["Answer"]
    # The intro's PPR note points to the decision.
    intro = squash(text.split("\n## ", 1)[0])
    assert "Q1 and Q17 then need their answers before the release goes out" in intro


# The protocol's dosing duties by title key: (day, programmes, also gives tetanus).
Q18_SINGLE_PROGRAMME_DUTIES = {
    "quarantine_deworm": (4, ("Deworming",)),
    "quarantine_ppr_vaccine": (10, ("PPR",)),
    "quarantine_goat_pox_vaccine": (30, ("Goat Pox",)),
    "quarantine_fmd_vaccine": (40, ("FMD",)),
}
Q18_SUMMARY = (
    "Quarantine protocol duties after a dose given since arrival: no day-4 combination drench "
    "after any single drench, a purchase-day dose counts, FMD and Goat Pox boosters after a "
    "round dose in quarantine"
)


def q18_duties() -> dict[str, tuple[int, str, tuple[str, ...], bool]]:
    """The protocol's dosing duties: day, protocol phrase, programmes, tetanus."""
    duties: dict[str, tuple[int, str, tuple[str, ...], bool]] = {}
    for offset, category, key, title in _QUARANTINE_PROTOCOL:
        programmes, combined = batch_duty_programmes(title, category.value)
        if programmes:
            duties[key] = (offset, title, programmes, combined)
    return duties


def test_q18_states_which_protocol_duties_leave_a_dosed_animal_out() -> None:
    """signoff-fu-01 D2. batch_duty_programmes gives the day-4 deworming,
    day-10 PPR, day-30 Goat Pox and day-40 FMD duties one programme each and
    no tetanus, so batch_duty_doses leaves out an animal with any dose of it
    since the purchase day; only the day-20 ET + Tetanus duty keeps and marks
    her. The day-4 duty is the combination drench, a resistance barrier,
    and any deworming record counts against it."""
    duties = q18_duties()
    single = {
        key: (offset, programmes)
        for key, (offset, _title, programmes, combined) in duties.items()
        if not combined
    }
    assert single == Q18_SINGLE_PROGRAMME_DUTIES, single
    combined = {
        key: (offset, programmes)
        for key, (offset, _title, programmes, combined) in duties.items()
        if combined
    }
    assert combined == {"quarantine_et_tetanus_vaccine": (20, (ET,))}, combined
    drench_title = duties["quarantine_deworm"][1]
    drugs = drench_title.split("— ", 1)[1]
    assert drugs == "Albendazole/Closantel oral + Ivermectin SC", drench_title

    text = signoff_text()
    cells = summary_cells(text, "Q18")
    assert cells[0].endswith(Q18_SUMMARY), cells
    assert cells[1:3] == ["Day 4 of the next purchase batch", "Vet"], cells
    # signoff-answers: decided on 18 December 2026.
    assert cells[3].startswith(f"{DECIDED}: "), cells
    fields = decision_fields("Q18")
    current = fields["Current behaviour"]
    days = {key: offset for key, (offset, _p) in Q18_SINGLE_PROGRAMME_DUTIES.items()}
    for phrase in (
        "`_QUARANTINE_PROTOCOL` in `backend/app/models/helpers.py`",
        "day N is due on the purchase date plus N − 1 days",
        "`batch_duty_programmes` in `backend/app/services/health_rounds.py`",
        f'the day-{days["quarantine_deworm"]} deworming ("{drugs}", recorded against the '
        f"Deworming template), the day-{days['quarantine_ppr_vaccine']} PPR, the "
        f"day-{days['quarantine_goat_pox_vaccine']} Goat Pox and the "
        f"day-{days['quarantine_fmd_vaccine']} FMD",
        "dated from the purchase day, that day included, to the day the duty is recorded "
        "(`batch_duty_doses` in `backend/app/services/health_rounds.py`",
        "the record route refuses a set that still includes her",
        "`inferred_schedule_template` in `backend/app/services/health.py`",
        "so any single drench counts for the day-4 duty",
        "The day-20 ET + Tetanus duty is the exception: it keeps such an animal listed and "
        "marks her",
        "(1) The day-4 combination drench after a single-drug drench",
        "albendazole given to a sick arrival on day 2",
        "She then never gets the protocol's combination",
        "closantel again within days of a closantel dose",
        "(2) The purchase day",
        "(3) FMD and Goat Pox boosters after a herd-round dose early in quarantine",
    ):
        assert phrase in current, f"Q18 Current behaviour lacks {phrase!r}"
    options = fields["Options"]
    for phrase in (
        "Keep it: any drench since arrival leaves the animal out of the day-4 duty",
        "Always give it: the day-4 duty keeps an animal with an earlier drench listed and marks it",
        "`batch_duty_programmes` treat the day-4 duty (title key `quarantine_deworm`) like the "
        "ET + Tetanus duty",
    ):
        assert phrase in options, f"Q18 Options lack {phrase!r}"
    assert fields["Deadline"].startswith("Day 4 of the next purchase batch"), fields["Deadline"]
    assert fields["Who decides"] == "The farm vet.", fields["Who decides"]
    assert fields["Answer"].startswith(f"{DECIDED}: "), fields["Answer"]


async def test_q18_any_drench_from_the_purchase_day_leaves_an_animal_out_of_the_day4_duty(
    client: httpx.AsyncClient,
) -> None:
    """Q18 (1) and (2) on the record route. A sick arrival's albendazole on
    day 2, recorded on her alone with no programme named (every deworming
    record is linked to the Deworming template), and a seller's drench
    dated on the purchase day (the flag is refused that day) both leave the
    animal out of the day-4 combination drench: its review lists only the
    third, whose seller's drench the day before never counts, and the record
    route refuses the whole batch."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    arrived = today() - timedelta(days=5)
    batch_id = await purchase_batch(client, headers, arrived, count=3)
    async with get_sessionmaker()() as db:
        animals = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    sick, seller_that_day, seller_before = animals
    (deworm,) = [
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == "quarantine_deworm"
    ]
    day_4 = Q18_SINGLE_PROGRAMME_DUTIES["quarantine_deworm"][0]
    assert deworm.due_date == arrived + timedelta(days=day_4 - 1)

    async def drench(animal_id: int, on: date, **extra: object) -> httpx.Response:
        return await client.post(
            "/api/health/events",
            json={
                "scope": "animal",
                "animal_id": animal_id,
                "type": "DEWORMING",
                # medicine-register (H07-VALUES, Q14): albendazole for a
                # female in quarantine is cautioned; the farm's white drench
                # is fenbendazole. The subject here is the purchase-day rule.
                "product_name": "Fenbendazole",
                "date": on.isoformat(),
                **extra,
            },
            headers=headers,
        )

    day_2 = arrived + timedelta(days=1)
    written = await drench(sick, day_2)
    assert written.status_code == 201, written.text
    refused = await drench(seller_that_day, arrived, given_before_purchase=True)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == GIVEN_BEFORE_PURCHASE_DATE_DETAIL
    written = await drench(seller_that_day, arrived)
    assert written.status_code == 201, written.text
    written = await drench(seller_before, arrived - timedelta(days=1), given_before_purchase=True)
    assert written.status_code == 201, written.text

    review = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": deworm.id},
        headers=headers,
    )
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == [seller_before]
    assert [
        (row["animal_id"], row["component"], row["date"], row["left_out"])
        for row in body["already_dosed"]
    ] == [
        (sick, "Deworming", day_2.isoformat(), True),
        (seller_that_day, "Deworming", arrived.isoformat(), True),
    ]
    everyone = await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": animals,
            "type": "DEWORMING",
            "product_name": "Albendazole + Ivermectin",
            "task_id": deworm.id,
            "date": today().isoformat(),
        },
        headers=headers,
    )
    assert everyone.status_code == 409, everyone.text
    assert everyone.json()["code"] == "STALE_STATE_CONFLICT"


# Q18 (3): a batch bought so that the March FMD round falls on its day 5.
Q18_ARRIVAL = date(2027, 2, 25)
Q18_ROUND = date(2027, 3, 1)


def test_q18_states_the_booster_wait_after_a_round_dose_early_in_quarantine() -> None:
    """Q18 (3). A round dose on day 5 of quarantine leaves the animal out of
    the day-40 FMD duty, so it stays her only dose. Its booster date falls in
    quarantine, when no round lists her; the release joins whole-herd rounds
    only (young-stock rounds are in _RELEASE_IGNORES_ROUND_KEYS) and the
    sweep issues a month's booster round once, so the booster comes on
    release day at the earliest (40 days after the dose) or on the next
    month's 1st (61 days in the page's example, about 70 at most), where
    the day-40 duty would have given the second dose after 35 days."""
    seeded = {name: weeks for name, _age, weeks, _repeat, _note in VACCINE_TEMPLATES}
    fmd_weeks, pox_weeks = seeded["FMD"], seeded["Goat Pox"]
    # health-07 (register Q3): Goat Pox has no booster; one dose is the course.
    assert fmd_weeks is not None and pox_weeks is None
    batch = PurchaseBatch(id=1, farm_id=1, date=Q18_ARRIVAL)
    due = {spec["title_key"]: spec["due_date"] for spec in quarantine_schedule(batch)}
    calendar = {
        key: {month for month, _c, k, _t in _CALENDAR_ROUNDS if k == key}
        for key in ("fmd_vaccination_round", "goat_pox_round")
    }
    assert Q18_ROUND.day == 1 and Q18_ROUND.month in calendar["fmd_vaccination_round"]
    dose_day = (Q18_ROUND - Q18_ARRIVAL).days + 1
    release_day = next(
        offset for offset, _c, key, _t in _QUARANTINE_PROTOCOL if key == "quarantine_release"
    )
    fmd_day = Q18_SINGLE_PROGRAMME_DUTIES["quarantine_fmd_vaccine"][0]
    pox_day = Q18_SINGLE_PROGRAMME_DUTIES["quarantine_goat_pox_vaccine"][0]
    fmd_duty = due["quarantine_fmd_vaccine"]
    release = due["quarantine_release"]
    assert (fmd_duty - Q18_ROUND).days == fmd_day - dose_day
    assert (release - Q18_ROUND).days == release_day - dose_day
    booster = Q18_ROUND + _booster_interval(float(fmd_weeks))
    assert Q18_ROUND < booster < release
    # April's round is declared on its 1st, while the batch is in quarantine;
    # May's is the next one, and both windows reach the booster date.
    april = date(release.year, release.month, 1)
    may = add_months(april, 1)
    assert april < release < may
    for anchor in (april, may):
        start, end = cohort_window(anchor)
        assert start <= booster <= end, anchor
    assert YOUNG_STOCK_ROUND_KEYS <= _RELEASE_IGNORES_ROUND_KEYS
    longest_wait = 31  # release day to the next month's 1st, at most
    earliest = release_day - dose_day
    latest = earliest + longest_wait
    assert (earliest, round(latest, -1)) == (40, 70)
    # Goat Pox: the round on day 5 is the whole course; the day-30 duty
    # leaves the animal out. herd-vaccines-01-cadence re-baseline: the Goat
    # Pox round is the 15 December one.
    assert 12 in calendar["goat_pox_round"]

    current = decision_fields("Q18")["Current behaviour"]
    for phrase in (
        f"A batch is bought on {day_month(Q18_ARRIVAL)} {Q18_ARRIVAL.year}, so its day "
        f"{dose_day} is {day_month(Q18_ROUND)}, the day the FMD round is declared",
        f"The day-{fmd_day} FMD duty, due on {day_month(fmd_duty)} "
        f"({(fmd_duty - Q18_ROUND).days} days after that dose), then leaves them out",
        f"Its booster date, {day_month(booster)}, falls while they are still in quarantine",
        "`round_eligibility_clause` in `backend/app/services/health_rounds.py`",
        f"The release on day {release_day} ({day_month(release)}, "
        f"{(release - Q18_ROUND).days} days after the dose) adds them to open whole-herd "
        "rounds only (`add_released_animals_to_open_rounds` in "
        "`backend/app/services/health_rounds.py`)",
        f"the booster comes on {day_month(may)}, {(may - Q18_ROUND).days} days after the first "
        "dose, unless someone adds them to April's round by hand",
        f"{(release - Q18_ROUND).days} days after it",
        f"So a round dose on day {dose_day} is boosted about {earliest} to {round(latest, -1)} "
        f"days later, where the day-{fmd_day} duty would have given the second dose "
        f"{fmd_day - dose_day} days after it",
        f"Goat Pox has no booster since health-07 (Q3): a 15 December Goat Pox round dose on day "
        f"{dose_day} is the animal's whole course, and the day-{pox_day} duty, which would have "
        f"given it {pox_day - dose_day} days after that dose, leaves it out",
    ):
        assert phrase in current, f"Q18 Current behaviour lacks {phrase!r}"


# ---------------------------------------------------------------------------
# signoff-answers: the decisions of 18 December 2026
# ---------------------------------------------------------------------------
# On 17 December 2026 the owner ruled that clinical and husbandry questions
# are decided by research for this farm, not left to a vet. The register of
# 18 December 2026 (six topic researchers, two skeptics each, a gap-fill and
# a final integration) is kept in the repo. Every decision on the page
# records its answer from it; the register's other rows are recorded under
# their own heading. The farm had no goats when the decisions were made, so
# no page keeps an interim step worked by hand until a cluster ships, and the
# register's owner actions are the owner's setup and recurring ones.
REGISTER = DOCS / "clinical-decisions-2026-12.md"
REGISTER_TITLE = "Clinical decisions (December 2026)"
REGISTER_LINK = f"[{REGISTER_TITLE}](clinical-decisions-2026-12.md)"
FIELD_WORKFLOWS = DOCS / "field-workflows.md"
FURTHER_HEADING = "## Further decisions of 18 December 2026"
OWNER_ACTIONS_HEADING = "## Owner actions (setup and recurring)"
# The register's own sections, in order.
REGISTER_SECTIONS = (
    "## Summary",
    "## Decisions",
    "## Farm health calendar",
    "## Quarantine protocol (v2, new batches)",
    "## Kid programme",
    "## Pregnancy programme",
    "## Cross-topic conflicts and how they were resolved",
    OWNER_ACTIONS_HEADING,
    "## Build plan",
)
# The register outside its owner actions (from the start of the page to the
# "## Owner actions" heading, then from "## Build plan" to the end) is the
# research run's copy of 18 December 2026, byte for byte: its sha256.
REGISTER_OUTSIDE_OWNER_ACTIONS_SHA256 = (
    "9c9cc3e1cd944d7a44c1b06a4f26fa6c142d6366159471fc4c32718bdd123221"
)
# The owner's update of 18 December 2026: the farm has no goats yet, so the
# register's owner actions are these setup and recurring ones, in order, with
# no one-off 2026 or 2027 date. Each is (its bold lead, what its action says).
NO_GOATS_SENTENCE = (
    "The farm had no goats when these decisions were made (December 2026), so the interim "
    "steps for a farm already holding goats were dropped"
)
OWNER_ACTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Each January and June",
        (
            "District Veterinary Officer",
            "PPR, goat pox, deworming and NADCP FMD camp dates and whether goats are included",
            "the HS and anthrax village lists",
            "any Bharat Pashudhan dose records",
        ),
    ),
    (
        "Before the first day-30 quarantine visit",
        (
            "RBPT and iELISA, pooled McMaster and sedimentation counts, and capA/capB and "
            "Mycoplasma PCR (ADDL Nizamabad, VBRI Hyderabad, PVNR TVU), with turnaround and cost",
        ),
    ),
    (
        "Each joining",
        ("two transabdominal scan visits at joining start + 69 and + 90 days", "kid counts"),
    ),
    (
        "Before the first monsoon with goats",
        ("FAMACHA cards and training for one worker given the VET preset",),
    ),
    (
        "At the August worm check of the first year with goats",
        ("drench test (FECRT), then every 2-3 years",),
    ),
    (
        "With the first batches",
        (
            "Feed-lab Ca and P of the five recipes, Napier dry matter and aflatoxin",
            "each mineral-mix label",
            "a test of each water source (Mg, hardness, TDS, fluoride)",
        ),
    ),
    (
        "For each product bought",
        (
            "its leaflet (pregnancy wording, withdrawal, opened-vial life; the stricter label "
            "wins)",
            "stock ET + TT before January, May and September and goat FMD vaccine before March "
            "and September",
        ),
    ),
    (
        "Each year",
        (
            "Confirm the local Bakrid date",
            "check CDSCO for a licensed CCPP vaccine",
            "choose the toltrazuril-manure plots",
            "have a Telugu speaker review new strings",
        ),
    ),
)
# Round 1's interim owner actions (a field-guide section of steps worked by
# hand until each cluster ships), removed on 18 December 2026: no page keeps
# them, links them or repeats their one-off steps. The phrases are the ones
# round 1 and its verifiers pinned or found loose.
DROPPED_INTERIM_HEADING = "Interim owner actions"
DROPPED_INTERIM_ANCHOR = "#interim-owner-actions"
DROPPED_INTERIM_PHRASES = (
    # The December 2026 goat pox and PPR list, the annual PPR round.
    "no dose of that vaccine since 17 November 2024",
    "with a PPR dose since 17 November 2024",
    # The A does' day-100 ET + TT and the B priming.
    "EKD-56 to EKD-50",
    "never later than gestation day 114",
    "latest ET dose is before 2 May 2026",
    "ET + TT priming at the B joining",
    # The 1 January 2027 CCPP skip and the deworming round worked as a check.
    "no CCPP round, and the deworming round",
    "Checked — no drench needed (test-and-treat)",
    # The 1 February 2027 worm check by hand.
    "the pre-kidding worm check by hand",
    "whose count is over its limit",
    "200 eggs per gram",
    "400 for MALE_KIDS and FEMALE_KIDS",
    # The kids of an unprotected dam.
    "at 7 days old and again 28 days later (day 35)",
    "If a kids' ET round later lists it, exclude it",
    # The 1 March 2027 FMD exclusion list.
    "the FMD exclusion list",
    "served on or after 19 January 2027",
    "15 March or 1 April 2027 session",
    "expected kidding date is on or before 15 March 2027",
    "kidded on or after 15 February 2027",
    "given ET or ET + TT since 22 February 2027",
    "to be sold by 30 April 2027",
    # The 1 May 2027 contingency round.
    "the May round gives ET only",
    "Give the rest ET + TT",
    # The interim medicine rules and the 2027 Qurbani lot by hand.
    "Until medicine-register ships",
    "Never give a goat",
    "until 18 March 2027",
    "no closantel from 22 March 2027",
    "no vaccine from 19 April 2027",
    "catch-up doses from 24 May 2027",
    # Quarantine protocol v2 by hand.
    "protocol v2 by hand",
    # Standing tasks with one-off dates.
    "about 26 March 2027 and 16 April 2027",
    "Before 1 June 2027",
)
# Four of the register's first-affected dates name a step by hand; the page's
# summary of the further decisions gives each date without it.
DROPPED_FIRST_AFFECTED: dict[str, str] = {
    "H06-PARTIAL": "; A pre-kidding doses Jan-Feb 2027 by hand",
    "H08-QUARANTINE": "by hand until built, ",
    "CAL-FMD": " (manual exclusion list if needed)",
    "CAL-GOAT-POX": "Dec 2026 owner list; ",
}
# The page's decisions by register id: the known gap is KNOWN-GAP there.
REGISTER_IDS: dict[str, str] = {
    **{f"Q{number}": f"Q{number}" for number in range(1, 19)},
    "Known gap": "KNOWN-GAP",
}
# The register's rows this page never asked, each under FURTHER_HEADING.
FURTHER_DECISIONS = (
    "LITTER-CHECKS",
    "H06-PARTIAL",
    "H07-TIERS",
    "H07-VALUES",
    "H08-QUARANTINE",
    "H08-GAP",
    "CAL-FMD",
    "CAL-ET-HS",
    "CAL-GOAT-POX",
    "CAL-CCPP",
    "CAL-DEWORMING",
    "CAL-FAMACHA",
    "CAL-ECTOPARASITE",
    "CAL-BAKRID",
)
# domain.md's sentence on where the decisions are (was: "The open clinical and
# ration decisions, with the current defaults and their deadlines, are listed
# in [Clinical sign-off](clinical-signoff.md).").
DOMAIN_DECISIONS_SENTENCE = (
    "The clinical and ration decisions behind them were settled on 18 December 2026 by "
    f"research for this farm ({REGISTER_LINK}), and [Clinical sign-off](clinical-signoff.md) "
    "lists each one with the default the code still applies, its answer and the clusters that "
    "build it. Until a cluster ships, the rules below describe the code as it is."
)


@dataclass(frozen=True)
class RegisterRow:
    """One decision as docs/clinical-decisions-2026-12.md states it."""

    decision: str  # the decision paragraph, squashed
    confidence: str
    first_affected: str
    sources: tuple[str, ...]  # the key sources' URLs
    build: tuple[str, ...]  # the clusters that build it


def register_rows() -> dict[str, RegisterRow]:
    """Every ``### <id>`` row under the register's "## Decisions"."""
    assert REGISTER.is_file(), f"{REGISTER.relative_to(REPO_ROOT)} is missing"
    text = REGISTER.read_text(encoding="utf-8")
    decisions = text.split("\n## Decisions\n", 1)[1].split("\n## ", 1)[0]
    rows: dict[str, RegisterRow] = {}
    for chunk in re.split(r"^### ", decisions, flags=re.M)[1:]:
        heading, body = chunk.split("\n", 1)
        paragraphs = [part.strip() for part in body.split("\n\n") if part.strip()]
        confidence = re.search(r"^- Confidence: (.+)$", paragraphs[0], re.M)
        first_affected = re.search(r"^- First affected: (.+)$", paragraphs[0], re.M)
        assert confidence is not None and first_affected is not None, heading
        sources, build = body.split("Key sources:", 1)[1].split("Build:", 1)
        rows[heading.strip()] = RegisterRow(
            decision=squash(paragraphs[1]),
            confidence=confidence.group(1).strip(),
            first_affected=first_affected.group(1).strip(),
            sources=tuple(re.findall(r"https?://\S+", sources)),
            build=tuple(re.findall(r"^- (\S+)\s*$", build, re.M)),
        )
    return rows


def heading_slug(heading: str) -> str:
    """GitHub's heading anchor: lower case, punctuation other than '-' and
    '_' dropped, spaces turned into hyphens."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def assert_records_the_register(answer: str, register_id: str, row: RegisterRow) -> None:
    """``answer`` (squashed) records the register's row: decided, the decision
    as the register words it (no paraphrase can drift from its values), the
    key sources' URLs, every building cluster, the confidence, and a link to
    the row's section of the register."""
    assert answer.startswith(f"{DECIDED}: "), (register_id, answer[:120])
    assert row.decision in answer, f"{register_id}: the answer does not quote the register"
    for url in row.sources:
        assert f"<{url}>" in answer, f"{register_id}: no source {url}"
    for cluster in row.build:
        assert re.search(rf"(?<![\w-]){re.escape(cluster)}(?![\w-])", answer), (
            f"{register_id}: does not name {cluster}"
        )
    assert f"Confidence: {row.confidence}." in answer, register_id
    link = f"](clinical-decisions-2026-12.md#{heading_slug(register_id)})"
    assert link in answer, f"{register_id}: no link to its register section"


def further_sections() -> dict[str, str]:
    """The ``### <id>. <title>`` sections under FURTHER_HEADING, keyed by id."""
    text = signoff_text()
    assert f"\n{FURTHER_HEADING}\n" in text, f"no {FURTHER_HEADING!r}"
    further = text.split(f"\n{FURTHER_HEADING}\n", 1)[1].split("\n## ", 1)[0]
    sections: dict[str, str] = {}
    for chunk in re.split(r"^### ", further, flags=re.M)[1:]:
        sections[chunk.split("\n", 1)[0].split(".", 1)[0].strip()] = chunk
    return sections


def test_the_register_is_kept_in_the_repo_and_linked() -> None:
    """The register is in the repo, whole: every decision the page records,
    the calendar, the three programmes, the owner actions and the build
    plan. The docs index lists it and the top of the page links it."""
    rows = register_rows()
    text = REGISTER.read_text(encoding="utf-8")
    assert text.startswith(f"# {REGISTER_TITLE}\n\n[Documentation index](README.md)"), text[:120]
    assert tuple(re.findall(r"^## .+$", text, re.M)) == REGISTER_SECTIONS
    expected = set(REGISTER_IDS.values()) | set(FURTHER_DECISIONS)
    assert set(rows) == expected, set(rows) ^ expected
    for register_id, row in rows.items():
        assert row.decision and row.sources and row.build, register_id
    index = (DOCS / "README.md").read_text(encoding="utf-8")
    assert re.search(rf"^\| {re.escape(REGISTER_LINK)} \| .+ \|$", index, re.M), index
    title, top, _rest = signoff_text().split("\n\n", 2)
    assert title == "# Clinical sign-off"
    assert REGISTER_LINK in top, top


def test_every_decision_records_the_registers_answer() -> None:
    """Q1-Q18 and the known gap were open. Each Answer now records the
    register's decision with its key sources, the clusters that build it,
    the confidence and the register section, and the summary row says it is
    decided. No URL on the page is anything but a register source."""
    rows = register_rows()
    text = signoff_text()
    for decision in DECISIONS:
        register_id = REGISTER_IDS[decision]
        answer = decision_fields(decision)["Answer"]
        assert_records_the_register(answer, register_id, rows[register_id])
        assert summary_cells(text, decision)[3].startswith(f"{DECIDED}: "), decision
    assert re.search(r"\*\*Answer\.\*\*\s+Open\b", text) is None
    sources = {url for row in rows.values() for url in row.sources}
    stray = set(re.findall(r"https?://[^\s>)]+", text)) - sources
    assert stray == set(), stray


def test_the_further_decisions_record_the_registers_answers() -> None:
    """The register's rows the page never asked (the litter checks the
    health-03 hand-off left to the vet, health-06's partial dose, health-07's
    tiers and counting values, health-08's quarantine and drench gap, the
    calendar) each get a section with what the code does today and the
    answer, recorded as for Q1-Q18, and a summary row with the register's
    first affected date. Round 2: where the register's date names a step by
    hand (DROPPED_FIRST_AFFECTED), the row gives the date without it."""
    rows = register_rows()
    text = signoff_text()
    sections = further_sections()
    assert tuple(sections) == FURTHER_DECISIONS, tuple(sections)
    assert set(DROPPED_FIRST_AFFECTED) <= set(FURTHER_DECISIONS)
    further = text.split(f"\n{FURTHER_HEADING}\n", 1)[1].split("\n## ", 1)[0]
    for register_id, section in sections.items():
        heading = section.split("\n", 1)[0]
        assert re.search(r"^\*\*Current behaviour\.\*\* \S", section, re.M), register_id
        assert section.count("**Answer.**") == 1, register_id
        answer = squash(section.split("**Answer.**", 1)[1])
        assert_records_the_register(answer, register_id, rows[register_id])
        (row,) = [line for line in further.splitlines() if line.startswith(f"| [{register_id}](")]
        cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
        assert len(cells) == 3, cells
        assert cells[0] == f"[{register_id}](#{heading_slug(heading)})", cells
        first_affected = rows[register_id].first_affected.split(" Doc:", 1)[0].rstrip(".")
        dropped = DROPPED_FIRST_AFFECTED.get(register_id, "")
        assert first_affected.count(dropped) == 1 if dropped else True, (register_id, dropped)
        assert cells[1] == first_affected.replace(dropped, "", 1), cells
        for step in ("by hand", "manual", "owner list", "interim"):
            assert step not in cells[1], cells
        assert cells[2].startswith(f"{DECIDED}: "), cells


def test_the_intro_says_the_decisions_are_made_and_the_tables_hold_the_code() -> None:
    """The page no longer says the decisions are open. It says who decided
    them and how, that the checked tables keep the code's values until each
    build ships, and how a cluster marks its part built. Round 2: it sends
    the owner to no interim steps, since the farm had no goats when the
    decisions were made."""
    text = signoff_text()
    intro = squash(text.split("\n## ", 1)[0])
    assert "The decisions below are still open" not in intro
    assert "Write the answer and the date on its **Answer** line" not in intro
    for phrase in (
        "On 17 December 2026 the owner ruled that these questions are decided by research for "
        "this farm rather than left to a vet, and every question on this page was decided on "
        f"18 December 2026: the register, with its evidence, is {REGISTER_LINK}.",
        "whom it was first put to (**Who decides**)",
        "Until those clusters ship, the code still does what **Current behaviour** says, and the "
        "checked tables below keep the code's values, not the decided ones.",
        'adds "built by" and its name (for example "built by health-07") to the Answer lines it '
        "completes",
    ):
        assert phrase in intro, phrase
    assert DROPPED_INTERIM_ANCHOR not in intro, intro
    assert "by hand" not in intro, intro


def test_the_domain_model_says_the_decisions_are_settled() -> None:
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    head = squash((DOCS / "domain.md").read_text(encoding="utf-8").split("\n## ", 1)[0])
    assert DOMAIN_DECISIONS_SENTENCE in head
    assert "The open clinical and ration decisions" not in domain


def test_the_q6_and_q13_summaries_keep_their_qualifiers() -> None:
    """The summary cells name who each age or intake is for: the day-7 ET of
    an unprotected dam's kids and the 7-month second PPR and Goat Pox (Q6),
    and the mature does of the 2.5% intake (Q13). The domain model's
    young-stock course says the same of Q6."""
    text = signoff_text()
    q6 = summary_cells(text, "Q6")[3]
    assert "(day 7 for kids of an unprotected dam)" in q6, q6
    assert "second PPR and Goat Pox at 7 months after a first dose under 6 months" in q6, q6
    q13 = summary_cells(text, "Q13")[3]
    assert "below day 100 for mature does (maidens 3.0%)" in q13, q13
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    assert "(for a kid of an unprotected dam, at 7 days old and 28 days later instead)" in domain
    assert "plus a second PPR and Goat Pox dose at 7 months when the first came under 6 months" in (
        domain
    )


def build_plan_clusters() -> tuple[str, ...]:
    """The clusters of the register's build plan, in order."""
    text = REGISTER.read_text(encoding="utf-8")
    plan = text.split("\n## Build plan\n", 1)[1]
    return tuple(re.findall(r"^### (\S+) — ", plan, re.M))


def test_no_page_keeps_an_interim_step_for_a_farm_already_holding_goats() -> None:
    """The owner, 18 December 2026: the farm has no goats yet and the app is
    being built new, so no page tells anyone to work a decided rule by hand
    until its cluster ships. Round 1's interim owner actions (one-off steps
    for December 2026 and early 2027, the March FMD exclusion list, the May
    contingency round, the February worm check and quarantine protocol v2 by
    hand, the interim medicine rules) were removed from the field guide, not
    corrected: no page keeps, links or repeats them. The decisions they stood
    in for stay on the Answer lines and in the register, each with the
    clusters that build it."""
    clusters = build_plan_clusters()
    assert {"signoff-answers", "quarantine-v2", "medicine-register", "hfu-08"} <= set(clusters)
    pages = sorted(path for path in DOCS.glob("*.md") if path != REGISTER)
    names = {"field-workflows.md", "clinical-signoff.md", "domain.md", "deployment.md"}
    assert names | {"README.md"} <= {page.name for page in pages}
    for page in pages:
        text = page.read_text(encoding="utf-8")
        flat = squash(text)
        assert DROPPED_INTERIM_ANCHOR not in text, page.name
        assert DROPPED_INTERIM_HEADING.casefold() not in flat.casefold(), page.name
        for phrase in (*DROPPED_INTERIM_PHRASES, "Owner actions until it is built", "if not built"):
            assert phrase not in flat, (page.name, phrase)
        for cluster in clusters:
            for step in (
                f"until {cluster} ships",
                f"until {cluster} is live",
                f"if {cluster} is not live",
                f"{cluster} is still not live",
            ):
                assert step not in flat, (page.name, step)
    # No section or bold lead of the field guide is a one-off dated step.
    guide = FIELD_WORKFLOWS.read_text(encoding="utf-8")
    dated = re.findall(r"^(?:#{1,6} [^\n]*|\s*- \*\*[^*\n]*)\b202[67]\b", guide, re.M)
    assert dated == [], dated


def owner_actions() -> tuple[str, list[tuple[str, str]]]:
    """The register's owner actions: the paragraph before the list, and each
    bullet's bold lead and action."""
    text = REGISTER.read_text(encoding="utf-8")
    assert f"\n{OWNER_ACTIONS_HEADING}\n" in text, OWNER_ACTIONS_HEADING
    section = text.split(f"\n{OWNER_ACTIONS_HEADING}\n", 1)[1].split("\n## ", 1)[0]
    blocks = [block.strip() for block in section.split("\n\n") if block.strip()]
    assert len(blocks) == 2, blocks
    intro, bullets = blocks
    actions: list[tuple[str, str]] = []
    for line in bullets.splitlines():
        match = re.fullmatch(r"- \*\*(.+?)\*\* — (.+)", line)
        assert match is not None, line
        actions.append((match.group(1), match.group(2)))
    return intro, actions


def test_the_registers_owner_actions_are_the_setup_and_recurring_ones() -> None:
    """The register's owner actions are what research cannot settle and the
    app cannot do, for a farm starting with no goats: the owner's eight
    setup and recurring actions of 18 December 2026, in order, with no
    one-off date and no step for the time before a cluster ships. One
    sentence before them says the interim steps were dropped, and why."""
    intro, actions = owner_actions()
    assert intro.startswith(NO_GOATS_SENTENCE), intro
    assert intro.endswith(".") and ". " not in intro, intro
    assert [lead for lead, _action in actions] == [lead for lead, _phrases in OWNER_ACTIONS]
    for (lead, action), (_lead, phrases) in zip(actions, OWNER_ACTIONS, strict=True):
        for phrase in phrases:
            assert phrase in action, (lead, phrase)
        line = f"{lead} {action}"
        for step in ("interim", "until", "ships", "by hand", "if not built"):
            assert step not in line, (lead, step)
        assert re.search(r"\b20\d\d\b", line) is None, line


def test_the_register_outside_its_owner_actions_is_the_research_runs_copy() -> None:
    """The register is a dated record. Outside its owner actions it is the
    research run's copy of 18 December 2026, byte for byte, the notes on
    interim steps included: the owner actions' first sentence says those
    steps were dropped. A decision that changes later goes into a new
    register, not into this one."""
    text = REGISTER.read_text(encoding="utf-8")
    head, rest = text.split("\n## Owner actions", 1)
    tail = rest.split("\n## Build plan", 1)[1]
    outside = f"{head}\n## Build plan{tail}"
    digest = hashlib.sha256(outside.encode("utf-8")).hexdigest()
    assert digest == REGISTER_OUTSIDE_OWNER_ACTIONS_SHA256, digest
