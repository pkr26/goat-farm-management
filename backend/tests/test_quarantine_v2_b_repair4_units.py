"""quarantine-v2 round B, repair 4: the pure rules.

* The worm-count story (R18 (2), R35): a re-drench given on the failing
  sample's own day follows that sample and is her re-drench when she had her
  protocol drench before; a first four-drug drench that happens to fall on
  that day is neither R nor a reason to change her count's kind.
* The duty titles (R9, Q14, pa-02 (3)): every re-drench text says no
  levamisole for a filling udder and, with the oxyclozanide swap, still names
  the swap whole; both second skin treatments keep the late-pregnancy rule; and
  every step's title fits its 200 characters with its goats.
* The arrival check's late-pregnancy look: live from its day to the day that
  settles it, and never past the end of the pregnancy it saw.
* A stay in the ward meets another when they share a day.
* The unanswered pooled baseline is decided on the fluke drench's own day.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta

import pytest

from app.models import (
    MAX_TASK_TITLE_LENGTH,
    QUARANTINE_STEP_BY_KEY,
    PurchaseBatch,
    QuarantineStepKind,
    quarantine_step_spec,
)
from app.models.helpers import (
    QUARANTINE_GOAT_LIST_PHRASES,
    QUARANTINE_GOAT_LIST_VARIANT_PHRASES,
    quarantine_step_title,
)
from app.models.species import GOAT_PROFILE
from app.services.bars import WardStay
from app.services.health import protocol_phrase_of, template_names_for_task
from app.services.quarantine_counts import StoryDrench, StorySample, build_story
from app.services.quarantine_drench_chains import baseline_decided_on
from app.services.quarantine_steps import WARD_STEP_KEYS
from app.services.vaccine_deferrals import LATE_PREGNANT_LOOK_BOUND_DAYS, LatePregnantLook

BOUGHT = date(2027, 3, 1)
NO_LEVAMISOLE = "no levamisole for a doe whose udder is filling"
SPOT_ONLY = "(late-pregnant does: spot treatment only)"


def day(number: int) -> date:
    return BOUGHT + timedelta(days=number - 1)


def _drench(on: int, *, redrench_like: bool = True, moving: bool = True) -> StoryDrench:
    return StoryDrench(day(on), on, moving, redrench_like)


def _sample(on: int, result: str | None, *, sample_id: int | None = None) -> StorySample:
    return StorySample(sample_id or on, day(on), None, False, result, 100 + on, day(on))


# ---------------------------------------------------------------------------
# R18 (2), R35: a re-drench on the failing sample's own day
# ---------------------------------------------------------------------------
def test_a_re_drench_on_the_failing_samples_day_is_hers_and_follows_it() -> None:
    """Drenched on day 4, eggs on a count sampled and read on day 25, the four
    drugs again that day: R is day 25, the count is answered, and her next
    count (day 39) is the one after the re-drench."""
    story = build_story(
        {1: [_drench(4), _drench(25)]}, {1: [_sample(25, "POSITIVE"), _sample(39, "POSITIVE")]}
    )
    assert story.trigger == day(26)
    assert story.redrench_dose == {1: day(25)}
    assert story.goats[1].follows(day(25))
    assert not story.goats[1].follows(day(26))
    eggs = story.eggs_after_redrench(1)
    assert eggs is not None and eggs.on == day(39)
    assert [sample.on for sample in story.failing_counts(1)] == [day(25)]


def test_a_first_four_drug_drench_on_that_day_is_no_re_drench() -> None:
    """Goat 2 refused every drench until the day goat 1's failing count was
    sampled (day 18): her first four drugs are her protocol drench, not a
    re-drench, so her count 14 days later is an ordinary one: eggs there are a
    failing count, never the meat-only bar."""
    story = build_story(
        {1: [_drench(4)], 2: [_drench(18)]},
        {1: [_sample(18, "POSITIVE")], 2: [_sample(32, "POSITIVE", sample_id=2)]},
    )
    assert story.redrench_dose == {}
    assert story.eggs_after_redrench(2) is None
    assert [sample.on for sample in story.failing_counts(2)] == [day(32)]


def test_a_single_drug_on_that_day_is_no_re_drench_either() -> None:
    """A lone fenbendazole dose given outside the batch's steps on the sample's
    day moves her count floor but answers nothing."""
    story = build_story(
        {1: [_drench(4), _drench(25, redrench_like=False)]}, {1: [_sample(25, "POSITIVE")]}
    )
    assert story.redrench_dose == {}
    assert not story.goats[1].follows(day(25))
    assert story.goats[1].valid(story.goats[1].samples[0])


@pytest.mark.parametrize(
    ("earlier", "expected"),
    [
        # Her own protocol drench before: a same-day dose is her re-drench.
        ([_drench(4)], day(18)),
        # A single-drug drench only: the same-day four drugs are her first.
        ([_drench(4, redrench_like=False)], None),
        # No drench before at all.
        ([], None),
    ],
)
def test_the_same_day_dose_needs_her_protocol_drench_before_it(
    earlier: Sequence[StoryDrench], expected: date | None
) -> None:
    story = build_story(
        {1: [_drench(4)], 2: [*earlier, _drench(18)]}, {1: [_sample(18, "POSITIVE")]}
    )
    assert story.redrench_dose.get(2) == expected


def test_a_dose_after_the_sample_keeps_the_older_rule() -> None:
    """RB-05, narrowed by repair 5 (W9): a single wormer on day 4 is no
    quarantine drench, so her four drugs of day 19 are her first and no
    re-drench (any count-moving drench before them used to be enough)."""
    story = build_story(
        {1: [_drench(4)], 2: [_drench(4, redrench_like=False), _drench(19)]},
        {1: [_sample(18, "POSITIVE")]},
    )
    assert story.redrench_dose == {}


# ---------------------------------------------------------------------------
# The duty titles
# ---------------------------------------------------------------------------
_CLAUSES: tuple[tuple[str, dict[str, object]], ...] = (
    ("quarantine_redrench", {}),
    ("quarantine_redrench", {"oxyclozanide": True}),
    ("quarantine_drench_catch_up", {}),
    ("quarantine_drench_catch_up", {"redrench": True}),
    ("quarantine_drench_catch_up", {"redrench": True, "oxyclozanide": True}),
    ("quarantine_drench_catch_up", {"fluke": True}),
    ("quarantine_fluke_drench", {}),
    ("quarantine_fluke_drench", {"baseline_missed": True}),
    ("quarantine_brucellosis_rbpt", {"confirm": True}),
    ("quarantine_skin_treatment", {}),
    ("quarantine_skin_repeat", {}),
    ("quarantine_skin_repeat_late", {}),
)


def _batch(batch_id: int) -> PurchaseBatch:
    return PurchaseBatch(id=batch_id, farm_id=1, date=BOUGHT, sex="F", count=2)


@pytest.mark.parametrize(("key", "args"), _CLAUSES)
def test_every_drench_and_skin_title_fits_with_its_goats(key: str, args: dict[str, object]) -> None:
    """No clause is ever cut mid-word: the whole phrase is in the title of a
    batch with a five-digit number, and a goat-list step still names or counts
    its goats."""
    step = QUARANTINE_STEP_BY_KEY[key]
    goats = [(number, f"B12345-{number:02d}") for number in range(1, 9)]
    listed = step.kind == QuarantineStepKind.GOAT_LIST
    spec = quarantine_step_spec(
        _batch(12345), key, day(18), animals=goats if listed else (), extra=args
    )
    phrase = quarantine_step_title(step, args)
    assert spec["title"].startswith(f"[Batch #12345] {phrase}")
    assert len(spec["title"]) <= MAX_TASK_TITLE_LENGTH
    if listed:
        assert "more" in spec["title"] or "B12345-08" in spec["title"]


def test_every_re_drench_text_names_the_levamisole_rule_and_the_swap() -> None:
    catch_up = QUARANTINE_STEP_BY_KEY["quarantine_drench_catch_up"]
    group = QUARANTINE_STEP_BY_KEY["quarantine_redrench"]
    plain = quarantine_step_title(catch_up, {"redrench": True})
    swapped = quarantine_step_title(catch_up, {"redrench": True, "oxyclozanide": True})
    for title in (plain, swapped):
        assert NO_LEVAMISOLE in title, title
    whole = quarantine_step_title(group, {"oxyclozanide": True})
    for title in (swapped, whole):
        assert "oxyclozanide 15 mg/kg in place of closantel, not both" in title, title
    assert "amphistome eggs were found" in whole


def test_the_two_second_skin_treatments_spare_a_late_pregnant_doe() -> None:
    """pa-02 (3): the repeat falls 14 days later in her pregnancy."""
    for key in (
        "quarantine_skin_treatment",
        "quarantine_skin_repeat",
        "quarantine_skin_repeat_late",
    ):
        assert SPOT_ONLY in QUARANTINE_STEP_BY_KEY[key].title, key


def test_a_tag_naming_a_disease_never_decides_a_variants_programme() -> None:
    """The goat lists' phrases are fixed phrases (services/health
    protocol_phrase_of): none is a prefix of another, and a goat tagged
    'PPR-01' on any of them changes nothing."""
    phrases = [*QUARANTINE_GOAT_LIST_PHRASES, *QUARANTINE_GOAT_LIST_VARIANT_PHRASES]
    assert len(set(phrases)) == len(phrases)
    for phrase in phrases:
        assert not [other for other in phrases if other != phrase and other.startswith(phrase)]
        assert protocol_phrase_of(f"[Batch #7] {phrase}: PPR-01") == phrase
    for args in ({"redrench": True}, {"redrench": True, "oxyclozanide": True}):
        title = quarantine_step_title(QUARANTINE_STEP_BY_KEY["quarantine_drench_catch_up"], args)
        assert template_names_for_task(f"[Batch #7] {title}: PPR-01", "DEWORMING") == ("Deworming",)


# ---------------------------------------------------------------------------
# The arrival check's late-pregnancy look, the ward stays, the baseline's day
# ---------------------------------------------------------------------------
def test_the_look_is_live_until_it_is_settled_or_the_pregnancy_must_be_over() -> None:
    look = LatePregnantLook(day(1))
    assert not look.live_on(day(1) - timedelta(days=1))
    assert look.live_on(day(1))
    last = day(1) + timedelta(days=LATE_PREGNANT_LOOK_BOUND_DAYS)
    assert look.live_on(last)
    assert not look.live_on(last + timedelta(days=1))
    # A doe at day 100 or later: the longest pregnancy (200 days) and the 13
    # quiet days after it end within that bound.
    assert (
        GOAT_PROFILE.max_gestation_days - GOAT_PROFILE.pregnancy_late_day
    ) <= LATE_PREGNANT_LOOK_BOUND_DAYS
    settled = LatePregnantLook(day(1), day(30))
    assert settled.live_on(day(29))
    assert not settled.live_on(day(30))


@pytest.mark.parametrize(
    ("first", "second", "meets"),
    [
        ((1, None), (30, None), True),
        ((1, 20), (20, None), True),  # the day one leaves, the other is there
        ((1, 20), (21, None), False),
        ((21, None), (1, 20), False),
        ((5, 6), (1, 30), True),
    ],
)
def test_two_ward_stays_meet_when_they_share_a_day(
    first: tuple[int, int | None], second: tuple[int, int | None], meets: bool
) -> None:
    def stay(span: tuple[int, int | None]) -> WardStay:
        return WardStay(day(span[0]), day(span[1]) if span[1] is not None else None)

    assert stay(first).meets(stay(second)) is meets
    assert stay(second).meets(stay(first)) is meets


def test_the_unanswered_baseline_is_decided_on_the_fluke_drenchs_day() -> None:
    """Drenched on day 4: day 18; drenched late, on day 9: day 23."""
    assert baseline_decided_on(day(4)) == day(18)
    assert baseline_decided_on(day(9)) == day(23)


def test_the_shed_wide_steps_are_the_skin_treatment_and_its_repeat() -> None:
    assert frozenset({"quarantine_skin_treatment", "quarantine_skin_repeat"}) == WARD_STEP_KEYS
