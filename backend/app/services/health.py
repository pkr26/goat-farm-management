"""Health / vaccination schedule."""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from types import MappingProxyType
from typing import Any, Protocol

from sqlalchemy import Integer, and_, column, exists, literal, or_, select, true, union_all, values
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ..models import (
    SCHEDULE_EVENT_TYPES,
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    Farm,
    HealthEvent,
    HealthEventProduct,
    HealthEventType,
    KiddingRecord,
    KidEntry,
    MovementRestrictionAction,
    ProgrammeTier,
    Task,
    TaskCategory,
    Transaction,
    TransactionCategory,
    TransactionType,
    VaccineTemplate,
    counted_dose_clause,
    live_health_event,
    seller_unverified,
)
from ..models.helpers import (
    QUARANTINE_ET_FOLLOW_UP_TITLE,
    QUARANTINE_GOAT_LIST_PHRASES,
    QUARANTINE_GOAT_LIST_VARIANT_PHRASES,
    QUARANTINE_TT_FOLLOW_UP_TITLE,
)
from ..models.medicine_reference import RESERVE_CODES
from ..seed import VACCINE_TEMPLATE_METADATA, VACCINE_TEMPLATES
from ..utils import add_months, allocate_money, money, today, utcnow
from .herd_series import series_round_programme
from .vaccine_course import (
    counted_course_doses,
    dam_et_protected,
    early_course_dose_counts,
    merge_near_duplicates,
    valid_dose_from,
)

# HealthEvent.type → TransactionCategory: what P&L bucket the spend belongs in.
# TREATMENT/FOOTBATH/VITAMIN/EXAM/FECAL_EXAM → VET (consultation, clinical and
# dung exams, hoof care, tonics).
# VACCINE/DEWORMING → MEDICINE (the actual drug/vaccine spend).
_HEALTH_TYPE_TO_TX_CATEGORY: dict[str, str] = {
    HealthEventType.VACCINE.value: TransactionCategory.MEDICINE.value,
    HealthEventType.DEWORMING.value: TransactionCategory.MEDICINE.value,
    HealthEventType.TREATMENT.value: TransactionCategory.VET.value,
    HealthEventType.FOOTBATH.value: TransactionCategory.VET.value,
    HealthEventType.VITAMIN.value: TransactionCategory.VET.value,
    HealthEventType.EXAM.value: TransactionCategory.VET.value,
    HealthEventType.FECAL_EXAM.value: TransactionCategory.VET.value,
}


# Canonical title of the generated pre-kidding vaccine duty. Owned here (with
# the rest of the programme vocabulary) so services.breeding builds exactly the
# phrase protocol_phrase_of/template_name_for_task recognise; the doe's tag is
# appended as ": {tag_number}" display text and carries no programme meaning.
PRE_KIDDING_VACCINE_TITLE = "Pre-kidding ET+TT vaccine"

# kidding-litter-and-colostrum: the fixed phrases of the vaccine duties a
# kidding puts on the board (services/kidding). Like the pre-kidding title,
# each is followed by ": " and display text (tags, dates), which
# protocol_phrase_of drops, so a tag naming a disease ("PPR-01") never
# decides the duty's programme.
#
# A kid without colostral ET protection gets ET at 7 days old (register Q6),
# with its booster dated 4 weeks later; the booster is its own duty only
# while the kid is still in its dam's purchase quarantine. Both phrases name
# ET alone: the dose is an ET dose, recorded against Enterotoxaemia (ET), and
# an ET-only vial closes the duty (ET never waits for tetanus, register
# H06-PARTIAL); a dose of the farm's ET + TT vial is recorded with a disease
# target naming both, so the kid's tetanus row moves too. A dam whose answer
# to her ET + TT after kidding gave ET only owes the tetanus after kidding
# (services/kidding.close_answered_kidding_doses).
KID_EARLY_ET_TITLE = "Early ET for a kid without colostral protection"
KID_EARLY_ET_BOOSTER_TITLE = "Early ET booster for a kid in quarantine"
# A dam whose ET course is not complete at kidding owes one ET + TT dose at
# the first vaccination session from kidding + 14 (register Q4, the pregnancy
# programme's "Kidding + 14"); one whose pre-kidding dose gave ET but no
# tetanus owes the tetanus (H06-PARTIAL).
POST_KIDDING_ET_TT_TITLE = "ET + TT after kidding"
POST_KIDDING_TT_TITLE = "Tetanus (TT) after kidding"
KID_EARLY_ET_KEY = "kid_early_et"
KID_EARLY_ET_BOOSTER_KEY = "kid_early_et_booster"
POST_KIDDING_ET_TT_KEY = "post_kidding_et_tt"
POST_KIDDING_TT_KEY = "post_kidding_tt"
# The next-due authority a colostrally unprotected kid's first ET dose below
# the valid window is stored with, however it is recorded, unless the record
# gives its own date (services/kidding.kid_early_et_first_doses): the booster
# 4 weeks later is the farm's protocol for a kid without colostral protection.
KID_EARLY_ET_NEXT_DUE_AUTHORITY = "Farm protocol: dam not protected"
# herd-vaccines-01-cadence (register CAL-ET-HS, Q5): the fixed phrase the
# cadence's 1 May round title starts with (services/cadence
# _SERIES_ROUND_TITLES). The round asks ET only: its server-owned components
# are ['Enterotoxaemia (ET)'], and the title rule reads this phrase as ET too
# (template_names_for_task), so the two agree on every cadence title. The
# phrase names neither tetanus nor HS: the year and the display text after
# it are never scanned.
PREMONSOON_ET_ROUND_TITLE = "ET pre-monsoon round"
# quarantine-v2: the goat-list steps' phrases (models/helpers
# QUARANTINE_GOAT_LIST_PHRASES), each followed by ": " and the tags it lists,
# which protocol_phrase_of drops, so a tag naming a disease ("PPR-01") never
# decides the step's programme.
_FIXED_PHRASE_TITLES = (
    PRE_KIDDING_VACCINE_TITLE,
    KID_EARLY_ET_BOOSTER_TITLE,
    KID_EARLY_ET_TITLE,
    POST_KIDDING_ET_TT_TITLE,
    POST_KIDDING_TT_TITLE,
    PREMONSOON_ET_ROUND_TITLE,
    *QUARANTINE_GOAT_LIST_PHRASES,
    *QUARANTINE_GOAT_LIST_VARIANT_PHRASES,
)

# Herd-level VACCINE rounds whose programme items are server-owned data, not
# title text (health-03). A young-stock cohort round names its components in
# ``title_args["components"]`` (exact VaccineTemplate names, in course order);
# its English title is display text only and is never scanned for aliases.
YOUNG_STOCK_FIRST_DOSE_ROUND_KEY = "young_stock_first_dose_round"
# dated-repeats-and-young-stock-guards (register KNOWN-GAP): the booster round
# is the 'booster and repeat round' (key kept): it also lists the dated repeats
# of boosted FMD and ET courses (services/young_stock).
YOUNG_STOCK_BOOSTER_ROUND_KEY = "young_stock_booster_round"
# dated-repeats-and-young-stock-guards (register Q6, Q17): the kids' second
# PPR and Goat Pox dose at 7 months after a first dose given under 6 months.
YOUNG_STOCK_SECOND_DOSE_ROUND_KEY = "young_stock_second_dose_round"
YOUNG_STOCK_ROUND_KEYS: frozenset[str] = frozenset(
    {
        YOUNG_STOCK_FIRST_DOSE_ROUND_KEY,
        YOUNG_STOCK_BOOSTER_ROUND_KEY,
        YOUNG_STOCK_SECOND_DOSE_ROUND_KEY,
    }
)
# H08-GAP (register, decided 18 December 2026): the programmes a drench is
# kept at least DEWORM_VACCINE_WARN_DAYS (services/health_rounds) away from, in
# either order. dated-repeats-and-young-stock-guards moved the tuple to this
# leaf module, so the kids' rounds read the same programmes for their
# give-from day (services/young_stock.give_from_day: a kids' step holding one
# of them is given from the 10th in a worm-check month); health_rounds
# re-exports it.
DEWORM_GAP_PROGRAMMES: tuple[str, ...] = (
    "PPR",
    "Goat Pox",
    "FMD",
    "Haemorrhagic Septicaemia (HS)",
    "CCPP",
)
# The herd-level round a purchase batch's release issues for the vaccines the
# herd had while the batch was in quarantine and its protocol never gives
# (CCPP, HS as seeded): services/health_rounds.py. Like a young-stock round it
# names its components in ``title_args["components"]`` (server-owned), with
# the batch, the source rounds and their age gate.
QUARANTINE_CATCH_UP_ROUND_KEY = "quarantine_release_catch_up_round"
# hfu-09: the herd-level round a voided health record issues for the vaccines
# its animals now owe (services/health_void.py). Its components, animals and
# per-component rule are server-owned args (services/health_rounds
# void_catch_up_of).
VOID_CATCH_UP_ROUND_KEY = "health_record_void_catch_up_round"
# herd-round-deferrals-and-spacing: the herd-level round the cadence issues on
# a vaccination session day (the 1st or the 15th) or a Bakrid catch-up day for
# the doses the one deferral rule held back and that are now owed
# (services/health_rounds.owed_doses). Its components, the session and the
# animals it lists are server-owned args (owed_session_of).
OWED_DOSE_SESSION_ROUND_KEY = "owed_vaccine_dose_session"
# The vet's look at a goat that failed the vaccination fitness check twice
# (a HEALTH_CHECK duty routed to the VET role; services/health_rounds).
VACCINE_FITNESS_VET_REVIEW_KEY = "vaccine_fitness_vet_review"


def _words(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[a-z0-9]+", text.lower()))


def target_is_blank(target: str | None) -> bool:
    """health-06: the one definition of a blank disease target.

    A target is blank when it has no recognised token, a word of ASCII
    letters or digits (_words): empty, a dash, or a disease name written in
    Telugu. A blank target names no programme, so it never matches or covers
    one by its text: the linked duty, the chosen schedule template or the
    confirmed ``schedule_components`` decide what the record names (what it
    then counts for is record_programme_names: a pre-kidding dose counts for
    its course, ET and Tetanus, whatever its ticks). Every
    reader of a target's text goes through this rule
    (target_matches_template, target_matches_task, target_matches_programme,
    preferred_template_for_target, record_programme_names,
    health_rounds.recorded_components and the record route).
    """
    return not _words(target or "")


def _normalize(text: str) -> str:
    return " ".join(text.lower().replace("+", " + ").split())


def _has_alias(words: tuple[str, ...], *aliases: str) -> bool:
    """Match complete words/phrases, never substrings inside another word."""
    for alias in aliases:
        alias_words = _words(alias)
        if not alias_words:
            continue
        width = len(alias_words)
        windows = range(len(words) - width + 1)
        if any(words[index : index + width] == alias_words for index in windows):
            return True
    return False


def protocol_phrase_of(title: str) -> str:
    """The operator-free portion of an auto-generated health-duty title.

    Generated titles wrap user text around a fixed protocol phrase: the
    quarantine schedule prefixes ``[Batch #{batch id}] `` (legacy rows may
    still carry a supplier-bearing ``[{supplier} #{batch id}] `` prefix) and
    the pre-kidding duty, and since kidding-litter-and-colostrum the
    kidding's vaccine duties (_FIXED_PHRASE_TITLES), append ``: {tag}`` and
    more display text. A supplier or tag naming
    another disease ("PPR Traders", a doe tagged "PPR-01") must never decide
    which programme item the duty belongs to, so both wrappers are removed
    before any alias scan.
    """
    phrase = title
    if phrase.startswith("["):
        # A supplier may itself contain "]"; the generated prefix always ends
        # at the LAST one, because no protocol phrase contains a bracket.
        closing = phrase.rfind("]")
        if closing != -1:
            phrase = phrase[closing + 1 :]
    phrase = phrase.strip()
    for fixed in _FIXED_PHRASE_TITLES:
        if phrase.startswith(fixed):
            return fixed
    return phrase


def template_names_for_task(title: str, category: str) -> tuple[str, ...]:
    """Seeded templates an auto-generated health duty may be recorded against.

    The task is the authoritative link; free text remains useful as a product
    note but cannot silently complete a different programme item — which is
    also why only the protocol phrase of the title is scanned. Most duties map
    to exactly one item. A round a farm or a test declares with a title
    naming ET and HS ("ET + HS pre-monsoon round") requires both component
    vaccines for every included animal; either component can be recorded as
    partial evidence, and the coverage ledger decides when the round is
    complete. The cadence's own May round asks ET only
    (herd-vaccines-01-cadence: its fixed phrase PREMONSOON_ET_ROUND_TITLE).
    """
    words = _words(protocol_phrase_of(title))
    if category == HealthEventType.DEWORMING.value:
        return ("Deworming",)
    if _has_alias(words, "ppr", "peste des petits"):
        return ("PPR",)
    if _has_alias(words, "goat pox", "goatpox"):
        return ("Goat Pox",)
    if _has_alias(words, "fmd", "foot and mouth"):
        return ("FMD",)
    et_matches = _has_alias(words, "et", "enterotoxaemia", "enterotoxemia")
    tt_matches = _has_alias(words, "tt", "tetanus", "tetanus toxoid")
    hs_matches = _has_alias(words, "hs", "haemorrhagic septicaemia", "hemorrhagic septicemia")
    if _has_alias(words, "pre kidding") and et_matches and tt_matches:
        return ("ET + TT pre-kidding",)
    if et_matches and hs_matches:
        return ("Enterotoxaemia (ET)", "Haemorrhagic Septicaemia (HS)")
    if hs_matches:
        return ("Haemorrhagic Septicaemia (HS)",)
    if _has_alias(words, "ccpp", "contagious caprine pleuropneumonia"):
        return ("CCPP",)
    if et_matches and tt_matches:
        # The combined ET + Tetanus vial is recorded against ET (the
        # quarantine ET + TT steps; kidding-litter-and-colostrum: the ET + TT
        # a dam owes after kidding).
        return ("Enterotoxaemia (ET)",)
    # kidding-litter-and-colostrum: the kidding's single-vaccine duties, by
    # their fixed phrase only (any other title naming ET or tetanus alone
    # still names no programme): a kid's early ET and its quarantine booster
    # are ET doses, and the tetanus a dam owes after kidding when her
    # pre-kidding dose gave ET only (register H06-PARTIAL) a tetanus dose.
    phrase = protocol_phrase_of(title)
    if phrase in (KID_EARLY_ET_TITLE, KID_EARLY_ET_BOOSTER_TITLE):
        return (ET_TEMPLATE,)
    # herd-vaccines-01-cadence: the cadence's 1 May round, ET only.
    if phrase == PREMONSOON_ET_ROUND_TITLE:
        return (ET_TEMPLATE,)
    if phrase == POST_KIDDING_TT_TITLE:
        return (TETANUS_TEMPLATE,)
    # quarantine-v2 (H06-PARTIAL, R24): the follow-up of a one-vaccine ET + TT
    # record gives its one missing vaccine.
    if phrase == QUARANTINE_TT_FOLLOW_UP_TITLE:
        return (TETANUS_TEMPLATE,)
    if phrase == QUARANTINE_ET_FOLLOW_UP_TITLE:
        return (ET_TEMPLATE,)
    return ()


def combined_product_components(title: str, category: str) -> tuple[str, ...]:
    """The vaccines one dose of a combined-product duty administers
    (health-06): what its record must name or confirm to close the duty.

    A VACCINE duty whose protocol phrase names both ET and tetanus is one
    combined vial: the quarantine's ET + TT steps (dose 1 on day 4, the
    day-25 booster and their catch-ups) and the pre-kidding "ET+TT" duty and
    its booster administer (Enterotoxaemia
    (ET), Tetanus (TT)). Its record must name both (target_matches_task) or
    confirm both (``schedule_components``): ET alone, or a target the server
    cannot read, never closes it, and there is no partial close (one vaccine
    is recorded without the duty). Every other duty: (). Only the protocol
    phrase is scanned, as by every alias rule; a herd round is never read
    this way (its components are its round's).

    This is not what the record counts for. That is programmes_given_by_task
    (record_programme_names), which follows the record's link: a quarantine
    ET + TT dose, linked to ET, counts for ET and TT; a pre-kidding dose counts for
    its course and, since hfu-08 (register Q4), for ET and TT as well, so the
    doe's ET and Tetanus schedule rows show it, and dose_gives_et reads it as
    an ET dose. docs/field-workflows.md and docs/domain.md say so per duty,
    held to this by tests/test_health_06_component_evidence.py.
    """
    if category != HealthEventType.VACCINE.value:
        return ()
    words = _words(protocol_phrase_of(title))
    if _has_alias(words, "et", "enterotoxaemia", "enterotoxemia") and _has_alias(
        words, "tt", "tetanus", "tetanus toxoid"
    ):
        return (ET_TEMPLATE, TETANUS_TEMPLATE)
    return ()


def title_gives_tetanus(title: str) -> bool:
    """The duty's protocol phrase also names tetanus: an ET + Tetanus product
    (the quarantine protocol's ET + TT steps).

    template_names_for_task records such a duty against Enterotoxaemia (ET)
    alone, so a herd round's ET dose matches it by template, yet that dose
    gave no tetanus (hfu-17). Only the protocol phrase is scanned, like every
    other alias rule.
    """
    return _has_alias(_words(protocol_phrase_of(title)), "tt", "tetanus", "tetanus toxoid")


# health-fu-03: the seeded programmes whose dose gives enterotoxaemia (ET)
# toxoid: the herd's ET (the quarantine's ET + TT steps, the May
# ET round, the kids' 4-month course) and the pre-kidding ET + TT.
ET_TEMPLATE = "Enterotoxaemia (ET)"
TETANUS_TEMPLATE = "Tetanus (TT)"
PRE_KIDDING_ET_TEMPLATE = "ET + TT pre-kidding"
ET_TEMPLATES: frozenset[str] = frozenset({ET_TEMPLATE, PRE_KIDDING_ET_TEMPLATE})
# hfu-08 (register Q4: "the pre-kidding dose counts as ET and TT
# everywhere"): a pre-kidding ET + TT dose is one vial of both vaccines, and
# it is the doe's yearly ET and TT dose. Every dose reader counts it for these
# programmes as well as for the pre-kidding course: record_programme_names
# (the schedule page, a void, a catch-up), the herd rounds' credit
# (services/health_rounds) and the kids' course (services/young_stock).
PRE_KIDDING_COUNTS_AS: frozenset[str] = frozenset({ET_TEMPLATE, TETANUS_TEMPLATE})


def dose_template_names(name: str) -> frozenset[str]:
    """The programmes whose linked records are doses of ``name`` (hfu-08):
    ``name`` itself, and for ET and Tetanus also the pre-kidding ET + TT
    (PRE_KIDDING_COUNTS_AS). The set-based dose rules (a herd round's credit,
    the kids' course) read the records linked to these templates."""
    if name in PRE_KIDDING_COUNTS_AS:
        return frozenset({name, PRE_KIDDING_ET_TEMPLATE})
    return frozenset({name})


# Two ET doses this close together are a double dose, not a course: the kids'
# ET booster comes 18 or more days after the first dose (young_stock) and the
# pre-kidding booster is scheduled 15 days after the first (services/breeding
# PRE_KIDDING_BOOSTER_GAP_DAYS). A pregnant arrival's pre-kidding ET + TT can
# fall within days of her batch's ET + TT steps, so the recording guard
# (api/health.py ET_REPEAT_DETAIL), the batch review's PRE_KIDDING_ET mark and
# the pre-kidding duty's clause use this window. A warning window pending the
# vet's word (docs/clinical-signoff.md Q14), not a label interval.
ET_REPEAT_WINDOW_DAYS = 14
# The pre-kidding booster duty keeps its date when the first dose is given
# late (the record route refuses a linked dose before its due date, so the
# first dose is only ever late), and the batch's day-4 ET + TT dose 1 can be
# given in place of the first dose. A dose recorded from the booster duty is
# her course's second dose, not a repeat, when the course's only ET dose came
# at least this many days before it: a first dose up to 5 days late leaves
# the booster on its own day (api/health.nearest_et_doses). Closer than this,
# or a third ET dose in the course, the guard still asks for the vet's word.
# A course spacing pending the vet's word (Q14), not a label interval.
ET_COURSE_BOOSTER_MIN_GAP_DAYS = 10
PRE_KIDDING_BOOSTER_TITLE_KEY = "pre_kidding_vaccine_booster"

# dated-repeats-and-young-stock-guards (register KNOWN-GAP, CAL-ET-HS, Q2,
# decided 18 December 2026): the farm protocol's dated ET repeats for the
# growing stock that eats concentrate, written by the record route when no
# date was typed (et_protocol_next_dues) and read by every reader through one
# rule (et_protocol_due): a meat male (a finisher) is repeated
# ET_FINISHER_FIRST_REPEAT_MONTHS after the dose that completes his course,
# then every ET_FINISHER_REPEAT_MONTHS; a young female in the kid and
# foundation pens (a grower) every ET_GROWER_REPEAT_MONTHS until she is bred.
# Goats lose clostridial antitoxin quickly (MSD: boosters every 3-4 months
# after the primary course; Uzal and Kelly: re-vaccinate 2-3 months after it),
# and these goats eat a high-concentrate ration for months.
ET_FINISHER_FIRST_REPEAT_MONTHS = 3
ET_FINISHER_REPEAT_MONTHS = 4
ET_GROWER_REPEAT_MONTHS = 4
ET_PROTOCOL_FINISHER = "finisher"
ET_PROTOCOL_GROWER = "grower"
# The next-due authorities the record route stores a protocol date with,
# compared by equality (a hand-typed copy is read as the protocol's: owner
# sign-off R15). Any other authority is the vet's date, which the protocol
# never replaces. 'Farm protocol: dam not protected' (the kid-early ET booster)
# is a booster date, not one of these.
ET_FINISHER_NEXT_DUE_AUTHORITY = "Farm protocol: finisher ET"
ET_GROWER_NEXT_DUE_AUTHORITY = "Farm protocol: grower ET"
ET_PROTOCOL_AUTHORITIES: Mapping[str, str] = MappingProxyType(
    {
        ET_FINISHER_NEXT_DUE_AUTHORITY: ET_PROTOCOL_FINISHER,
        ET_GROWER_NEXT_DUE_AUTHORITY: ET_PROTOCOL_GROWER,
    }
)
ET_PROTOCOL_AUTHORITY_OF: Mapping[str, str] = MappingProxyType(
    {group: authority for authority, group in ET_PROTOCOL_AUTHORITIES.items()}
)
# Owner sign-off R30: an ET course completed below ET's valid window (a
# colostrally unprotected kid's day-7 and day-35 doses) does not start the
# protocol clock. Such a kid's next ET comes in the month it turns ET's
# first-dose age (2 months), and the protocol counts from that dose: doses in
# its first weeks may not take while its mother's antibodies last (de la Rosa
# 1997; Simpson 2018). False reads the register's Day-7 row literally (the
# day-35 dose completes the course for the protocol too).
ET_EARLY_COURSE_RESTARTS_PROTOCOL = True
# A dated repeat (a vet's or the protocol's date on a boosted course) is never
# asked sooner than this many days after the latest dose: one day more than
# the inclusive ET repeat guard (ET_REPEAT_WINDOW_DAYS), so the record route
# never refuses a dose its round listed (owner sign-off R21). A protocol date
# is never before the first 1st of a month at least this long after the dose.
DATED_REPEAT_MIN_DAYS = ET_REPEAT_WINDOW_DAYS + 1


def is_pre_kidding_booster_duty(task: Task) -> bool:
    """The pre-kidding ET + TT booster duty (services/breeding
    _schedule_pregnancy_duties): by its title key, or for a row stored before
    title keys by its English title (as health_rounds.pregnancy_notes reads a
    pre-kidding duty)."""
    if task.category != TaskCategory.VACCINE.value:
        return False
    if task.title_key is not None:
        return task.title_key == PRE_KIDDING_BOOSTER_TITLE_KEY
    return task.title.startswith(f"{PRE_KIDDING_VACCINE_TITLE} booster")


def dose_gives_et(
    *,
    template_name: str | None,
    schedule_template_name: str | None,
    product_name: str | None,
    disease_target: str | None,
) -> bool:
    """A VACCINE dose that gives ET (health-fu-03): its linked template is an
    ET programme; with no linked template, its recorded template name is one,
    or its product or target text names ET the way the schedule's
    compatibility match reads a pre-linkage row (_legacy_event_matches)."""
    if template_name is not None:
        return template_name in ET_TEMPLATES
    return any(
        _legacy_event_matches(
            name,
            event_type=HealthEventType.VACCINE.value,
            schedule_template_name=schedule_template_name,
            product_name=product_name,
            disease_target=disease_target,
        )
        for name in sorted(ET_TEMPLATES)
    )


async def et_dose_dates(
    db: AsyncSession,
    *,
    farm_id: int,
    animal_ids: Sequence[int],
    start: date,
    end: date,
    include_seller: bool = True,
) -> dict[int, list[date]]:
    """Each animal's ET-giving VACCINE dose dates (dose_gives_et) from
    ``start`` through ``end``, newest first, one entry per dose (health-fu-03).

    One statement over these animals' live VACCINE events in the window: a
    voided record (hfu-09) gave no dose, so the ET repeat guard, the
    et-repeat-check, the pre-kidding duties' clause and the reviews' ET marks
    never name it.
    """
    ids = sorted(set(animal_ids))
    if not ids or start > end:
        return {}
    rows = await db.execute(
        select(
            HealthEvent.animal_id,
            HealthEvent.date,
            VaccineTemplate.name,
            HealthEvent.schedule_template_name,
            HealthEvent.product_name,
            HealthEvent.disease_target,
        )
        .outerjoin(VaccineTemplate, VaccineTemplate.id == HealthEvent.schedule_template_id)
        .where(
            HealthEvent.farm_id == farm_id,
            HealthEvent.animal_id.in_(ids),
            HealthEvent.type == HealthEventType.VACCINE.value,
            HealthEvent.date >= start,
            HealthEvent.date <= end,
            live_health_event(),
            # quarantine-v2 (R9 (3)): a seller's uncarded vaccine is history
            # only; a carded one is a dose (a batch duty's refusal ignores
            # every seller dose: include_seller False).
            counted_dose_clause(),
            HealthEvent.given_before_purchase.is_(False) if not include_seller else true(),
        )
        .order_by(HealthEvent.animal_id, HealthEvent.date.desc(), HealthEvent.id.desc())
    )
    found: dict[int, list[date]] = {}
    for animal_id, dose_day, template_name, recorded_name, product, target in rows.all():
        if animal_id is None or not dose_gives_et(
            template_name=template_name,
            schedule_template_name=recorded_name,
            product_name=product,
            disease_target=target,
        ):
            continue
        found.setdefault(animal_id, []).append(dose_day)
    return found


def template_name_for_task(title: str, category: str) -> str | None:
    """Canonical (primary) template inferred from an auto-generated health task."""
    names = template_names_for_task(title, category)
    return names[0] if names else None


def is_young_stock_round(task: Task) -> bool:
    """A herd-level young-stock cohort round (health-03)."""
    return (
        task.title_key in YOUNG_STOCK_ROUND_KEYS
        and task.category == HealthEventType.VACCINE.value
        and task.animal_id is None
        and task.purchase_batch_id is None
    )


def is_quarantine_catch_up_round(task: Task) -> bool:
    """A herd-level catch-up round issued by a purchase batch's release (hfu-02)."""
    return (
        task.title_key == QUARANTINE_CATCH_UP_ROUND_KEY
        and task.category == HealthEventType.VACCINE.value
        and task.animal_id is None
        and task.purchase_batch_id is None
    )


def is_void_catch_up_round(task: Task) -> bool:
    """A herd-level catch-up round issued by a voided health record (hfu-09)."""
    return (
        task.title_key == VOID_CATCH_UP_ROUND_KEY
        and task.category == HealthEventType.VACCINE.value
        and task.animal_id is None
        and task.purchase_batch_id is None
    )


def is_owed_session_round(task: Task) -> bool:
    """A herd-level round of owed doses (herd-round-deferrals-and-spacing)."""
    return (
        task.title_key == OWED_DOSE_SESSION_ROUND_KEY
        and task.category == HealthEventType.VACCINE.value
        and task.animal_id is None
        and task.purchase_batch_id is None
    )


def herd_programme_round_programme(task: Task) -> str | None:
    """herd-vaccines-01-cadence: the programme a herd-level VACCINE round
    of the whole-herd calendar (a WHOLE_HERD_SERIES round key: FMD, the May
    ET round, PPR, Goat Pox) or a farm's first PPR or Goat Pox round
    (FIRST_ROUND_KEYS) gives, by its title key (herd_series
    series_round_programme); None for every other duty."""
    if (
        task.category != HealthEventType.VACCINE.value
        or task.animal_id is not None
        or task.purchase_batch_id is not None
    ):
        return None
    return series_round_programme(task.title_key)


def _declares_components(task: Task) -> bool:
    return isinstance(task.title_args, dict) and "components" in task.title_args


def has_server_owned_components(task: Task) -> bool:
    """A herd round whose programmes are its ``title_args["components"]``:
    the young-stock, catch-up and owed-dose rounds, and
    (herd-vaccines-01-cadence) a calendar or first round whose args declare
    its components (every round the cadence issues; a keyed row without
    them, declared by hand, keeps the title rule)."""
    return (
        is_young_stock_round(task)
        or is_quarantine_catch_up_round(task)
        or is_void_catch_up_round(task)
        or is_owed_session_round(task)
        or (herd_programme_round_programme(task) is not None and _declares_components(task))
    )


def server_owned_components(title_args: object) -> tuple[str, ...]:
    """``title_args["components"]`` when it is a non-empty list of names, else ()."""
    components = title_args.get("components") if isinstance(title_args, dict) else None
    if (
        not isinstance(components, list)
        or not components
        or not all(isinstance(item, str) and item.strip() for item in components)
    ):
        return ()
    return tuple(components)


def programme_components_for_task(task: Task) -> tuple[str, ...]:
    """Seeded programme items a health duty may be recorded against.

    Task-aware wrapper of template_names_for_task: a young-stock cohort round
    carries its components as server-owned args, because one round can name
    several first doses (FMD, PPR and Goat Pox at 3 months) and the title
    alias scan stops at the first programme it recognizes. A quarantine
    catch-up round (hfu-02) names its components the same way. Malformed
    args yield no programme instead of a guess from the display title. Every
    other duty keeps the protocol-phrase title rule.

    herd-vaccines-01-cadence: a calendar round or a farm's first round
    declares its one component, and it must be its title key's programme
    (herd_programme_round_programme): anything else (another programme, an
    empty or malformed list) gives no programme, so the round fails closed
    (no snapshot, no start, no linked record).
    """
    if has_server_owned_components(task):
        components = server_owned_components(task.title_args)
        keyed = herd_programme_round_programme(task)
        if keyed is not None and components != (keyed,):
            return ()
        return components
    return template_names_for_task(task.title, task.category)


def target_matches_programme(target: str, task: Task) -> bool:
    """Validate an explicitly supplied disease target against the whole duty.

    A multi-component young-stock or quarantine catch-up round is recorded
    one component per event, like a declared ET + HS round: a target
    naming any one of its components is a faithful record of part of it, and
    the coverage ledger decides when the round is complete. Combined products
    keep their rule through target_matches_task (an ET + TT duty needs both
    named).
    """
    if not has_server_owned_components(task):
        return target_matches_task(target, task.title, task.category)
    if target_is_blank(target):
        return True
    return any(
        target_matches_template(target, component)
        for component in programme_components_for_task(task)
    )


def preferred_template_for_target(target: str, template_names: tuple[str, ...]) -> str:
    """Component template an explicitly recorded target names, when it names one.

    For a combined round (a declared ET + HS round) the closing event usually
    records a single component: bind the template whose programme the target
    actually names instead of defaulting to the pair's first element. A blank
    or unmatched
    target falls back to the primary (health-06: blank by target_is_blank,
    so a target the server cannot read names nothing).
    """
    if template_names:
        if not target_is_blank(target):
            for name in template_names:
                if target_matches_template(target, name):
                    return name
        return template_names[0]
    return ""


def target_matches_template(target: str, template_name: str) -> bool:
    """Validate only an explicitly supplied target; a blank target is filled
    by the linked task's canonical template rather than guessed from a brand.
    Blank is target_is_blank (health-06): a target with no recognised token
    names nothing, so it matches whatever the record is linked to."""
    if target_is_blank(target):
        return True
    target_words = _words(target)

    et_matches = _has_alias(target_words, "et", "enterotoxaemia", "enterotoxemia")
    tt_matches = _has_alias(target_words, "tt", "tetanus", "tetanus toxoid")
    if template_name == "ET + TT pre-kidding":
        # A combined duty is complete only when both vaccine components were
        # explicitly recorded. "ET" alone must never close the TT half.
        return et_matches and tt_matches
    if template_name == "Enterotoxaemia (ET)":
        return et_matches
    if template_name == "FMD":
        return _has_alias(target_words, "fmd", "foot and mouth")
    if template_name == "PPR":
        return _has_alias(target_words, "ppr", "peste des petits")
    if template_name == "Goat Pox":
        return _has_alias(target_words, "goat pox", "goatpox")
    if template_name == "Deworming":
        return any(word.startswith("deworm") for word in target_words)
    # A template that advertises its own abbreviation — "Haemorrhagic
    # Septicaemia (HS)" — must accept it: the read/inference path already does
    # (_legacy_event_matches), so rejecting it here would punish the more
    # precise entry while a blank target is accepted.
    abbrev_match = re.search(r"\(([^)]+)\)", template_name)
    aliases = [template_name.split("(")[0]]
    if abbrev_match:
        aliases.append(abbrev_match.group(1))
    return _has_alias(target_words, *aliases)


def canonical_target_for_task(title: str, category: str) -> str | None:
    """Disease/programme target represented by an auto-generated duty.

    Quarantine's ET + Tetanus duty is stored against the seeded ET schedule
    template, but its factual target still has two required components. A
    declared round naming ET and HS names both of its components too (the
    cadence's own May round asks ET only: herd-vaccines-01-cadence).
    """
    template_name = template_name_for_task(title, category)
    if template_name is None:
        return None
    words = _words(protocol_phrase_of(title))
    et_matches = _has_alias(words, "et", "enterotoxaemia", "enterotoxemia")
    tt_matches = _has_alias(words, "tt", "tetanus", "tetanus toxoid")
    hs_matches = _has_alias(words, "hs", "haemorrhagic septicaemia", "hemorrhagic septicemia")
    if et_matches and tt_matches:
        return "Enterotoxaemia (ET) + Tetanus (TT)"
    if et_matches and hs_matches:
        return "Enterotoxaemia (ET) + Haemorrhagic Septicaemia (HS)"
    return template_name


def target_matches_task(target: str, title: str, category: str) -> bool:
    """Validate an explicitly supplied target against the complete duty.

    The schedule template alone is insufficient for quarantine's combined
    ET + Tetanus item because that duty deliberately reuses the seeded ET
    template. An empty target remains valid and is canonicalised by the API.

    health-06: a non-empty target with no recognised token (target_is_blank:
    a dash, or the name written in Telugu) names nothing this server can
    read. On a combined-product duty (combined_product_components) it cannot
    say the dose gave both vaccines, so it fails closed; the record route
    then takes it only with both vaccines confirmed in
    ``schedule_components``. On any other duty it names no other programme,
    and the duty's own decides.
    """
    if target_is_blank(target):
        return not target.strip() or not combined_product_components(title, category)
    target_words = _words(target)
    task_words = _words(protocol_phrase_of(title))
    task_has_et = _has_alias(task_words, "et", "enterotoxaemia", "enterotoxemia")
    task_has_tt = _has_alias(task_words, "tt", "tetanus", "tetanus toxoid")
    task_has_hs = _has_alias(task_words, "hs", "haemorrhagic septicaemia", "hemorrhagic septicemia")
    if task_has_et and task_has_tt:
        target_has_et = _has_alias(target_words, "et", "enterotoxaemia", "enterotoxemia")
        target_has_tt = _has_alias(target_words, "tt", "tetanus", "tetanus toxoid")
        return target_has_et and target_has_tt
    if task_has_et and task_has_hs:
        # Either component of a declared ET + HS round is a faithful record
        # of (half of) the sweep; a target naming neither is wrong.
        target_has_et = _has_alias(target_words, "et", "enterotoxaemia", "enterotoxemia")
        target_has_hs = _has_alias(
            target_words, "hs", "haemorrhagic septicaemia", "hemorrhagic septicemia"
        )
        return target_has_et or target_has_hs
    template_name = template_name_for_task(title, category)
    return template_name is None or target_matches_template(target, template_name)


def place_movement_restriction(
    db: AsyncSession,
    animal: Animal,
    *,
    disease_target: str,
    restriction_reason: str,
    action_reference: str,
    acted_by_id: int | None,
    health_event_id: int | None = None,
    acted_at: datetime | None = None,
) -> MovementRestrictionAction:
    """Start and audit a new scheduled-disease restriction episode.

    A later placement supersedes an earlier still-open episode by advancing
    the monotonic version; it does not fabricate a clearance for the older
    concern. Only a referenced explicit clearance appends ``CLEARED``.
    """
    target = disease_target.strip()
    if not target:
        raise ValueError("A suspected scheduled disease requires a disease target")
    animal.restriction_version = (animal.restriction_version or 0) + 1
    animal.suspected_scheduled_disease = True
    animal.suspected_disease = target
    animal.movement_restricted = True
    animal.restriction_reason = restriction_reason
    # Like the clearance route's own episode-scoping, these three columns
    # describe the CURRENT episode only: leaving a previous episode's
    # clearance attached to a freshly placed hold would present an active
    # restriction as already authoritatively cleared. The historical fact is
    # preserved on the CLEARED action row for that episode.
    animal.restriction_cleared_at = None
    animal.restriction_cleared_by_id = None
    animal.restriction_clearance_reference = None
    action = MovementRestrictionAction(
        farm_id=animal.farm_id,
        animal_id=animal.id,
        restriction_version=animal.restriction_version,
        action="PLACED",
        acted_at=acted_at or utcnow(),
        acted_by_id=acted_by_id,
        action_reference=action_reference,
        disease_target=target,
        health_event_id=health_event_id,
    )
    db.add(action)
    return action


async def validated_template(
    db: AsyncSession,
    template_name: str | None,
    event_type: str,
) -> VaccineTemplate | None:
    """Return an exact seeded template or reject a free-form override.

    health-07: a template is recorded as its own ``event_type`` (DEWORMING
    for deworming, TREATMENT for the anti-coccidial drench, VACCINE for every
    vaccine), so a drench is no longer filed as a vaccine.
    """
    if not template_name:
        return None
    if event_type not in SCHEDULE_EVENT_TYPES:
        raise ValueError(
            "A schedule template is valid only for vaccine, deworming or treatment events"
        )
    template = (
        await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == template_name))
    ).scalar_one_or_none()
    if template is None:
        raise ValueError("Unknown schedule template")
    if template.event_type != event_type:
        if template.event_type == HealthEventType.DEWORMING.value:
            raise ValueError("Deworming template requires a DEWORMING event")
        if template.event_type == HealthEventType.TREATMENT.value:
            raise ValueError("Treatment template requires a TREATMENT event")
        raise ValueError("Vaccine template requires a VACCINE event")
    return template


async def canonical_treatment_programme(db: AsyncSession, name: str | None) -> str | None:
    """The TREATMENT programme (health-07: the anti-coccidial drench) a
    treatment's schedule name names, as record_programme_names reads it
    (``_normalize``: case and spacing), or None (one statement).

    medicine-register (I28): the record route and the medicine check store
    and link that programme's exact name in its place, so the medicine rules,
    the link and every dose reader name the same programme ("anti-coccidial
    drench" is the drench, its 116-day floor and its heap included); any
    other schedule name on a treatment stays free text."""
    wanted = _normalize(name or "")
    if not wanted:
        return None
    names = (
        await db.execute(
            select(VaccineTemplate.name)
            .where(VaccineTemplate.event_type == HealthEventType.TREATMENT.value)
            .order_by(VaccineTemplate.id)
        )
    ).scalars()
    return next((str(found) for found in names if _normalize(str(found)) == wanted), None)


@dataclass(frozen=True)
class RowMedicine:
    """One goat's medicine facts in a submission (medicine-register): what
    she was given and her hold, computed by services/medicines from her own
    given products, stored on her row in the same INSERT. ``product_links``
    are (product_id, position, given) in canonical position order."""

    substances: tuple[str, ...]
    withdrawal_until: date | None
    withdrawal_rule_until: date | None
    withdrawal_rule: str | None
    course_days: int | None
    manure_heap_until: date | None
    medicine_cautions: tuple[str, ...]
    product_links: tuple[tuple[int, int, bool], ...] = ()
    # medicine-fu-01: how the row's prescription stands (PRESCRIBED, MISSING,
    # SELLER; None: no antibiotic, NSAID, tick fever medicine or refused
    # drug), and each given product's dose basis (product_id -> the dose the
    # medicine check showed, services/medicines.ProductDose).
    prescription_state: str | None = None
    product_doses: Mapping[int, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NextDueOverride:
    """One animal's own next-due provenance in a submission
    (kidding-litter-and-colostrum, register Q6): a colostrally unprotected
    kid's first ET dose below the valid window is stored with its booster
    dated 28 days later on the farm protocol, while the submission's other
    animals keep the date the form gave. The four values satisfy
    ck_health_events_next_due_provenance together: a dated next-due always
    carries its schedule's name and an authority, and the name its id."""

    next_due_date: date
    next_due_authority: str
    schedule_template_id: int
    schedule_template_name: str


async def record_health_event(
    db: AsyncSession,
    farm: Farm,
    animals: list[Animal],
    event_date: date,
    event_type: str,
    product_name: str,
    disease_target: str,
    dose: str,
    route: str,
    vet_name: str,
    total_cost: float | None,
    next_due_date: date | None,
    schedule_template_name: str | None,
    schedule_template_id: int | None,
    next_due_authority: str | None,
    product_lot: str,
    product_manufactured_on: date | None,
    product_expires_on: date | None,
    vaccine_valid_until: date | None,
    certificate_number: str,
    official_tag_number: str,
    administered_by: str,
    withdrawal_until: date | None,
    suspected_scheduled_disease: bool,
    authority_notified_at: date | None,
    isolation_started_at: date | None,
    notes: str,
    purchase_batch_id: int | None = None,
    created_by_id: int | None = None,
    restriction_target: str | None = None,
    next_due_overrides: Mapping[int, NextDueOverride] | None = None,
    medicines: Mapping[int, RowMedicine] | None = None,
    withdrawal_authority: str | None = None,
    dosed_on: date | None = None,
    no_medicine_given: bool = False,
    prescription_ref: str | None = None,
    reserve_justification_kind: str | None = None,
    reserve_justification: str | None = None,
    deferral_reasons: Mapping[int, Sequence[str]] | None = None,
    given_before_purchase: bool = False,
    seller_card_seen: bool = False,
) -> list[HealthEvent]:
    """Create one HealthEvent row per animal; total cost divided in paise.

    ``given_before_purchase`` and ``seller_card_seen`` (quarantine-v2, R9): a
    seller's dose, from the seller's card, written once with the record.

    Shares are exact and non-negative even when the total is smaller than the
    animal count; an explicit ₹0 cost is stored as 0.00, not NULL.

    ``restriction_target`` (health-06): the suspicion's words for a movement
    restriction this record places, when the record itself stores its
    linked duty's canonical target in place of a target the server cannot
    read (the entered text, often Telugu); ``disease_target`` otherwise.

    ``next_due_overrides`` (kidding-litter-and-colostrum): an animal in the
    map is stored with its own next-due date, authority and schedule
    (NextDueOverride), in the same INSERT; every other animal keeps the
    shared values. The cost split, the entry, the ledger row and any
    restriction are the submission's as before.

    ``medicines`` (medicine-register): an animal in the map is stored with
    its own substances, withdrawal (the rule's date, its basis and the
    effective date), course, manure-heap date and acknowledged cautions, and
    its product links are inserted after the first flush. An animal not in
    the map keeps the shared ``withdrawal_until`` and the substances the
    column's default recognises. ``withdrawal_authority``, ``dosed_on`` and
    ``no_medicine_given`` are the submission's.

    medicine-fu-01: a row in ``medicines`` stores its prescription state and,
    only when it has one, the submission's ``prescription_ref`` (the vet is
    ``vet_name``); a reserve antibiotic's justification only on a row giving
    a reserve (AMEG category B) drug; each given product link its dose basis.

    ``deferral_reasons`` (herd-round-deferrals-and-spacing): an animal in the
    map is a vaccine dose given while the one deferral rule left her out
    ('Vaccinated anyway'), stored with the reasons it overrode.
    """
    exact_total_cost = money(total_cost) if total_cost is not None else None
    suspicion = restriction_target if restriction_target is not None else disease_target
    if suspected_scheduled_disease and not suspicion.strip():
        raise ValueError("A suspected scheduled disease requires a disease target")
    costs: list[Decimal | None] = []
    if exact_total_cost is not None and animals:
        costs.extend(allocate_money(exact_total_cost, len(animals)))
    else:
        costs.extend([None] * len(animals))
    events = []
    placed_restrictions: list[tuple[Animal, HealthEvent]] = []
    overrides = next_due_overrides or {}
    row_medicines = medicines or {}
    for animal, per_animal_cost in zip(animals, costs, strict=True):
        own = overrides.get(animal.id)
        medicine = row_medicines.get(animal.id)
        event = HealthEvent(
            farm_id=farm.id,
            animal_id=animal.id,
            purchase_batch_id=purchase_batch_id,
            date=event_date,
            type=event_type,
            product_name=product_name or None,
            disease_target=disease_target or None,
            dose=dose or None,
            route=route or None,
            vet_name=vet_name or None,
            cost=per_animal_cost,
            next_due_date=own.next_due_date if own is not None else next_due_date,
            schedule_template_name=(
                own.schedule_template_name if own is not None else schedule_template_name or None
            ),
            schedule_template_id=(
                own.schedule_template_id if own is not None else schedule_template_id
            ),
            next_due_authority=(
                own.next_due_authority if own is not None else next_due_authority or None
            ),
            product_lot=product_lot or None,
            product_manufactured_on=product_manufactured_on,
            product_expires_on=product_expires_on,
            vaccine_valid_until=vaccine_valid_until,
            certificate_number=certificate_number or None,
            official_tag_number=official_tag_number or None,
            administered_by=administered_by or None,
            given_before_purchase=given_before_purchase,
            seller_card_seen=seller_card_seen,
            withdrawal_until=(
                medicine.withdrawal_until if medicine is not None else withdrawal_until
            ),
            suspected_scheduled_disease=suspected_scheduled_disease,
            authority_notified_at=authority_notified_at,
            isolation_started_at=isolation_started_at,
            notes=notes or None,
            created_by_id=created_by_id,
            withdrawal_authority=withdrawal_authority or None,
            dosed_on=dosed_on,
            no_medicine_given=no_medicine_given,
        )
        overrode = (deferral_reasons or {}).get(animal.id)
        if overrode:
            event.deferral_reasons = list(overrode)
        if medicine is not None:
            event.substances = list(medicine.substances)
            event.withdrawal_rule_until = medicine.withdrawal_rule_until
            event.withdrawal_rule = medicine.withdrawal_rule
            event.course_days = medicine.course_days
            event.manure_heap_until = medicine.manure_heap_until
            event.medicine_cautions = list(medicine.medicine_cautions)
            event.prescription_state = medicine.prescription_state
            if medicine.prescription_state is not None:
                event.prescription_ref = prescription_ref or None
                if reserve_justification_kind and set(medicine.substances) & set(RESERVE_CODES):
                    event.reserve_justification_kind = reserve_justification_kind
                    event.reserve_justification = reserve_justification or None
        db.add(event)
        events.append(event)
        if suspected_scheduled_disease:
            placed_restrictions.append((animal, event))
    # Book the health-event spend in the ledger. Without
    # this, monthly P&L reports ₹0 medicine/vet spend even when HealthEvent
    # rows carry a cost — a farmer's monthly loss would be understated for
    # every vaccination round. One aggregated Transaction per record_health_event
    # call (matches how the user entered it in the UI: one form, one total).
    # Allocate event ids before creating the source-linked aggregate ledger
    # row. The first event is the stable identity of this one submitted form.
    await db.flush()
    # hfu-09: every record of this submission names its first record as its
    # entry (the ledger row's source_id), so a void can find the rest of the
    # submission and re-book what its live records still carry. Written once
    # (trg_health_events_void_once refuses moving a set entry).
    for event in events:
        event.entry_id = events[0].id
    for animal, event in zip(animals, events, strict=True):
        medicine = row_medicines.get(animal.id)
        for product_id, position, given in medicine.product_links if medicine else ():
            basis = medicine.product_doses.get(product_id) if medicine and given else None
            db.add(
                HealthEventProduct(
                    health_event_id=event.id,
                    product_id=product_id,
                    farm_id=farm.id,
                    position=position,
                    given=given,
                    dose_weight_kg=basis.weight_kg if basis is not None else None,
                    dose_weight_on=basis.weight_on if basis is not None else None,
                    dose_band_kg=basis.band_kg if basis is not None else None,
                    dose_mg_per_kg=basis.mg_per_kg if basis is not None else None,
                    dose_mg=basis.mg if basis is not None else None,
                    dose_ml=basis.ml if basis is not None else None,
                    dose_dilute=basis.dilute if basis is not None else None,
                )
            )
    placed_at = utcnow()
    for animal, event in placed_restrictions:
        place_movement_restriction(
            db,
            animal,
            disease_target=suspicion,
            restriction_reason="Scheduled-disease suspicion recorded in health log",
            action_reference=f"Health event #{event.id}",
            acted_by_id=created_by_id,
            health_event_id=event.id,
            acted_at=placed_at,
        )
        # Deliberately assigned, not merged: this column describes the CURRENT
        # episode only. place_movement_restriction opens a new episode for every
        # suspicion, so carrying a previous date forward would falsely assert
        # the authority had been told about THIS concern. The historical fact is
        # not lost — it stays on the HealthEvent that recorded it, which the
        # restriction action cites via health_event_id.
        animal.authority_notified_at = authority_notified_at
    if exact_total_cost is not None and animals:
        db.add(
            Transaction(
                farm_id=farm.id,
                date=event_date,
                type=TransactionType.EXPENSE.value,
                category=_HEALTH_TYPE_TO_TX_CATEGORY.get(
                    event_type, TransactionCategory.MEDICINE.value
                ),
                amount=exact_total_cost,
                related_animal_id=animals[0].id if len(animals) == 1 else None,
                notes=_health_transaction_note(
                    event_type, product_name, disease_target, len(animals)
                ),
                created_by_id=created_by_id,
                source_type="HEALTH_EVENT",
                source_id=events[0].id,
            )
        )
    await db.flush()
    return events


def _health_transaction_note(
    event_type: str, product_name: str, disease_target: str, animal_count: int
) -> str:
    """Human-readable ledger note for a health-event Transaction."""
    label = (product_name or disease_target or event_type).strip() or event_type
    head = f"for {animal_count} animal" + ("" if animal_count == 1 else "s")
    return f"{label} {head}"


# Common trade names / aliases for the seeded vaccine templates:
# matching is otherwise a conservative substring on the template name, so an
# event recorded by drug brand with a blank disease target would never match.
# Keyed by the NORMALIZED (lowercase) template name sans parenthetical;
# values are matched as substrings of the normalized "product + target"
# haystack. Keep aliases specific — a bare brand prefix ("raksha") spans
# multiple vaccines.
_TEMPLATE_ALIASES: dict[str, tuple[str, ...]] = {
    "fmd": ("raksha-triovac", "triovac", "raksha-ovac"),
    "ppr": ("raksha-ppr",),
    "goat pox": ("goatpox", "goat-pox", "raksha-gp"),
    "enterotoxaemia": ("entero", "raksha-et"),
    "haemorrhagic septicaemia": ("hemorrhagic", "raksha-hs"),
}

LEGACY_SCHEDULE_SCAN_LIMIT = 500


def _legacy_event_matches(
    template_name: str,
    *,
    event_type: str,
    schedule_template_name: str | None,
    product_name: str | None,
    disease_target: str | None,
) -> bool:
    """Compatibility match for a bounded set of pre-linkage event rows."""
    key = _normalize(template_name.split("(")[0])
    if key.startswith("deworm"):
        if event_type != HealthEventType.DEWORMING.value:
            return False
    elif event_type != HealthEventType.VACCINE.value:
        return False
    if schedule_template_name:
        return _normalize(schedule_template_name) == _normalize(template_name)
    haystack = _normalize(f"{product_name or ''} {disease_target or ''}")
    words = _words(haystack)
    if key.startswith("deworm"):
        return True
    if key and _has_alias(words, key):
        return True
    if any(_has_alias(words, alias) for alias in _TEMPLATE_ALIASES.get(key, ())):
        return True
    abbrev_match = re.search(r"\(([^)]+)\)", template_name)
    abbrev = abbrev_match.group(1).strip().lower() if abbrev_match else ""
    return bool(abbrev) and re.search(rf"\b{re.escape(abbrev)}\b", haystack) is not None


async def inferred_schedule_template(
    db: AsyncSession,
    event_type: str,
    product_name: str,
    disease_target: str,
) -> VaccineTemplate | None:
    """Canonicalize a new unlabelled event only when its legacy text is unique."""
    if event_type == HealthEventType.DEWORMING.value:
        return (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == "Deworming"))
        ).scalar_one_or_none()
    if event_type != HealthEventType.VACCINE.value:
        return None
    templates = list(
        (
            await db.execute(
                select(VaccineTemplate).where(
                    VaccineTemplate.name != "Deworming",
                    (VaccineTemplate.first_dose_age_months.is_not(None))
                    | (VaccineTemplate.repeat_months.is_not(None)),
                )
            )
        ).scalars()
    )
    matches = [
        template
        for template in templates
        if _legacy_event_matches(
            template.name,
            event_type=event_type,
            schedule_template_name=None,
            product_name=product_name,
            disease_target=disease_target,
        )
    ]
    return matches[0] if len(matches) == 1 else None


def _booster_interval(booster_weeks: float) -> timedelta:
    """Days from primary dose to booster, rounded half-up.

    ``date + timedelta(weeks=...)`` silently drops the timedelta's sub-day
    remainder (date arithmetic ignores seconds/microseconds), so a seeded
    3.5-week interval would floor to 24 days instead of the intended 25.
    """
    days = Decimal(str(booster_weeks * 7)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return timedelta(days=int(days))


# ---------------------------------------------------------------------------
# hfu-09: one evidence predicate, one loader, two pure standings
# ---------------------------------------------------------------------------
class ProgrammeSpec(Protocol):
    """A vaccination programme's seeded schedule (VaccineTemplate or a
    SeededProgramme)."""

    @property
    def name(self) -> str: ...

    @property
    def first_dose_age_months(self) -> float | None: ...

    @property
    def booster_weeks(self) -> float | None: ...

    @property
    def repeat_months(self) -> float | None: ...

    # health-07: the programme's tier, upper age and event type.
    @property
    def programme_tier(self) -> str: ...

    @property
    def max_age_months(self) -> float | None: ...

    @property
    def event_type(self) -> str: ...

    # hfu-08: how a whole-herd round credits an earlier dose (PrecreditRule,
    # or None for a programme no herd round asks for) and whether a dose
    # given young is repeated once the animal is older (register Q1).
    @property
    def precredit_rule(self) -> str | None: ...

    @property
    def juvenile_revaccination(self) -> bool: ...


@dataclass(frozen=True)
class SeededProgramme:
    """One row of app.seed.VACCINE_TEMPLATES, without a database."""

    name: str
    first_dose_age_months: float | None
    booster_weeks: float | None
    repeat_months: float | None
    programme_tier: str = ProgrammeTier.CORE.value
    max_age_months: float | None = None
    event_type: str = HealthEventType.VACCINE.value
    precredit_rule: str | None = None
    juvenile_revaccination: bool = False


# The seeded programmes (app.seed.VACCINE_TEMPLATES and
# VACCINE_TEMPLATE_METADATA, pinned to the vaccine_templates rows by
# tests/test_health_void_dose_rule.py): what a duty's dose gives is read
# against these (programmes_given_by_task) without a query.
SEEDED_PROGRAMMES: tuple[SeededProgramme, ...] = tuple(
    SeededProgramme(
        name,
        first_age,
        booster,
        repeat,
        programme_tier=VACCINE_TEMPLATE_METADATA[name].programme_tier,
        max_age_months=VACCINE_TEMPLATE_METADATA[name].max_age_months,
        event_type=VACCINE_TEMPLATE_METADATA[name].event_type,
        precredit_rule=VACCINE_TEMPLATE_METADATA[name].precredit_rule,
        juvenile_revaccination=VACCINE_TEMPLATE_METADATA[name].juvenile_revaccination,
    )
    for name, first_age, booster, repeat, _note in VACCINE_TEMPLATES
)


def is_schedule_programme(programme: ProgrammeSpec) -> bool:
    """A programme the per-animal schedule page has a row for: an age-based
    first dose or a repeat interval (the pre-kidding ET + TT course has
    neither: it is dosed per pregnancy, never by the schedule)."""
    return programme.first_dose_age_months is not None or bool(programme.repeat_months)


def record_counts_as(programme: ProgrammeSpec, event_type: str) -> bool:
    """A record of ``event_type`` can be a dose of ``programme``: one of its
    own event type (health-07: vaccine_templates.event_type), or for a
    TREATMENT programme (the anti-coccidial drench) a VACCINE record filed
    before the drench was recorded as a treatment."""
    if programme.event_type == event_type:
        return True
    return (
        programme.event_type == HealthEventType.TREATMENT.value
        and event_type == HealthEventType.VACCINE.value
    )


def record_programme_names(
    *,
    linked: str | None,
    event_type: str,
    schedule_template_name: str | None,
    product_name: str | None,
    disease_target: str | None,
    programmes: Sequence[ProgrammeSpec],
    seller_unverified: bool,
) -> tuple[str, ...]:
    """The programmes a VACCINE, DEWORMING or TREATMENT record is a dose of (hfu-09).

    quarantine-v2 (R9 (3), pa-41 (6)): ``seller_unverified`` is required, so
    every reader decides it (models.seller_unverified of the record): a
    seller's VACCINE record with no certificate number and no 'card seen'
    tick is history only and counts for no programme (no course, reach
    credit, booster round, owed dose or adult PPR dose). Its SQL twin is
    models.counted_dose_clause. A seller's drench is never history only.

    The one definition every dose reader that reads a record's text shares:
    the schedule page (load_dose_evidence), a void's evidence and its
    catch-up's credit, what a batch protocol duty gives
    (programmes_given_by_task) and the open-round same-day twin.

    * Not a VACCINE, DEWORMING or TREATMENT record: none.
    * A record counts only for a programme of its own event type
      (record_counts_as): Deworming only for a DEWORMING record, the
      anti-coccidial drench for a TREATMENT record (or a VACCINE record filed
      before health-07), every vaccine only for a VACCINE record.
    * A TREATMENT record counts only for the TREATMENT programme it is
      linked to or names exactly (``schedule_template_name``): a treatment's
      product and target never stand for a dose.
    * A record linked to a schedule programme (``linked``) counts for it and
      for every schedule programme its product or target names (text_named):
      a quarantine ET-linked "Enterotoxaemia (ET) + Tetanus (TT)" dose gave
      tetanus too, and a TT-linked "ET + TT" gave ET.
    * A record linked to a programme off the schedule counts for that
      programme. A pre-kidding ET + TT record (linked to the course or naming
      it) also counts for ET and Tetanus (hfu-08, register Q4: one vial of
      both, and the doe's yearly ET and TT dose; PRE_KIDDING_COUNTS_AS).
      Before hfu-08 it counted for its own course only, so the May round and
      the June booster round asked her for ET again.
    * An unlinked record with a recorded programme name counts for exactly
      that name (the schedule's compatibility rule), and an unlinked record
      without one for every schedule programme its text names.

    text_named: the schedule's compatibility match of the product and target
    (_legacy_event_matches), or a non-blank target naming the programme as
    a round records it (target_matches_template), so a record that covers a
    round's component always counts for it here too.
    """
    if seller_unverified and event_type == HealthEventType.VACCINE.value:
        return ()
    return _with_pre_kidding_parts(
        _record_programme_names(
            linked=linked,
            event_type=event_type,
            schedule_template_name=schedule_template_name,
            product_name=product_name,
            disease_target=disease_target,
            programmes=programmes,
        ),
        programmes,
    )


def _with_pre_kidding_parts(
    names: tuple[str, ...], programmes: Sequence[ProgrammeSpec]
) -> tuple[str, ...]:
    """``names``, and when they include the pre-kidding ET + TT course, also
    the programmes it counts as (PRE_KIDDING_COUNTS_AS) among
    ``programmes``."""
    if PRE_KIDDING_ET_TEMPLATE not in names:
        return names
    known = {programme.name for programme in programmes}
    return tuple(sorted(set(names) | (PRE_KIDDING_COUNTS_AS & known)))


def _record_programme_names(
    *,
    linked: str | None,
    event_type: str,
    schedule_template_name: str | None,
    product_name: str | None,
    disease_target: str | None,
    programmes: Sequence[ProgrammeSpec],
) -> tuple[str, ...]:
    """record_programme_names before the pre-kidding course's parts are added."""
    if event_type not in SCHEDULE_EVENT_TYPES:
        return ()
    if event_type == HealthEventType.TREATMENT.value:
        if linked is not None:
            spec = next((programme for programme in programmes if programme.name == linked), None)
            return (linked,) if spec is not None and record_counts_as(spec, event_type) else ()
        recorded = _normalize((schedule_template_name or "").strip())
        if not recorded:
            return ()
        return tuple(
            sorted(
                programme.name
                for programme in programmes
                if programme.event_type == event_type and _normalize(programme.name) == recorded
            )
        )

    target = disease_target or ""

    def text_named(programme: ProgrammeSpec) -> bool:
        if not is_schedule_programme(programme) or not record_counts_as(programme, event_type):
            return False
        if _legacy_event_matches(
            programme.name,
            event_type=event_type,
            schedule_template_name=None,
            product_name=product_name,
            disease_target=disease_target,
        ):
            return True
        return not target_is_blank(target) and target_matches_template(target, programme.name)

    if linked is None:
        recorded = (schedule_template_name or "").strip()
        if recorded:
            return tuple(
                sorted(
                    {
                        programme.name
                        for programme in programmes
                        if record_counts_as(programme, event_type)
                        and _legacy_event_matches(
                            programme.name,
                            event_type=event_type,
                            schedule_template_name=recorded,
                            product_name=product_name,
                            disease_target=disease_target,
                        )
                    }
                )
            )
        return tuple(sorted({programme.name for programme in programmes if text_named(programme)}))
    spec = next((programme for programme in programmes if programme.name == linked), None)
    if spec is not None and is_schedule_programme(spec):
        return tuple(
            sorted({linked} | {programme.name for programme in programmes if text_named(programme)})
        )
    return (linked,)


def record_programmes(event: HealthEvent, templates: Sequence[VaccineTemplate]) -> tuple[str, ...]:
    """record_programme_names of a stored record, against ``templates``."""
    linked = next(
        (template.name for template in templates if template.id == event.schedule_template_id),
        None,
    )
    return record_programme_names(
        linked=linked,
        event_type=event.type,
        schedule_template_name=event.schedule_template_name,
        product_name=event.product_name,
        disease_target=event.disease_target,
        programmes=templates,
        seller_unverified=event_seller_unverified(event),
    )


def event_seller_unverified(event: HealthEvent) -> bool:
    """models.seller_unverified of a stored record (quarantine-v2, R9 (3))."""
    return seller_unverified(
        given_before_purchase=bool(event.given_before_purchase),
        certificate_number=event.certificate_number,
        seller_card_seen=bool(event.seller_card_seen),
    )


def programmes_given_by_task(title: str, category: str) -> tuple[str, ...]:
    """The programmes a dose recorded through this duty gives (hfu-09).

    The duty's dose is recorded against its template (template_name_for_task)
    with its canonical target (canonical_target_for_task), so it gives what
    record_programme_names reads in that record: a quarantine ET + TT step
    gives ET and TT, a pre-kidding duty its course, ET and TT (hfu-08).
    """
    linked = template_name_for_task(title, category)
    if linked is None:
        return ()
    return record_programme_names(
        linked=linked,
        event_type=category,
        schedule_template_name=None,
        product_name=None,
        disease_target=canonical_target_for_task(title, category) or "",
        programmes=SEEDED_PROGRAMMES,
        # A duty's dose is the farm's own, never a seller's.
        seller_unverified=False,
    )


# hfu-09 (critique #3): a herd round asking both halves of a combined vial
# accepts the vial as ONE review and record. Only ET + Tetanus: ET + HS are
# two separate vaccines, recorded one component at a time.
COMBINED_ROUND_TARGETS: dict[str, tuple[str, ...]] = {
    "Enterotoxaemia (ET) + Tetanus (TT)": (ET_TEMPLATE, TETANUS_TEMPLATE),
}


def round_component_parts(
    required_components: Sequence[str], value: str | None
) -> tuple[str, ...] | None:
    """The round components a pen review or record of ``value`` covers.

    A required component covers itself; a combined target
    (COMBINED_ROUND_TARGETS) covers its parts when the round requires every
    one of them; anything else covers nothing (None).
    """
    if value is None:
        return None
    if value in required_components:
        return (value,)
    parts = COMBINED_ROUND_TARGETS.get(value)
    if parts is not None and all(part in required_components for part in parts):
        return parts
    return None


# health-06: the record route's refusals of a linked record whose disease
# target names nothing it can read (target_is_blank), and of a
# schedule_components it cannot take. Byte-pinned by
# tests/test_health_06_component_evidence.py; the health page maps the first
# (server-error-phrases.ts), the only one its form can meet.
COMBINED_TARGET_UNREADABLE_DETAIL = (
    "This duty's vaccine gives ET and Tetanus (TT) in one dose, and the disease target names "
    "neither: write both (for example 'ET + TT'), leave it blank, or confirm both in "
    "schedule_components"
)
ROUND_TARGET_UNREADABLE_DETAIL = (
    "The disease target names none of this round's vaccines: say which vaccine this record "
    "gives (schedule_template_name or schedule_components)"
)
SCHEDULE_COMPONENTS_UNKNOWN_DETAIL = (
    "schedule_components may name only the vaccines this duty asks for"
)
SCHEDULE_COMPONENTS_COMBINED_DETAIL = (
    "This duty's vaccine gives ET and Tetanus (TT) in one dose: schedule_components must list both"
)
SCHEDULE_COMPONENTS_ONE_VACCINE_DETAIL = (
    "Record each vaccine of this round on its own: only a combined ET + Tetanus vial covers "
    "two of its vaccines in one record"
)
SCHEDULE_COMPONENTS_TARGET_DETAIL = (
    "The disease target names other vaccines than schedule_components"
)
SCHEDULE_COMPONENTS_TEMPLATE_DETAIL = (
    "The schedule template must be the vaccine schedule_components names (Enterotoxaemia (ET) "
    "for a combined ET + Tetanus vial)"
)
# quarantine-v2 (H06-PARTIAL, R24 (1)): a one-vaccine record on a quarantine
# ET + TT step whose vaccine product gives or names another vaccine (the
# combined ET + TT vial gives both). Byte-pinned by
# tests/test_quarantine_v2_repair3.py; the health page maps it
# (server-error-phrases.ts), since its form meets it when the combined vial
# is picked with one vaccine ticked.
SCHEDULE_COMPONENTS_PRODUCT_DETAIL = (
    "The vaccine product gives other vaccines than schedule_components: confirm every vaccine "
    "it gives (the combined ET + TT vial gives both), or record the product of the one vaccine "
    "given"
)


def one_vaccine_record_refusal(
    component: str,
    *,
    disease_target: str | None,
    product_name: str | None,
    product_programmes: Collection[str],
    programmes: Sequence[ProgrammeSpec],
) -> str | None:
    """The refusal detail of a one-vaccine record of ``component`` on a
    quarantine ET + TT step that would count for another vaccine too, or
    None (quarantine-v2, H06-PARTIAL, R24 (1)).

    Such a record counts for the one vaccine its ticks confirm and for no
    other (register H06-PARTIAL: 'a dose counts for what it contained'; 'TT
    only: it counts only as tetanus'). ET is the release condition: a
    tetanus-only dose credited as ET would close the batch's ET follow-up
    'given since' and complete the course with one real ET dose. Every dose
    reader credits a record with what record_programme_names reads in its
    link, product and target, so it is refused, before any write, when

    * its product gives another vaccine (SCHEDULE_COMPONENTS_PRODUCT_DETAIL):
      a registered vaccine declaring another programme
      (``product_programmes``; a pre-kidding ET + TT product gives ET and
      Tetanus, PRE_KIDDING_COUNTS_AS), or a product name naming one. The
      combined ET + TT vial gives both, so the crew confirms both, or records
      the product of the one vaccine given;
    * its disease target names another vaccine
      (SCHEDULE_COMPONENTS_TARGET_DETAIL, as the herd rounds refuse it).

    The product is judged first: a blank target takes a registered vaccine's
    programmes (medicines.resolve_record_medicines), so a target the product
    filled is never blamed on the crew. Neither the product nor the target
    is rewritten to fit the ticks: the product is what the medicine register,
    the lot and the withdrawal read.
    """

    def others(*, product: str | None, target: str | None) -> set[str]:
        return set(
            record_programme_names(
                linked=component,
                event_type=HealthEventType.VACCINE.value,
                schedule_template_name=component,
                product_name=product,
                disease_target=target,
                programmes=programmes,
                seller_unverified=False,
            )
        ) - {component}

    declared = set(product_programmes)
    if PRE_KIDDING_ET_TEMPLATE in declared:
        declared |= PRE_KIDDING_COUNTS_AS
    if declared - {component} or others(product=product_name, target=None):
        return SCHEDULE_COMPONENTS_PRODUCT_DETAIL
    if others(product=None, target=disease_target):
        return SCHEDULE_COMPONENTS_TARGET_DETAIL
    return None


def round_components_target(components: Sequence[str]) -> str | None:
    """The disease target a herd-round record covering ``components`` is
    stored under (health-06): its one vaccine's name, or both halves of a
    combined vial's target (COMBINED_ROUND_TARGETS, "Enterotoxaemia (ET) +
    Tetanus (TT)"), which every evidence reader reads as a dose of each;
    None for any other set."""
    if len(components) == 1:
        return components[0]
    wanted = set(components)
    return next(
        (
            target
            for target, parts in COMBINED_ROUND_TARGETS.items()
            if len(parts) == len(components) and set(parts) == wanted
        ),
        None,
    )


def round_components_link(components: Sequence[str]) -> str:
    """The programme a herd-round record covering ``components`` is linked
    to: its one vaccine, or a combined vial's first part (ET, as the round's
    pen review names it, HealthRoundCombinedTargetOut.template). The caller
    passes a set round_components_target accepts."""
    combined = round_components_target(components)
    if len(components) > 1 and combined is not None:
        return COMBINED_ROUND_TARGETS[combined][0]
    return components[0]


def confirmed_schedule_components(
    requested: Sequence[str],
    components: Sequence[str],
    *,
    combined: bool,
    herd_round: bool,
) -> tuple[str, ...]:
    """The vaccines a linked record's ``schedule_components`` confirms (health-06).

    The health form's ticks say which of a duty's vaccines were given, in
    any language: a target the server cannot read (target_is_blank) then
    still records exactly what was given. ``components`` are what the
    linked duty asks for: a herd round's required components, both vaccines
    of a combined-product duty (combined_product_components), or the duty's
    one programme. Returned in the duty's order:

    * every name is one of them;
    * a combined product (``combined``) is one dose of both: both are listed;
    * a herd round's record gives one vaccine (ET and HS are two vaccines,
      recorded one at a time, hfu-09), or both halves of a combined vial
      the round asks for (round_components_target), as its pen review takes
      it. A record is linked to one programme, and the herd rounds' credit
      of an earlier dose reads that link, so two separate vaccines in one
      record would leave the other unread there.

    Raises ValueError with the refusal's detail.
    """
    wanted = set(requested)
    if not wanted or not wanted <= set(components):
        raise ValueError(SCHEDULE_COMPONENTS_UNKNOWN_DETAIL)
    if combined and wanted != set(components):
        raise ValueError(SCHEDULE_COMPONENTS_COMBINED_DETAIL)
    if herd_round and len(wanted) > 1 and round_components_target(sorted(wanted)) is None:
        raise ValueError(SCHEDULE_COMPONENTS_ONE_VACCINE_DETAIL)
    return tuple(name for name in components if name in wanted)


@dataclass(frozen=True)
class DoseRecord:
    """One live dose record counted for a programme."""

    event_id: int
    event_date: date
    next_due_date: date | None
    next_due_authority: str | None


@dataclass(frozen=True)
class ProgrammeEvidence:
    """An animal's live doses of one programme: every dose the loader read,
    newest first, and the earliest (primary) dose, which may be older than
    them all."""

    doses: tuple[DoseRecord, ...] = ()
    primary: DoseRecord | None = None


_NO_EVIDENCE = ProgrammeEvidence()
_DOSE_TYPES = (HealthEventType.VACCINE.value, HealthEventType.DEWORMING.value)
# health-07: a TREATMENT record is a dose of a programme only when it names
# one (the anti-coccidial drench), so the scan reads only those treatments.
_SCHEDULED_TREATMENT = and_(
    HealthEvent.type == HealthEventType.TREATMENT.value,
    or_(
        HealthEvent.schedule_template_id.is_not(None),
        HealthEvent.schedule_template_name.is_not(None),
    ),
)


def _dose_key(dose: DoseRecord) -> tuple[date, int]:
    return (dose.event_date, dose.event_id)


async def load_dose_evidence(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    templates: Sequence[VaccineTemplate],
    *,
    upto: date,
) -> dict[int, dict[int, ProgrammeEvidence]]:
    """Each animal's live dose evidence per programme, dated ``upto`` or before.

    Two statements over the animals' live VACCINE and DEWORMING records, and
    the TREATMENT records that cite a programme (health-07: the
    anti-coccidial drench is recorded as a treatment):

    * a bounded probe of the records LINKED to each programme: the newest two
      and the earliest per animal and programme (at most three rows each),
      which distinguish a lone first dose from a completed booster and keep
      the booster anchor however long the history is;
    * a scan of each animal's newest LEGACY_SCHEDULE_SCAN_LIMIT records of
      any linkage, each counted for every programme record_programme_names
      names (a combined "ET + TT" counts for both; a record linked to ET
      whose target names tetanus counts for TT too).

    The two are merged by record id. ``{animal_id: {template_id: evidence}}``;
    an animal or programme with no dose is absent.
    """
    ids = sorted(set(animal_ids))
    template_ids = sorted({template.id for template in templates})
    if not ids or not template_ids:
        return {}
    # (i) Per (animal, programme): the newest two linked doses and the
    # earliest, each an index probe (ix_health_events_animal_template_latest)
    # that reads at most that many rows, however long the history.
    wanted = values(
        column("animal_id", Integer), column("template_id", Integer), name="wanted_programmes"
    ).data([(animal_id, template_id) for animal_id in ids for template_id in template_ids])

    def linked_probe(primary: bool) -> Any:
        ordering = (
            (HealthEvent.date, HealthEvent.id)
            if primary
            else (HealthEvent.date.desc(), HealthEvent.id.desc())
        )
        doses = (
            select(
                HealthEvent.id.label("event_id"),
                HealthEvent.date.label("event_date"),
                HealthEvent.next_due_date.label("next_due_date"),
                HealthEvent.next_due_authority.label("next_due_authority"),
            )
            .where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id == wanted.c.animal_id,
                HealthEvent.schedule_template_id == wanted.c.template_id,
                HealthEvent.type.in_(SCHEDULE_EVENT_TYPES),
                HealthEvent.date <= upto,
                live_health_event(),
                # quarantine-v2 (R9 (3)): a seller's uncarded vaccine is
                # history only.
                counted_dose_clause(),
            )
            .order_by(*ordering)
            .limit(1 if primary else 2)
            .lateral("primary_dose" if primary else "newest_doses")
        )
        return select(
            wanted.c.template_id.label("template_id"),
            doses.c.event_id,
            doses.c.event_date,
            doses.c.next_due_date,
            doses.c.next_due_authority,
            literal(primary).label("is_primary"),
            wanted.c.animal_id.label("animal_id"),
        ).select_from(wanted.join(doses, true()))

    by_animal: dict[int, dict[int, dict[int, DoseRecord]]] = {}
    primaries: dict[tuple[int, int], DoseRecord] = {}
    for row in (await db.execute(union_all(linked_probe(False), linked_probe(True)))).all():
        dose = DoseRecord(
            int(row.event_id), row.event_date, row.next_due_date, row.next_due_authority
        )
        key = (int(row.animal_id), int(row.template_id))
        if row.is_primary:
            primaries[key] = dose
        else:
            by_animal.setdefault(key[0], {}).setdefault(key[1], {})[dose.event_id] = dose
    # (ii) Per animal: its newest LEGACY_SCHEDULE_SCAN_LIMIT dose records of
    # any linkage (ix_health_events_animal_date_id), read by their text.
    scan_animals = values(column("animal_id", Integer), name="scanned_animals").data(
        [(animal_id,) for animal_id in ids]
    )
    scanned = (
        select(
            HealthEvent.id.label("event_id"),
            HealthEvent.date.label("event_date"),
            HealthEvent.next_due_date.label("next_due_date"),
            HealthEvent.next_due_authority.label("next_due_authority"),
            HealthEvent.type.label("event_type"),
            HealthEvent.schedule_template_id.label("template_id"),
            HealthEvent.schedule_template_name.label("schedule_template_name"),
            HealthEvent.product_name.label("product_name"),
            HealthEvent.disease_target.label("disease_target"),
            HealthEvent.given_before_purchase.label("given_before_purchase"),
            HealthEvent.certificate_number.label("certificate_number"),
            HealthEvent.seller_card_seen.label("seller_card_seen"),
        )
        .where(
            HealthEvent.farm_id == farm_id,
            HealthEvent.animal_id == scan_animals.c.animal_id,
            or_(HealthEvent.type.in_(_DOSE_TYPES), _SCHEDULED_TREATMENT),
            HealthEvent.date <= upto,
            live_health_event(),
        )
        .order_by(HealthEvent.date.desc(), HealthEvent.id.desc())
        .limit(LEGACY_SCHEDULE_SCAN_LIMIT)
        .lateral("scanned_doses")
    )
    by_name = {template.name: template for template in templates}
    # A record's linkage is read against every programme, not only those
    # asked for: a record linked to the pre-kidding course counts for its
    # course, and as an ET and a Tetanus dose (hfu-08, register Q4:
    # PRE_KIDDING_COUNTS_AS), as record_programme_names reads it.
    every_programme = list((await db.execute(select(VaccineTemplate))).scalars())
    names_by_id = {template.id: template.name for template in every_programme}
    for row in (
        await db.execute(
            select(scan_animals.c.animal_id.label("animal_id"), scanned).select_from(
                scan_animals.join(scanned, true())
            )
        )
    ).all():
        names = record_programme_names(
            linked=names_by_id.get(row.template_id) if row.template_id is not None else None,
            event_type=row.event_type,
            schedule_template_name=row.schedule_template_name,
            product_name=row.product_name,
            disease_target=row.disease_target,
            programmes=every_programme,
            seller_unverified=seller_unverified(
                given_before_purchase=bool(row.given_before_purchase),
                certificate_number=row.certificate_number,
                seller_card_seen=bool(row.seller_card_seen),
            ),
        )
        if not names:
            continue
        dose = DoseRecord(
            int(row.event_id), row.event_date, row.next_due_date, row.next_due_authority
        )
        for name in names:
            template = by_name.get(name)
            if template is None:
                continue
            by_animal.setdefault(int(row.animal_id), {}).setdefault(template.id, {})[
                dose.event_id
            ] = dose
    evidence: dict[int, dict[int, ProgrammeEvidence]] = {}
    for key in set(primaries) | {
        (animal_id, template_id)
        for animal_id, per_template in by_animal.items()
        for template_id in per_template
    }:
        doses = sorted(
            by_animal.get(key[0], {}).get(key[1], {}).values(), key=_dose_key, reverse=True
        )
        primary = primaries.get(key)
        if doses and (primary is None or _dose_key(doses[-1]) < _dose_key(primary)):
            primary = doses[-1]
        evidence.setdefault(key[0], {})[key[1]] = ProgrammeEvidence(tuple(doses), primary)
    return evidence


# health-07: the schedule row's statuses. NOT_APPLICABLE: a programme this
# farm does not run by age for this animal (a CONDITIONAL, TRIGGERED or
# ADVISORY programme with no dose recorded, or a row past its upper age).
SCHEDULE_STATUSES = ("DONE", "OVERDUE", "UPCOMING", "UNKNOWN", "NOT_APPLICABLE")


@dataclass(frozen=True)
class ScheduleStanding:
    """One row of the per-animal schedule (GET /api/health/schedule)."""

    first_due: date | None
    booster_due: date | None
    last_done: date | None
    next_due: date | None
    status: str
    # The latest counted dose the row reads, cited when a round credits it.
    latest_dose_id: int | None
    # health-07: a dose was recorded below the programme's valid window and
    # does not count (services/vaccine_course).
    below_min_age_dose: bool = False
    programme_tier: str = ProgrammeTier.CORE.value


def _early_primary(template: ProgrammeSpec, dose: DoseRecord, dam_protected: bool | None) -> bool:
    """``dose``, below ``template``'s valid window, is an early course's
    primary (services/vaccine_course.early_course_dose_counts)."""
    return early_course_dose_counts(
        template.name,
        booster_weeks=template.booster_weeks,
        dose_date=dose.event_date,
        next_due_date=dose.next_due_date,
        next_due_authority=dose.next_due_authority,
        et_programme=template.name == ET_TEMPLATE,
        dam_et_protected=dam_protected,
    )


def counted_schedule_doses(
    template: ProgrammeSpec,
    evidence: ProgrammeEvidence | None,
    dob: date | None,
    *,
    dam_et_protected: bool | None = None,
) -> tuple[list[DoseRecord], list[DoseRecord]]:
    """(every dose of ``template`` the evidence holds, the doses that count),
    oldest first: the counting of schedule_standing (see its docstring).

    The one counting rule of the schedule page and the kids' course
    (hfu-08 verification round 1): young_stock.with_early_courses loads the
    doses this counts for every animal with an early-course-shaped record,
    so the kids' rounds count a dose below the valid window exactly when
    the animal's schedule row does.
    """
    evidence = evidence or _NO_EVIDENCE
    by_id = {dose.event_id: dose for dose in evidence.doses}
    if evidence.primary is not None:
        by_id.setdefault(evidence.primary.event_id, evidence.primary)
    ordered = sorted(by_id.values(), key=_dose_key)
    valid_from = (
        valid_dose_from(template.name, template.first_dose_age_months, dob)
        if template.event_type == HealthEventType.VACCINE.value
        else None
    )
    counted = counted_course_doses(
        ordered,
        dose_date=lambda dose: dose.event_date,
        valid_from=valid_from,
        early_primary=lambda dose: _early_primary(template, dose, dam_et_protected),
    )
    return ordered, counted


# ---------------------------------------------------------------------------
# dated-repeats-and-young-stock-guards: dated repeats and the ET protocol
# ---------------------------------------------------------------------------
def is_protocol_authority(authority: str | None) -> bool:
    """``authority`` is one of the ET protocol's (ET_PROTOCOL_AUTHORITIES):
    the date it carries is the farm protocol's, never a vet's date and never
    a booster date."""
    return (authority or "").strip() in ET_PROTOCOL_AUTHORITIES


def vet_next_due(group: Sequence[DoseRecord]) -> date | None:
    """The vet's next-due date on a dose group (oldest first): the newest
    next-due date carrying an authority that is not the ET protocol's. The
    schedule page, the kids' booster and repeat rounds and the herd credit
    read a group's vet date through this one rule."""
    return next(
        (
            dose.next_due_date
            for dose in reversed(group)
            if dose.next_due_date is not None
            and (dose.next_due_authority or "").strip()
            and not is_protocol_authority(dose.next_due_authority)
        ),
        None,
    )


def protocol_stamp_group(group: Sequence[DoseRecord]) -> str | None:
    """The protocol group a dose group's stored protocol date was written
    for (the newest stamp in the group), or None: a stamp's group is durable
    (register KNOWN-GAP; owner sign-off R20), so the date it asks is asked
    whatever pen the animal is in now."""
    for dose in reversed(group):
        if dose.next_due_date is not None and is_protocol_authority(dose.next_due_authority):
            return ET_PROTOCOL_AUTHORITIES[(dose.next_due_authority or "").strip()]
    return None


def first_day_on_or_after(day: date) -> date:
    """The first 1st of a month on or after ``day``."""
    if day.day == 1:
        return day
    return add_months(day.replace(day=1), 1)


def et_protocol_group(
    *,
    sex: str | None,
    bucket: str | None,
    dam_id: int | None,
    served_as_buck: bool,
    open_service: bool,
    bred_as_doe: bool,
) -> str | None:
    """The ET protocol group an animal is in by its current facts (register
    KNOWN-GAP and its conflicts section; owner research follow-up R11).

    * A finisher: a male not in BREEDING who has never served (no breeding
      record names him as its buck). A male kept as a future sire but still
      in MALE_KIDS is one until he moves to BREEDING (R19); a working buck
      moved to QUARANTINE or RECOVERY never is.
    * A grower: a female in FEMALE_KIDS or FOUNDATION with no open service (a
      PENDING or CONFIRMED_PREGNANT record not yet ended by a kidding), so a
      doeling scanned open and back in FOUNDATION is one again; or a female
      kid still with her dam in RECOVERY or QUARANTINE (a dam recorded, and no
      breeding or kidding record of her own).

    None for every other animal: the protocol does not date its ET."""
    if sex == "M":
        if bucket == Bucket.BREEDING.value or served_as_buck:
            return None
        return ET_PROTOCOL_FINISHER
    if sex == "F":
        if bucket in (Bucket.FEMALE_KIDS.value, Bucket.FOUNDATION.value) and not open_service:
            return ET_PROTOCOL_GROWER
        if (
            bucket in (Bucket.RECOVERY.value, Bucket.QUARANTINE.value)
            and dam_id is not None
            and not bred_as_doe
        ):
            return ET_PROTOCOL_GROWER
    return None


@dataclass(frozen=True)
class EtProtocolDue:
    """The farm protocol's next ET date for a boosted course (et_protocol_due).

    ``due`` is always the 1st of a month. ``basis`` 'course' counts
    ``months`` from the latest dose group's first dose; 'early_course' is the
    month the kid reaches ET's first-dose age (``age_months``) after an ET
    course completed below the valid window. ``stamped``: the latest group
    carries a stored protocol date (its group is then ``group``)."""

    due: date
    group: str
    stamped: bool
    basis: str
    months: int | None
    age_months: int | None
    latest_dose: date
    group_first: date


def et_protocol_due(
    counted: Sequence[DoseRecord],
    *,
    valid_from: date | None,
    dob: date | None,
    et_first_dose_age_months: float | None,
    group_now: str | None,
    pre_kidding_ids: Collection[int] = frozenset(),
    restarts: bool | None = None,
) -> EtProtocolDue | None:
    """The farm protocol's next ET date (register KNOWN-GAP, CAL-ET-HS, Q2).

    ``counted``: the animal's ET doses the schedule counts (counted_schedule_
    doses, oldest first), grouped into one dose per group by
    merge_near_duplicates. ``valid_from``: ET's valid window for the animal
    (vaccine_course.valid_dose_from; None: no birth date).

    None when there is no date to give: a lone first dose (its next date is
    its booster), a latest group carrying a vet's date (the vet's date
    wins), a latest group under 'ET + TT pre-kidding' (``pre_kidding_ids``:
    the pregnancy planner dates a doe's ET), or no group (the latest group's
    stamp's, else ``group_now``).

    The group that completes the course (the second) takes
    ET_FINISHER_FIRST_REPEAT_MONTHS for a finisher and
    ET_GROWER_REPEAT_MONTHS for a grower; every later group
    ET_FINISHER_REPEAT_MONTHS or ET_GROWER_REPEAT_MONTHS. With
    ET_EARLY_COURSE_RESTARTS_PROTOCOL (``restarts``), a course completed
    below the valid window does not start the clock: while every group is
    below it the date is the month the kid reaches ET's first-dose age, and
    the first group in the window then counts as the one completing the
    course.

    The date is the 1st of the month in which the group's first dose plus
    those months falls (owner sign-off R29: the register's 3 and 4 months are
    the upper ends of the sources' intervals, so the month's own round asks
    it), never before the first 1st at least DATED_REPEAT_MIN_DAYS after the
    latest dose."""
    groups = merge_near_duplicates(list(counted), lambda dose: dose.event_date)
    if len(groups) < 2:
        return None
    latest = groups[-1]
    if vet_next_due(latest) is not None:
        return None
    if latest[0].event_id in pre_kidding_ids:
        return None
    stamped_group = protocol_stamp_group(latest)
    group = stamped_group or group_now
    if group not in (ET_PROTOCOL_FINISHER, ET_PROTOCOL_GROWER):
        return None
    latest_dose = latest[-1].event_date
    floor = first_day_on_or_after(latest_dose + timedelta(days=DATED_REPEAT_MIN_DAYS))
    finisher = group == ET_PROTOCOL_FINISHER
    first_months = ET_FINISHER_FIRST_REPEAT_MONTHS if finisher else ET_GROWER_REPEAT_MONTHS
    later_months = ET_FINISHER_REPEAT_MONTHS if finisher else ET_GROWER_REPEAT_MONTHS
    early_restarts = ET_EARLY_COURSE_RESTARTS_PROTOCOL if restarts is None else restarts
    completing = 1
    if early_restarts and valid_from is not None and groups[1][0].event_date < valid_from:
        in_window = next(
            (index for index, found in enumerate(groups) if found[0].event_date >= valid_from),
            None,
        )
        if in_window is None:
            if dob is None or et_first_dose_age_months is None:
                return None
            age = int(et_first_dose_age_months)
            due = max(add_months(dob, age).replace(day=1), floor)
            return EtProtocolDue(
                due=due,
                group=group,
                stamped=stamped_group is not None,
                basis="early_course",
                months=None,
                age_months=age,
                latest_dose=latest_dose,
                group_first=latest[0].event_date,
            )
        completing = in_window
    months = first_months if len(groups) - 1 == completing else later_months
    due = max(add_months(latest[0].event_date, months).replace(day=1), floor)
    return EtProtocolDue(
        due=due,
        group=group,
        stamped=stamped_group is not None,
        basis="course",
        months=months,
        age_months=None,
        latest_dose=latest_dose,
        group_first=latest[0].event_date,
    )


@dataclass(frozen=True)
class DatedRepeat:
    """A boosted FMD or ET course's dated repeat (dated_repeat_of): the vet's
    date on its latest dose group (``kind`` 'vet'), or for ET the farm
    protocol's (``kind`` 'protocol', with its EtProtocolDue fields)."""

    programme: str
    due: date
    kind: str
    stamped: bool
    group: str | None
    basis: str | None
    months: int | None
    age_months: int | None
    latest_dose: date
    group_first: date


DATED_REPEAT_PROGRAMMES: tuple[str, ...] = ("FMD", ET_TEMPLATE)


def dated_repeat_of(
    programme: str,
    counted: Sequence[DoseRecord],
    *,
    valid_from: date | None,
    dob: date | None,
    et_first_dose_age_months: float | None,
    group_now: str | None,
    pre_kidding_ids: Collection[int] = frozenset(),
) -> DatedRepeat | None:
    """The one rule for a dated repeat (register KNOWN-GAP): for a boosted
    FMD or ET course (two dose groups or more), the vet's date on its latest
    group (vet_next_due), else for ET the farm protocol's date
    (et_protocol_due). None for an unboosted course (its next date is its
    booster), any other programme or no date. The record route's stamp, the
    schedule page, the kids' booster and repeat rounds and the herd credit
    read this one rule."""
    if programme not in DATED_REPEAT_PROGRAMMES:
        return None
    groups = merge_near_duplicates(list(counted), lambda dose: dose.event_date)
    if len(groups) < 2:
        return None
    latest = groups[-1]
    vet = vet_next_due(latest)
    if vet is not None:
        return DatedRepeat(
            programme=programme,
            due=vet,
            kind="vet",
            stamped=False,
            group=None,
            basis=None,
            months=None,
            age_months=None,
            latest_dose=latest[-1].event_date,
            group_first=latest[0].event_date,
        )
    if programme != ET_TEMPLATE:
        return None
    found = et_protocol_due(
        counted,
        valid_from=valid_from,
        dob=dob,
        et_first_dose_age_months=et_first_dose_age_months,
        group_now=group_now,
        pre_kidding_ids=pre_kidding_ids,
    )
    if found is None:
        return None
    return DatedRepeat(
        programme=programme,
        due=found.due,
        kind="protocol",
        stamped=found.stamped,
        group=found.group,
        basis=found.basis,
        months=found.months,
        age_months=found.age_months,
        latest_dose=found.latest_dose,
        group_first=found.group_first,
    )


def schedule_standing(
    template: ProgrammeSpec,
    evidence: ProgrammeEvidence | None,
    dob: date | None,
    reference_date: date,
    *,
    dam_et_protected: bool | None = None,
    et_protocol_group: str | None = None,
    pre_kidding_ids: Collection[int] = frozenset(),
) -> ScheduleStanding:
    """The schedule page's row for ``template`` from an animal's evidence.

    Counting (health-07, services/vaccine_course, register H07-VALUES): a
    vaccine's dose counts only from its valid window (the first-dose age
    less 14 days, or 7 for a live vaccine), or below it as an early course's
    primary (an inactivated programme with a booster, a dated booster 14-42
    days later, and for ET a dam not known to have protected the kid:
    ``dam_et_protected`` True means she did, None that no dam is recorded)
    and as that course's later doses (counted_course_doses).
    A dose below the window that does not count sets ``below_min_age_dose``.
    Deworming and the drench count every recorded dose. Counted doses less
    than 14 days apart are one dose, the earliest; a counted dose at least 14
    days after the earliest completes the course (course boosted).

    Status (CORE): DONE (dose counted, next due today or later) / OVERDUE
    (due date passed, or an unboosted course's booster date passed) /
    UPCOMING (first dose not yet due) / UNKNOWN (an age-based programme, no
    birth date, no dose) / NOT_APPLICABLE (no dose and past the programme's
    upper age). A CONDITIONAL, TRIGGERED or ADVISORY programme is never
    OVERDUE (register H07-TIERS): NOT_APPLICABLE with no counted dose,
    otherwise DONE while the dose still covers the animal and UPCOMING once
    its next date has passed.

    An unboosted course's booster date anchors on its earliest counted dose;
    a vet-set next-due date on the latest counted dose (or a near-duplicate
    of it) is authoritative (hfu-16: an unboosted course's vet date is its
    booster date). Repeats run from the earliest dose of the latest group.

    dated-repeats-and-young-stock-guards (register KNOWN-GAP): a date stored
    with an ET protocol authority is never a vet's date nor a booster date
    (vet_next_due skips it). A boosted ET course with no vet's date shows the
    protocol's next date (et_protocol_due, from the latest group's stamp or
    ``et_protocol_group``, the animal's current protocol group; never under
    the pre-kidding records ``pre_kidding_ids``), so the row is OVERDUE from
    the 2nd of that month until the dose is given, as that month's booster
    and repeat round asks it. A void or an entry out of date order is read
    from the live doses: a void that leaves the course unboosted shows its
    booster (first dose plus the interval) again.

    The counting is counted_schedule_doses, which the kids' course reads
    too (young_stock.with_early_courses).
    """
    tier = template.programme_tier
    first_due = (
        add_months(dob, template.first_dose_age_months)
        if dob and template.first_dose_age_months is not None
        else None
    )
    ordered, counted = counted_schedule_doses(
        template, evidence, dob, dam_et_protected=dam_et_protected
    )
    below_min_age_dose = len(counted) < len(ordered)
    last_done = ordered[-1].event_date if ordered else None
    interval = _booster_interval(float(template.booster_weeks)) if template.booster_weeks else None
    if not counted:
        # Before any counted dose, show the planned DOB-derived booster date.
        booster_due = first_due + interval if first_due and interval else None
        past_max_age = (
            dob is not None
            and template.max_age_months is not None
            and reference_date > add_months(dob, template.max_age_months)
        )
        status: str
        if tier != ProgrammeTier.CORE.value or past_max_age:
            status = "NOT_APPLICABLE"
        elif first_due is None and dob is None and template.first_dose_age_months is not None:
            # Age-based template but the animal's DOB is unknown → no date can
            # be computed; not the same as "due now" (that's for a herd-wide
            # recurring item with no age-based dose).
            status = "UNKNOWN"
        elif first_due is None or first_due < reference_date:
            status = "OVERDUE"
        else:
            status = "UPCOMING"
        return ScheduleStanding(
            first_due=first_due,
            booster_due=booster_due,
            last_done=last_done,
            next_due=None,
            status=status,
            latest_dose_id=None,
            below_min_age_dose=below_min_age_dose,
            programme_tier=tier,
        )
    groups = merge_near_duplicates(counted, lambda dose: dose.event_date)
    boosted = len(groups) > 1
    latest_group = groups[-1]
    # Once the first counted dose exists, its actual date is the booster's
    # anchor; otherwise a late primary dose could make its booster appear to
    # have happened in the past and jump straight to the repeat cadence.
    booster_due = groups[0][0].event_date + interval if interval else None
    # dated-repeats-and-young-stock-guards: the vet's date only; a protocol
    # date is never authoritative here (et_protocol_due re-derives it).
    authoritative_next_due = vet_next_due(latest_group)
    if authoritative_next_due is not None and not boosted and booster_due is not None:
        # hfu-16: an unboosted course's vet-set date is its booster date, as
        # in the young-stock booster rounds (young_stock.course_booster_date).
        booster_due = authoritative_next_due
    protocol = (
        et_protocol_due(
            counted,
            valid_from=valid_dose_from(template.name, template.first_dose_age_months, dob),
            dob=dob,
            et_first_dose_age_months=template.first_dose_age_months,
            group_now=et_protocol_group,
            pre_kidding_ids=pre_kidding_ids,
        )
        if template.name == ET_TEMPLATE and boosted and authoritative_next_due is None
        else None
    )
    next_due: date | None
    if authoritative_next_due is not None:
        next_due = authoritative_next_due
    elif not boosted and booster_due is not None:
        next_due = booster_due
    elif protocol is not None:
        next_due = protocol.due
    elif template.repeat_months:
        next_due = add_months(latest_group[0].event_date, int(template.repeat_months))
    else:
        next_due = None
    booster_missed = (
        authoritative_next_due is None
        and not boosted
        and booster_due is not None
        and booster_due < reference_date
    )
    covered = not booster_missed and (next_due is None or next_due >= reference_date)
    if tier == ProgrammeTier.CORE.value:
        status = "DONE" if covered else "OVERDUE"
    else:
        status = "DONE" if covered else "UPCOMING"
    return ScheduleStanding(
        first_due=first_due,
        booster_due=booster_due,
        last_done=last_done,
        next_due=next_due,
        status=status,
        latest_dose_id=counted[-1].event_id,
        below_min_age_dose=below_min_age_dose,
        programme_tier=tier,
    )


def owes_on_schedule(standing: ScheduleStanding, day: date) -> bool:
    """The schedule row asks for a dose on ``day``: a CORE row OVERDUE or
    UNKNOWN, or DONE with its next due date on or before ``day`` (a dose due
    today is owed, as every round counts it, though the page still shows
    DONE). A CONDITIONAL, TRIGGERED or ADVISORY row never asks (health-07)."""
    if standing.programme_tier != ProgrammeTier.CORE.value:
        return False
    if standing.status in ("OVERDUE", "UNKNOWN"):
        return True
    return standing.status == "DONE" and standing.next_due is not None and standing.next_due <= day


async def et_dam_protection(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal]
) -> dict[int, bool | None]:
    """Whether each animal's dam protected it against ET through her
    colostrum: ``{animal_id: True/False}``, or None when no dam or no birth
    date is recorded.

    kidding-litter-and-colostrum: a kid's own record decides first. Its
    kidding stored the kid's colostral ET protection
    (KidEntry.colostral_et_protected: the dam BOOSTED, colostrum within 2 h,
    not rejected; register Q6's kid programme), so a kid of a BOOSTED dam that
    had no colostrum, or that she rejected, is unprotected like a kid of an
    unprotected dam: its day-7 ET counts as its early course. An animal with
    no stored flag (farm-born before the flag, or entered as born on the farm
    without a kidding record) falls back to register Q6's kidding test on its
    dam's doses (services/vaccine_course dam_et_protected): her live ET and
    pre-kidding ET + TT records (load_dose_evidence, so an "ET + TT" record
    counts), dated on or before the animal's birth."""
    births = {
        animal.id: (animal.dam_id, animal.date_of_birth or animal.estimated_dob)
        for animal in animals
    }
    result: dict[int, bool | None] = dict.fromkeys(births)
    stored: dict[int, bool] = (
        {
            int(animal_id): bool(flag)
            for animal_id, flag in (
                await db.execute(
                    select(KidEntry.animal_id, KidEntry.colostral_et_protected).where(
                        KidEntry.farm_id == farm_id,
                        KidEntry.animal_id.in_(sorted(births)),
                        KidEntry.colostral_et_protected.is_not(None),
                    )
                )
            ).all()
            if animal_id is not None
        }
        if births
        else {}
    )
    result.update(stored)
    asked = {
        animal_id: (dam_id, born)
        for animal_id, (dam_id, born) in births.items()
        if dam_id is not None and born is not None and animal_id not in stored
    }
    if not asked:
        return result
    templates = list(
        (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name.in_(ET_TEMPLATES)))
        ).scalars()
    )
    upto = max(born for _dam, born in asked.values())
    evidence = await load_dose_evidence(
        db, farm_id, sorted({dam_id for dam_id, _born in asked.values()}), templates, upto=upto
    )
    for animal_id, (dam_id, born) in asked.items():
        dates: set[date] = set()
        for template in templates:
            found = evidence.get(dam_id, {}).get(template.id, _NO_EVIDENCE)
            primary = (found.primary,) if found.primary is not None else ()
            dates.update(
                dose.event_date for dose in (*found.doses, *primary) if dose.event_date <= born
            )
        result[animal_id] = dam_et_protected(sorted(dates), born)
    return result


async def vaccination_schedule_for_animal(db: AsyncSession, animal: Animal) -> list[dict[str, Any]]:
    """Per-animal vaccination schedule from seeded VaccineTemplates.
    Status: DONE / OVERDUE / UPCOMING / UNKNOWN / NOT_APPLICABLE
    (schedule_standing).

    Each row is schedule_standing over load_dose_evidence (hfu-09): every
    counted dose the loader read plus the earliest (primary) per programme,
    from live records only. That bounded set distinguishes a lone first dose
    from a completed booster, preserves the actual booster anchor, and
    derives the latest repeat/authority date without lifetime-volume memory
    growth. ET reads whether the animal's dam protected it
    (et_dam_protection, health-07).
    """
    farm = await db.get(Farm, animal.farm_id)
    reference_date = today(farm.timezone) if farm is not None else today()
    templates_result = await db.execute(select(VaccineTemplate).order_by(VaccineTemplate.id))
    every_template = list(templates_result.scalars())
    templates = [template for template in every_template if is_schedule_programme(template)]
    # dated-repeats-and-young-stock-guards: the pre-kidding course's records
    # (the protocol never dates a doe's pre-kidding ET + TT) and the animal's
    # protocol group read the ET row's protocol date.
    pre_kidding = next(
        (template for template in every_template if template.name == PRE_KIDDING_ET_TEMPLATE),
        None,
    )
    evidence = (
        await load_dose_evidence(
            db,
            animal.farm_id,
            [animal.id],
            [*templates, *([pre_kidding] if pre_kidding is not None else [])],
            upto=reference_date,
        )
    ).get(animal.id, {})
    dam_protected = (
        (await et_dam_protection(db, animal.farm_id, [animal]))[animal.id]
        if animal.dam_id is not None
        else None
    )
    group = (await protocol_facts(db, animal.farm_id, [animal]))[animal.id].group
    pre_kidding_ids = _evidence_ids(evidence.get(pre_kidding.id) if pre_kidding else None)
    rows: list[dict[str, Any]] = []
    for template in templates:
        standing = schedule_standing(
            template,
            evidence.get(template.id),
            animal.effective_dob,
            reference_date,
            dam_et_protected=dam_protected if template.name == ET_TEMPLATE else None,
            et_protocol_group=group if template.name == ET_TEMPLATE else None,
            pre_kidding_ids=pre_kidding_ids if template.name == ET_TEMPLATE else frozenset(),
        )
        rows.append(
            {
                "template": template,
                "first_due": standing.first_due,
                "booster_due": standing.booster_due,
                "last_done": standing.last_done,
                "next_due": standing.next_due,
                "status": standing.status,
                "latest_dose_id": standing.latest_dose_id,
                "below_min_age_dose": standing.below_min_age_dose,
                "programme_tier": standing.programme_tier,
            }
        )
    return rows


# ---------------------------------------------------------------------------
# dated-repeats-and-young-stock-guards: the loaders and the write path
# ---------------------------------------------------------------------------
# A service open on this outcome is a possible pregnancy for the grower group
# (et_protocol_group): until a kidding ends it, or the scan or a loss changes
# its outcome.
_OPEN_SERVICE_OUTCOMES: tuple[str, ...] = (
    BreedingOutcome.PENDING.value,
    BreedingOutcome.CONFIRMED_PREGNANT.value,
)
# The sentinel id of a dose about to be written (et_protocol_next_dues): it
# sorts after every stored record of its day, so a same-day dose already on
# record keeps the group's first place.
_NEW_DOSE_ID = 2**31


@dataclass(frozen=True)
class ProtocolFacts:
    """What the ET protocol group reads of one animal (et_protocol_group):
    its current sex, pen, dam and birth date, and its breeding history."""

    sex: str
    bucket: str
    dam_id: int | None
    dob: date | None
    served_as_buck: bool = False
    open_service: bool = False
    bred_as_doe: bool = False

    @property
    def group(self) -> str | None:
        return et_protocol_group(
            sex=self.sex,
            bucket=self.bucket,
            dam_id=self.dam_id,
            served_as_buck=self.served_as_buck,
            open_service=self.open_service,
            bred_as_doe=self.bred_as_doe,
        )


async def protocol_facts(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal]
) -> dict[int, ProtocolFacts]:
    """{animal_id: ProtocolFacts} for these animals of the farm: a fixed
    number of statements (the bucks that served, the does' services and
    kiddings), whatever the herd's size."""
    found = {animal.id: animal for animal in animals}
    if not found:
        return {}
    males = sorted(animal_id for animal_id, animal in found.items() if animal.sex == "M")
    females = sorted(animal_id for animal_id, animal in found.items() if animal.sex == "F")
    served: set[int] = set()
    if males:
        served = {
            int(buck_id)
            for buck_id in (
                await db.execute(
                    select(BreedingRecord.buck_id)
                    .where(BreedingRecord.farm_id == farm_id, BreedingRecord.buck_id.in_(males))
                    .distinct()
                )
            ).scalars()
            if buck_id is not None
        }
    services: dict[int, list[tuple[int, date, str]]] = {}
    kiddings: dict[int, list[tuple[date, int | None]]] = {}
    if females:
        for record_id, doe_id, served_on, outcome in (
            await db.execute(
                select(
                    BreedingRecord.id,
                    BreedingRecord.doe_id,
                    BreedingRecord.breeding_date,
                    BreedingRecord.outcome,
                ).where(BreedingRecord.farm_id == farm_id, BreedingRecord.doe_id.in_(females))
            )
        ).all():
            services.setdefault(int(doe_id), []).append((int(record_id), served_on, outcome))
        for doe_id, kidded_on, record_id in (
            await db.execute(
                select(
                    KiddingRecord.doe_id, KiddingRecord.date, KiddingRecord.breeding_record_id
                ).where(KiddingRecord.farm_id == farm_id, KiddingRecord.doe_id.in_(females))
            )
        ).all():
            kiddings.setdefault(int(doe_id), []).append(
                (kidded_on, int(record_id) if record_id is not None else None)
            )
    facts: dict[int, ProtocolFacts] = {}
    for animal_id, animal in found.items():
        own_services = services.get(animal_id, [])
        own_kiddings = kiddings.get(animal_id, [])
        open_service = any(
            outcome in _OPEN_SERVICE_OUTCOMES
            and not any(
                linked == record_id or kidded_on >= served_on for kidded_on, linked in own_kiddings
            )
            for record_id, served_on, outcome in own_services
        )
        facts[animal_id] = ProtocolFacts(
            sex=animal.sex,
            bucket=animal.current_bucket,
            dam_id=animal.dam_id,
            dob=animal.effective_dob,
            served_as_buck=animal_id in served,
            open_service=open_service,
            bred_as_doe=bool(own_services or own_kiddings),
        )
    return facts


def _evidence_ids(evidence: ProgrammeEvidence | None) -> frozenset[int]:
    """Every record id an evidence holds (its doses and its primary)."""
    if evidence is None:
        return frozenset()
    ids = {dose.event_id for dose in evidence.doses}
    if evidence.primary is not None:
        ids.add(evidence.primary.event_id)
    return frozenset(ids)


def _evidence_upto(evidence: ProgrammeEvidence | None, day: date) -> ProgrammeEvidence | None:
    """``evidence`` limited to the doses dated on or before ``day``."""
    if evidence is None:
        return None
    doses = tuple(dose for dose in evidence.doses if dose.event_date <= day)
    primary = evidence.primary
    if primary is None or primary.event_date > day:
        primary = min(doses, key=_dose_key) if doses else None
    if not doses and primary is None:
        return None
    return ProgrammeEvidence(doses, primary)


@dataclass
class DatedRepeatInputs:
    """The farm's dated-repeat inputs (load_dated_repeat_inputs), read once
    per cohort or credit build and judged as of any day in Python: the
    schedule's own evidence for FMD, ET and the pre-kidding course, each
    animal's dam protection and protocol facts. ``repeats`` gives the one
    rule (dated_repeat_of) as of a day, so the kids' rounds, the herd credit
    and the record route read the same date the schedule page shows."""

    templates: Mapping[str, VaccineTemplate]
    pre_kidding_template_id: int | None
    evidence: Mapping[int, Mapping[int, ProgrammeEvidence]]
    dams: Mapping[int, bool | None]
    facts: Mapping[int, ProtocolFacts]
    _cache: dict[tuple[str, date], dict[int, DatedRepeat]] = field(default_factory=dict)

    @property
    def animal_ids(self) -> list[int]:
        return sorted(self.facts)

    def group_now(self, animal_id: int) -> str | None:
        facts = self.facts.get(animal_id)
        return facts.group if facts is not None else None

    def pre_kidding_ids(self, animal_id: int) -> frozenset[int]:
        if self.pre_kidding_template_id is None:
            return frozenset()
        return _evidence_ids(self.evidence.get(animal_id, {}).get(self.pre_kidding_template_id))

    def raw(self, programme: str, animal_id: int, day: date) -> ProgrammeEvidence | None:
        template = self.templates.get(programme)
        if template is None:
            return None
        return _evidence_upto(self.evidence.get(animal_id, {}).get(template.id), day)

    def counted(
        self,
        programme: str,
        animal_id: int,
        day: date,
        *,
        extra: Sequence[DoseRecord] = (),
    ) -> list[DoseRecord]:
        """The doses of ``programme`` the animal's schedule counts, dated on
        or before ``day`` (with ``extra`` doses added)."""
        template = self.templates.get(programme)
        if template is None:
            return []
        evidence = self.raw(programme, animal_id, day)
        if extra:
            doses = (*(evidence.doses if evidence else ()), *extra)
            primary = min(
                (*((evidence.primary,) if evidence and evidence.primary else ()), *doses),
                key=_dose_key,
            )
            evidence = ProgrammeEvidence(tuple(sorted(doses, key=_dose_key, reverse=True)), primary)
        facts = self.facts.get(animal_id)
        _ordered, counted = counted_schedule_doses(
            template,
            evidence,
            facts.dob if facts is not None else None,
            dam_et_protected=self.dams.get(animal_id) if programme == ET_TEMPLATE else None,
        )
        return list(counted)

    def repeat_of(
        self,
        programme: str,
        animal_id: int,
        day: date,
        *,
        extra: Sequence[DoseRecord] = (),
    ) -> DatedRepeat | None:
        template = self.templates.get(programme)
        if template is None:
            return None
        facts = self.facts.get(animal_id)
        dob = facts.dob if facts is not None else None
        return dated_repeat_of(
            programme,
            self.counted(programme, animal_id, day, extra=extra),
            valid_from=valid_dose_from(programme, template.first_dose_age_months, dob),
            dob=dob,
            et_first_dose_age_months=template.first_dose_age_months,
            group_now=self.group_now(animal_id),
            pre_kidding_ids=self.pre_kidding_ids(animal_id),
        )

    def repeats(self, programme: str, day: date) -> dict[int, DatedRepeat]:
        """{animal_id: DatedRepeat} of ``programme`` as of ``day``."""
        key = (programme, day)
        cached = self._cache.get(key)
        if cached is None:
            cached = {}
            for animal_id in self.facts:
                found = self.repeat_of(programme, animal_id, day)
                if found is not None:
                    cached[animal_id] = found
            self._cache[key] = cached
        return cached


async def load_dated_repeat_inputs(
    db: AsyncSession, farm_id: int, *, animal_ids: Sequence[int] | None = None
) -> DatedRepeatInputs:
    """The dated-repeat inputs of the farm's ACTIVE animals with a live
    vaccine record (only ``animal_ids`` when given): the schedule's evidence
    loader over FMD, ET and the pre-kidding course (live records only,
    load_dose_evidence), the dams' ET protection (et_dam_protection) and the
    protocol facts (protocol_facts). A fixed number of statements, whatever
    the herd's size; every query carries the farm."""
    templates = {
        template.name: template
        for template in (
            await db.execute(
                select(VaccineTemplate).where(
                    VaccineTemplate.name.in_([*DATED_REPEAT_PROGRAMMES, PRE_KIDDING_ET_TEMPLATE])
                )
            )
        ).scalars()
    }
    dosed = aliased(HealthEvent, name="dated_repeat_dose")
    query = select(Animal).where(
        Animal.farm_id == farm_id,
        Animal.status == AnimalStatus.ACTIVE.value,
        exists()
        .where(
            dosed.farm_id == Animal.farm_id,
            dosed.animal_id == Animal.id,
            dosed.type == HealthEventType.VACCINE.value,
            live_health_event(dosed),
        )
        .correlate(Animal),
    )
    if animal_ids is not None:
        query = query.where(Animal.id.in_(sorted(set(animal_ids))))
    animals = list((await db.execute(query.order_by(Animal.id))).scalars())
    pre_kidding = templates.get(PRE_KIDDING_ET_TEMPLATE)
    evidence = (
        await load_dose_evidence(
            db, farm_id, [animal.id for animal in animals], list(templates.values()), upto=date.max
        )
        if animals and templates
        else {}
    )
    dams = (
        await et_dam_protection(db, farm_id, [animal for animal in animals if animal.dam_id])
        if ET_TEMPLATE in templates
        else {}
    )
    return DatedRepeatInputs(
        templates={name: templates[name] for name in DATED_REPEAT_PROGRAMMES if name in templates},
        pre_kidding_template_id=pre_kidding.id if pre_kidding is not None else None,
        evidence=evidence,
        dams=dams,
        facts=await protocol_facts(db, farm_id, animals),
    )


@dataclass(frozen=True)
class ProtocolStamp:
    """The farm protocol's next ET date the record route stores on one
    animal's dose (et_protocol_next_dues): its derivation and the override
    the record is written with."""

    animal_id: int
    due: EtProtocolDue
    override: NextDueOverride


async def et_protocol_next_dues(
    db: AsyncSession,
    farm_id: int,
    animals: Sequence[Animal],
    *,
    dose_date: date,
    event_type: str,
    template: VaccineTemplate | None,
    template_name: str | None,
    product_name: str,
    disease_target: str,
    given_next_due: date | None,
    seller_unverified: bool = False,
) -> dict[int, ProtocolStamp]:
    """The protocol dates a record about to be written stores (register
    KNOWN-GAP; dated-repeats-and-young-stock-guards), ``{animal id:
    ProtocolStamp}``. The record route is the only writer, so every path
    (the round panel, a pen, one animal, a linked duty, an offline replay)
    stamps alike; nothing is written here, and the caller holds the
    animals' locks.

    A dose is stamped when the record counts as an ET course dose (linked to
    ET, by its own, chosen or inferred schedule; or with no schedule, naming
    ET by its text: it is then linked to ET), never under 'ET + TT
    pre-kidding'; no next-due date was typed (a typed date, for one animal or
    a pen, is the vet's and is never replaced); the animal is in a protocol
    group now (et_protocol_group, as at replay for an offline record); the
    new dose is the animal's latest live ET dose and the first of its group
    (merge_near_duplicates: a dose under 14 days after the group's first is
    the same dose); and et_protocol_due over its counted ET doses with the
    new one gives a date. The date is the 1st of a month; the authority
    names the group (ET_FINISHER_NEXT_DUE_AUTHORITY,
    ET_GROWER_NEXT_DUE_AUTHORITY)."""
    if (
        event_type != HealthEventType.VACCINE.value
        or given_next_due is not None
        or not animals
        # quarantine-v2 (R9 (3)): a seller's uncarded dose is history only and
        # dates no farm protocol repeat.
        or seller_unverified
    ):
        return {}
    every = list((await db.execute(select(VaccineTemplate))).scalars())
    et = next((row for row in every if row.name == ET_TEMPLATE), None)
    if et is None:
        return {}
    link: VaccineTemplate
    if template is not None:
        if template.name != ET_TEMPLATE:
            return {}
        link = template
    else:
        names = record_programme_names(
            linked=None,
            event_type=event_type,
            schedule_template_name=template_name,
            product_name=product_name or None,
            disease_target=disease_target or None,
            programmes=every,
            seller_unverified=seller_unverified,
        )
        if ET_TEMPLATE not in names or PRE_KIDDING_ET_TEMPLATE in names:
            return {}
        link = et
    inputs = await load_dated_repeat_inputs(
        db, farm_id, animal_ids=[animal.id for animal in animals]
    )
    # An animal with no live vaccine record yet has no facts in the inputs:
    # its dose is a lone first dose, which the protocol never dates.
    new_dose = DoseRecord(_NEW_DOSE_ID, dose_date, None, None)
    stamps: dict[int, ProtocolStamp] = {}
    for animal in animals:
        group_now = inputs.group_now(animal.id)
        if group_now is None:
            continue
        stored = inputs.raw(ET_TEMPLATE, animal.id, date.max)
        if stored is not None and any(
            dose.event_date > dose_date
            for dose in (*stored.doses, *((stored.primary,) if stored.primary else ()))
        ):
            # A later dose is on record: this one is not the latest.
            continue
        counted = inputs.counted(ET_TEMPLATE, animal.id, date.max, extra=(new_dose,))
        groups = merge_near_duplicates(counted, lambda dose: dose.event_date)
        if not groups or groups[-1][0].event_id != _NEW_DOSE_ID:
            continue
        dob = animal.effective_dob
        due = et_protocol_due(
            counted,
            valid_from=valid_dose_from(ET_TEMPLATE, et.first_dose_age_months, dob),
            dob=dob,
            et_first_dose_age_months=et.first_dose_age_months,
            group_now=group_now,
            pre_kidding_ids=inputs.pre_kidding_ids(animal.id),
        )
        if due is None:
            continue
        stamps[animal.id] = ProtocolStamp(
            animal.id,
            due,
            NextDueOverride(
                next_due_date=due.due,
                next_due_authority=ET_PROTOCOL_AUTHORITY_OF[due.group],
                schedule_template_id=link.id,
                schedule_template_name=link.name,
            ),
        )
    return stamps
