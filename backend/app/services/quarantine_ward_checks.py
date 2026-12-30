"""The brucellosis cohort's blood tests (quarantine-v2 round B; R39, R44).

Repair 5: who is asked, and when, is a want of the one settle step
(services/quarantine_wants.cohort_wants): a doeling that turned 6 months after
the day-30 visit, a male kept for breeding, a bought goat of the herd that was
never tested. So is penning a male of 4 months apart (separation_wants). This
module is the cadence's name for one sweep of a farm.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession


async def ensure_cohort_rbpt(db: AsyncSession, farm_id: int, day: date) -> int:
    """One sweep of the farm's quarantine; how many duties it booked. It never
    waits: a ward another request holds is left for the next sweep (R89)."""
    from .quarantine_settle import settle_quarantine

    return len((await settle_quarantine(db, farm_id, day=day, sweep=True)).created)


__all__ = ["ensure_cohort_rbpt"]
