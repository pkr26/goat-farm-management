"""herd-vaccines-01-cadence: the notes, the guide and the pages say what the
code does.

* HV-B29: every seeded note of a vaccine the crew gives names 'a new needle
  for every goat' (pa-23 part 1); NO_FARM_INJECTION is the three not given
  here; the HS note names the register's triggers; dated-repeats' content
  stays; every note fits the column, and the database holds the seed;
* HV-B31: the en catalog's programme notes are the seed's, byte for byte,
  and each has its Telugu;
* HV-B32: 'Before you vaccinate' (P1) has eight steps in the order of work in
  the field guide, word for word as the catalog's; P2 points to steps 2 to 7;
* HV-B33, HV-B34: the sign-off page and the other pages state the new
  calendar, with no stale sentence left;
* HV-B45: each handling rule has one wording;
* HV-R1-14 (verification round 1): the pages say a skip of a farm's first
  round keeps a person's 'Not eligible' or 'No dose owed', and no page or
  code file states the old rule;
* HV-B28: the mutation harness names real symbols, and the domain spec's
  day-15 mutant exists once in cadence.py.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import TIMING_NOTE_MAX_LENGTH, VaccineTemplate
from app.seed import NO_FARM_INJECTION, VACCINE_TEMPLATE_METADATA, VACCINE_TEMPLATES
from app.services.cadence import CADENCE_HERD_ROUND_KEYS
from app.services.herd_series import FIRST_ROUND_KEYS

REPO = Path(__file__).resolve().parents[2]
DOCS = REPO / "docs"
EN = REPO / "frontend" / "src" / "lib" / "i18n" / "en.ts"
TE = REPO / "frontend" / "src" / "lib" / "i18n" / "te.ts"
GUIDE = DOCS / "field-workflows.md"
SIGNOFF = DOCS / "clinical-signoff.md"
NEEDLE = "a new needle for every goat"
# The programme notes' catalog keys (frontend lib/programme-notes.ts).
NOTE_SLUGS = {
    "FMD": "fmd",
    "PPR": "ppr",
    "Enterotoxaemia (ET)": "enterotoxaemia_et",
    "Haemorrhagic Septicaemia (HS)": "haemorrhagic_septicaemia_hs",
    "Goat Pox": "goat_pox",
    "Black Quarter": "black_quarter",
    "Johne's Disease": "johne_s_disease",
    "Anthrax": "anthrax",
    "CCPP": "ccpp",
    "Tetanus (TT)": "tetanus_tt",
    "ET + TT pre-kidding": "et_tt_pre_kidding",
    "Deworming": "deworming",
    "Anti-coccidial drench": "anti_coccidial_drench",
}
REASONS = (
    "diseaseHold",
    "mayBeInKid",
    "nearKidding",
    "earlyPregnancy",
    "bakridLot",
    "spacing",
    # quarantine-v2 re-baseline: the quarantine drench spacing and the
    # release day, two new reasons (R11, R32).
    "quarantineDrench",
    "releasedToday",
    "marketReady",
    "secondDoseSeason",
    "notFit",
)
STEP5 = ("Cold", "Live", "Needle", "Site", "Dose", "Sharps", "NeedleStick")


def squash(text: str) -> str:
    return " ".join(text.split())


def catalog(path: Path) -> dict[str, str]:
    source = path.read_text(encoding="utf-8")
    return {
        key: json.loads(f'"{value}"')
        for key, value in re.findall(r'^  "([^"]+)":\s*\n?\s*"((?:[^"\\]|\\.)*)"', source, re.M)
    }


def section(text: str, heading: str) -> str:
    assert f"\n{heading}\n" in text, heading
    return text.split(f"\n{heading}\n", 1)[1].split("\n## ", 1)[0]


def decision(text: str, name: str) -> str:
    start = text.index(f"\n### {name}.")
    ends = [text.find(marker, start + 1) for marker in ("\n### ", "\n## ")]
    return text[start : min(end for end in ends if end != -1)]


def field(block: str, label: str) -> str:
    match = re.search(rf"\*\*{label}\.\*\* (.*?)(?=\n\*\*[A-Z][a-z ]+\.\*\*|\Z)", block, re.S)
    assert match is not None, label
    return squash(match.group(1))


# ---------------------------------------------------------------------------
# HV-B29, HV-B31: the notes
# ---------------------------------------------------------------------------
def test_every_note_of_a_vaccine_the_crew_gives_names_the_needle_rule() -> None:
    notes = {name: note for name, *_values, note in VACCINE_TEMPLATES}
    vaccines = {
        name for name, meta in VACCINE_TEMPLATE_METADATA.items() if meta.event_type == "VACCINE"
    }
    assert {"Black Quarter", "Johne's Disease", "CCPP"} == NO_FARM_INJECTION
    assert vaccines >= NO_FARM_INJECTION
    for name in sorted(vaccines - NO_FARM_INJECTION):
        assert NEEDLE in notes[name].lower(), name
    hs = notes["Haemorrhagic Septicaemia (HS)"]
    for phrase in ("type B or E", "in goats or sheep", "Nizamabad", "Nirmal", "Jagtial"):
        assert phrase in hs, phrase
    assert "Kamareddy" in hs and "Nanded" in hs
    for name in ("PPR", "Goat Pox"):
        assert "7 months" in notes[name] and "June-September" in notes[name], name
        assert "chilled diluent" in notes[name] and "within 1 hour" in notes[name], name
    assert "Meat males 3 months on" in notes["Enterotoxaemia (ET)"]
    assert "2 ml under the skin of the neck, from the ET + TT vial" in notes["Enterotoxaemia (ET)"]
    assert all(len(note) <= TIMING_NOTE_MAX_LENGTH for note in notes.values())


async def test_the_database_holds_the_seeded_notes() -> None:
    notes = {name: note for name, *_values, note in VACCINE_TEMPLATES}
    async with get_sessionmaker()() as db:
        stored = {
            row.name: row.timing_note
            for row in (await db.execute(select(VaccineTemplate))).scalars()
        }
    for name, note in notes.items():
        assert stored[name] == note, name


def test_the_catalogs_programme_notes_are_the_seeds_and_each_has_its_telugu() -> None:
    """HV-B31 (I11)."""
    en = catalog(EN)
    te = catalog(TE)
    notes = {name: note for name, *_values, note in VACCINE_TEMPLATES}
    assert set(NOTE_SLUGS) == set(notes)
    for name, slug in NOTE_SLUGS.items():
        key = f"health.programmeNote.{slug}"
        assert en[key] == notes[name], name
        assert te.get(key), name
        assert te[key] != en[key], name


# ---------------------------------------------------------------------------
# HV-B32: Before you vaccinate, in the order of work
# ---------------------------------------------------------------------------
def test_before_you_vaccinate_has_eight_steps_in_the_order_of_work() -> None:
    en = catalog(EN)
    p1 = section(GUIDE.read_text(encoding="utf-8"), "## Before you vaccinate")
    items = [line for line in p1.splitlines() if re.match(r"^(\d\.|   -) ", line)]
    expected = [f"1. {en['health.vaxGuide.step1']}"]
    expected += [f"   - {en[f'health.vaxGuide.reason.{key}']}" for key in REASONS]
    expected += [f"{n}. {en[f'health.vaxGuide.step{n}']}" for n in (2, 3, 4)]
    expected += [
        f"   - {en[f'health.vaxGuide.step4{part}']}" for part in ("Drench", "Fever", "Other")
    ]
    expected += [f"5. {en['health.vaxGuide.step5']}"]
    expected += [f"   - {en[f'health.vaxGuide.step5{part}']}" for part in STEP5]
    expected += [f"{n}. {en[f'health.vaxGuide.step{n}']}" for n in (6, 7, 8)]
    assert items == expected
    assert en["health.vaxGuide.step5"].startswith("Never vaccinate a sick goat")
    assert "did not vaccinate" in en["health.vaxGuide.step6"]
    assert "1 hour after the last injection" in en["health.vaxGuide.step7"]
    assert "reaction kit at once" in en["health.vaxGuide.step7"]
    assert "never inject her a second time" in en["health.vaxGuide.step5Dose"]
    assert "at once" in en["health.vaxGuide.step5NeedleStick"]
    assert "today" not in en["health.vaxGuide.step5NeedleStick"]
    assert "watch those goats for 1 hour too" in en["health.vaxGuide.step8"]
    assert en["health.vaxGuide.reminder"] == (
        "A new needle for every goat; watch the goats for 1 hour after the last injection."
    )
    owed = squash(section(GUIDE.read_text(encoding="utf-8"), "## Working an Owed doses list"))
    assert "[Before you vaccinate](#before-you-vaccinate), steps 2 to 7." in owed
    assert "gets both in one handling" not in owed
    assert (
        "Skipping a farm's first PPR or goat pox round (before its first 15 December round) "
        "puts it off: the next 1st or 15th lists its goats again."
    ) in owed


def test_each_handling_rule_has_one_wording() -> None:
    """HV-B45 (I15): the vial, needle, site, watch and freezing phrases are
    only in the guide's keys, the programme notes and P1's section (and the
    seed's notes, which the programme notes copy)."""
    phrases = (
        "within 1 hour",
        "new needle for every goat",
        "opposite sides of the neck",
        "1 hour after the last injection",
        "never frozen",
    )
    en = catalog(EN)

    def vaccine_sentences(text: str) -> list[str]:
        # A dung sample is also kept 'never frozen' (the worm check's own
        # rule, not a vaccine's): only the vaccine handling counts here.
        return [
            paragraph.lower()
            for paragraph in re.split(r"\n\s*\n|\n(?=\s*(?:\d+\.|-) )", text)
            if "dung" not in paragraph.lower() and "dropping" not in paragraph.lower()
        ]

    for key, value in en.items():
        for phrase in phrases:
            if any(phrase in sentence for sentence in vaccine_sentences(value)):
                assert key.startswith(("health.vaxGuide.", "health.programmeNote.")), (key, phrase)
    guide = GUIDE.read_text(encoding="utf-8")
    p1 = section(guide, "## Before you vaccinate")
    rest = guide.replace(p1, "")
    for phrase in phrases:
        assert not any(phrase in sentence for sentence in vaccine_sentences(rest)), phrase
    notes = {name: note for name, *_values, note in VACCINE_TEMPLATES}
    step5 = " ".join(en[f"health.vaxGuide.step5{part}"] for part in STEP5).lower()
    for name in ("PPR", "Goat Pox", "FMD", "Enterotoxaemia (ET)"):
        for phrase in ("within 1 hour", NEEDLE):
            if phrase in notes[name].lower():
                assert phrase in step5, (name, phrase)


# ---------------------------------------------------------------------------
# HV-B33, HV-B34: the pages
# ---------------------------------------------------------------------------
def test_the_signoff_page_states_the_new_calendar_and_who_built_it() -> None:
    text = SIGNOFF.read_text(encoding="utf-8")
    intro = squash(text.split("\n## ", 1)[0])
    assert "_ensure_ppr_round" not in intro and "has no fixed month" not in intro
    assert "`_ensure_first_rounds`" in intro
    assert "Q1 and Q17 then need their answers before the release goes out" in intro
    for name in ("Q1", "Q5", "Q17", "CAL-FMD", "CAL-ET-HS", "CAL-GOAT-POX", "CAL-BAKRID"):
        assert "built by herd-vaccines-01-cadence" in field(decision(text, name), "Answer"), name
    current = {
        name: field(decision(text, name), "Current behaviour")
        for name in ("Q5", "Q7", "Q17", "CAL-FMD", "CAL-ET-HS", "CAL-GOAT-POX", "CAL-BAKRID")
    }
    assert "No round asks for HS" in current["Q5"]
    assert "the 1 May round asks ET only" in current["Q7"]
    assert "The PPR round comes once a year on 15 December" in current["Q17"]
    assert "_ensure_ppr_round" not in current["Q17"]
    assert "WHOLE_HERD_SERIES" in current["CAL-FMD"]
    assert (
        "The May round comes on 1 May and, since herd-vaccines-01-cadence, asks ET only"
        in (current["CAL-ET-HS"])
    )
    assert "the Goat Pox round comes on 15 December" in current["CAL-GOAT-POX"]
    assert "asks every held dose (Bakrid + 7, whatever the month" in current["CAL-BAKRID"]


def test_no_page_states_the_old_calendar() -> None:
    """HV-B34: the stale sentences are gone from the field guide, the domain
    model, the retention page and the sign-off page's current behaviour."""
    stale = (
        "ET + HS round",
        "ET+HS round",
        "record the HS",
        "always asks for HS",
        "annual PPR round",
        "PPR anniversary",
        "Goat Pox round (November",
        "Goat Pox Nov",
        "_ensure_ppr_round",
    )
    allowed = (
        # The hfu-05 repair of pre-fix rounds describes the rounds it repairs.
        "An ET + HS round from before title keys",
        "A keyed ET + HS round from before then",
        "(the CCPP and ET + HS rounds)",
        # health-06's account of what a blank target did before it.
        "closed the ET + HS round",
    )
    for page in ("field-workflows.md", "domain.md", "data-retention.md"):
        flat = squash((DOCS / page).read_text(encoding="utf-8"))
        for sentence in allowed:
            flat = flat.replace(sentence, "")
        for phrase in stale:
            assert phrase not in flat, (page, phrase)
    signoff = SIGNOFF.read_text(encoding="utf-8")
    for block in signoff.split("\n### ")[1:]:
        if "**Current behaviour.**" not in block:
            continue
        current = squash(block.split("**Current behaviour.**", 1)[1].split("\n**", 1)[0])
        for phrase in ("ET + HS round", "_ensure_ppr_round", "Goat Pox round comes on 1 November"):
            assert phrase not in current, (block.split("\n", 1)[0], phrase)
    retention = squash((DOCS / "data-retention.md").read_text(encoding="utf-8"))
    assert "These rounds add 9 duties per farm per year: 9 calendar rounds." in retention
    for key in FIRST_ROUND_KEYS.values():
        assert f"`{key}`" in retention, key
        assert key in CADENCE_HERD_ROUND_KEYS


# ---------------------------------------------------------------------------
# HV-R1-14 (verification round 1): a skip keeps a person's decision
# ---------------------------------------------------------------------------
def test_the_pages_say_a_skip_keeps_a_persons_decision() -> None:
    """The field guide, the retention page and the sign-off page state the
    first rounds' hold (health_rounds.first_round_hold_clause): a skip puts a
    first round off, a goat added by hand too, but never a goat a person left
    out as 'Not eligible' or 'No dose owed', whom the 15 December round or an
    open round the owner adds her to by hand asks again. A possible pregnancy
    and a wrong age go to their own records, and 'No dose owed' is never for
    an undocumented dose. No page or code file states the old rule (the goats
    an earlier first round listed, or not skipped, never asked again).
    Verification round 2: the remedies are the app's own (an open first round,
    or the vet's dose on her own record), as
    test_the_pages_name_only_remedies_the_app_has pins."""
    guide = GUIDE.read_text(encoding="utf-8")
    owed = squash(section(guide, "## Working an Owed doses list"))
    flat = squash(guide)
    for sentence in (
        # (a) P2 step 3.
        "A list that takes her in later asks, or owes, its own dose again; a farm's first PPR "
        "and goat pox rounds do not take her in again (the 15 December round does, and so does "
        "an open round the owner adds her to by hand).",
        'A doe that may be in kid is not "Not eligible": have her pregnancy recorded (from an '
        "estimated service date), so the app leaves her out and owes her doses after kidding.",
        'If she was already left out as "Not eligible", record her pregnancy. Then, if a first '
        "round of that vaccine is open and does not list her, add her to it by hand: it judges "
        "her as a doe in kid, leaving her out of a dose she may not have now and owing it from "
        "kidding + 14.",
        "A goat younger than her record says: correct her birth date, so the kids' rounds ask "
        "her at the right age.",
        '"No dose owed" is never for a dose with no card, camp slip or Bharat Pashudhan record: '
        "give the dose, or record the documented dose with its real date so the rounds credit "
        "it.",
        # (b) P2 step 4: the pinned sentence, then what a skip keeps.
        "Skipping a farm's first PPR or goat pox round (before its first 15 December round) "
        "puts it off: the next 1st or 15th lists its goats again. That is the 15th in "
        "February, June, August and October, and the 15 December round for a round skipped "
        "on 15 November; a goat added to it by hand is put off with it.",
        'A goat a person left out as "Not eligible" or "No dose owed", on it or on another '
        "list, stays off the later first rounds, and the 15 December round asks her again.",
    ):
        assert sentence in owed, sentence
    for sentence in (
        # (c) the 'Leaving a goat out of a round' bullet.
        'A doe that may be in kid, or a goat younger than her record says, is not "Not '
        'eligible": record her pregnancy or correct her birth date instead (the same step 3).',
        # (d) the gap report's next herd round.
        "round for an animal the first rounds hold: her latest first-round listing is on a "
        'round nobody skipped, or a "Not eligible" or "No dose owed" about her dose stands '
        "with no list taking her in since; no later first round lists her), often months away.",
        # (e) go-live step 7.
        'A skipped first round comes back at the next 1st or 15th, without the goats a "Not '
        'eligible" or "No dose owed" left out: the 15 December round asks them again.',
    ):
        assert sentence in flat, sentence
    retention = squash((DOCS / "data-retention.md").read_text(encoding="utf-8"))
    for sentence in (
        # (f) the series table, (g) the horizon's key list.
        "the session's first round (any status), the goats its earlier first rounds hold (her "
        'latest first-round listing, on a round nobody skipped) and the "Not eligible" and "No '
        'dose owed" decisions about them on any vaccine list, with the lists that took them in '
        "since",
        "the record of which goats they listed and of the decisions recorded on them, so no "
        "later first round asks again a goat they hold",
    ):
        assert sentence in retention, sentence
    signoff_text = SIGNOFF.read_text(encoding="utf-8")
    signoff = squash(signoff_text)
    for sentence in (
        # (h) the intro, (i) the paragraph after the checked gates table.
        "for the goats the first rounds do not hold (her latest first-round listing is on a "
        'round nobody skipped, or a person\'s "Not eligible" or "No dose owed" about her dose '
        "still stands) and the reach rule does not cover",
        "list the goats the first rounds do not hold (a skipped one puts its goats off to the "
        'next session, but never a goat a person left out as "Not eligible" or "No dose owed"), '
        "and never once",
    ):
        assert sentence in signoff, sentence
    # (j) Q17's current behaviour.
    q17 = squash(decision(signoff_text, "Q17"))
    assert "The PPR round comes once a year on 15 December" in q17
    assert (
        "each listing the goats the first rounds do not hold (a skipped one puts its goats off "
        'to the next session, but never a goat a person left out as "Not eligible" or "No dose '
        'owed").'
    ) in q17
    banned = (
        "no earlier first round listed",
        "no first round has listed",
        "earlier first rounds not skipped list",
        "not skipped lists the animal",
        "for an animal an earlier first round lists",
    )
    backend = REPO / "backend"
    pages = {
        "docs/field-workflows.md": flat,
        "docs/data-retention.md": retention,
        "docs/clinical-signoff.md": signoff,
        **{
            path: squash((backend / path).read_text(encoding="utf-8"))
            for path in (
                "app/services/herd_series.py",
                "app/services/cadence.py",
                "app/services/health_rounds.py",
                "scripts/report_vaccination_gaps.py",
            )
        },
    }
    for name, text in pages.items():
        for phrase in banned:
            assert phrase not in text, (name, phrase)


# ---------------------------------------------------------------------------
# HV-R2-02 (verification round 2): only remedies the app has
# ---------------------------------------------------------------------------
def test_the_pages_name_only_remedies_the_app_has() -> None:
    """A goat a person's 'Not eligible' or 'No dose owed' holds off a farm's
    first rounds is asked again by the 15 December round. Sooner, the pages
    offer only what the app does: the owner's add by hand to an OPEN first
    round (no first round comes for a held goat alone:
    round_cohort_has_uncredited_member), or the vet's dose on her own record,
    given only when that record's vaccine form names no reason the app leaves
    her out (POST /api/health/events/vaccine-deferral-check, the form's
    health.form.vaccineDeferralWarning; the record route refuses such a dose
    with 409 VACCINE_DEFERRED). Nobody can make a vaccine round: a manual duty
    is FEED, CLEANING or OTHER only (api/tasks.MANUAL_TASK_CATEGORIES), and an
    OTHER duty is no vaccine list. So no page tells the owner to declare a PPR
    or goat pox round, or to wait for 'the next first round' or 'a later
    list'. HV-R2-01 (test_herd_vaccines_01_skip_decisions.py) runs the
    remedy."""
    from app.api.tasks import MANUAL_TASK_CATEGORIES

    # What the pages state about the app (a release that changes it must
    # change these pages too).
    assert "VACCINE" not in MANUAL_TASK_CATEGORIES
    warning = catalog(EN)["health.form.vaccineDeferralWarning"]
    assert warning.startswith("The app leaves this goat out of this vaccine today: "), warning
    quoted = warning.split(":", 1)[0]
    guide = GUIDE.read_text(encoding="utf-8")
    owed = squash(section(guide, "## Working an Owed doses list"))
    flat = squash(guide)
    for sentence in (
        # P2 step 3: the doe already left out as 'Not eligible'.
        "When none is open, nothing in the app owes her that dose (no first round comes for "
        "her alone, and no vaccine round can be made by hand): the vet gives it on her own "
        "record when its form allows, usually from 14 days after she kids.",
        f'Open the vaccine form on her record before the dose; if it says "{quoted}", do not '
        "give it (the form names the reason, such as a new pregnancy, and when her dose is "
        "owed).",
        "The next whole-herd round of that vaccine (for PPR and goat pox, the 15 December "
        "round) asks her for any dose she still lacks.",
        # P2 step 4: after a skip.
        "To dose her sooner, add her by hand to an open first round of that vaccine (it then "
        "asks her, and skipping it puts her off in turn); when none is open, the vet gives the "
        "dose on her own record, as in step 3.",
    ):
        assert sentence in owed, sentence
    for sentence in (
        # The gap report's line for a held doe whose pregnancy is now recorded.
        'A doe held by a "Not eligible" because she might be in kid, whose pregnancy is now '
        "recorded: ask the vet, then do as [Working an Owed doses "
        "list](#working-an-owed-doses-list) step 3 says (add her by hand to an open first "
        "round of that vaccine; when none is open, the vet gives the dose on her own record "
        "when its form allows, usually from 14 days after she kids).",
        # Go-live step 7.
        "To dose one sooner, add her by hand to an open first round of that vaccine; when none "
        "is open, the vet gives the dose on her own record, after checking its form ([Working "
        "an Owed doses list](#working-an-owed-doses-list) step 3).",
    ):
        assert sentence in flat, sentence
    banned = (
        "declare a ppr or goat pox round",
        "a round the farm declares or",
        "to the next first round",
        "a later list",
    )
    pages = {
        "docs/field-workflows.md": flat,
        "docs/data-retention.md": squash((DOCS / "data-retention.md").read_text(encoding="utf-8")),
        "docs/clinical-signoff.md": squash(SIGNOFF.read_text(encoding="utf-8")),
    }
    for name, text in pages.items():
        for phrase in banned:
            assert phrase not in text.lower(), (name, phrase)
    # The skip dialog's line says the same (the catalog, both languages).
    skip_en = catalog(EN)["tasks.skip.firstRoundHint"]
    assert (
        "To dose her sooner, add her by hand to an open first round, or have the vet give the "
        "dose on her own record."
    ) in skip_en
    assert "later list" not in skip_en and "declare" not in skip_en.lower()
    skip_te = catalog(TE)["tasks.skip.firstRoundHint"]
    assert "తెరిచి ఉన్న మొదటి రౌండ్‌లో" in skip_te and "ఆమె సొంత నమోదులో" in skip_te
    assert "తర్వాతి లిస్టులో" not in skip_te


# ---------------------------------------------------------------------------
# HV-B28: the mutation harness and the domain spec
# ---------------------------------------------------------------------------
def test_the_mutation_harness_names_the_new_symbols_and_the_day_15_mutant() -> None:
    import sys

    sys.path.insert(0, str(REPO / "backend"))
    from mutation import staged_contracts

    keys = set(staged_contracts.FUNCTION_ORACLES)
    assert ("app/services/cadence.py", "_ensure_ppr_round") not in keys
    for name in (
        "_ensure_first_rounds",
        "first_round_session",
        "next_first_round_day",
        "series_calendar_rounds",
        "calendar_round_day",
        "calendar_round_args",
    ):
        assert ("app/services/cadence.py", name) in keys, name
    assert ("app/services/health_rounds.py", "round_cohort_has_uncredited_member") in keys
    # Verification round 1: the first rounds' hold and the one waiver test.
    for name in (
        "_waiver_conditions",
        "standing_decision_clause",
        "_first_round_listing",
        "first_round_hold_clause",
        "first_round_clause",
    ):
        assert ("app/services/health_rounds.py", name) in keys, name
    assert ("app/services/health.py", "herd_programme_round_programme") in keys
    for name in ("WHOLE_HERD_SERIES", "FIRST_ROUND_KEYS"):
        assert ("app/services/herd_series.py", name) in staged_contracts.ASSIGNMENT_ORACLES, name
    specs = json.loads((REPO / "backend" / "mutation" / "domain_specs.json").read_text())
    cadence = (REPO / "backend" / "app" / "services" / "cadence.py").read_text(encoding="utf-8")
    (day,) = [
        spec
        for spec in specs
        if spec["domain"] == 19
        and spec["file"] == "app/services/cadence.py"
        and "_latest_occurrence" in spec["detail"]
    ]
    assert cadence.count(day["original"]) == 1
    assert "add_months(latest_due, 12)" not in cadence
    for test in day["tests"]:
        path, _, name = test.partition("::")
        assert f"def {name.split('[', 1)[0]}(" in (REPO / "backend" / path).read_text(), test
