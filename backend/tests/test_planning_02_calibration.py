"""planning-02: 'Use farm records' strips the Bakrid premium only from the
sales the projection will put it back on.

Calibration divides Bakrid-month sale prices by (1 + uplift) so the engine,
which re-applies the uplift in festival months, does not count the premium
twice. Before planning-02 the engine re-applied it to every young-stock sale,
so every Bakrid-month observation was deflated. Now the engine applies it only
to animals that qualify (old enough, and male unless the scope is 'all'), and
to culls within the scope. Calibration mirrors that with the same rule
(market.festival_price_applies):

- a 9-month male's Bakrid-month sale keeps its price (he never earned the
  premium, and the projection will not add it back; planning-03 names this
  rule for the young-stock side);
- a 13-month male's is deflated, and so is a sale whose age is unknown (as
  before this change: the conservative reading for a lender's projection);
- a doeling's keeps its price under the default 'males' scope;
- a cull buck's Bakrid-month price is deflated, because the projection now
  adds the uplift to cull bucks sold at Bakrid; a cull doe's is kept.

The farm-local date is frozen at 15 June 2026, so the 12-month lookback holds
the May 2026 Bakrid month (28 May 2026, the embedded calendar).
"""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal, Farm
from app.services.simulation_calibration import calibrate_farm_assumptions
from app.simulation.engine import MODEL_VERSION

from .conftest import owner_with_farm

FROZEN = date(2026, 6, 15)
BAKRID_MONTH_SALE = date(2026, 5, 20)
DEFLATOR = 1.0 / 1.35

# The evidence methods (services/simulation_calibration.py). The frontend maps
# these exact sentences to Telugu (lib/simulation-evidence-text.ts), so they
# are pinned whole, and the frontend's copy is checked below.
SALE_METHOD = (
    "Median sale amount divided by latest pre-sale recorded live weight, scaled by the mean "
    "of the fitted seasonal curve when available (Bakrid-month sales of the animals the "
    "Bakrid price applies to deflated to the plain market level when festival pricing will "
    "re-apply the premium)"
)
CULL_METHOD = (
    "Median cull sale amount divided by latest pre-sale live weight (Bakrid-month culls the "
    "Bakrid price applies to deflated to the plain market level when festival pricing will "
    "re-apply the premium)"
)
FRONTEND_COPY = (
    Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "simulation-evidence-text.ts"
)


@pytest.fixture()
def frozen_calibration_date(monkeypatch: pytest.MonkeyPatch) -> date:
    monkeypatch.setattr("app.services.simulation_calibration.today", lambda _timezone: FROZEN)
    return FROZEN


def _sold(
    farm_id: int,
    tag: str,
    *,
    sex: str,
    born: date | None,
    price_per_kg: float,
    kg: float = 25.0,
    status: str = "SOLD",
) -> Animal:
    values: dict[str, Any] = {
        "farm_id": farm_id,
        "tag_number": tag,
        "sex": sex,
        "status": status,
        "status_date": BAKRID_MONTH_SALE,
        "source": "PURCHASED",
        "current_bucket": "MALE_KIDS" if sex == "M" else "FOUNDATION",
        "date_of_birth": born,
        "sale_price": Decimal(str(round(price_per_kg * kg, 2))),
        "sale_weight_kg": Decimal(str(kg)),
    }
    return Animal(**values)


async def _calibrate(farm_id: int, animals: list[Animal]) -> Any:
    async with get_sessionmaker()() as db:
        db.add_all(animals)
        await db.commit()
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return await calibrate_farm_assumptions(
            db, farm, breed="osmanabadi", system="stall_fed", lookback_months=12
        )


@pytest.mark.parametrize(
    ("sex", "born", "observed", "expected"),
    [
        # 9 months at the sale: kept at ₹400 (the pre-fix calibration gave ₹296.30).
        ("M", date(2025, 8, 10), 400.0, 400.0),
        # 13 months: the observed ₹540 carried the premium, so ₹400.
        ("M", date(2025, 4, 10), 540.0, 540.0 * DEFLATOR),
        # A doeling of 13 months under the default 'males' scope: kept.
        ("F", date(2025, 4, 10), 400.0, 400.0),
        # No recorded age: deflated, as before.
        ("M", None, 540.0, 540.0 * DEFLATOR),
    ],
    ids=["nine-month-male", "yearling-male", "yearling-female", "unknown-age"],
)
async def test_only_a_sale_the_bakrid_price_applies_to_loses_the_premium(
    client: httpx.AsyncClient,
    frozen_calibration_date: date,
    sex: str,
    born: date | None,
    observed: float,
    expected: float,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    calibration = await _calibrate(
        farm_id,
        [
            _sold(farm_id, f"S-{index}", sex=sex, born=born, price_per_kg=observed)
            for index in range(5)
        ],
    )
    assert calibration.assumptions.sales.meat_price_per_kg == pytest.approx(expected, rel=1e-9)
    evidence = {item.path: item for item in calibration.evidence}
    assert evidence["sales.meat_price_per_kg"].sample_size == 5
    assert evidence["sales.meat_price_per_kg"].method == SALE_METHOD


async def test_a_bakrid_month_cull_buck_loses_the_premium_and_a_cull_doe_keeps_it(
    client: httpx.AsyncClient, frozen_calibration_date: date
) -> None:
    """Three spent bucks culled in the Bakrid month at ₹324/kg (₹240 plus the
    35% premium) calibrate a ₹240/kg cull buck price, which the projection
    lifts back to ₹324 in festival months only. Three cull does at ₹297/kg
    keep it: under 'males' the projection never adds the premium to a doe."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    calibration = await _calibrate(
        farm_id,
        [
            *(
                _sold(
                    farm_id,
                    f"CB-{index}",
                    sex="M",
                    born=date(2021, 1, 1),
                    price_per_kg=324.0,
                    kg=35.0,
                    status="CULLED",
                )
                for index in range(3)
            ),
            *(
                _sold(
                    farm_id,
                    f"CD-{index}",
                    sex="F",
                    born=date(2021, 1, 1),
                    price_per_kg=297.0,
                    kg=33.0,
                    status="CULLED",
                )
                for index in range(3)
            ),
        ],
    )
    sales = calibration.assumptions.sales
    assert sales.cull_buck_price_per_kg == pytest.approx(240.0, rel=1e-9)
    assert sales.cull_doe_price_per_kg == pytest.approx(297.0, rel=1e-9)
    evidence = {item.path: item for item in calibration.evidence}
    assert evidence["sales.cull_buck_price_per_kg"].method == CULL_METHOD
    assert evidence["sales.cull_doe_price_per_kg"].method == CULL_METHOD
    assert MODEL_VERSION == "3.8.0"


def test_the_frontend_translates_both_evidence_methods_by_their_exact_sentences() -> None:
    if not FRONTEND_COPY.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/simulation-evidence-text.ts not present")
    source = FRONTEND_COPY.read_text(encoding="utf-8")
    assert f'"{SALE_METHOD}": "simulation.evidence.method.salePrice"' in source
    assert f'"{CULL_METHOD}": "simulation.evidence.method.cullPrice"' in source
