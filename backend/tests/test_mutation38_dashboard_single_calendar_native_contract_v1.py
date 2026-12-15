"""One independently dated male on the Qurbani-age edge (planning-02): born
exactly a year before the next Bakrid, he is of Qurbani age on the day.

The advice is given only in the 5 months before Bakrid (the projection's
default festival hold), so on the farm's real day the test expects it only
inside that window and, before it opens, checks the same edge with the day
frozen at the window's opening day.

(It used to pin the old advice's 9-month finish edge: a male finishing in
the two months before Bakrid was counted for 'hold for the festival price',
though he was only 9-11 months old on the day.)"""

from calendar import monthrange
from datetime import date

import httpx
import pytest
from sqlalchemy import Date, cast, func, select

from app.db import get_sessionmaker
from app.models import Animal, Farm
from app.services.dashboard import bakrid_hold_advisory
from app.simulation.market import bakrid_occurrences

from .conftest import owner_with_farm


def shift_month(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    month += 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


async def test_native_single_male_born_a_year_before_bakrid_is_of_qurbani_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="mutation-dashboard-single-calendar@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        day = (
            await db.execute(
                select(cast(func.timezone(Farm.timezone, func.now()), Date)).where(
                    Farm.id == farm_id
                )
            )
        ).scalar_one()
        assert isinstance(day, date)
        festival = next(
            entry.observed_on for entry in bakrid_occurrences() if entry.observed_on > day
        )
        born = shift_month(festival, -12)
        # A year before the festival is before the previous Bakrid (about 11
        # days less than a year earlier), so he is always already born.
        assert born <= day
        assert shift_month(born, 12) == festival
        assert shift_month(born, 11) < festival
        db.add(
            Animal(
                farm_id=farm_id,
                tag_number="SINGLE-QURBANI-AGE",
                sex="M",
                source="BORN",
                date_of_birth=born,
                birth_type="SINGLE",
                birth_weight=2.5,
                current_bucket="MALE_KIDS",
            )
        )
        await db.commit()
    expected = {
        "key": "bakrid_hold",
        "args": {
            "count": 1,
            "festival_date": festival.isoformat(),
            "min_age_months": 12,
            "too_young_count": 0,
        },
    }
    from app.simulation.assumptions import DEFAULT_FESTIVAL_HOLD_MONTHS

    opens = shift_month(festival, -DEFAULT_FESTIVAL_HOLD_MONTHS)
    response = await client.get("/api/dashboard", headers=owner)
    assert response.status_code == 200, response.text
    # `day` comes from PostgreSQL's clock and the service reads Python's: a
    # run that crosses farm-local midnight on the window's opening day (or on
    # Bakrid day) could see two different days. The chance is negligible.
    assert response.json()["advisory"] == (expected if day >= opens else None)
    if day < opens:
        # Before the window opens the real calendar gives no advice, so the
        # edge is checked with the day frozen at the opening day: the same
        # festival (the previous Bakrid < day < opens < festival), and the
        # male is born on or before day.
        monkeypatch.setattr("app.services.dashboard.today", lambda _tz: opens)
        async with get_sessionmaker()() as db:
            farm = await db.get(Farm, farm_id)
            assert farm is not None
            assert await bakrid_hold_advisory(db, farm) == expected
