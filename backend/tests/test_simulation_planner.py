"""Planner tests: feasibility, gap closing, risk scoring, and the API surface."""

import random
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.simulation.assumptions import (
    HerdEventAssumptions,
    ParityMultipliers,
    SimulationAssumptions,
)
from app.simulation.backward_planner import month_label
from app.simulation.defaults import PRESET_FACTORIES, get_preset
from app.simulation.engine import _run_core
from app.simulation.market import bakrid_festival_months
from app.simulation.montecarlo import _apply_annual_price_variation
from app.simulation.planner import (
    SaleTarget,
    build_plan_report,
    close_gaps,
    evaluate_plan,
    plan_probabilities,
)
from app.simulation.shocks import MonthlyShockPath


def base_assumptions(**overrides: object) -> SimulationAssumptions:
    a = SimulationAssumptions()
    a.herd.max_breeding_does = 150
    for key, value in overrides.items():
        setattr(a, key, value)
    return a


def test_bakrid_months_from_default_start() -> None:
    # Default start 2026-08: Bakrid 2027-05-17 is simulation month 10, and the
    # table's dates drift ~10.5 days earlier per year through the horizon.
    months = bakrid_festival_months("2026-08", 120)
    assert months[0] == 10
    assert months == sorted(set(months))
    assert all(1 <= m <= 120 for m in months)


def test_bakrid_months_respect_horizon_and_unknown_years() -> None:
    assert bakrid_festival_months("2026-08", 9) == []  # first Bakrid is month 10
    assert bakrid_festival_months("2026-08", 10) == [10]
    # Far-future starts have no embedded calendar: no festival, no guess.
    assert bakrid_festival_months("2200-01", 120) == []


def test_seasonality_defaults_average_exactly_one() -> None:
    a = SimulationAssumptions()
    mults = a.sales.monthly_meat_price_multipliers
    assert sum(mults) / 12.0 == pytest.approx(1.0, abs=1e-12)
    # Monsoon trough, winter peak: the documented Indian market shape.
    assert min(mults[5:9]) < 1.0 < max(mults[10:12]) + max(mults[0:2])


def test_festival_months_beyond_horizon_are_pruned_not_rejected() -> None:
    # Loading defaults (festivals pre-filled for 120 months) and shrinking the
    # horizon must stay a valid document — a festival past the horizon simply
    # is not part of that plan. Validation runs at parse time, so this checks
    # the model_validate path the API actually uses.
    document = SimulationAssumptions().model_dump(mode="json")
    document["sales"]["festival_sale_months"] = [10, 22, 33]
    document["meta"]["horizon_months"] = 24
    a = SimulationAssumptions.model_validate(document)
    assert a.sales.festival_sale_months == [10, 22]
    document["sales"]["festival_sale_months"] = [10, 10]
    with pytest.raises(Exception, match="duplicates"):
        SimulationAssumptions.model_validate(document)


# ---------------------------------------------------------------------------
# Festival-month re-anchoring (P2-8, 2026-09-20 audit): auto-fill only ran
# when festival_sale_months was None, so a horizon shrink materialized a
# pruned (possibly EMPTY) list that extending the horizon never restored.
# ---------------------------------------------------------------------------


def test_festival_months_round_trip_120_24_120_restores_the_full_list() -> None:
    """Shrinking the decade plan to 24 months prunes the Bakrid list to its
    first two months; extending back to 120 must re-derive the FULL calendar,
    not carry the 2-month prefix forever."""
    full = SimulationAssumptions().sales.festival_sale_months
    assert full is not None
    assert len(full) == 10  # the default decade start covers ten Bakrids

    document = SimulationAssumptions().model_dump(mode="json")
    document["meta"]["horizon_months"] = 24
    shrunk = SimulationAssumptions.model_validate(document)
    assert shrunk.sales.festival_sale_months == full[:2]

    regrown = shrunk.model_dump(mode="json")
    regrown["meta"]["horizon_months"] = 120
    extended = SimulationAssumptions.model_validate(regrown)
    assert extended.sales.festival_sale_months == full


def test_festival_months_empty_list_re_anchors_when_the_horizon_grows() -> None:
    """The residual P2-8 bug: starting 2039-02, the first Bakrid inside a
    12-month horizon does not exist (Bakrid 2039 fell in January, 2040 in
    December — simulation month 23). Materializing [] froze that "no Bakrid
    this year" into the scenario, and extending the horizon carried it into
    the decade as "no Bakrid, ever". The empty calendar now stays None — the
    auto-fill stays live — so extending the horizon re-derives the decade's
    festival months."""
    short = SimulationAssumptions.model_validate(
        {"meta": {"start_year_month": "2039-02", "horizon_months": 12}}
    )
    # NOT []: an empty calendar is never materialized, because a stored []
    # is the user's explicit "no festival months" and must be respected.
    # The corrected calendar includes the SECOND 2039 occurrence in December.
    assert short.sales.festival_sale_months == [11]

    decade_document = short.model_dump(mode="json")
    decade_document["meta"]["horizon_months"] = 120
    decade = SimulationAssumptions.model_validate(decade_document)
    assert decade.sales.festival_sale_months == bakrid_festival_months("2039-02", 120)
    assert decade.sales.festival_sale_months  # non-empty: the auto-fill fired


def test_genuinely_festival_free_horizon_and_explicit_empty_list() -> None:
    """A horizon whose FULL Bakrid calendar is empty keeps the auto-fill
    live (None, not []) — 2039-02 + 22 months ends before the month-23
    Bakrid of 2040. An explicitly empty list, by contrast, is the user's
    "no festival months" and is respected verbatim on ANY horizon."""
    assert bakrid_festival_months("2051-02", 12) == []
    validated = SimulationAssumptions.model_validate(
        {"meta": {"start_year_month": "2051-02", "horizon_months": 12}}
    )
    assert validated.sales.festival_sale_months is None
    # Round-tripping the None keeps the auto-fill live for a later extension.
    again = SimulationAssumptions.model_validate(validated.model_dump(mode="json"))
    assert again.sales.festival_sale_months is None

    # The explicit disable is honored — including on horizons that DO contain
    # festivals; it must never be re-expanded by the re-anchor rule.
    document = SimulationAssumptions().model_dump(mode="json")
    document["sales"]["festival_sale_months"] = []
    disabled = SimulationAssumptions.model_validate(document)
    assert disabled.sales.festival_sale_months == []


def test_customized_non_prefix_festival_list_is_untouched() -> None:
    """A hand-set list that is NOT a prefix of the Bakrid chain is a
    customization, not an auto-derived calendar: re-anchoring must leave it
    exactly as the planner set it ([3] vs the chain's first month 10)."""
    document = SimulationAssumptions().model_dump(mode="json")
    document["sales"]["festival_sale_months"] = [3]
    validated = SimulationAssumptions.model_validate(document)
    assert validated.sales.festival_sale_months == [3]


# ---------------------------------------------------------------------------
# Festival-month provenance (planning-01). festival_sale_months counts months
# from meta.start_year_month, so a list worked out for one start month names
# the wrong calendar months under another. The preset fills it for its fixed
# 2026-08 start: [10, 22, 33, 45, ...] = May 2027, May 2028, Apr 2029, Apr
# 2030. The Planner moves the preset to the farm's month (2026-11 today), and
# the old prefix-of-the-current-chain rule kept that list as a "custom" one,
# so the +35% landed on Aug 2027, Aug 2028, Jul 2029, Jul 2030 (the monsoon
# trough). festival_months_anchor now records the start month an auto list
# was derived for; null marks a list the user set.
# ---------------------------------------------------------------------------

# The preset's own list: Bakrid 17 May 2027 is (2027 - 2026) * 12 + 5 - 8 + 1
# = month 10 from 2026-08, 5 May 2028 month 22, 24 Apr 2029 month 33, ...
PRESET_FESTIVAL_MONTHS = [10, 22, 33, 45, 57, 68, 80, 91, 103, 115]


def _preset_at(start: str) -> dict[str, Any]:
    """The preset as built (as GET /api/simulation/defaults serves it in
    August 2026: the endpoint starts it in the farm's current month,
    ui-bug-11), with only the start month moved, as the Planner page and the
    editor's start-month field move it."""
    document = get_preset("osmanabadi").model_dump(mode="json")
    document["meta"]["start_year_month"] = start
    return document


def test_every_preset_carries_the_start_month_its_bakrid_list_was_derived_for() -> None:
    assert bakrid_festival_months("2026-08", 120) == PRESET_FESTIVAL_MONTHS
    for breed in PRESET_FACTORIES:
        preset = get_preset(breed)
        assert preset.meta.start_year_month == "2026-08", breed
        assert preset.sales.festival_sale_months == PRESET_FESTIVAL_MONTHS, breed
        assert preset.sales.festival_months_anchor == "2026-08", breed


def test_the_preset_moved_to_november_prices_the_real_bakrid_months() -> None:
    """be-simulation-economics-1 / x-time-money-units-1: from a 2026-11 start,
    Bakrid 17 May 2027 is (2027 - 2026) * 12 + 5 - 11 + 1 = month 7, not the
    preset's month 10 (Aug 2027 under a November start)."""
    validated = SimulationAssumptions.model_validate(_preset_at("2026-11"))
    months = validated.sales.festival_sale_months
    assert months == bakrid_festival_months("2026-11", 120)
    assert months is not None and months[:4] == [7, 19, 30, 42]
    assert [month_label("2026-11", month) for month in months[:4]] == [
        "2027-05",
        "2028-05",
        "2029-04",
        "2030-04",
    ]
    assert validated.sales.festival_months_anchor == "2026-11"


def test_a_list_derived_for_one_start_month_follows_the_next_move() -> None:
    """Moving a correctly anchored 2026-11 document on to 2027-03 derives the
    list again: May 2027 is (2027 - 2027) * 12 + 5 - 3 + 1 = month 3."""
    november = SimulationAssumptions.model_validate(_preset_at("2026-11")).model_dump(mode="json")
    assert november["sales"]["festival_months_anchor"] == "2026-11"
    november["meta"]["start_year_month"] = "2027-03"
    march = SimulationAssumptions.model_validate(november)
    assert march.sales.festival_sale_months == bakrid_festival_months("2027-03", 120)
    assert march.sales.festival_sale_months is not None
    assert march.sales.festival_sale_months[:3] == [3, 15, 26]
    assert march.sales.festival_months_anchor == "2027-03"


def test_an_old_document_without_the_anchor_key_is_derived_again() -> None:
    """Stored scenarios, saved plans and pre-change clients carry no anchor.
    The 2026-08 chain under another start month came from the preset (2026-08
    is the only start month a preset ever shipped with): derive it again."""
    document = _preset_at("2026-11")
    document["sales"].pop("festival_months_anchor", None)
    assert document["sales"]["festival_sale_months"] == PRESET_FESTIVAL_MONTHS
    validated = SimulationAssumptions.model_validate(document)
    assert validated.sales.festival_sale_months == bakrid_festival_months("2026-11", 120)
    assert validated.sales.festival_months_anchor == "2026-11"
    # A keyless list that is its own start month's chain is the auto list too.
    own = _preset_at("2026-11")
    own["sales"].pop("festival_months_anchor", None)
    own["sales"]["festival_sale_months"] = bakrid_festival_months("2026-11", 24)
    assert SimulationAssumptions.model_validate(own).sales.festival_months_anchor == "2026-11"
    # A keyless list that is neither is the user's own and stays as it is.
    custom = _preset_at("2026-11")
    custom["sales"].pop("festival_months_anchor", None)
    custom["sales"]["festival_sale_months"] = [3]
    kept = SimulationAssumptions.model_validate(custom)
    assert kept.sales.festival_sale_months == [3]
    assert kept.sales.festival_months_anchor is None


def test_an_explicit_null_anchor_keeps_the_users_list() -> None:
    """null is the user's own list: kept as written under any start month,
    even a list that is a prefix of the Bakrid chain (a calendar shortened on
    purpose, which the old prefix rule re-expanded)."""
    document = _preset_at("2026-08")
    document["sales"]["festival_sale_months"] = [3]
    document["sales"]["festival_months_anchor"] = None
    validated = SimulationAssumptions.model_validate(document)
    assert validated.sales.festival_sale_months == [3]
    assert validated.sales.festival_months_anchor is None

    document["sales"]["festival_sale_months"] = [10, 22]
    shortened = SimulationAssumptions.model_validate(document)
    assert shortened.sales.festival_sale_months == [10, 22]
    assert shortened.sales.festival_months_anchor is None


def test_an_edit_under_a_stale_anchor_is_kept_as_the_users_list() -> None:
    """A browser still running the previous bundle passes the anchor through
    untouched while the user edits the list. A list that is no longer a prefix
    of its anchor's chain is the user's own: never thrown away."""
    document = _preset_at("2026-11")
    assert document["sales"]["festival_months_anchor"] == "2026-08"
    document["sales"]["festival_sale_months"] = [7, 20]
    validated = SimulationAssumptions.model_validate(document)
    assert validated.sales.festival_sale_months == [7, 20]
    assert validated.sales.festival_months_anchor is None


def test_dates_empty_lists_and_festival_free_horizons_carry_no_anchor() -> None:
    dated = _preset_at("2026-08")
    dated["sales"]["festival_date_overrides"] = ["2027-05-17"]
    from_dates = SimulationAssumptions.model_validate(dated)
    assert from_dates.sales.festival_sale_months == [10]
    assert from_dates.sales.festival_months_anchor is None

    disabled = _preset_at("2026-11")
    disabled["sales"]["festival_sale_months"] = []
    off = SimulationAssumptions.model_validate(disabled)
    assert off.sales.festival_sale_months == []
    assert off.sales.festival_months_anchor is None

    # No Bakrid inside the embedded calendar for 2051-02 + 12 months: the list
    # stays None (auto-fill live) and so does the anchor, even when the
    # incoming anchor said the list was the preset's.
    beyond = _preset_at("2051-02")
    beyond["meta"]["horizon_months"] = 12
    free = SimulationAssumptions.model_validate(beyond)
    assert free.sales.festival_sale_months is None
    assert free.sales.festival_months_anchor is None


@pytest.mark.parametrize(
    "variant",
    ["preset_november", "user_list", "empty", "dates", "festival_free", "keyless_preset"],
)
def test_every_festival_form_validates_to_itself(variant: str) -> None:
    """The run echo, the saved copy and the planner's re-validation must never
    drift: a validated document validates to the identical document."""
    document = _preset_at("2026-11")
    if variant == "user_list":
        document["sales"]["festival_sale_months"] = [7, 19]
        document["sales"]["festival_months_anchor"] = None
    elif variant == "empty":
        document["sales"]["festival_sale_months"] = []
    elif variant == "dates":
        document["sales"]["festival_date_overrides"] = ["2027-05-17", "2028-05-05"]
    elif variant == "festival_free":
        document["meta"]["start_year_month"] = "2051-02"
        document["meta"]["horizon_months"] = 12
    elif variant == "keyless_preset":
        document["sales"].pop("festival_months_anchor", None)
    once = SimulationAssumptions.model_validate(document).model_dump(mode="json")
    twice = SimulationAssumptions.model_validate(once).model_dump(mode="json")
    assert twice == once


def test_the_anchor_must_be_a_real_year_month() -> None:
    document = _preset_at("2026-08")
    for bad in ("2026-13", "26-08", "2026-8", "2300-01", ""):
        document["sales"]["festival_months_anchor"] = bad
        with pytest.raises(ValidationError, match="festival_months_anchor must be a real YYYY-MM"):
            SimulationAssumptions.model_validate(document)


def test_evaluate_plan_reports_honest_shortfalls() -> None:
    a = base_assumptions()
    targets = [SaleTarget(month=22, animal_class="male_grower", count=30.0)]
    evaluation = evaluate_plan(a, targets)
    fill = evaluation.targets[0]
    assert 0.0 < fill.filled < 30.0
    assert fill.shortfall == pytest.approx(30.0 - fill.filled)
    assert not fill.met and not evaluation.all_met
    assert fill.price_per_head > 0.0


def test_planner_owns_sale_events_no_double_selling() -> None:
    # A stale sale event in the assumptions must not double-sell the pool the
    # planner targets: the planner replaces sales, keeps purchases.
    a = base_assumptions()
    a.events = [
        HerdEventAssumptions(month=22, kind="sale", animal_class="male_grower", count=5),
        HerdEventAssumptions(month=3, kind="purchase", animal_class="doe", count=20),
    ]
    targets = [SaleTarget(month=22, animal_class="male_grower", count=10.0)]
    from app.simulation.planner import _plan_assumptions

    planned = _plan_assumptions(a, targets)
    sales = [e for e in planned.events if e.kind == "sale"]
    purchases = [e for e in planned.events if e.kind == "purchase"]
    assert len(sales) == 1 and sales[0].count == 10.0
    assert len(purchases) == 1 and purchases[0].month == 3


def test_close_gaps_backfills_with_purchases_until_met() -> None:
    a = base_assumptions()
    targets = [SaleTarget(month=24, animal_class="male_grower", count=25.0)]
    purchases, evaluation, closed, notes = close_gaps(a, targets)
    assert closed, notes
    assert evaluation.targets[0].filled >= 25.0 - 0.5
    assert purchases, "a shortfall of this size needs does"
    assert all(p.kind == "purchase" and p.animal_class == "doe" for p in purchases)
    # The purchase lands early enough for the offspring to reach the class.
    sale_age = a.growth.sale_age_months
    for target in targets:
        for purchase in purchases:
            assert purchase.month <= target.month - sale_age - a.reproduction.gestation_months


def test_close_gaps_refuses_impossible_targets_without_runaway() -> None:
    a = base_assumptions()
    # Month 6 grower sale: kids cannot exist yet from any purchase.
    targets = [SaleTarget(month=6, animal_class="male_grower", count=25.0)]
    purchases, _evaluation, closed, notes = close_gaps(a, targets)
    assert not closed
    assert purchases == []
    assert any("impossible" in note for note in notes)


def test_close_gaps_zero_progress_guard_sale_age_boundary() -> None:
    """P2-9 (2026-09-20 audit): at sale_age_months=6 the male-grower chain is
    a single month wide, so the marginal mirror promises yield the engine
    never delivers — every pass used to pile a full extra round of does onto
    the same permanent shortfall and the plan read as "buy ~300 does". The
    zero-progress guard must catch even the first phantom round: zero doe
    purchases, gaps open, and a note explaining purchases cannot back the
    targets."""
    a = base_assumptions()
    a.growth.sale_age_months = 6
    purchases, evaluation, closed, notes = close_gaps(
        a, [SaleTarget(month=24, animal_class="male_grower", count=25.0)]
    )
    assert purchases == []  # not one doe bought for a target no doe can back
    assert not closed
    assert evaluation.targets[0].shortfall > 0.0
    assert any("Purchases cannot back these targets" in note for note in notes)


def test_close_gaps_zero_progress_guard_no_sire_and_no_auto_purchase() -> None:
    """P2-9, sire form: with bucks=0 and auto_purchase_bucks=False no doe ever
    conceives, so purchased does close nothing — the same guard must stop the
    escalation instead of recommending a sterile herd of bought does."""
    a = base_assumptions()
    a.herd.bucks = 0
    a.herd.auto_purchase_bucks = False
    purchases, evaluation, closed, notes = close_gaps(
        a, [SaleTarget(month=24, animal_class="male_grower", count=25.0)]
    )
    assert purchases == []
    assert not closed
    assert evaluation.targets[0].shortfall > 0.0
    assert any("Purchases cannot back these targets" in note for note in notes)


def test_plan_probabilities_are_bounded_and_deterministic() -> None:
    a = base_assumptions()
    targets = [SaleTarget(month=24, animal_class="male_grower", count=25.0)]
    purchases, _, closed, _ = close_gaps(a, targets)
    assert closed
    first = plan_probabilities(a, targets, purchases, runs=25, seed=7)
    second = plan_probabilities(a, targets, purchases, runs=25, seed=7)
    assert [r.p_full for r in first] == [r.p_full for r in second]
    for risk in first:
        assert 0.0 <= risk.p_full <= 1.0
        assert risk.p_eighty >= risk.p_full


def test_plan_probabilities_honors_within_run_price_variation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B10 (2026-09-21 audit): the risk pass layers the Monte Carlo's annual
    price years onto each run exactly when the flag is on; off recovers the
    legacy flat run-level draws untouched (mirrors the montecarlo-side pin in
    test_simulation_audit_remediation.test_within_run_variation_flag_controls_the_process)."""
    import app.simulation.planner as planner_module

    a = base_assumptions()
    targets = [SaleTarget(month=24, animal_class="male_grower", count=25.0)]
    purchases, _, closed, _ = close_gaps(a, targets)
    assert closed

    real = _apply_annual_price_variation
    calls: list[int] = []

    def spying(
        path: MonthlyShockPath,
        draws: dict[str, float],
        assumptions: SimulationAssumptions,
        rng: random.Random,
    ) -> dict[str, float]:
        calls.append(1)
        return real(path, draws, assumptions, rng)

    monkeypatch.setattr(planner_module, "_apply_annual_price_variation", spying)

    a.risk.within_run_price_variation = True
    plan_probabilities(a, targets, purchases, runs=5, seed=7)
    assert len(calls) == 5  # one annual price layer per risk run

    a.risk.within_run_price_variation = False
    calls.clear()
    flat = plan_probabilities(a, targets, purchases, runs=5, seed=7)
    assert calls == []  # the flag fully disables the annual layer
    assert 0.0 <= flat[0].p_full <= 1.0


def test_build_plan_report_risk_pass_is_optional() -> None:
    a = base_assumptions()
    targets = [SaleTarget(month=24, animal_class="male_grower", count=25.0)]
    report = build_plan_report(a, targets, risk_runs=0)
    assert report.probabilities is None
    assert report.gaps_closed
    assert report.after is not None and report.after.all_met
    # The closed plan's NPV should be reported for both phases.
    assert report.before.npv != report.after.npv


def test_purchased_doe_settles_before_first_service() -> None:
    def assumptions(settling_months: int) -> SimulationAssumptions:
        a = base_assumptions()
        a.mortality.adult = 0.0
        a.herd.bucks = 3
        a.herd.auto_purchase_bucks = False  # isolate the doe purchase's effect
        a.herd.purchased_doe_settling_months = settling_months
        # Flat parity: the bought cohort must not shift the herd-wide parity
        # weighting (it would move every other doe's conception rate too).
        a.reproduction.parity_multipliers = ParityMultipliers(
            litter_size=[1.0], conception_rate=[1.0]
        )
        a.events = [HerdEventAssumptions(month=3, kind="purchase", animal_class="doe", count=10)]
        return a

    settling = _run_core(assumptions(1))
    immediate = _run_core(assumptions(0))
    without_purchase = assumptions(1)
    without_purchase.events = []
    base = _run_core(without_purchase)

    m3, m3_now, m3_base = settling.months[2], immediate.months[2], base.months[2]
    # She is in the herd from month 3 (fed, counted, mortal)...
    assert m3.purchases_head == 10.0
    assert m3.total_herd > m3_base.total_herd + 9.0
    # ...but with settling=1 she cannot conceive in her arrival month: the
    # pregnancy count matches the no-purchase run, while settling=0 lifts it
    # by roughly the bought cohort's conceptions (~10 x 0.85).
    assert m3.pregnant_does == pytest.approx(m3_base.pregnant_does, abs=1e-9)
    assert m3_now.pregnant_does > m3_base.pregnant_does + 5.0


def test_run_simulation_revalidates_mutated_assumptions() -> None:
    # Programmatic mutation bypasses field validators; the public entry must
    # refuse an incoherent document (negative equity) instead of running it.
    from pydantic import ValidationError

    bad = SimulationAssumptions()
    bad.finance.subsidy_fraction = 0.5  # 0.85 loan + 0.50 subsidy > 1
    with pytest.raises(ValidationError):
        _ = __import__("app.simulation.engine", fromlist=["run_simulation"]).run_simulation(bad)


# ---------------------------------------------------------------------------
# API surface
# ---------------------------------------------------------------------------
async def test_run_endpoint_returns_structured_event_fills(client: httpx.AsyncClient) -> None:
    """The /run response carries the planner's structured fills end to end."""
    from .conftest import owner_with_farm

    headers = await owner_with_farm(client)
    document = {
        "meta": {"horizon_months": 24},
        "herd": {"does": 50, "bucks": 2, "max_breeding_does": 150},
        "events": [
            {"month": 22, "kind": "sale", "animal_class": "male_grower", "count": 30},
            {"month": 3, "kind": "purchase", "animal_class": "doe", "count": 10},
        ],
    }
    resp = await client.post("/api/simulation/run", json={"assumptions": document}, headers=headers)
    assert resp.status_code == 200, resp.text
    months = resp.json()["months"]
    sale_month = next(m for m in months if m["month"] == 22)
    fills = sale_month["event_fills"]
    assert len(fills) == 1
    fill = fills[0]
    assert fill["kind"] == "sale" and fill["animal_class"] == "male_grower"
    assert fill["requested"] == 30.0
    assert 0.0 < fill["filled"] < 30.0
    assert fill["shortfall"] == 30.0 - fill["filled"]
    purchase_month = next(m for m in months if m["month"] == 3)
    assert purchase_month["event_fills"][0]["kind"] == "purchase"
    assert purchase_month["event_fills"][0]["shortfall"] == 0.0


# ---------------------------------------------------------------------------
# Audit regression tests: plans that cannot be represented must 422, not 500
# ---------------------------------------------------------------------------
def test_oversized_purchase_is_chunked_not_rejected() -> None:
    from app.simulation.planner import _purchases_from

    events = _purchases_from({8: 165_000.0})
    assert [event.count for event in events] == [100_000.0, 65_000.0]
    assert all(event.month == 8 and event.animal_class == "doe" for event in events)


def test_earliest_supply_boundary_month_is_reported_not_skipped() -> None:
    """Growers first become purchasable at month 14 (defaults): month 13 must
    carry the impossible note; month 14 must close. The boundary used to be
    off by one, silently skipping month 13 with a misleading generic note."""
    a = SimulationAssumptions()
    impossible = build_plan_report(
        a, [SaleTarget(month=13, animal_class="male_grower", count=25.0)]
    )
    assert impossible.recommended_purchases == []
    assert any("impossible" in note for note in impossible.notes)

    possible = build_plan_report(a, [SaleTarget(month=14, animal_class="male_grower", count=25.0)])
    assert possible.gaps_closed
    assert possible.after is not None and possible.after.targets[0].met


def test_doe_sale_shortfall_gets_a_policy_note_not_silence() -> None:
    report = build_plan_report(
        SimulationAssumptions(), [SaleTarget(month=24, animal_class="doe", count=100.0)]
    )
    assert any("never buys breeding stock" in note for note in report.notes)
    assert report.recommended_purchases == []
