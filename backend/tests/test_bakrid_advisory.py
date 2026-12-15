"""Bakrid advisory on the dashboard (services/dashboard.bakrid_hold_advisory).

Since planning-02 the advice follows the Qurbani age: a male who will be at
least 12 months (and under 24) on the next Bakrid is worth selling to a
Qurbani buyer in the 1-3 weeks before it (``bakrid_hold``), and one who
finishes (9 months) by then but will still be under 12 is too young for the
premium and is sold when ready (``too_young_count``, or ``bakrid_too_young``
when only such males finish). It used to count the males whose 9-month
finish fell in the two months before Bakrid and say 'hold for the festival
price', though on the day they were only 9-11 months old.
test_planning_02_bakrid_advisory.py holds the edge cases.

The advice is given only in the 5 months before Bakrid
(test_planning_02_advice_window.py); this file's frozen dates (2026-03-01,
and 2034-01-15 for the month-end edges) are inside that window.
"""

from datetime import date, timedelta
from typing import Any

import httpx
import pytest

from app.services.dashboard import next_bakrid_date
from app.utils import today

from .conftest import owner_with_farm, provisioned_worker_login
from .type_helpers import json_object

FROZEN = date(2026, 3, 1)
NEXT_BAKRID = "2026-05-28"  # simulation/market.py calendar, verified year


@pytest.fixture()
def frozen_business_date(monkeypatch: pytest.MonkeyPatch) -> date:
    """Pin the farm-local business date the advisory computes against."""

    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return FROZEN

    monkeypatch.setattr("app.services.dashboard.today", frozen_today)
    return FROZEN


def iso_days_ago(days: int) -> str:
    return (today() - timedelta(days=days)).isoformat()


async def make_animal(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    tag: str,
    *,
    sex: str,
    date_of_birth: str,
) -> dict[str, Any]:
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "PURCHASED",
            # Finishing males live in MALE_KIDS: FOUNDATION, the doelings'
            # pen, takes no new male (UI decision 7).
            "current_bucket": "MALE_KIDS" if sex == "M" else "FOUNDATION",
            "date_of_birth": date_of_birth,
            "historical_import_reason": "Bakrid advisory test fixture",
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def change_status(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    animal_id: int,
    new_status: str,
    **extra: object,
) -> None:
    resp = await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": new_status, "date": today().isoformat(), **extra},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text


def test_next_bakrid_date_walks_the_calendar() -> None:
    assert next_bakrid_date(date(2026, 5, 27)) == date(2026, 5, 28)
    assert next_bakrid_date(date(2026, 5, 28)) == date(2027, 5, 17)  # same-day looks ahead
    assert next_bakrid_date(date(2050, 8, 28)) is None  # beyond the calendar: no next date


async def test_bakrid_hold_advisory_counts_qurbani_age_and_too_young_males(
    client: httpx.AsyncClient, frozen_business_date: date
) -> None:
    headers = await owner_with_farm(client)
    # On Bakrid (2026-05-28): of Qurbani age when born 2024-05-29..2025-05-28,
    # finished but too young when born 2025-05-29..2025-08-28.
    await make_animal(client, headers, "BK-Q", sex="M", date_of_birth="2025-04-01")  # 13.9 mo ✓
    await make_animal(client, headers, "BK-A", sex="M", date_of_birth="2025-07-15")  # 10.4: young
    await make_animal(client, headers, "BK-B", sex="M", date_of_birth="2024-01-01")  # 28: adult ✗
    await make_animal(client, headers, "BK-C", sex="M", date_of_birth="2025-08-01")  # 9.9: young
    await make_animal(
        client, headers, "BK-D", sex="M", date_of_birth="2025-09-01"
    )  # 8.9: no finish
    await make_animal(client, headers, "BK-DOE", sex="F", date_of_birth="2025-04-01")  # not male
    sold = await make_animal(client, headers, "BK-SOLD", sex="M", date_of_birth="2025-04-01")
    await change_status(client, headers, sold["id"], "SOLD", sale_price=8000.0)

    dashboard = await client.get("/api/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    advisory = dashboard.json()["advisory"]
    assert advisory is not None
    assert advisory["key"] == "bakrid_hold"
    assert advisory["args"] == {
        "count": 1,
        "festival_date": NEXT_BAKRID,
        "min_age_months": 12,
        "too_young_count": 2,
    }


async def test_bakrid_hold_advisory_absent_without_qualifying_males(
    client: httpx.AsyncClient, frozen_business_date: date
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "BK-E", sex="M", date_of_birth="2024-01-01")
    await make_animal(client, headers, "BK-DOE-2", sex="F", date_of_birth="2025-07-15")

    dashboard = await client.get("/api/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["advisory"] is None


async def test_bakrid_hold_advisory_follows_the_animals_view_gate(
    client: httpx.AsyncClient, frozen_business_date: date
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "BK-F", sex="M", date_of_birth="2025-07-15")

    # A dashboard-only worker (no animals.view) must not learn herd composition.
    role = await client.post(
        "/api/team/roles",
        json={"name": "Dashboard Only", "permissions": ["dashboard.view"]},
        headers=headers,
    )
    assert role.status_code == 201, role.text
    worker = await client.post(
        "/api/team/workers",
        json={
            "name": "Watcher",
            "email": "watcher@farm.in",
            "password": "workerpass123",
            "role_id": role.json()["id"],
        },
        headers=headers,
    )
    assert worker.status_code == 201, worker.text
    watcher, _ = await provisioned_worker_login(client, "watcher@farm.in", "workerpass123")
    watcher = watcher | {"X-Farm-Id": headers["X-Farm-Id"]}

    dashboard = await client.get("/api/dashboard", headers=watcher)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["advisory"] is None


async def test_bakrid_age_edges_are_calendar_dates_at_a_month_end_festival(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-10-01 audit, 03-5: PostgreSQL interval month-addition overflows
    the day FORWARD (2033-05-31 + 9 months → 2034-03-03) where utils.add_months
    clamps to the month's end. Since planning-02 every edge is worked out in
    Python, back from the festival day with add_months, and compared with the
    date of birth: no interval arithmetic remains to drift. The edges are
    completed months, as ``_age_months`` counts them, so at a month-end
    festival (2034-02-28) a male born 2033-02-28 is 12 (of Qurbani age), one
    born 2033-05-28 is 9 (finished, too young), and one born 2033-05-31 has
    not completed 9 months (no advice)."""
    from app.db import get_sessionmaker
    from app.models import Animal, Farm
    from app.services.dashboard import bakrid_hold_advisory

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])

    frozen = date(2034, 1, 15)  # next Bakrid: 2034-02-28 (embedded calendar)

    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return frozen

    monkeypatch.setattr("app.services.dashboard.today", frozen_today)

    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        # Direct rows: the animals API's real-clock future-date guard would
        # refuse 2033 birth dates; the advisory math is what is under test.
        for tag, born in (
            ("BK-YEAR", date(2033, 2, 28)),
            ("BK-NINE", date(2033, 5, 28)),
            ("BK-MONTH-END", date(2033, 5, 31)),
        ):
            db.add(
                Animal(
                    farm_id=farm_id,
                    tag_number=tag,
                    sex="M",
                    status="ACTIVE",
                    source="PURCHASED",
                    current_bucket="MALE_KIDS",
                    date_of_birth=born,
                )
            )
        await db.commit()
        advisory = await bakrid_hold_advisory(db, farm)

    assert advisory == {
        "key": "bakrid_hold",
        "args": {
            "count": 1,
            "festival_date": "2034-02-28",
            "min_age_months": 12,
            "too_young_count": 1,
        },
    }


EOF_MARKER_NOT_USED = None
