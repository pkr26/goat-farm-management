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
            "npv_p5_ci": [-662050.6770991231, -551832.7686086113],
            "npv_p50_ci": [-524445.3560377338, -451027.88755845313],
            "npv_p95_ci": [-375899.6521702269, -229738.81483774103],
            "minimum_cash_p5_ci": [-469361.0017314046, -394955.84355968697],
        },
        {
            "npv_p5_ci_low": -662050.6770991231,
            "npv_p5_ci_high": -551832.7686086113,
            "npv_p50_ci_low": -524445.3560377338,
            "npv_p50_ci_high": -451027.88755845313,
            "npv_p95_ci_low": -375899.6521702269,
            "npv_p95_ci_high": -229738.81483774103,
        },
    ),
    (
        10,
        42,
        {
            "npv_p5_ci": [-564335.9709848119, -483908.5084860645],
            "npv_p50_ci": [-511165.71135784476, -399246.1922461951],
            "npv_p95_ci": [-423247.1055655331, -340996.19480638136],
            "minimum_cash_p5_ci": [-452805.84276173305, -360885.7122947953],
        },
        {
            "npv_p5_ci_low": -564335.9709848119,
            "npv_p5_ci_high": -483908.5084860645,
            "npv_p50_ci_low": -511165.71135784476,
            "npv_p50_ci_high": -399246.1922461951,
            "npv_p95_ci_low": -423247.1055655331,
            "npv_p95_ci_high": -340996.19480638136,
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
