"""Current-release seeded uncertainty reports retain recorded public values.

The references come from actual native ordinary JSON runs in the frozen B6
release, with seed 7/42, 24 months and 30/10 runs. Production promises fixed draw
order and seeded replay; this regression protects that release's public report
compatibility. Intentional algorithm or assumption-default changes require a
reviewed new native reference. No bootstrap count or salt is asserted.

Immutable reference provenance: domain32-bootstrap-cdf-native-json-probe/
871dffeddda741c6ab598d4266e86783/original.json, plus completion-source-review/
735acf43e3ed47b19a3c7b9790887174/review.json. These scratch documents are audit
bindings; this test neither reads them nor substitutes their result at runtime.

Re-recorded for model 3.6.0 (planning-04, an intentional algorithm change):
males held for Bakrid now age with the festival month before the holding pen
is sold. These 24-month runs from January 2026 price Bakrid in months 5 and 17
with the default 2-month hold, so in every seeded draw the held pens sell a
month heavier, and every bound below rises by about ₹3.5k-6.5k (the seed-7 NPV
p50 interval moved from [-529,283, -456,442] to [-524,445, -451,028]). The draw
order and seeded replay are unchanged: running the same two payloads with the
planning-04 reorder reverted reproduces the previous reference values exactly.

Re-recorded for model 3.8.0 (planning-02, an intentional default change): the
Bakrid premium is paid only for animals of Qurbani age (12 months; males and
cull bucks by default) and the default festival hold rises from 2 to 5
months, keeping only males who reach 12 by the festival. In these runs the
month-5 Bakrid sells nothing and the month-17 one sells about 10 qualifying
head out of 15; the 9-month finishers and doelings sold in month 17 lose the
uplift and the longer hold adds feed, so every bound falls by about
₹6k-30k (the seed-7 NPV p50 interval moved from [-524,445, -451,028] to
[-550,258, -475,650]). The draw order and seeded replay are unchanged:
running the same two payloads with the old 2-month hold, the age gate off
(festival_min_age_months 0) and the pre-planning-02 rule patched in (every
young animal takes the festival price, no cull does) reproduces the previous
reference values exactly.
"""

from __future__ import annotations

import json

import pytest

from app.simulation.assumptions import SimulationAssumptions
from app.simulation.engine import run_simulation

_RELEASE_REPORTS: tuple[tuple[int, int, dict[str, list[float]], dict[str, float]], ...] = (
    (
        30,
        7,
        {
            "npv_p5_ci": [-668229.8579350137, -576485.0865739232],
            "npv_p50_ci": [-550257.6622257201, -475650.05629875],
            "npv_p95_ci": [-398895.73661149316, -254491.07352800522],
            "minimum_cash_p5_ci": [-493544.2693620551, -421957.53667216026],
        },
        {
            "npv_p5_ci_low": -668229.8579350137,
            "npv_p5_ci_high": -576485.0865739232,
            "npv_p50_ci_low": -550257.6622257201,
            "npv_p50_ci_high": -475650.05629875,
            "npv_p95_ci_low": -398895.73661149316,
            "npv_p95_ci_high": -254491.07352800522,
        },
    ),
    (
        10,
        42,
        {
            "npv_p5_ci": [-591405.7549259478, -509125.5674931581],
            "npv_p50_ci": [-541061.872156767, -427527.8045221274],
            "npv_p95_ci": [-450219.88026424777, -361942.6626606364],
            "minimum_cash_p5_ci": [-481348.94678746694, -380403.5425643037],
        },
        {
            "npv_p5_ci_low": -591405.7549259478,
            "npv_p5_ci_high": -509125.5674931581,
            "npv_p50_ci_low": -541061.872156767,
            "npv_p50_ci_high": -427527.8045221274,
            "npv_p95_ci_low": -450219.88026424777,
            "npv_p95_ci_high": -361942.6626606364,
        },
    ),
)


@pytest.mark.parametrize(
    ("runs", "seed", "expected_ci", "expected_figures"),
    _RELEASE_REPORTS,
    ids=("thirty-runs-seed-seven", "ten-runs-seed-forty-two"),
)
def test_current_release_seeded_uncertainty_report_matches_native_reference(
    runs: int,
    seed: int,
    expected_ci: dict[str, list[float]],
    expected_figures: dict[str, float],
) -> None:
    payload = {
        "meta": {"horizon_months": 24, "start_year_month": "2026-01"},
        "risk": {"monte_carlo_runs": runs, "seed": seed},
    }
    assumptions = SimulationAssumptions.model_validate_json(json.dumps(payload))
    result = run_simulation(assumptions, with_break_even=False, with_monte_carlo=True).model_dump(
        mode="json"
    )
    monte_carlo = result["monte_carlo"]
    assert monte_carlo["runs"] == runs
    assert monte_carlo["seed"] == seed
    actual_ci = {field: monte_carlo[field] for field in expected_ci}
    assert actual_ci == expected_ci
    risks = next(section for section in result["narrative_report"] if section["key"] == "risks")
    actual_figures = {field: risks["figures"][field] for field in expected_figures}
    assert actual_figures == expected_figures
