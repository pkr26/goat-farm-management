"""planning-02 (domain-osmanabadi-telangana-9): the dashboard's Bakrid advice
follows the Qurbani age, not the 9-month finish.

The old advisory counted males whose 9-month finish fell in the two months
before Bakrid and said 'hold for the festival price': on Bakrid day they were
9-11 months old, and Qurbani buyers (the Hanafi rule most Telangana buyers
follow: a goat must have completed one year) turn them away. Now:

- ``bakrid_hold`` counts ACTIVE males in the meat pens (not in BREEDING and not
  kept as a sire) who will be at least 12 months and under 24 months old on
  Bakrid day, and the dashboard advises selling them in the 1-3 weeks before
  the festival; its args carry ``min_age_months`` and ``too_young_count``;
- the males who reach the 9-month finish by Bakrid but will still be under 12
  months on the day are counted apart (``too_young_count``), so the owner is
  told to sell them when they are ready rather than hold them; when they are
  the only ones, the advisory is ``bakrid_too_young``, a key an older client
  ignores instead of reading it as 'hold';
- the age edges are calendar dates worked out in Python (a male born exactly
  12 months before Bakrid is 12 on the day), so PostgreSQL interval
  arithmetic never moves an edge.

The farm-local business date is frozen at 1 March 2027, the finding's own
scenario: the next Bakrid is 17 May 2027 (the embedded calendar). That date
is inside the advice window: the advice is given only in the 5 months before
Bakrid (test_planning_02_advice_window.py).
"""

from datetime import date
from typing import Any

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal, Farm
from app.services.dashboard import bakrid_hold_advisory

from .conftest import owner_with_farm

FROZEN = date(2027, 3, 1)
BAKRID = "2027-05-17"


@pytest.fixture()
def frozen_business_date(monkeypatch: pytest.MonkeyPatch) -> date:
    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return FROZEN

    monkeypatch.setattr("app.services.dashboard.today", frozen_today)
    return FROZEN


def _animal(farm_id: int, tag: str, born: date | None, **fields: Any) -> Animal:
    values: dict[str, Any] = {
        "farm_id": farm_id,
        "tag_number": tag,
        "sex": "M",
        "status": "ACTIVE",
        "source": "PURCHASED",
        "current_bucket": "MALE_KIDS",
        "date_of_birth": born,
    }
    values.update(fields)
    return Animal(**values)


async def _advisory(farm_id: int, animals: list[Animal]) -> dict[str, Any] | None:
    async with get_sessionmaker()() as db:
        db.add_all(animals)
        await db.commit()
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return await bakrid_hold_advisory(db, farm)


async def test_males_of_qurbani_age_on_bakrid_day_are_counted_and_the_young_apart(
    client: httpx.AsyncClient, frozen_business_date: date
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    advisory = await _advisory(
        farm_id,
        [
            # Exactly 12 months on 17 May 2027: completed a year, counted.
            _animal(farm_id, "Q-EDGE", date(2026, 5, 17)),
            # A day short of 24 months on the day: still a meat-pen male.
            _animal(farm_id, "Q-OLD", date(2025, 5, 18)),
            # A fattening batch still in quarantine today is out by Bakrid.
            _animal(farm_id, "Q-QUAR", date(2026, 2, 1), current_bucket="QUARANTINE"),
            # Exactly 24 months: an adult, not a meat-pen yearling.
            _animal(farm_id, "Q-24", date(2025, 5, 17)),
            # A day short of 12 months on the day: too young for Qurbani.
            _animal(farm_id, "Y-EDGE", date(2026, 5, 18)),
            # Exactly 9 months on the day: finished, but too young.
            _animal(farm_id, "Y-FIN", date(2026, 8, 17)),
            # Not 9 months by Bakrid: no finish, no advice.
            _animal(farm_id, "KID", date(2026, 8, 18)),
            # Sires: the BREEDING pen, and a male kept for breeding.
            _animal(farm_id, "SIRE-PEN", date(2026, 1, 1), current_bucket="BREEDING"),
            _animal(farm_id, "KEPT", date(2026, 1, 1), retain_as_sire=True),
            _animal(farm_id, "DOE", date(2026, 1, 1), sex="F", current_bucket="FOUNDATION"),
            _animal(
                farm_id,
                "SOLD",
                date(2026, 1, 1),
                status="SOLD",
                status_date=date(2027, 2, 1),
            ),
            _animal(farm_id, "NO-DOB", None),
        ],
    )
    assert advisory == {
        "key": "bakrid_hold",
        "args": {
            "count": 3,
            "festival_date": BAKRID,
            "min_age_months": 12,
            "too_young_count": 2,
        },
    }


async def test_the_findings_march_males_are_never_told_to_hold(
    client: httpx.AsyncClient, frozen_business_date: date
) -> None:
    """The audit's scenario: in March 2027 the old dashboard told the owner to
    hold 25 males born mid-June to mid-August 2026 for Bakrid. They are 9-11
    months old on 17 May 2027: the advice is now the 'too young' notice,
    under its own key."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    born = [date(2026, 6, 15), date(2026, 7, 1), date(2026, 7, 15), date(2026, 8, 15)]
    advisory = await _advisory(
        farm_id, [_animal(farm_id, f"JUN-AUG-{index}", day) for index, day in enumerate(born)]
    )
    assert advisory == {
        "key": "bakrid_too_young",
        "args": {"count": 4, "festival_date": BAKRID, "min_age_months": 12},
    }


async def test_no_advice_without_a_male_finishing_or_of_qurbani_age(
    client: httpx.AsyncClient, frozen_business_date: date
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    advisory = await _advisory(
        farm_id,
        [
            _animal(farm_id, "KID", date(2026, 12, 1)),
            _animal(farm_id, "ADULT", date(2024, 1, 1)),
            _animal(farm_id, "SIRE", date(2026, 1, 1), current_bucket="BREEDING"),
        ],
    )
    assert advisory is None


async def test_the_dashboard_serves_the_advice(
    client: httpx.AsyncClient, frozen_business_date: date
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        db.add_all(
            [
                _animal(farm_id, "Q-1", date(2026, 4, 1)),
                _animal(farm_id, "Y-1", date(2026, 7, 1)),
            ]
        )
        await db.commit()
    response = await client.get("/api/dashboard", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["advisory"] == {
        "key": "bakrid_hold",
        "args": {
            "count": 1,
            "festival_date": BAKRID,
            "min_age_months": 12,
            "too_young_count": 1,
        },
    }
