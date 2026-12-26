"""Pin the farm's business day for a test (hfu-08 verification round 1).

The herd credit's reach rule depends on the calendar: a round snapshotted on
day S looks to the programme's next whole-herd round after S
(herd_series.next_whole_herd_round_date). A test that derives its doses from
the real ``today()`` therefore passes on some days and fails on others (from
March 2027 for FMD, May 2027 for ET). ``pin_business_day`` fixes the day the
app reads:

* ``today`` in every loaded ``app.*`` module that imported app.utils.today
  (the FarmCalendar pattern of tests/test_health_fu_01_independent.py), and
  in the test modules named in ``modules``;
* ``utcnow`` in app.services.health_rounds (a round's snapshot_at and each
  addition's added_at) and app.services.tasks (completed_at), set to 06:00
  IST on the pinned day, so a round the code declares or closes during the
  test (a void catch-up included) is stamped on that day too.

Token and session clocks (app.security, app.api.auth) stay real: a token's
expiry is checked against the real clock.
"""

from __future__ import annotations

import sys
from datetime import date, datetime
from types import ModuleType

import pytest

from app import utils as app_utils
from app.utils import DEFAULT_BUSINESS_TIMEZONE

# Modules whose clock must stay real (token expiry, session lifetimes).
_REAL_CLOCK_MODULES = frozenset({"app.security", "app.api.auth"})


def farm_morning(day: date) -> datetime:
    """06:00 IST on ``day`` as the naive UTC instant the app stores."""
    return datetime(day.year, day.month, day.day, 0, 30)


def pin_business_day(
    monkeypatch: pytest.MonkeyPatch, day: date, *, modules: tuple[ModuleType, ...] = ()
) -> date:
    """Make ``day`` the farm's business day for the rest of the test.

    ``modules``: test modules whose own ``today`` (imported from app.utils)
    must read the pinned day as well. Returns ``day``.
    """
    real_today = app_utils.today

    def pinned_today(timezone_name: str = DEFAULT_BUSINESS_TIMEZONE) -> date:
        del timezone_name
        return day

    for name, module in list(sys.modules.items()):
        if name != "app" and not name.startswith("app."):
            continue
        if name in _REAL_CLOCK_MODULES:
            continue
        if getattr(module, "today", None) is real_today:
            monkeypatch.setattr(module, "today", pinned_today)
    for module in modules:
        if getattr(module, "today", None) is real_today:
            monkeypatch.setattr(module, "today", pinned_today)
    morning = farm_morning(day)
    monkeypatch.setattr("app.services.health_rounds.utcnow", lambda: morning)
    monkeypatch.setattr("app.services.tasks.utcnow", lambda: morning)
    return day
