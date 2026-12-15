"""Tests for the explainability layer (app/simulation/explain.py).

Every simulation result carries a complete viability-metric explanation set and a 6-section
narrative report, generated deterministically from the run's own numbers.
Runs use ``with_break_even=False`` unless the metric under test needs the
bisection, to keep the file cheap.
"""

import hashlib
import json
from typing import cast

import pytest

from app.simulation import (
    MetaAssumptions,
    OptimizationCandidate,
    OptimizationResult,
    SensitivityItem,
    SimulationAssumptions,
    SimulationResult,
    run_simulation,
)
from app.simulation.assumptions import HerdEventAssumptions
from app.simulation.explain import (
    _inr,
    _inr_per_kg,
    _outstanding_at_horizon,
    _pct,
    _ranked,
    _share,
    _year_of,
    build_metric_explanations,
    build_narrative_report,
)
from app.simulation.market import festival_month_labels
from app.simulation.results import MetricExplanation, ReportSection

METRIC_KEYS = {
    "project_cost",
    "loan_amount",
    "subsidy_amount",
    "equity",
    "npv",
    "irr",
    "mirr",
    "bcr",
    "avg_dscr",
    "min_dscr",
    "payback_month",
    "break_even_meat_price_per_kg",
    "peak_capacity_head",
    "terminal_value",
    "tax_total",
    "accounting_profit_total",
    "minimum_cash_balance",
    "operating_margin",
}

SECTION_KEYS = {
    "overview",
    "herd_trajectory",
    "revenue_mix",
    "cost_mix",
    "viability_verdict",
    "risks",
}


def _verdict(result: SimulationResult) -> str:
    section = next(s for s in result.narrative_report if s.key == "viability_verdict")
    return str(section.figures["verdict"])


def test_narrative_formatters_hold_exact_public_boundaries() -> None:
    assert _inr(99_999.0) == "₹99,999"
    assert _inr(100_000.0) == "₹1.00 lakh"
    # This value sits on the two-decimal rounding edge, so even a one-rupee
    # drift in the crore divisor changes the public amount.
    assert _inr(10_050_001.0) == "₹1.01 crore"
    assert _inr(-10_000_000.0) == "-₹1.00 crore"
    # Break-even ₹/kg carries Indian digit grouping, matching the money
    # formatter the frontend renders these narratives with.
    assert _inr_per_kg(370.0) == "₹370/kg"
    assert _inr_per_kg(123_456.0) == "₹1,23,456/kg"
    assert _inr_per_kg(-1_234_567.0) == "-₹12,34,567/kg"
    assert _pct(0.1235) == "12.3%"
    assert _share(1.0, 4.0) == "25.0%"
    assert _share(0.5, 1.0) == "50.0%"
    assert _share(1.0, 0.0) == "—"
    assert _share(1.0, -1.0) == "—"
    assert _year_of(-1) == "project start (month 0)"
    assert _year_of(0) == "project start (month 0)"
    assert _year_of(1) == "month 1 (year 1)"
    assert _year_of(12) == "month 12 (year 1)"
    assert _year_of(13) == "month 13 (year 2)"
    assert (
        _ranked(
            [("feed", 100_000.0), ("labour", 200_000.0), ("vet", 0.0)],
            300_000.0,
        )
        == "labour ₹2.00 lakh (66.7%), feed ₹1.00 lakh (33.3%) and vet ₹0 (0.0%)"
    )
    assert _ranked([("feed", 100.0)], 100.0) == "feed ₹100 (100.0%)"
    assert _ranked([("feed", 60.0), ("vet", 40.0)], 100.0) == (
        "feed ₹60 (60.0%) and vet ₹40 (40.0%)"
    )


def test_every_run_has_all_explanations_and_sections() -> None:
    res = run_simulation(SimulationAssumptions(), with_break_even=False)
    assert {e.key for e in res.metric_explanations} == METRIC_KEYS
    assert len(res.metric_explanations) == len(METRIC_KEYS)
    for entry in res.metric_explanations:
        assert entry.title.strip()
        assert entry.explanation.strip()
    assert {s.key for s in res.narrative_report} == SECTION_KEYS
    assert len(res.narrative_report) == 6
    for section in res.narrative_report:
        assert section.title.strip()
        assert section.paragraphs
        assert all(p.strip() for p in section.paragraphs)


def test_explanation_figures_match_metrics() -> None:
    res = run_simulation(SimulationAssumptions(), with_break_even=False)
    m = res.metrics
    by_key = {e.key: e.figures for e in res.metric_explanations}
    assert by_key["project_cost"]["project_cost"] == pytest.approx(m.project_cost)
    assert by_key["loan_amount"]["loan_amount"] == pytest.approx(m.loan_amount)
    assert by_key["subsidy_amount"]["subsidy_amount"] == pytest.approx(m.subsidy_amount)
    assert by_key["equity"]["equity"] == pytest.approx(m.equity)
    assert by_key["npv"]["npv"] == pytest.approx(m.npv)
    assert by_key["npv"]["discount_rate_annual"] == pytest.approx(0.12)
    assert by_key["irr"]["irr"] == pytest.approx(m.irr)
    assert by_key["mirr"]["mirr"] == pytest.approx(m.mirr)
    assert by_key["bcr"]["bcr"] == pytest.approx(m.bcr)
    assert by_key["avg_dscr"]["avg_dscr"] == pytest.approx(m.avg_dscr)
    assert by_key["min_dscr"]["min_dscr"] == pytest.approx(m.min_dscr)
    assert by_key["payback_month"]["payback_month"] == m.payback_month
    assert by_key["break_even_meat_price_per_kg"]["assumed_meat_price_per_kg"] == (
        SimulationAssumptions().sales.meat_price_per_kg
    )
    assert by_key["peak_capacity_head"]["capacity_places"] == pytest.approx(m.peak_capacity_head)
    assert by_key["terminal_value"]["terminal_value"] == pytest.approx(m.terminal_value)
    assert by_key["tax_total"]["tax_total"] == pytest.approx(m.tax_total)
    assert by_key["accounting_profit_total"]["accounting_profit_total"] == pytest.approx(
        m.accounting_profit_total
    )
    assert by_key["minimum_cash_balance"]["minimum_cash_balance"] == pytest.approx(
        m.minimum_cash_balance
    )
    assert by_key["operating_margin"]["operating_margin"] == pytest.approx(m.operating_margin)


def test_project_cost_explanation_figures_sum_to_project_cost() -> None:
    res = run_simulation(SimulationAssumptions(), with_break_even=False)
    entry = next(e for e in res.metric_explanations if e.key == "project_cost")
    figures = entry.figures
    component_sum = sum(
        cast(float, figures[key])
        for key in ("shed_cost", "equipment_cost", "stock_cost", "working_capital")
    )
    assert component_sum == pytest.approx(figures["project_cost"])
    assert component_sum == pytest.approx(res.metrics.project_cost)
    b = res.project_cost_breakdown
    assert figures["shed_cost"] == pytest.approx(b.shed_cost)
    assert figures["working_capital"] == pytest.approx(b.working_capital)
    assert "highest physical headcount reached" in entry.explanation
    assert "projected monthly peak" not in entry.explanation


def test_verdict_not_viable_for_default_run() -> None:
    # The default Osmanabadi unit is NPV-negative at a 12% discount rate.
    res = run_simulation(SimulationAssumptions(), with_break_even=False)
    assert res.metrics.npv <= 0.0
    assert _verdict(res) == "NOT VIABLE"


def _viable_assumptions() -> SimulationAssumptions:
    """A run where every standard check genuinely passes, weakest debt year
    included (a short, half-financed loan against strong early meat sales).
    Priced at ₹1,000/kg against the recalibrated 2025-26 cost base: viability
    needs a genuine premium over the ₹370 farm-gate default."""
    a = SimulationAssumptions()
    a.sales.meat_price_per_kg = 1000.0
    a.herd.male_growers = 250  # meat revenue from month 1
    a.finance.loan_term_months = 12
    a.finance.moratorium_months = 6
    a.finance.loan_fraction_of_project_cost = 0.5
    a.finance.working_capital_months = 6
    return a


def _explanation_digest(result: SimulationResult) -> str:
    payload = json.dumps(
        [entry.model_dump(mode="json") for entry in result.metric_explanations],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _report_digest(result: SimulationResult) -> str:
    payload = json.dumps(
        [section.model_dump(mode="json") for section in result.narrative_report],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def test_metric_narratives_are_stable_across_core_financial_branches() -> None:
    """Bank-facing explanations change only through an explicit contract update.

    Digests refreshed for the 2026-09-20 audit's intentional narrative fixes
    (payback-by-liquidation wording, balloon-excluded debt_years, per-month
    family-labour imputation, toggle-aware Monte Carlo paragraph)."""
    default = run_simulation(SimulationAssumptions(), with_break_even=False)
    viable = run_simulation(_viable_assumptions(), with_break_even=False)
    no_debt_or_terminal = SimulationAssumptions()
    no_debt_or_terminal.finance.loan_fraction_of_project_cost = 0.0
    no_debt_or_terminal.finance.include_terminal_value = False
    no_debt = run_simulation(no_debt_or_terminal, with_break_even=False)
    risk_assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=24))
    risk_assumptions.risk.monte_carlo_runs = 10
    risk = run_simulation(
        risk_assumptions,
        with_break_even=False,
        with_monte_carlo=True,
        with_sensitivity=True,
    )

    # D26-07: explicit disposal book cost changes P&L, tax explanations and
    # surviving terminal book components. The reviewed full narratives are
    # retained in the remediation evidence/explanation-contract.json.
    assert _explanation_digest(default) == (
        "ce874e4dd29e99fb51e00aeff33894d57d9a498a7e344be1314d5f152f45ff81"
    )
    assert _explanation_digest(viable) == (
        "6641f4312bbae3fe367d34ba696f8df37589135b7bdbee363960b8827321a13f"
    )
    assert _explanation_digest(no_debt) == (
        "aea88d24e760fb2018724ddc6fc2491397014a0e0c796411d4a25a1bf80e876c"
    )
    assert _report_digest(default) == (
        "ff9240b60498900f33bdcda89cd8acb8ba4e6f0892263509e62c45b1108120d4"
    )
    assert _report_digest(viable) == (
        "2245935366866823507c2bbb576f92877a33c06b338c7176f25450a6e02751be"
    )
    assert _report_digest(no_debt) == (
        "c7461cf04cfcfb3c14b1b7b92cfedde9504840e1011f970430950efd34dedddc"
    )
    # Digests regenerated in the audit-remediation contract update: the
    # labour-rule, DSCR-window and growth-curve corrections changed the
    # default run's numbers, so every narrative quoting them re-hashed.
    # Re-hashed again in the 2026-09-04 red-team remediation: the Monte-Carlo
    # feed-price draw no longer scales home-grown green fodder (a cultivation
    # cost — consistent with the drought channel), shifting the risk band the
    # narratives quote. Re-hashed in the 2026-09 audit remediation (model
    # 3.1.0): repeat-breeder culls, parity structure, the SPEC kidding cycle,
    # breeding-stock capitalization, half-unit labour, deseasonalized
    # insurance valuation, Telangana selling-cost defaults, and Monte Carlo
    # confidence-interval sentences all changed quoted figures. Re-hashed in
    # the 2026-09 husbandry-standards wave: the adult buck weight
    # recalibration 42 → 35 kg (NBAGR/TNAU Osmanabadi descriptors) and the
    # breed_price_premium_pct market toggle changed the runs' own numbers.
    # Re-hashed in the goat-meat-only wave (model 3.3.0): the dairy purge
    # (12-month first service, flat surplus-milk line), the NLM subsidy
    # explanation, parity-keyed litter expectations and the water-demand
    # paragraph changed the quoted figures and texts.
    # Re-hashed in planning-01 (model 3.5.0): the Bakrid paragraph names its
    # months by calendar month ("May 2027 (month 10), May 2028 (month 22)"
    # instead of "months 10, 22") and the revenue-mix figures gain
    # festival_calendar_months. Nothing else moved: rewriting that one
    # paragraph back to "applies in months 10, 22, ..." and dropping the new
    # figure reproduces all four previous report digests exactly, and the
    # three explanation digests above are unchanged.
    # Re-hashed in planning-04 (model 3.6.0): males held for Bakrid now sell
    # at the age they reach in the festival month, so each run's held pens
    # sell a month heavier (the default run's meat revenue +₹50,775 over ten
    # years, NPV −₹8.56 → −₹8.30 lakh) and every figure that quotes revenue,
    # selling cost, profit, NPV, MIRR, BCR, DSCR, cash or the risk band
    # moved. No wording changed: the cost-mix, revenue-mix, verdict and risk
    # paragraphs and the metric explanations differ only in their numbers
    # (the default run's accrual profit now prints as −₹57,730 instead of
    # −₹1.07 lakh because it crossed the lakh format threshold). Running
    # these four scenarios with the planning-04 reorder reverted (ageing the
    # holding pen after the festival sale) reproduces all seven previous
    # digests exactly.
    # Re-hashed in planning-02 (model 3.8.0): the Bakrid premium is paid only
    # for animals of Qurbani age (12 months; males and cull bucks by default)
    # and the default festival hold rises from 2 to 5 months, keeping only
    # males who reach 12 by the festival, so every run re-prices (the default
    # run's NPV −₹8.30 → −₹9.16 lakh) and every figure that quotes revenue,
    # cost, profit, NPV, MIRR, BCR, DSCR, cash or the risk band moved. The
    # Bakrid paragraph now names who the price applies to and counts only the
    # head sold at it ("... to males at least 12 months old; 89 such head sell
    # inside them."), and the revenue-mix figures gain
    # festival_min_age_months, festival_uplift_scope and festival_sales_head.
    # Running these four scenarios with the 2-month hold, the age gate off
    # (festival_min_age_months 0), the pre-planning-02 pricing rule patched in
    # (every young animal takes the festival price, no cull does) and the old
    # Bakrid paragraph and figures reproduces all seven previous digests
    # exactly.
    assert _report_digest(risk) == (
        "863e90e1fc715cd2f74b360d5139b3a91f9c8ec320a443118a7c96039ef6d394"
    )


def test_positive_economics_with_unproven_irr_requires_caution() -> None:
    a = _viable_assumptions()
    res = run_simulation(a, with_break_even=False)
    m = res.metrics
    # All hard and soft checks pass: npv > 0, bcr >= 1, irr >= discount rate,
    # a real debt year with min_dscr >= 1, payback present.
    assert m.npv > 0.0 and m.bcr is not None and m.bcr >= 1.0
    assert m.irr is None and m.irr_status == "indeterminate"
    assert m.payback_month is not None
    assert m.min_dscr is not None and m.min_dscr >= 1.0
    assert m.additional_working_capital_required == 0.0
    assert _verdict(res) == "VIABLE WITH CAUTION"
    section = next(s for s in res.narrative_report if s.key == "viability_verdict")
    assert any("unique IRR is not established" in p for p in section.paragraphs)


def test_verdict_rejects_a_projected_herd_above_funded_capacity() -> None:
    a = _viable_assumptions()
    a.costs.capacity_basis = "planned"
    a.costs.planned_capacity_head = 1

    res = run_simulation(a, with_break_even=False)

    assert res.metrics.npv > 0.0
    assert res.project_cost_breakdown.projected_peak_head > 1.0
    assert _verdict(res) == "NOT VIABLE"
    section = next(s for s in res.narrative_report if s.key == "viability_verdict")
    assert any("exceeds funded housing and equipment capacity" in p for p in section.paragraphs)


def test_verdict_viable_with_caution_for_borderline_run() -> None:
    # Positive NPV but the weakest debt year cannot cover its repayment
    # (min_dscr in (0, 1)): viable, with a warning.
    a = SimulationAssumptions()
    a.herd.male_growers = 60  # early meat revenue keeps year-1 EBITDA positive
    a.finance.moratorium_months = 0  # full EMI from month 1 squeezes year-1 DSCR
    a.sales.meat_price_per_kg = 550.0
    res = run_simulation(a, with_break_even=False)
    m = res.metrics
    assert m.npv > 0.0 and m.bcr is not None and m.bcr >= 1.0
    assert m.min_dscr is not None and 0.0 < m.min_dscr < 1.0
    assert _verdict(res) == "VIABLE WITH CAUTION"
    section = next(s for s in res.narrative_report if s.key == "viability_verdict")
    assert any("DSCR below 1.0" in p for p in section.paragraphs)


def test_verdict_never_hides_a_negative_weakest_debt_year() -> None:
    """A DSCR at or below zero is strictly worse than 0.5 — the debt year had
    no operating surplus at all. The guard was `0.0 < min_dscr < 1.0`, so
    every negative year fell through it and the report printed "VIABLE — all
    standard checks pass" with no mention of the DSCR."""
    a = SimulationAssumptions()
    a.sales.meat_price_per_kg = 1200.0
    # Full EMI from month 1: year 1 is a PRINCIPAL-REPAYING year (moratorium
    # years are excluded from min_dscr by design) that cannot service the loan.
    a.finance.moratorium_months = 0
    res = run_simulation(a, with_break_even=False)
    m = res.metrics
    # Everything else passes; only year 1 cannot service the loan.
    assert m.npv > 0.0 and m.bcr is not None and m.bcr > 1.0
    assert m.irr is None and m.irr_status == "indeterminate"
    assert m.payback_month is not None
    assert m.min_dscr is not None and m.min_dscr < 0.0
    assert m.dscr_per_year[0] < 0.0
    assert _verdict(res) == "VIABLE WITH CAUTION"
    section = next(s for s in res.narrative_report if s.key == "viability_verdict")
    assert any("non-positive DSCR" in p for p in section.paragraphs)
    assert not any("All standard checks pass" in p for p in section.paragraphs)


def test_verdict_holds_exact_viability_boundaries() -> None:
    assumptions = _viable_assumptions()
    result = run_simulation(assumptions, with_break_even=False)
    # Isolate narrative decision boundaries from solver-domain limits.
    result.metrics = result.metrics.model_copy(update={"irr": 0.2, "irr_status": "unique"})

    def section(
        *,
        capacity_places: float | None = None,
        projected_peak_head: float | None = None,
        **metric_updates: float | int | None,
    ) -> ReportSection:
        breakdown = result.project_cost_breakdown
        if capacity_places is not None or projected_peak_head is not None:
            breakdown = breakdown.model_copy(
                update={
                    "capacity_places": (
                        breakdown.capacity_places if capacity_places is None else capacity_places
                    ),
                    "projected_peak_head": (
                        breakdown.projected_peak_head
                        if projected_peak_head is None
                        else projected_peak_head
                    ),
                }
            )
        changed = result.model_copy(
            update={
                "metrics": result.metrics.model_copy(update=metric_updates),
                "project_cost_breakdown": breakdown,
            }
        )
        return next(
            item
            for item in build_narrative_report(assumptions, changed)
            if item.key == "viability_verdict"
        )

    zero_npv = section(npv=0.0)
    assert zero_npv.figures["verdict"] == "VIABLE WITH CAUTION"
    assert zero_npv.paragraphs[1] == (
        "Watch out: the NPV is exactly zero — the project only just clears the "
        "discount rate, with no margin."
    )

    assert section(npv=0.5).figures["verdict"] == "VIABLE"
    assert section(bcr=1.0).figures["verdict"] == "VIABLE"
    assert section(irr=assumptions.finance.discount_rate_annual).figures["verdict"] == "VIABLE"
    assert section(min_dscr=1.0).figures["verdict"] == "VIABLE"

    zero_dscr = section(min_dscr=0.0)
    assert zero_dscr.paragraphs[1] == (
        "Watch out: the weakest debt year has a non-positive DSCR (no operating surplus "
        "to pay the instalment from)."
    )
    low_dscr = section(min_dscr=0.5)
    assert low_dscr.paragraphs[1] == ("Watch out: the weakest debt year has a DSCR below 1.0.")
    tiny_shortfall = section(additional_working_capital_required=0.5)
    assert tiny_shortfall.paragraphs[1] == (
        "Watch out: the funded working-capital reserve becomes negative and additional "
        "liquidity is needed."
    )

    epsilon_capacity = section(
        capacity_places=1e-9,
        projected_peak_head=2e-9,
    )
    assert epsilon_capacity.figures["verdict"] == "VIABLE"
    half_head_short = section(capacity_places=1.0, projected_peak_head=1.5)
    assert half_head_short.figures["verdict"] == "NOT VIABLE"
    assert (
        "exceeds funded housing and equipment capacity by 0.5 head"
        in (half_head_short.paragraphs[1])
    )

    negative_npv_only = section(npv=-0.5)
    assert negative_npv_only.figures["verdict"] == "NOT VIABLE"


def test_dscr_explanations_never_claim_no_debt_when_debt_years_exist() -> None:
    """Both DSCR explanations used a positivity test as a proxy for "debt
    service exists", so the stock default (year-1 DSCR -6.13 over six real
    debt years) was described as having no debt in the horizon at all — while
    the figures in the same payload said debt_years = 6."""
    # A loss-making run (heavy hired labour) supplies the negative-DSCR shape
    # the calibrated defaults no longer produce after the labour-rule fix.
    a = SimulationAssumptions()
    a.costs.labour_per_month = 42000.0  # three hired workers for a 50+2 unit
    res = run_simulation(a, with_break_even=False)
    m = res.metrics
    assert m.avg_dscr is not None and m.avg_dscr < 0.0
    assert m.min_dscr is not None and m.min_dscr < 0.0
    by_key = {e.key: e for e in res.metric_explanations}
    avg = by_key["avg_dscr"]
    assert avg.figures["debt_years"] == 5  # principal-repaying years only
    assert "No principal-repaying year" not in avg.explanation
    assert f"{m.avg_dscr:.2f}" in avg.explanation
    weakest = by_key["min_dscr"]
    assert "No principal-repaying year in the horizon" not in weakest.explanation
    assert f"{m.min_dscr:.2f}" in weakest.explanation
    assert "cannot pay any part of the instalment" in weakest.explanation


def test_dscr_explanations_report_no_debt_only_when_there_is_none() -> None:
    a = SimulationAssumptions()
    a.finance.loan_fraction_of_project_cost = 0.0
    res = run_simulation(a, with_break_even=False)
    assert res.metrics.avg_dscr is None and res.metrics.min_dscr is None
    by_key = {e.key: e for e in res.metric_explanations}
    assert "No principal-repaying year falls inside" in by_key["avg_dscr"].explanation
    assert by_key["avg_dscr"].figures["debt_years"] == 0
    assert "No principal-repaying year in the horizon" in by_key["min_dscr"].explanation


def test_metric_explanations_cover_undefined_and_dscr_boundary_branches() -> None:
    assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    result = run_simulation(assumptions, with_break_even=False)

    def entry(key: str, **metric_updates: float | None) -> MetricExplanation:
        changed = result.model_copy(
            update={"metrics": result.metrics.model_copy(update=metric_updates)}
        )
        return next(
            item
            for item in build_metric_explanations(
                assumptions,
                changed,
                break_even_computed=False,
            )
            if item.key == key
        )

    assert entry("mirr", mirr=None).explanation == (
        "MIRR is undefined because this projection does not contain both a negative and a "
        "positive cash flow."
    )
    assert entry("bcr", bcr=None).explanation == (
        "Benefit-cost ratio is undefined because the project has no discounted costs at all "
        "(e.g. a fully subsidised, immediately cash-positive setup)."
    )
    assert entry("min_dscr", min_dscr=0.0).explanation == (
        "The worst single debt year: 0.00. It is not positive, so that year's operating "
        "surplus (EBITDA) was zero or negative — the farm cannot pay any part of the "
        "instalment out of operations and must fund it from the promoter's pocket, a longer "
        "moratorium or a rescheduling."
    )
    assert entry("min_dscr", min_dscr=0.5).explanation == (
        "The worst single debt year: 0.50. That is below 1.0, so the farm cannot cover that "
        "year's repayment from operations and needs a cash buffer or a rescheduling."
    )
    assert entry("operating_margin", operating_margin=None).explanation == (
        "Operating margin is undefined because the projection has no operating revenue."
    )

    without_loss_carryforward = assumptions.model_copy(deep=True)
    without_loss_carryforward.finance.tax_loss_carryforward = False
    tax = next(
        item
        for item in build_metric_explanations(
            without_loss_carryforward,
            result,
            break_even_computed=False,
        )
        if item.key == "tax_total"
    )
    assert tax.explanation == (
        f"The model pays {_inr(result.metrics.tax_total)} of cash tax at an assumed "
        f"{_pct(without_loss_carryforward.finance.income_tax_rate)} rate after interest, "
        "straight-line depreciation, disposed breeding-stock carrying costs "
        "and current-period losses only."
    )


def test_metric_explanations_hold_exact_financial_decision_boundaries() -> None:
    assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    result = run_simulation(assumptions, with_break_even=False)

    def entry(key: str, **metric_updates: float | None) -> MetricExplanation:
        changed = result.model_copy(
            update={"metrics": result.metrics.model_copy(update=metric_updates)}
        )
        return next(
            item
            for item in build_metric_explanations(
                assumptions,
                changed,
                break_even_computed=True,
            )
            if item.key == key
        )

    assert "exactly zero" in entry("npv", npv=0.0).explanation
    assert "positive NPV" in entry("npv", npv=0.5).explanation
    assert (
        "beats the required return"
        in entry("irr", irr=assumptions.finance.discount_rate_annual).explanation
    )
    assert "If this dips below 1.0" in entry("min_dscr", min_dscr=1.0).explanation
    assert (
        "needs at least another"
        in entry(
            "minimum_cash_balance",
            additional_working_capital_required=0.5,
        ).explanation
    )

    tiny_subsidy = entry("subsidy_amount", subsidy_amount=0.5)
    assert tiny_subsidy.explanation.startswith("User-assumed up-front capital subsidy at")
    assert "No capital subsidy" not in tiny_subsidy.explanation

    annual_pl = [row.model_copy(update={"debt_service": 0.0}) for row in result.annual_pl]
    # Give year 1 real OPERATING principal (and clear the schedule's terminal
    # balance, which the horizon-year balloon subtraction would otherwise
    # cancel — the engine's own DSCR filter, which the figure now mirrors).
    annual_pl[0] = annual_pl[0].model_copy(update={"debt_service": 0.5, "principal": 0.2})
    tiny_debt_result = result.model_copy(
        update={
            "annual_pl": annual_pl,
            "amortization": [
                row.model_copy(update={"closing_balance": 0.0}) for row in result.amortization
            ],
            "metrics": result.metrics.model_copy(update={"avg_dscr": 1.5}),
        }
    )
    average = next(
        item
        for item in build_metric_explanations(
            assumptions,
            tiny_debt_result,
            break_even_computed=True,
        )
        if item.key == "avg_dscr"
    )
    assert average.figures["debt_years"] == 1
    assert "averaged over the 1 principal-repaying" in average.explanation


def test_loan_explanation_uses_the_exact_horizon_balance_and_positive_threshold() -> None:
    assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    result = run_simulation(assumptions, with_break_even=False)
    assert len(result.amortization) > assumptions.meta.horizon_months + 1

    schedule = list(result.amortization)
    balances = {
        assumptions.meta.horizon_months - 2: 222_222.0,
        assumptions.meta.horizon_months - 1: 111_111.0,
        assumptions.meta.horizon_months + 1: 333_333.0,
    }
    for index, balance in balances.items():
        schedule[index] = schedule[index].model_copy(update={"closing_balance": balance})
    changed = result.model_copy(update={"amortization": schedule})
    loan = next(
        item
        for item in build_metric_explanations(
            assumptions,
            changed,
            break_even_computed=True,
        )
        if item.key == "loan_amount"
    )
    expected = balances[assumptions.meta.horizon_months - 1]
    assert f"{_inr(expected)} still outstanding" in loan.explanation
    assert _inr(balances[assumptions.meta.horizon_months - 2]) not in loan.explanation
    assert _inr(balances[assumptions.meta.horizon_months + 1]) not in loan.explanation

    schedule = list(result.amortization)
    schedule[assumptions.meta.horizon_months - 1] = schedule[
        assumptions.meta.horizon_months - 1
    ].model_copy(update={"closing_balance": 0.5})
    tiny_balance_result = result.model_copy(update={"amortization": schedule})
    tiny_loan = next(
        item
        for item in build_metric_explanations(
            assumptions,
            tiny_balance_result,
            break_even_computed=True,
        )
        if item.key == "loan_amount"
    )
    assert "still outstanding is charged" in tiny_loan.explanation
    assert _outstanding_at_horizon(assumptions, tiny_balance_result) == 0.5


def test_loan_explanation_omits_zero_moratorium_and_reports_one_month() -> None:
    assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    result = run_simulation(assumptions, with_break_even=False)

    zero = assumptions.model_copy(deep=True)
    zero.finance.moratorium_months = 0
    zero_text = next(
        item.explanation
        for item in build_metric_explanations(zero, result, break_even_computed=True)
        if item.key == "loan_amount"
    )
    assert "interest-only moratorium" not in zero_text
    assert "annual interest. The 12-month projection ends first" in zero_text

    one = assumptions.model_copy(deep=True)
    one.finance.moratorium_months = 1
    one_text = next(
        item.explanation
        for item in build_metric_explanations(one, result, break_even_computed=True)
        if item.key == "loan_amount"
    )
    assert "interest-only moratorium for the first 1 month(s)" in one_text


def test_break_even_explanation_covers_no_solution_and_margin_boundaries() -> None:
    assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    result = run_simulation(assumptions, with_break_even=False)

    def explanation(value: float | None, *, computed: bool = True) -> str:
        changed = result.model_copy(
            update={
                "metrics": result.metrics.model_copy(update={"break_even_meat_price_per_kg": value})
            }
        )
        return next(
            item.explanation
            for item in build_metric_explanations(
                assumptions,
                changed,
                break_even_computed=computed,
            )
            if item.key == "break_even_meat_price_per_kg"
        )

    assert explanation(None) == (
        "Even at the break-even search ceiling the project cannot reach NPV = 0 — the "
        "economics need structural changes (costs, herd size, financing), not just a better "
        "market price."
    )
    defaulted = next(
        item
        for item in build_metric_explanations(assumptions, result)
        if item.key == "break_even_meat_price_per_kg"
    )
    assert defaulted.explanation == explanation(None)
    assert defaulted.figures["safety_margin"] is None
    assert explanation(0.0) == (
        "The project is profitable even with meat revenue at zero — the break-even "
        "meat price is effectively ₹0/kg."
    )
    zero_price_result = result.model_copy(
        update={"metrics": result.metrics.model_copy(update={"break_even_meat_price_per_kg": 0.0})}
    )
    zero_price = next(
        item
        for item in build_metric_explanations(
            assumptions,
            zero_price_result,
            break_even_computed=True,
        )
        if item.key == "break_even_meat_price_per_kg"
    )
    assert zero_price.figures["safety_margin"] == 1.0
    assert explanation(1.0).startswith("Meat can fall to ₹1/kg")
    zero_margin = (
        "Meat can fall to ₹370/kg before the project's NPV turns negative. Your assumed "
        "price is ₹370/kg — a safety margin of 0.0%."
    )
    assert explanation(370.0) == zero_margin
    # The flag distinguishes only the two reasons a missing result is None;
    # it must not hide a result that is already present.
    assert explanation(370.0, computed=False) == zero_margin
    assert explanation(200.0) == (
        "Meat can fall to ₹200/kg before the project's NPV turns negative. Your assumed "
        "price is ₹370/kg — a safety margin of 45.9%."
    )

    one_rupee_assumption = assumptions.model_copy(deep=True)
    one_rupee_assumption.sales.meat_price_per_kg = 1.0
    needs_increase = result.model_copy(
        update={"metrics": result.metrics.model_copy(update={"break_even_meat_price_per_kg": 2.0})}
    )
    below_break_even = next(
        item.explanation
        for item in build_metric_explanations(
            one_rupee_assumption,
            needs_increase,
            break_even_computed=True,
        )
        if item.key == "break_even_meat_price_per_kg"
    )
    assert below_break_even == (
        "Meat must rise to ₹2/kg for the project to break even; your assumed price of "
        "₹1/kg is 100.0% too low."
    )


def test_cost_and_revenue_mix_rank_by_actual_magnitude() -> None:
    """The paragraphs used to hard-code "Feed is the largest" and "Meat sales
    dominate". Even on the half-attendant labour scale (0.5 x ₹14,000/month)
    labour outweighs feed for a smallholder herd — and the old sentence
    contradicted the figures printed in its own next clause."""
    a = SimulationAssumptions()
    a.herd.does = 2
    a.herd.max_breeding_does = 2
    res = run_simulation(a, with_break_even=False)
    sections = {s.key: s for s in res.narrative_report}
    cost = sections["cost_mix"]
    labour = cast(float, cost.figures["labour_cost"])
    feed = cast(float, cost.figures["feed_cost"])
    assert labour > feed  # the inversion that made the old sentence false
    paragraph = cost.paragraphs[0]
    assert paragraph.index("labour") < paragraph.index("feed")
    assert "Feed is the largest" not in paragraph
    revenue = sections["revenue_mix"]
    order = [
        name
        for name, _ in sorted(
            (
                ("meat sales", cast(float, revenue.figures["meat_revenue"])),
                ("cull sales", cast(float, revenue.figures["cull_revenue"])),
                ("milk", cast(float, revenue.figures["milk_revenue"])),
                ("manure", cast(float, revenue.figures["manure_revenue"])),
            ),
            key=lambda item: item[1],
            reverse=True,
        )
    ]
    positions = [revenue.paragraphs[0].index(name) for name in order]
    assert positions == sorted(positions), revenue.paragraphs[0]


def _moved_preset(start: str) -> SimulationAssumptions:
    """The preset as the Planner sends it: start month moved, list unchanged."""
    document = SimulationAssumptions().model_dump(mode="json")
    document["meta"]["start_year_month"] = start
    return SimulationAssumptions.model_validate(document)


def test_festival_narrative_names_the_calendar_months_it_prices() -> None:
    """x-time-money-units-1: "applies in months 10, 22, 33" told the farmer
    nothing about the calendar. From 2026-11 Bakrid 17 May 2027 is month 7,
    5 May 2028 month 19, 24 Apr 2029 month 30."""
    result = run_simulation(_moved_preset("2026-11"), with_break_even=False)
    revenue = {section.key: section for section in result.narrative_report}["revenue_mix"]
    paragraph = next(text for text in revenue.paragraphs if text.startswith("Bakrid pricing"))
    assert "applies in May 2027 (month 7), May 2028 (month 19), Apr 2029 (month 30)," in paragraph
    assert "Aug 2027" not in paragraph
    assert "in months " not in paragraph
    assert revenue.figures["festival_months"] == "7, 19, 30, 42, 54, 65, 77, 88, 100, 112"
    assert str(revenue.figures["festival_calendar_months"]).startswith("2027-05, 2028-05, 2029-04")


def test_festival_warning_tells_the_embedded_calendar_from_a_users_list() -> None:
    embedded = run_simulation(_moved_preset("2026-11"), with_break_even=False)
    assert any(w.startswith("Embedded future festival dates") for w in embedded.warnings)
    assert not any(w.startswith("Custom festival months") for w in embedded.warnings)

    document = _moved_preset("2026-11").model_dump(mode="json")
    document["sales"]["festival_sale_months"] = [7, 19]
    document["sales"]["festival_months_anchor"] = None
    own = run_simulation(SimulationAssumptions.model_validate(document), with_break_even=False)
    assert (
        "Custom festival months are tied to May 2027 (month 7), May 2028 (month 19); "
        "re-check them after moving the start month."
    ) in own.warnings
    assert not any(w.startswith("Embedded future festival dates") for w in own.warnings)
    # The user's own months are not the embedded calendar: no coverage caveat.
    assert not any(w.startswith("Festival calendar covers through") for w in own.warnings)


def test_festival_month_labels_name_every_month_a_valid_run_reaches() -> None:
    """Only the START month is held to the schema's 1900-2200 range. A run
    may start in 2200-12 and last 240 months, so its months run to Nov 2220:
    re-reading each computed month against the start month's range refused
    them (a 422 on /run and a 500 on the DPR, planning-01 round 3)."""
    assert festival_month_labels("2200-12", [1, 2, 13, 240]) == [
        "Dec 2200 (month 1)",
        "Jan 2201 (month 2)",
        "Dec 2201 (month 13)",
        "Nov 2220 (month 240)",
    ]
    assert festival_month_labels("1900-01", [1, 12, 13]) == [
        "Jan 1900 (month 1)",
        "Dec 1900 (month 12)",
        "Jan 1901 (month 13)",
    ]
    # The start month is still an input, checked like the schema checks it.
    with pytest.raises(ValueError, match="not a real YYYY-MM"):
        festival_month_labels("2201-01", [1])


# From a 2200-12 start, Jan 2201 is month 2, Nov 2201 month 12 and Nov 2220
# month 240, the last month of the longest horizon.
LATEST_RUN_FESTIVALS: dict[str, tuple[dict[str, object], list[str]]] = {
    "own_list": (
        {"festival_sale_months": [1, 2, 240], "festival_months_anchor": None},
        ["Dec 2200 (month 1)", "Jan 2201 (month 2)", "Nov 2220 (month 240)"],
    ),
    # The legacy recurring Gregorian month: the Bakrid table ends in 2050, so
    # the list stays None and every November carries the premium.
    "eid_month": (
        {"festival_sale_months": None, "eid_month": 11},
        ["Nov 2201 (month 12)", "Nov 2220 (month 240)"],
    ),
    "confirmed_dates": (
        {"festival_date_overrides": ["2201-01-15", "2220-11-02"]},
        ["Jan 2201 (month 2)", "Nov 2220 (month 240)"],
    ),
}


@pytest.mark.parametrize("source", sorted(LATEST_RUN_FESTIVALS))
def test_the_latest_valid_run_names_its_festival_months_through_2220(source: str) -> None:
    """The latest run the schema allows (start 2200-12, 240 months) runs and
    names the festival months it prices, whatever set them: the owner's list,
    the legacy eid_month or confirmed dates."""
    sales, labels = LATEST_RUN_FESTIVALS[source]
    document = SimulationAssumptions().model_dump(mode="json")
    document["meta"].update(start_year_month="2200-12", horizon_months=240)
    document["sales"].update(sales)
    result = run_simulation(SimulationAssumptions.model_validate(document), with_break_even=False)
    revenue = {section.key: section for section in result.narrative_report}["revenue_mix"]
    paragraph = next(text for text in revenue.paragraphs if text.startswith("Bakrid pricing"))
    for label in labels:
        assert label in paragraph, (label, paragraph)
    custom = [w for w in result.warnings if w.startswith("Custom festival months")]
    if source == "own_list":
        assert custom == [
            "Custom festival months are tied to Dec 2200 (month 1), Jan 2201 (month 2), "
            "Nov 2220 (month 240); re-check them after moving the start month."
        ]
    else:
        assert custom == []


def test_mix_totals_include_nonzero_milk_and_selling_cost() -> None:
    assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    result = run_simulation(assumptions, with_break_even=False)
    annual_pl = list(result.annual_pl)
    annual_pl[0] = annual_pl[0].model_copy(update={"milk_revenue": 123.0, "selling_cost": 45.0})
    changed = result.model_copy(update={"annual_pl": annual_pl})
    sections = {section.key: section for section in build_narrative_report(assumptions, changed)}

    revenue = sections["revenue_mix"].figures
    assert revenue["total_revenue"] == pytest.approx(
        cast(float, revenue["meat_revenue"])
        + cast(float, revenue["cull_revenue"])
        + cast(float, revenue["milk_revenue"])
        + cast(float, revenue["manure_revenue"])
    )
    costs = sections["cost_mix"].figures
    assert costs["total_opex"] == pytest.approx(
        cast(float, costs["feed_cost"])
        + cast(float, costs["labour_cost"])
        + cast(float, costs["stock_purchases"])
        + cast(float, costs["selling_cost"])
        + cast(float, costs["vet_cost"])
        + cast(float, costs["insurance_cost"])
        + cast(float, costs["misc_cost"])
    )


def test_risks_section_hint_without_monte_carlo_or_sensitivity() -> None:
    res = run_simulation(SimulationAssumptions(), with_break_even=False)
    assert res.monte_carlo is None and res.sensitivity is None
    risks = next(s for s in res.narrative_report if s.key == "risks")
    assert any("Run with Monte Carlo and sensitivity" in p for p in risks.paragraphs)
    assert "npv_mean" not in risks.figures
    assert "top_sensitivities" not in risks.figures


def test_risks_section_uses_monte_carlo_and_sensitivity() -> None:
    a = SimulationAssumptions(meta=MetaAssumptions(horizon_months=24))
    a.risk.monte_carlo_runs = 10
    res = run_simulation(a, with_break_even=False, with_monte_carlo=True, with_sensitivity=True)
    assert res.monte_carlo is not None and res.sensitivity is not None
    risks = next(s for s in res.narrative_report if s.key == "risks")
    assert any("Monte Carlo" in p for p in risks.paragraphs)
    assert not any("Run with Monte Carlo and sensitivity" in p for p in risks.paragraphs)
    assert risks.figures["mc_runs"] == 10
    assert risks.figures["npv_mean"] == pytest.approx(res.monte_carlo.npv_mean)
    assert risks.figures["npv_p5"] == pytest.approx(res.monte_carlo.npv_p5)
    assert risks.figures["prob_npv_negative"] == pytest.approx(res.monte_carlo.prob_npv_negative)
    assert risks.figures["prob_liquidity_shortfall"] == pytest.approx(
        res.monte_carlo.prob_liquidity_shortfall
    )
    # Sensitivity movers are named; meat price dominates the tornado ranking.
    assert any("move NPV the most" in p for p in risks.paragraphs)
    assert any("meat price" in p for p in risks.paragraphs)
    assert "meat_price" in str(risks.figures["top_sensitivities"])
    # Every mover quotes the perturbation the engine actually ran, never a
    # hard-coded "20%" (sale age moves in months, four cases clamp).
    movers = next(p for p in risks.paragraphs if "move NPV the most" in p)
    assert "20% moves NPV" not in movers
    top = sorted(
        res.sensitivity,
        key=lambda item: max(abs(item.delta_npv_low), abs(item.delta_npv_high)),
        reverse=True,
    )[:3]
    for item in top:
        larger = (
            item.label_low
            if abs(item.delta_npv_low) >= abs(item.delta_npv_high)
            else item.label_high
        )
        assert f"{larger} moves NPV by" in movers


def test_sensitivity_ties_deterministically_prefer_the_low_scenario() -> None:
    assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    result = run_simulation(assumptions, with_break_even=False)
    tied = SensitivityItem(
        parameter="tied_input",
        delta_npv_low=-100.0,
        delta_npv_high=100.0,
        label_low="low case",
        label_high="high case",
    )
    changed = result.model_copy(update={"sensitivity": [tied]})
    risks = next(
        section
        for section in build_narrative_report(assumptions, changed)
        if section.key == "risks"
    )
    assert (
        "The assumptions that move NPV the most: tied input (low case moves NPV by -₹100)."
    ) in risks.paragraphs


def test_revenue_and_cost_mix_totals_match_annual_pl() -> None:
    res = run_simulation(SimulationAssumptions(), with_break_even=False)
    sections = {s.key: s.figures for s in res.narrative_report}
    revenue = sections["revenue_mix"]
    assert revenue["meat_revenue"] == pytest.approx(sum(r.meat_revenue for r in res.annual_pl))
    assert revenue["cull_revenue"] == pytest.approx(sum(r.cull_revenue for r in res.annual_pl))
    assert revenue["milk_revenue"] == pytest.approx(sum(r.milk_revenue for r in res.annual_pl))
    assert revenue["manure_revenue"] == pytest.approx(sum(r.manure_revenue for r in res.annual_pl))
    assert revenue["total_revenue"] == pytest.approx(sum(r.total_revenue for r in res.annual_pl))
    cost = sections["cost_mix"]
    assert cost["feed_cost"] == pytest.approx(sum(r.feed_cost for r in res.annual_pl))
    assert cost["labour_cost"] == pytest.approx(sum(r.labour_cost for r in res.annual_pl))
    assert cost["stock_purchases"] == pytest.approx(sum(r.stock_purchases for r in res.annual_pl))
    assert cost["selling_cost"] == pytest.approx(sum(r.selling_cost for r in res.annual_pl))
    assert cost["total_opex"] == pytest.approx(sum(r.total_opex for r in res.annual_pl))


def test_fodder_deficit_narrative_matches_engine_costing() -> None:
    """A land-balance deficit is purchased and disclosed at the market price."""
    assumptions = SimulationAssumptions()
    result = run_simulation(assumptions, with_break_even=False)
    assert result.feed_summary.fodder_deficit_months > 0

    cost_mix = next(section for section in result.narrative_report if section.key == "cost_mix")
    # The land paragraph is located by content: the breeding-capitalization
    # note (present whenever sires are bought) also lives in this section.
    land_paragraph = next(p for p in cost_mix.paragraphs if "acre(s) on average" in p)

    purchased = sum(result.feed_summary.annual_purchased_green_kg)
    assert purchased > 0.0
    assert f"{purchased:,.0f}" in land_paragraph
    assert "bought at the configured market price" in land_paragraph
    assert "on-farm supply is costed separately" in land_paragraph


def test_fodder_narrative_distinguishes_zero_and_one_deficit_month() -> None:
    assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    result = run_simulation(assumptions, with_break_even=False)

    no_deficit = result.model_copy(
        update={
            "feed_summary": result.feed_summary.model_copy(
                update={
                    "fodder_deficit_months": 0,
                    "annual_purchased_green_kg": [0.0],
                }
            )
        }
    )
    no_deficit_costs = next(
        section
        for section in build_narrative_report(assumptions, no_deficit)
        if section.key == "cost_mix"
    )
    no_deficit_paragraph = next(p for p in no_deficit_costs.paragraphs if "acre(s) on average" in p)
    assert no_deficit_paragraph.endswith("acre(s) on average.")
    assert "falls short" not in no_deficit_paragraph

    one_deficit = result.model_copy(
        update={"feed_summary": result.feed_summary.model_copy(update={"fodder_deficit_months": 1})}
    )
    one_deficit_costs = next(
        section
        for section in build_narrative_report(assumptions, one_deficit)
        if section.key == "cost_mix"
    )
    one_deficit_paragraph = next(
        p for p in one_deficit_costs.paragraphs if "acre(s) on average" in p
    )
    assert "falls short in 1 month(s)" in one_deficit_paragraph
    assert "bought at the configured market price" in one_deficit_paragraph


def test_overview_lists_each_single_youngstock_cohort() -> None:
    assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    result = run_simulation(assumptions, with_break_even=False)
    cases = [
        ("male_kids", "plus 1 kids, 0 weaners and 0 growers"),
        ("female_weaners", "plus 0 kids, 1 weaners and 0 growers"),
        ("male_weaners", "plus 0 kids, 1 weaners and 0 growers"),
        ("female_growers", "plus 0 kids, 0 weaners and 1 growers"),
    ]

    for field, expected in cases:
        changed = assumptions.model_copy(deep=True)
        setattr(changed.herd, field, 1)
        overview = next(
            section
            for section in build_narrative_report(changed, result)
            if section.key == "overview"
        )
        assert expected in overview.paragraphs[0]


def test_overview_joins_purchase_and_sale_event_summaries() -> None:
    assumptions = SimulationAssumptions(
        meta=MetaAssumptions(horizon_months=12),
        events=[
            HerdEventAssumptions(
                month=2,
                kind="purchase",
                animal_class="female_kid",
                count=2,
            ),
            HerdEventAssumptions(
                month=3,
                kind="sale",
                animal_class="doe",
                count=1,
            ),
        ],
    )
    result = run_simulation(assumptions, with_break_even=False)
    overview = next(item for item in result.narrative_report if item.key == "overview")

    assert (
        "You have scheduled 2 herd event(s) along the way — buy 2 head and sell 1 head."
        in overview.paragraphs[0]
    )


def test_optimizer_report_never_labels_an_infeasible_plan_recommended() -> None:
    a = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    a.optimization.max_candidates = 3
    a.optimization.maximum_project_cost = 0.0
    result = run_simulation(a, with_break_even=False, with_optimization=True)
    assert result.optimization is not None and result.optimization.recommended is None
    section = next(item for item in result.narrative_report if item.key == "optimization")
    assert section.paragraphs == [
        "None of the 3 tested plans met every configured financing, liquidity, capacity and "
        "DSCR constraint. No plan is labelled as recommended; revise the constraints or "
        "economics before acting."
    ]
    assert section.figures == {
        "objective": "balanced",
        "evaluated_candidates": 3.0,
        "feasible_candidates": 0.0,
    }


def test_optimizer_report_exposes_the_complete_recommended_plan() -> None:
    assumptions = SimulationAssumptions(meta=MetaAssumptions(horizon_months=12))
    result = run_simulation(assumptions, with_break_even=False)
    recommended = OptimizationCandidate(
        rank=1,
        starting_does=42,
        starting_bucks=2,
        max_breeding_does=60,
        sale_age_months=10,
        female_retention_fraction=0.65,
        loan_fraction=0.40,
        festival_hold_months=2,
        max_services_before_cull=2,
        project_cost=900_000.0,
        capacity_places=80.0,
        projected_peak_head=70.0,
        npv=250_000.0,
        irr=0.20,
        min_dscr=1.35,
        minimum_cash_balance=10_000.0,
        funding_gap=0.0,
        feasible=True,
    )
    result = result.model_copy(
        update={
            "optimization": OptimizationResult(
                objective="npv",
                evaluated_candidates=7,
                feasible_candidates=2,
                baseline=recommended.model_copy(update={"rank": 0}),
                recommended=recommended,
            )
        }
    )

    section = next(
        item for item in build_narrative_report(assumptions, result) if item.key == "optimization"
    )

    assert section.title == "Decision optimization"
    assert section.paragraphs == [
        "Under the npv objective, the highest-ranked feasible plan starts with 42 does and "
        "2 bucks, targets 60 breeding does, sells at 10 months, retains 65.0% of eligible "
        "females and uses 40.0% debt. Its NPV is ₹2.50 lakh with a minimum DSCR of 1.35."
    ]
    assert section.figures == {
        "objective": "npv",
        "evaluated_candidates": 7.0,
        "feasible_candidates": 2.0,
        "recommended_npv": 250_000.0,
        "recommended_starting_does": 42.0,
        "recommended_min_dscr": 1.35,
    }

    assert result.optimization is not None
    no_debt_recommendation = result.model_copy(
        update={
            "optimization": result.optimization.model_copy(
                update={"recommended": recommended.model_copy(update={"min_dscr": None})}
            )
        }
    )
    no_debt_section = next(
        item
        for item in build_narrative_report(assumptions, no_debt_recommendation)
        if item.key == "optimization"
    )
    assert no_debt_section.title == "Decision optimization"
    assert no_debt_section.paragraphs[0].endswith("with a minimum DSCR of N/A.")


def test_payback_explanation_says_never_covers_when_no_payback() -> None:
    # A loss-making run (heavy hired labour) never covers its equity; the
    # calibrated defaults now reach a terminal-value close at month 120.
    a = SimulationAssumptions()
    a.costs.labour_per_month = 42000.0
    res = run_simulation(a, with_break_even=False)
    assert res.metrics.payback_month is None
    entry = next(e for e in res.metric_explanations if e.key == "payback_month")
    assert "never covers" in entry.explanation
    assert entry.figures["payback_month"] is None


def test_payback_discloses_when_only_terminal_value_closes_the_gap() -> None:
    """A payback that lands in the final month is usually the terminal
    recovery closing the gap: the disclosure (and its terminal_driven figure)
    must say so, or a lifetime of losses reads as 'paid back'."""
    a = SimulationAssumptions()
    a.sales.meat_price_per_kg = 440.0
    res = run_simulation(a, with_break_even=False)
    assert res.metrics.payback_month == a.meta.horizon_months
    entry = next(e for e in res.metric_explanations if e.key == "payback_month")
    assert entry.figures["terminal_driven"] == 1.0
    assert "payback by liquidation" in entry.explanation
    assert f"{_inr(res.metrics.terminal_value)}" in entry.explanation
    # A genuinely operating payback earlier in the horizon carries no such note.
    strong = SimulationAssumptions()
    strong.sales.meat_price_per_kg = 850.0
    strong_res = run_simulation(strong, with_break_even=False)
    strong_entry = next(e for e in strong_res.metric_explanations if e.key == "payback_month")
    assert strong_entry.figures["terminal_driven"] == 0.0
    assert "liquidation" not in strong_entry.explanation
