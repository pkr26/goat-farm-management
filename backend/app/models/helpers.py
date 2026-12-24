"""Computed domain logic (shared by routes, tests, and later phases)."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from datetime import date, timedelta
from typing import TYPE_CHECKING, TypedDict

from ..characters import FORBIDDEN_TEXT_CHARS
from .constants import (
    MAX_TASK_TITLE_LENGTH,
    QUARANTINE_RELEASE_MALES_TITLE_KEY,
    QUARANTINE_RELEASE_TITLE_KEY,
    QUARANTINE_REST_TITLE_KEY,
)
from .enums import BreedingOutcome, Bucket, ServiceOrigin, TaskCategory
from .species import GOAT_PROFILE

if TYPE_CHECKING:
    from sqlalchemy.sql.elements import ColumnElement

    from .breeding import BreedingRecord
    from .purchases import PurchaseBatch


def expected_kidding_date(breeding_date: date) -> date:
    """Expected kidding date."""
    return breeding_date + timedelta(days=GOAT_PROFILE.gestation_days)


def planned_ultrasound_date(breeding_date: date) -> date:
    """Planned pregnancy-check date after a service (ultrasound / PD)."""
    return breeding_date + timedelta(days=GOAT_PROFILE.pregnancy_check_after_service_days)


# A service counts as a conception once an ultrasound confirmed it, even if
# the pregnancy was later lost: ``mark_aborted`` returns early unless the
# record is already CONFIRMED_PREGNANT, so every ABORTED row *did* conceive.
# Pregnancy loss stays a separate fact (loss_date/loss_cause). Counting an
# abortion as a failure to conceive let an ordinary sale of a pregnant doe —
# which auto-aborts her pregnancy — retroactively rewrite this KPI.
CONCEIVED_OUTCOMES = frozenset(
    {BreedingOutcome.CONFIRMED_PREGNANT.value, BreedingOutcome.ABORTED.value}
)
ASSESSED_OUTCOMES = frozenset(
    {
        BreedingOutcome.CONFIRMED_PREGNANT.value,
        BreedingOutcome.ABORTED.value,
        BreedingOutcome.FAILED.value,
    }
)


def is_herd_recorded_service(record: BreedingRecord) -> bool:
    """A service the farm observed: a herd service with its real date.

    breeding-01: a pregnancy recorded from an off-farm (EXTERNAL) service or
    from an estimated service date is created already confirmed. Counting it
    would credit the herd with a conception it never attempted, and its date
    is a guess, so it stays out of the conception and first-cycle KPIs, the
    buck's open-service count, the simulation calibration and the
    purchase-date chronology. Its kidding, parity and litter count as usual.
    An unsaved row (no column defaults applied yet) reads as a herd service.
    """
    return record.service_origin != ServiceOrigin.EXTERNAL.value and not (
        record.service_date_estimated
    )


def herd_recorded_service_clause() -> ColumnElement[bool]:
    """SQL twin of :func:`is_herd_recorded_service`."""
    from sqlalchemy import and_

    from .breeding import BreedingRecord

    return and_(
        BreedingRecord.service_origin == ServiceOrigin.HERD.value,
        BreedingRecord.service_date_estimated.is_(False),
    )


def conception_rate(records: Iterable[BreedingRecord]) -> float | None:
    """Conceived / assessed breedings. Percent or ``None`` when none were assessed.

    ``GET /api/dashboard/reports`` computes the same metric in SQL from
    ``CONCEIVED_OUTCOMES`` over herd-recorded services
    (``herd_recorded_service_clause``); the two implementations must never
    drift.
    """
    completed = [
        r for r in records if r.outcome in ASSESSED_OUTCOMES and is_herd_recorded_service(r)
    ]
    if not completed:
        return None
    conceived = sum(1 for r in completed if r.outcome in CONCEIVED_OUTCOMES)
    return round(100.0 * conceived / len(completed), 1)


# 45-day quarantine protocols (day offsets relative to batch arrival date).
# Two duties may share one day offset (arrival day carries both the clinical
# inspection and the start of the rest period; day 30 pairs the Goat Pox
# vaccine with the pre-release fecal recheck) — everything downstream that
# derives work from this table must key on the entry, not the offset alone.
#
# ``_QUARANTINE_PROTOCOL`` carries each duty's localization key as a fourth
# element; the public QUARANTINE_PROTOCOL keeps the historical 3-tuple shape
# (offset, category, title) for consumers that predate title keys.
_QUARANTINE_PROTOCOL = [
    (
        1,
        TaskCategory.QUARANTINE,
        "quarantine_arrival_inspection",
        "Day 0–1: arrival inspection — dehydration (skin tent/gums), injuries, "
        "lameness, temperature; isolate sick immediately; handle quarantine "
        "animals LAST (dedicated boots/tools)",
    ),
    (
        1,
        TaskCategory.QUARANTINE,
        QUARANTINE_REST_TITLE_KEY,
        "Days 1–3: rest, electrolyte/jaggery water, dry roughage only, zero grain",
    ),
    (
        4,
        TaskCategory.DEWORMING,
        "quarantine_deworm",
        "Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC",
    ),
    (
        5,
        TaskCategory.QUARANTINE,
        "quarantine_liver_tonic",
        "Days 5–9: liver tonic in water + Vitamin AD3E injection",
    ),
    (10, TaskCategory.VACCINE, "quarantine_ppr_vaccine", "Day 10: vaccinate PPR (live viral, SC)"),
    (
        13,
        TaskCategory.QUARANTINE,
        "quarantine_fecal_exam",
        "Day 13: fecal/dung sample exam — confirm day-4 deworm efficacy "
        "(record result as a FECAL_EXAM health event)",
    ),
    (
        20,
        TaskCategory.VACCINE,
        "quarantine_et_tetanus_vaccine",
        "Day 20: vaccinate ET + Tetanus (toxoid, SC)",
    ),
    (
        30,
        TaskCategory.VACCINE,
        "quarantine_goat_pox_vaccine",
        "Day 30: vaccinate Goat Pox (live viral, SC)",
    ),
    (
        30,
        TaskCategory.QUARANTINE,
        "quarantine_prerelease_review",
        "Day 30: fecal recheck + clinical review before release",
    ),
    (40, TaskCategory.VACCINE, "quarantine_fmd_vaccine", "Day 40: vaccinate FMD (killed, SC)"),
    (
        45,
        TaskCategory.BUCKET_MOVE,
        QUARANTINE_RELEASE_TITLE_KEY,
        "Day 45: 10% zinc sulfate footbath → release to FOUNDATION",
    ),
]

QUARANTINE_PROTOCOL = [
    (offset, category, title) for offset, category, _title_key, title in _QUARANTINE_PROTOCOL
]

# Protocol steps a later protocol creates only on a result (quarantine-v2's
# re-drench, its counts, the fluke doses). Empty until quarantine-v2 enrols
# them; they are protocol steps, so they carry the batch link too.
QUARANTINE_CONDITIONAL_TITLE_KEYS: frozenset[str] = frozenset()

# The title keys of a purchase batch's quarantine protocol (medicine-fu-01
# repair): the only generated duties services._common._add_protocol_task
# links to their batch (Task.purchase_batch_id), the link the day-45 release,
# the occupied-batch skip guard, batch_protocol_state and the protocol
# closure read as "a step of this protocol". Legacy rows written before
# title keys (b7c1d5e9f3a2) also carry the link with no key: they are
# protocol steps too. A duty that is about a batch but not a step of its
# protocol names the batch in its title_args instead (hfu-02's catch-up
# round, medicine-fu-01's tick recheck and re-treat). Every version's table
# and every conditional step belongs here, and in the frontend's
# BATCH_DUTY_KEYS (tests/test_task_batch_link_writers.py, RB09, ties them).
QUARANTINE_PROTOCOL_TITLE_KEYS: frozenset[str] = (
    frozenset({title_key for _offset, _category, title_key, _title in _QUARANTINE_PROTOCOL})
    | {QUARANTINE_RELEASE_MALES_TITLE_KEY}
    | QUARANTINE_CONDITIONAL_TITLE_KEYS
)

# The release duty's text before its pens (animals-01-fu). The pens follow
# from quarantine_release_phrase; a legacy title keeps whatever prefix it has.
_RELEASE_STEP = "Day 45: 10% zinc sulfate footbath → "


def quarantine_release_bucket(sex: str | None) -> str:
    """The pen the day-45 release moves a bought animal to, by sex.

    animals-01 / UI decision 7: a bought male goes to MALE_KIDS, never into
    FOUNDATION's 6-7-month doelings (Osmanabadi bucks reach puberty at about
    6.5 months); a planned breeding buck goes on to BREEDING from there by
    hand. Every other animal goes to FOUNDATION. (breeding-01 places a doe
    bought in kid by gestation day and a dam that kidded in quarantine in
    RECOVERY; services.tasks applies those first.)
    """
    return Bucket.MALE_KIDS.value if sex == "M" else Bucket.FOUNDATION.value


def quarantine_release_destinations(sexes: Iterable[str | None]) -> list[str]:
    """The sorted pens a release sends these animals to by sex (animals-01-fu)."""
    return sorted({quarantine_release_bucket(sex) for sex in sexes})


# animals-fu-01: the pens the release's sex rule uses. The duty's main text
# names these by sex; any animal placed elsewhere (a doe bought in kid by
# gestation day, a dam that kidded in quarantine and her kids in RECOVERY, an
# orphaned doeling in FEMALE_KIDS) is named on its own as an exception.
RELEASE_BY_SEX_PENS = frozenset({Bucket.FOUNDATION.value, Bucket.MALE_KIDS.value})
# title_args a release duty's pens are carried in (animals-01-fu, animals-fu-01).
QUARANTINE_RELEASE_DISPLAY_ARGS = ("destinations", "exceptions")


class QuarantineReleaseException(TypedDict):
    """One animal the release puts outside the pens its main text names."""

    tag: str
    bucket: str


class QuarantineReleaseDisplay(TypedDict):
    """What a day-45 release duty tells the crew (animals-fu-01).

    ``destinations`` are the pens its main text names: FOUNDATION and/or
    MALE_KIDS when any animal goes there by sex ("release to FOUNDATION",
    "females to FOUNDATION, males to MALE_KIDS"), otherwise the one pen most
    of the batch goes to (a batch of one doe bought in kid reads "release to
    PREGNANCY_LATE"). ``exceptions`` name, by ear tag, every other animal and
    its pen, in tag order. Every one: the tablet and the batch page render
    the duty from these, and a goat they do not name is penned by the main
    text while her records and feed line go to her own pen. The batch bounds
    the list (MAX_BATCH_COUNT bought goats and the kids born to them in
    quarantine); only the English title, a MAX_TASK_TITLE_LENGTH column,
    counts the ones it has no room for (quarantine_release_title).
    """

    destinations: list[str]
    exceptions: list[QuarantineReleaseException]


def quarantine_release_display(
    placements: Iterable[tuple[str, str]],
) -> QuarantineReleaseDisplay | None:
    """The pens and exceptions of a release moving these (tag, pen) pairs.

    None when the release moves nobody (nobody left in quarantine).
    """
    placed = sorted(set(placements))
    if not placed:
        return None
    by_sex = sorted({pen for _tag, pen in placed if pen in RELEASE_BY_SEX_PENS})
    if by_sex:
        destinations = by_sex
    else:
        counts: dict[str, int] = {}
        for _tag, pen in placed:
            counts[pen] = counts.get(pen, 0) + 1
        destinations = [min(counts, key=lambda pen: (-counts[pen], pen))]
    exceptions: list[QuarantineReleaseException] = [
        {"tag": tag, "bucket": pen} for tag, pen in placed if pen not in destinations
    ]
    return {"destinations": destinations, "exceptions": exceptions}


def quarantine_release_args(
    title_args: dict[str, object], display: QuarantineReleaseDisplay
) -> dict[str, object]:
    """``title_args`` carrying ``display``: destinations always, exceptions
    (every one) only when there are any (a release with none keeps the
    animals-01-fu shape)."""
    args = {
        name: value
        for name, value in title_args.items()
        if name not in QUARANTINE_RELEASE_DISPLAY_ARGS
    }
    args["destinations"] = list(display["destinations"])
    if display["exceptions"]:
        args["exceptions"] = [dict(item) for item in display["exceptions"]]
    return args


def quarantine_release_phrase(destinations: Iterable[str]) -> str:
    """The release duty's English text for its pens.

    One pen reads "release to <PEN>"; FOUNDATION and MALE_KIDS together
    read "females to FOUNDATION, males to MALE_KIDS". No pens (nobody left
    in quarantine) keeps the legacy FOUNDATION text.
    """
    pens = sorted(set(destinations))
    female_pen, male_pen = Bucket.FOUNDATION.value, Bucket.MALE_KIDS.value
    if pens == [female_pen, male_pen]:
        return f"{_RELEASE_STEP}females to {female_pen}, males to {male_pen}"
    if len(pens) == 1:
        return f"{_RELEASE_STEP}release to {pens[0]}"
    return f"{_RELEASE_STEP}release to {female_pen}"


def _release_exceptions_clause(items: list[str], more: int) -> str:
    """'; except: G-7 -> DELIVERY, +3 more' (empty when there is nothing)."""
    parts = [*items, *([f"+{more} more"] if more > 0 else [])]
    return f"; except: {', '.join(parts)}" if parts else ""


def quarantine_release_step(title: str) -> str:
    """``title`` up to its day-45 release step, without the pens it names.

    The pens are display, not the duty's identity: the read path names them
    from the batch's quarantined animals, a male batch's duty is generated
    naming MALE_KIDS, and a pending duty generated before release by sex
    (keyed, or keyless from before b7c1d5e9f3a2) still names FOUNDATION.
    A title without the day-45 step is returned unchanged.
    """
    start = title.find(_RELEASE_STEP)
    return title if start < 0 else title[: start + len(_RELEASE_STEP)]


def quarantine_release_title(
    title: str,
    destinations: Iterable[str],
    *,
    batch_id: int,
    exceptions: Iterable[QuarantineReleaseException] = (),
) -> str:
    """``title`` with its day-45 text naming ``destinations``, then its
    exceptions ("; except: G-7 -> DELIVERY, G-9 -> RECOVERY").

    The batch prefix the title carries ("[Batch #12] ", or a legacy
    "[<supplier> #12] ") is kept while the whole title fits the column
    (MAX_TASK_TITLE_LENGTH). A legacy supplier prefix that would push it
    over is replaced by "[Batch #<batch_id>] " (animals-fu-01); exceptions
    that still do not fit are counted ("+3 more"), never cut mid-tag. Only
    this English text is bounded: title_args name every exception, so the
    tablet and the batch page still name the goats it counts. A title
    without the day-45 text is not a protocol title this code wrote, so it
    is returned unchanged.
    """
    start = title.find(_RELEASE_STEP)
    if start < 0:
        return title
    phrase = quarantine_release_phrase(destinations)
    items = [f"{item['tag']} -> {item['bucket']}" for item in exceptions]
    prefix = title[:start]
    rewritten = f"{prefix}{phrase}{_release_exceptions_clause(items, 0)}"
    if len(rewritten) <= MAX_TASK_TITLE_LENGTH:
        return rewritten
    batch_prefix = f"[Batch #{batch_id}] "
    if len(batch_prefix) < len(prefix):
        prefix = batch_prefix
    # The most leading items that fit with "+N more" for the rest, measured
    # without building each candidate (a batch can place hundreds elsewhere).
    head = len(prefix) + len(phrase)
    widths = [0]
    for item in items:
        widths.append(widths[-1] + len(item))
    for shown in range(len(items), -1, -1):
        rest = len(items) - shown
        parts = shown + (1 if rest else 0)
        clause = (
            len("; except: ")
            + widths[shown]
            + (len(f"+{rest} more") if rest else 0)
            + len(", ") * max(0, parts - 1)
            if parts
            else 0
        )
        if head + clause <= MAX_TASK_TITLE_LENGTH:
            return f"{prefix}{phrase}{_release_exceptions_clause(items[:shown], rest)}"
    # Unreachable for a title this code wrote: the batch prefix, the longest
    # phrase and "; except: +N more" fit well within the column.
    return title


class QuarantineTaskSpec(TypedDict):
    """One auto-generated quarantine task."""

    due_date: date
    category: str
    title: str
    # Localization contract (see Task.title_key / title_args).
    title_key: str
    title_args: dict[str, object]


def no_control_characters(value: str) -> str:
    """Reject control characters in identifier fields (tags, names).

    ``PostgresText`` whitelists ``\\t\\n\\r`` because narrative fields
    legitimately carry multi-line text; identifiers render on the task
    board, in pickers and in line-oriented exports, where embedded line
    breaks only produce visually confusable values. Other C0 controls and
    unpaired surrogates are already rejected by ``PostgresText`` itself.
    DEL (0x7F) and the C1 range (U+0080–U+009F) are not ``< " "`` so
    ``PostgresText`` lets them through; in identifiers they serve only
    terminal-escape/confusable-value attacks, so reject the whole Cc class
    here on top of the tab/LF/CR case. Bidirectional overrides/isolates and
    the Unicode line separators pass the Cc test yet visually reorder or
    split identifiers — ``FORBIDDEN_TEXT_CHARS``
    rejects those too.
    """
    if any(
        char in "\t\n\r" or char in FORBIDDEN_TEXT_CHARS or unicodedata.category(char) == "Cc"
        for char in value
    ):
        raise ValueError(
            "cannot contain tabs, line breaks, control, or directional formatting characters"
        )
    return value


def quarantine_schedule(batch: PurchaseBatch) -> list[QuarantineTaskSpec]:
    """Due-dated quarantine task definitions for a purchase batch.

    Titles reference the batch by its opaque id only. They surface on the
    task board to every role covering the protocol categories, while the
    supplier name is procurement data gated behind ``purchases.view`` — so
    it must not travel inside the title. (Legacy rows may still carry the
    old ``[<supplier> #id]`` prefix; title parsers strip any bracketed
    prefix.)
    """
    schedule: list[QuarantineTaskSpec] = []
    prefix = f"[Batch #{batch.id}] "
    for day_offset, category, protocol_key, protocol_title in _QUARANTINE_PROTOCOL:
        title_key = protocol_key
        if title_key == QUARANTINE_RELEASE_TITLE_KEY and batch.sex == "M":
            # animals-01 / UI decision 7: a male batch is released to
            # MALE_KIDS. The pens actually named are read from the batch's
            # quarantined animals when the duty is read (api._shared), since
            # a sex can be corrected after purchase.
            title_key = QUARANTINE_RELEASE_MALES_TITLE_KEY
            protocol_title = quarantine_release_phrase([Bucket.MALE_KIDS.value])
        due_date = batch.date + timedelta(days=day_offset - 1)
        schedule.append(
            {
                "due_date": due_date,
                "category": category.value,
                "title": f"{prefix}{protocol_title}",
                "title_key": title_key,
                "title_args": {
                    "batch_id": batch.id,
                    "day": day_offset,
                    "due_date": due_date.isoformat(),
                },
            }
        )
    return schedule
