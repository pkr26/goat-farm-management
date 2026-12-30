"""The words and category of the settle step's duties that are no step of a
batch's protocol (quarantine-v2 round B, repair 5): a goat's own duty (the
vet's look, penning her apart, a report), the farm's, and the herd's sample duty
(IR21: a protocol sample's twin for a goat out of the shed).

The titles are the English fallback; the client renders ``title_key`` with
``title_args`` in the user's language (frontend lib/task-title.ts).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from ..models import MAX_TASK_TITLE_LENGTH, TaskCategory
from ..models.helpers import (
    QUARANTINE_SKIN_RETREAT_PHRASE,
    QUARANTINE_TICK_DRUG_CLAUSE,
    tick_drug_words,
)
from ..models.quarantine_results import SERUM
from .quarantine_wants import (
    ARRIVAL_LATE_PREGNANT,
    OPEN_BUT_ARRIVAL_LATE_PREGNANT,
    OPEN_BUT_RECORDED_PREGNANT,
    RECORDS_CONFLICT,
    SCAN_MUCH_EARLIER,
    Want,
)
from .test_results import (
    BRUCELLOSIS_DVO_REPORT_KEY,
    BRUCELLOSIS_ISOLATE_KEY,
    FEVER_VET_KEY,
    FINDING_VET_KEY,
    JOHNES_REPORT_KEY,
    JOHNES_SEGREGATE_KEY,
    JOHNES_SOURCE_GOATS_KEY,
    KID_SCOURS_VET_KEY,
    MANGE_VET_REVIEW_KEY,
    RECORD_PREGNANCY_OWNER_KEY,
    SCAN_REVIEW_KEY,
    SEPARATE_MALE_KEY,
    SKIN_REPEAT_KEY,
    SKIN_TREATMENT_KEY,
    goat_asks,
    herd_kind_label,
)

TAG_MAX = 50
_SHOWN_TAGS = 20
Args = Mapping[str, object]

# What the vet checks in her pregnancy records, by the problem found.
_PREGNANCY_PROBLEMS: Mapping[str, str] = {
    ARRIVAL_LATE_PREGNANT: "she looked late in pregnancy at the arrival check and nothing "
    "recorded says so: record how far on she is, or that she is not",
    SCAN_MUCH_EARLIER: "a scan puts her much earlier in pregnancy than her record or the "
    "arrival check: confirm the scan or enter the right day",
    OPEN_BUT_RECORDED_PREGNANT: "scanned empty but recorded pregnant: record the loss or the "
    "wrong estimate",
    OPEN_BUT_ARRIVAL_LATE_PREGNANT: "scanned empty but she looked late-pregnant at arrival: "
    "record the loss or the wrong look",
    RECORDS_CONFLICT: "the scan does not fit her records",
}
# Why a herd goat's sample is asked, in English (title_args ``reason``); the
# frontend says each code in both languages (lib/task-title.ts).
SAMPLE_REASONS: Mapping[str, str] = {
    "NOT_SURE": "the last scan was not sure",
    "MISSED": "no sample was taken last time",
    "UNREADABLE": "the last sample could not be read",
    "VOIDED": "the last sample was another goat's or was voided",
    "ELISA_POSITIVE": "her Johne's blood test was positive: only the dung test confirms",
    "ELISA_POSITIVE_PCR_NEGATIVE": "her Johne's blood and dung tests disagree: both again",
    "POOL_POSITIVE": "a pool with her dung was positive",
    "POOL_UNREADABLE": "a pool with her dung could not be read",
    "POOL_VOIDED": "a pool with her dung was voided",
    "SUSPECT_SIX_MONTHS": "a Johne's suspect, 6 months after her release",
    "COHORT_RETEST": "she shared the shed with a brucellosis reactor",
    "KEPT_FOR_BREEDING": "kept as a sire",
    "BEFORE_BREEDING": "a bought doe is bred only after a negative brucellosis test",
    "AFTER_KIDDING": "the home herd's brucellosis test, 30 days after her kidding or loss",
    "AFTER_A_MATING": "mated with a bought goat that had no negative brucellosis test",
}


def reason_text(code: str) -> str:
    return SAMPLE_REASONS.get(code, "")


def _words(items: object) -> str:
    named: Sequence[object] = items if isinstance(items, list) else []
    return ", ".join(str(item).lower().replace("_", " ") for item in named)


def _fever(tag: str, args: Args) -> str:
    title = f"Vet within 24 hours: {tag} had {args.get('temperature')} C at the arrival check"
    if args.get("signs"):
        title += (
            f" with {_words(args.get('signs'))}: a scheduled disease may be starting; keep her "
            "apart and tell the owner at once"
        )
    return title


def _scours(tag: str, args: Args) -> str:
    if args.get("age_unknown"):
        return (
            f"Vet today: {tag} is scouring and her age is not known: ask her age first; a kid of "
            "3 weeks to 6 months gets a dung sample, a coccidiostat and fluids at once"
        )
    title = f"Vet today: {tag}, a bought kid, is scouring: dung sample, coccidiostat and fluids"
    return f"{title} at once" + ("; two or more scour: treat the pen" if args.get("pen") else "")


def _isolate(tag: str, args: Args) -> str:
    if args.get("suspect"):
        return (
            f"Keep {tag} apart now: swollen testicle, a brucellosis suspect (gloves and mask; no "
            "pregnant crew near him); the vet takes blood for the test"
        )
    return (
        f"Keep {tag} apart now: brucellosis test reactor (gloves and mask; no pregnant crew "
        "near her); the vet confirms the test"
    )


def _source_goats(tag: str, args: Args) -> str:
    raw = args.get("tags")
    tags = [str(item) for item in raw] if isinstance(raw, list) else []
    more = " +more" if len(tags) > _SHOWN_TAGS else ""
    return (
        f"Johne's found in {tag}: check the other goats from the same flock "
        f"({', '.join(tags[:_SHOWN_TAGS])}{more})"
    )


_SKIN = (
    "Ticks, lice or mange found: treat {tag} in the quarantine shed by the drug's label (a "
    "late-pregnant doe: spot treatment only) and record it as a treatment"
)
_SKIN_AGAIN = (
    "Skin parasite treatment again for {tag} in the quarantine shed, 14 days after her last (a "
    "late-pregnant doe: spot treatment only): record it as a treatment"
)
# Repair 7 (R60): the ticks survived her last treatment.
_SKIN_RETREAT = (
    f"{QUARANTINE_SKIN_RETREAT_PHRASE} {{failed}} on {{on}}: treat {{tag}} in the quarantine shed "
    "again, {next} by its label (a late-pregnant doe: spot treatment only)"
)


def _skin(words: str, tag: str, args: Args) -> str:
    """The shed's treatment of one goat: what the ticks survived is said too."""
    drugs = tick_drug_words(args)
    if args.get("retreat"):
        return _SKIN_RETREAT.format(tag=tag, on=args.get("failed_on"), **drugs)
    title = words.format(tag=tag)
    drug = QUARANTINE_TICK_DRUG_CLAUSE.format(**drugs) if args.get("next") else ""
    return f"{title}{drug}" if len(title) + len(drug) <= MAX_TASK_TITLE_LENGTH else title


_HEALTH = TaskCategory.HEALTH_CHECK
_TEXTS: Mapping[str, tuple[Callable[[str, Args], str], TaskCategory]] = {
    FEVER_VET_KEY: (_fever, _HEALTH),
    FINDING_VET_KEY: (
        lambda tag, args: (
            f"Vet: see {tag} in quarantine ({_words(args.get('findings'))}): keep her apart until "
            "you clear it"
        ),
        _HEALTH,
    ),
    KID_SCOURS_VET_KEY: (_scours, _HEALTH),
    MANGE_VET_REVIEW_KEY: (
        lambda tag, args: (
            f"Vet: {tag} still has mange after {args.get('count')} treatments: decide her treatment"
        ),
        _HEALTH,
    ),
    SCAN_REVIEW_KEY: (
        lambda tag, args: (
            f"Vet: check {tag}'s pregnancy records: "
            f"{_PREGNANCY_PROBLEMS.get(str(args.get('problem')), '')}"
        ),
        _HEALTH,
    ),
    RECORD_PREGNANCY_OWNER_KEY: (
        lambda tag, args: (
            f"Owner: {tag} was scanned pregnant from a service after her purchase: record the "
            "pregnancy; a male reached the females in quarantine"
        ),
        TaskCategory.OTHER,
    ),
    SEPARATE_MALE_KEY: (
        lambda tag, args: (
            f"Keep {tag} apart in the quarantine shed: an intact male of 4 months must not meet "
            "the females"
        ),
        TaskCategory.BUCKET_MOVE,
    ),
    BRUCELLOSIS_ISOLATE_KEY: (_isolate, _HEALTH),
    JOHNES_SEGREGATE_KEY: (
        lambda tag, args: (
            f"Segregate {tag} today: Johne's {args.get('kind')}. Hospital pen with its own trough "
            "and drain; never sold live; she leaves only for slaughter"
        ),
        _HEALTH,
    ),
    BRUCELLOSIS_DVO_REPORT_KEY: (
        lambda tag, args: (
            f"Report {tag}'s confirmed brucellosis to the veterinary officer (DVO) in writing; she "
            "leaves only for slaughter as the DVO directs, or put down"
        ),
        TaskCategory.OTHER,
    ),
    JOHNES_REPORT_KEY: (
        lambda tag, args: (
            f"Report {tag}'s Johne's disease in writing (village officer or panchayat) and send "
            "the lab report to the VAS"
        ),
        TaskCategory.OTHER,
    ),
    JOHNES_SOURCE_GOATS_KEY: (_source_goats, TaskCategory.OTHER),
    # A herd goat isolated in the shed, the only one still owed the shed's
    # treatment: no batch to link, the duty is hers.
    SKIN_TREATMENT_KEY: (
        lambda tag, args: _skin(_SKIN, tag, args),
        TaskCategory.QUARANTINE,
    ),
    SKIN_REPEAT_KEY: (
        lambda tag, args: _skin(_SKIN_AGAIN, tag, args),
        TaskCategory.QUARANTINE,
    ),
}


def duty_text(key: str, tag: str, args: Args) -> tuple[str, TaskCategory]:
    """The English title and the category of a duty that is no protocol step."""
    words, category = _TEXTS[key]
    return words(tag[:TAG_MAX], args)[:MAX_TASK_TITLE_LENGTH], category


def has_own_text(key: str) -> bool:
    return key in _TEXTS


def twin_args(want: Want, tag: str) -> dict[str, object]:
    """The herd sample duty's arguments: its protocol twin's, its key and what
    it asks (goat_asks reads both the same way)."""
    asks = goat_asks(want.key, want.animal_id or 0, tag, want.args)
    tests = [test for ask in asks for test in ask.default_tests]
    return {
        **want.args,
        "tag": tag[:TAG_MAX],
        "ask_key": want.key,
        "kind": asks[0].kind if asks else SERUM,
        "tests": tests,
        "reason": reason_text(want.why),
        "reason_code": want.why,
        "dedupe": f"{want.key}:{','.join(tests)}",
    }


def twin_title(want: Want, tag: str) -> str:
    asks = goat_asks(want.key, want.animal_id or 0, tag, want.args)
    kinds = " and ".join(sorted({herd_kind_label(ask.kind) for ask in asks}))
    tests = ", ".join(test for ask in asks for test in ask.default_tests)
    reason = reason_text(want.why)
    title = f"Vet: {kinds} sample from {tag[:TAG_MAX]} for {tests}"
    return (title + (f" ({reason})" if reason else ""))[:MAX_TASK_TITLE_LENGTH]


__all__ = [
    "SAMPLE_REASONS",
    "TAG_MAX",
    "duty_text",
    "has_own_text",
    "reason_text",
    "twin_args",
    "twin_title",
]
