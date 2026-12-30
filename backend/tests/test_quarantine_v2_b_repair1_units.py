"""quarantine-v2 round B, repair 1: the pure rules (no database).

* RB-43: the brucellosis case replay's truth table (services/brucellosis_case).
* RB-44: which drenches move a goat's worm-count floor (count_moving).
* RB-45 (pure half): the treatment evidence's per-goat judgement.
* RB-30, RB-70: the planner gate of a stored possible-pregnancy row (IR12).
* The count story's pure core (services/quarantine_counts.build_story).
"""

from __future__ import annotations

from datetime import date, timedelta

from app.models import Animal, Task
from app.services.brucellosis_case import (
    CaseEvidence,
    Serology,
    judge_serum,
    next_ask,
    replay,
)
from app.services.quarantine_counts import StoryDrench, StorySample, build_story
from app.services.quarantine_plan import GoatPlanFacts, RowFacts, _rejudged
from app.services.quarantine_steps import _DrenchDose, count_moving
from app.services.quarantine_treatments import (
    NEED_INJECTION,
    NEED_ORGANISM,
    NEED_REPEAT_GAP,
    NEED_ROUTE_UNKNOWN,
    TREATMENT_EVIDENCE,
    Dose,
    _judge_goat,
)
from app.services.vaccine_deferrals import DeferralFacts

D0 = date(2027, 3, 1)


def day(number: int) -> date:
    return D0 + timedelta(days=number - 1)


def rbpt(sample: int, on: int, outcome: str) -> Serology:
    return judge_serum(sample, day(on), [("RBPT", outcome, sample * 10)])


def ielisa(sample: int, on: int, outcome: str, *, rbpt_outcome: str | None = None) -> Serology:
    results = [("IELISA", outcome, sample * 10 + 1)]
    if rbpt_outcome is not None:
        results.append(("RBPT", rbpt_outcome, sample * 10))
    return judge_serum(sample, day(on), results)


def states(evidence: CaseEvidence) -> list[tuple[str, date]]:
    return [(episode.status, episode.start) for episode in replay(evidence)]


# ---------------------------------------------------------------------------
# RB-43: the case replay truth table
# ---------------------------------------------------------------------------
def test_rb43_no_trigger_no_episode() -> None:
    """1. Negatives with no trigger: no case (a stored row would be voided)."""
    assert replay(CaseEvidence(serologies=(rbpt(1, 30, "NEGATIVE"),))) == []


def test_rb43_suspect_closes_on_two_negatives_30_days_apart_the_later_confirmed() -> None:
    """2. A swollen testicle on day 1: RBPT negative on day 1 and a confirmed
    negative 30 days later close it; 29 days later it stays open."""
    closed = CaseEvidence(
        findings=((day(1), 5),),
        serologies=(rbpt(1, 1, "NEGATIVE"), ielisa(2, 31, "NEGATIVE", rbpt_outcome="NEGATIVE")),
    )
    assert states(closed) == [("NEGATIVE", day(1))]
    still = CaseEvidence(
        findings=((day(1), 5),),
        serologies=(rbpt(1, 1, "NEGATIVE"), ielisa(2, 30, "NEGATIVE", rbpt_outcome="NEGATIVE")),
    )
    assert states(still) == [("OPEN", day(1))]


def test_rb43_suspect_two_rbpt_only_negatives_stay_open_and_ask_a_confirmation() -> None:
    """3. R43 read strictly: two RBPT-only negatives 30 days apart do not
    close a suspected case; it asks the iELISA or CFT."""
    evidence = CaseEvidence(
        findings=((day(1), 5),),
        serologies=(rbpt(1, 1, "NEGATIVE"), rbpt(2, 31, "NEGATIVE")),
    )
    (episode,) = replay(evidence)
    assert episode.is_open and not episode.reactor
    ask = next_ask(episode, day(31))
    assert ask is not None and ask.key == "quarantine_brucellosis_confirm"


def test_rb43_reactor_needs_confirmations_not_rbpts() -> None:
    """4. A reactor with two later RBPT negatives stays open; 5. two
    confirmed negatives 30+ days apart after the trigger close it."""
    four = CaseEvidence(
        serologies=(rbpt(1, 30, "POSITIVE"), rbpt(2, 31, "NEGATIVE"), rbpt(3, 61, "NEGATIVE"))
    )
    assert states(four) == [("OPEN", day(30))]
    five = CaseEvidence(
        serologies=(
            rbpt(1, 30, "POSITIVE"),
            ielisa(2, 31, "NEGATIVE"),
            ielisa(3, 61, "NEGATIVE"),
        )
    )
    assert states(five) == [("NEGATIVE", day(30))]


def test_rb43_a_confirmed_negative_before_the_anchor_does_not_count() -> None:
    """6. A confirmed negative before the first reactor trigger is no part
    of the pair."""
    evidence = CaseEvidence(
        serologies=(
            ielisa(1, 1, "NEGATIVE"),
            rbpt(2, 30, "POSITIVE"),
            ielisa(3, 31, "NEGATIVE"),
        )
    )
    (episode,) = replay(evidence)
    assert episode.is_open
    ask = next_ask(episode, day(31))
    assert ask is not None and ask.key == "quarantine_brucellosis_reconfirm"
    assert ask.not_before == day(61)


def test_rb43_a_positive_confirmation_closes_positive() -> None:
    """7. iELISA positive: POSITIVE (the bar, the DVO report)."""
    evidence = CaseEvidence(serologies=(rbpt(1, 30, "POSITIVE"), ielisa(2, 30, "POSITIVE")))
    assert states(evidence) == [("POSITIVE", day(30))]


def test_rb43_an_inconclusive_rbpt_is_a_reactor() -> None:
    """8. INCONCLUSIVE RBPT counts as a reactor (the conservative reading)."""
    (episode,) = replay(CaseEvidence(serologies=(rbpt(1, 30, "INCONCLUSIVE"),)))
    assert episode.reactor and episode.is_open


def test_rb43_an_inconclusive_confirmation_restarts_the_pair() -> None:
    """9. iELISA negative day 31, inconclusive day 45, negative day 61: the
    pair counts only after the inconclusive (RECONFIRM due day 91)."""
    evidence = CaseEvidence(
        serologies=(
            rbpt(1, 30, "POSITIVE"),
            ielisa(2, 31, "NEGATIVE"),
            ielisa(3, 45, "INCONCLUSIVE"),
            ielisa(4, 61, "NEGATIVE"),
        )
    )
    (episode,) = replay(evidence)
    assert episode.is_open
    ask = next_ask(episode, day(61))
    assert ask is not None and ask.key == "quarantine_brucellosis_reconfirm"
    assert ask.due == day(91)


def test_rb43_a_later_reactor_rbpt_never_restarts_the_count() -> None:
    """10. A later positive RBPT inside the episode keeps the first anchor."""
    evidence = CaseEvidence(
        serologies=(
            rbpt(1, 30, "POSITIVE"),
            ielisa(2, 31, "NEGATIVE"),
            ielisa(3, 50, "NEGATIVE", rbpt_outcome="POSITIVE"),
            ielisa(4, 61, "NEGATIVE"),
        )
    )
    assert states(evidence) == [("NEGATIVE", day(30))]


def test_rb43_a_known_false_positive_closes_on_one_confirmed_negative() -> None:
    """11. A reactor RBPT after a reactor case closed NEGATIVE: one confirmed
    negative closes the new case (the same serum's iELISA too)."""
    evidence = CaseEvidence(
        serologies=(
            rbpt(1, 30, "POSITIVE"),
            ielisa(2, 31, "NEGATIVE"),
            ielisa(3, 61, "NEGATIVE"),
            ielisa(4, 75, "NEGATIVE", rbpt_outcome="POSITIVE"),
        )
    )
    assert states(evidence) == [("NEGATIVE", day(30)), ("NEGATIVE", day(75))]
    later = CaseEvidence(
        serologies=(
            rbpt(1, 30, "POSITIVE"),
            ielisa(2, 31, "NEGATIVE"),
            ielisa(3, 61, "NEGATIVE"),
            rbpt(4, 75, "POSITIVE"),
        )
    )
    *_closed, second = replay(later)
    assert second.is_open and second.post_false_positive
    ask = next_ask(second, day(75))
    assert ask is not None and ask.key == "quarantine_brucellosis_confirm"


def test_rb43_a_departure_while_open_closes_left_herd() -> None:
    """12. She leaves while the case is open: LEFT_HERD at the exit day."""
    evidence = CaseEvidence(findings=((day(1), 5),), departed_on=day(10))
    (episode,) = replay(evidence)
    assert episode.status == "LEFT_HERD" and episode.closed_on == day(10)
    assert episode.open_at_departure


# ---------------------------------------------------------------------------
# RB-44: count-moving drenches
# ---------------------------------------------------------------------------
def _dose(*given: str) -> _DrenchDose:
    return _DrenchDose(day(4), 1, frozenset(given), frozenset(), None, None)


def test_rb44_fluke_only_drenches_never_move_the_count_floor() -> None:
    assert not count_moving(_dose("triclabendazole"))
    assert not count_moving(_dose("oxyclozanide"))
    assert count_moving(_dose())
    assert count_moving(_dose("ivermectin"))
    assert count_moving(_dose("fenbendazole", "levamisole", "ivermectin", "oxyclozanide"))
    assert count_moving(_dose("closantel"))


# ---------------------------------------------------------------------------
# The count story's pure core (IR6)
# ---------------------------------------------------------------------------
def _sample(sample_id: int, on: int, result: str | None) -> StorySample:
    return StorySample(sample_id, day(on), None, False, result, sample_id, day(on))


def test_the_count_story_reads_her_own_redrench_dose() -> None:
    """IR6: a goat drenched late (day 12, her first) and never re-drenched:
    her first count after the group's re-drench day is a failing count, not
    an after-re-drench count; a goat re-drenched on day 25 is meat only only
    by a count 14+ days after her own re-drench."""
    story = build_story(
        {
            1: [StoryDrench(day(4), 1, True, True), StoryDrench(day(25), 2, True, True)],
            2: [StoryDrench(day(12), 3, True, True)],
        },
        {
            1: [_sample(10, 18, "POSITIVE"), _sample(11, 39, "POSITIVE")],
            2: [_sample(20, 26, "POSITIVE")],
        },
    )
    assert story.trigger == day(19)
    assert story.redrench_dose == {1: day(25)}
    assert story.eggs_after_redrench(1) is not None
    assert story.eggs_after_redrench(2) is None
    assert [sample.sample_id for sample in story.failing_counts(2)] == [20]
    floor = story.goats[1].floor_on(day(30))
    assert floor == day(39)


# ---------------------------------------------------------------------------
# RB-45 (pure half): the treatment evidence's judgement
# ---------------------------------------------------------------------------
def _task(key: str, **args: object) -> Task:
    return Task(id=1, farm_id=1, title="t", due_date=day(16), title_key=key, title_args=dict(args))


def _goat() -> Animal:
    return Animal(id=7, farm_id=1, tag_number="G-7", sex="F")


def _treated(on: int, *substances: str, route: str | None = "INJECTION") -> Dose:
    return Dose(on, 7, day(on), frozenset(substances), route)


def test_rb45_the_repeat_counts_from_the_dose_it_repeats() -> None:
    """A skin repeat after a day-2 first round: a day-5 re-treatment is no
    repeat; the earliest qualifying day is day 16."""
    task = _task(
        "quarantine_skin_repeat", treat_from=day(1).isoformat(), treated_after=day(2).isoformat()
    )
    evidence = TREATMENT_EVIDENCE["quarantine_skin_repeat"]
    found, need = _judge_goat(
        task, evidence, _goat(), [_treated(2, "deltamethrin"), _treated(5, "deltamethrin")]
    )
    assert found is None and need is not None
    assert (need.need, need.earliest) == (NEED_REPEAT_GAP, day(16))
    found, need = _judge_goat(
        task,
        evidence,
        _goat(),
        [_treated(2, "deltamethrin"), _treated(5, "deltamethrin"), _treated(16, "deltamethrin")],
    )
    assert found == day(16) and need is None


def test_rb45_mange_needs_an_injection_and_a_route() -> None:
    task = _task("quarantine_mange_treatment", treat_from=day(2).isoformat())
    evidence = TREATMENT_EVIDENCE["quarantine_mange_treatment"]
    _found, need = _judge_goat(task, evidence, _goat(), [_treated(4, "ivermectin", route="ORAL")])
    assert need is not None and need.need == NEED_INJECTION
    _found, need = _judge_goat(task, evidence, _goat(), [_treated(4, "ivermectin", route=None)])
    assert need is not None and need.need == NEED_ROUTE_UNKNOWN
    found, need = _judge_goat(task, evidence, _goat(), [_treated(2, "ivermectin")])
    assert found == day(2) and need is None
    # A late joiner (no dose of the first round): from treat_from.
    found, _need = _judge_goat(task, evidence, _goat(), [_treated(9, "ivermectin")])
    assert found == day(9)


def test_rb45_tick_fever_evidence_follows_the_organism() -> None:
    evidence = TREATMENT_EVIDENCE["quarantine_tick_fever_treatment"]
    named = _task(
        "quarantine_tick_fever_treatment", treat_from=day(1).isoformat(), organism="THEILERIA"
    )
    _found, need = _judge_goat(named, evidence, _goat(), [_treated(2, "oxytetracycline")])
    assert need is not None and need.need == NEED_ORGANISM
    found, _need = _judge_goat(named, evidence, _goat(), [_treated(2, "buparvaquone")])
    assert found == day(2)
    unnamed = _task("quarantine_tick_fever_treatment", treat_from=day(1).isoformat())
    found, _need = _judge_goat(unnamed, evidence, _goat(), [_treated(2, "oxytetracycline")])
    assert found == day(2)


# ---------------------------------------------------------------------------
# RB-30, RB-70: the planner gate of a stored possible-pregnancy row (IR12)
# ---------------------------------------------------------------------------
def _plan_goat(**facts: object) -> GoatPlanFacts:
    base: dict[str, object] = {
        "animal_id": 1,
        "sex": "F",
        "dob": D0 - timedelta(days=400),
        "purchase_on": D0,
        "current_bucket": "QUARANTINE",
        "quarantine_batch_id": 1,
        "today": day(40),
    }
    base.update(facts)
    return GoatPlanFacts(animal_id=1, tag="G", facts=DeferralFacts(**base))  # type: ignore[arg-type]


def test_rb30_a_kidding_leaves_the_stored_guard_row_a_verdict() -> None:
    """RB-30: a goat pox row stored on day 11 for a possibly pregnant bought
    doe: after she kids in quarantine the row stays the guard's verdict
    (EXCUSED, owed after release); with a certifying OPEN scan, or with her
    age corrected to under 3 months at purchase, it is re-judged."""
    row = RowFacts("LIVE_VACCINE_POSSIBLE_PREGNANCY", None, day(11))
    kidded = _plan_goat(kiddings=(day(20),))
    assert not _rejudged(kidded, "Goat Pox", row)
    certified = _plan_goat(kiddings=(day(20),), certified_open_scans=(day(30),))
    assert _rejudged(certified, "Goat Pox", row)
    young = _plan_goat(dob=D0 - timedelta(days=60))
    assert _rejudged(young, "Goat Pox", row)


def test_rb70_a_late_age_correction_re_judges_the_row() -> None:
    """RB-70: her arrival check, entered on day 20, records her as 2 months
    old at purchase: the day-11 row's reason no longer held on its day."""
    row = RowFacts("LIVE_VACCINE_POSSIBLE_PREGNANCY", None, day(11))
    assert _rejudged(_plan_goat(dob=D0 - timedelta(days=61)), "Goat Pox", row)
    assert not _rejudged(_plan_goat(), "Goat Pox", row)
