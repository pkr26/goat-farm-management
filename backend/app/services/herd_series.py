"""The whole-herd vaccination series (hfu-08, register Q1).

The owner's research register of 18 December 2026 (Q1, Q17, CAL-FMD,
CAL-ET-HS, CAL-GOAT-POX; docs/clinical-decisions-2026-12.md) gives each
vaccine that has a whole-herd round one calendar series:

- FMD on 1 March and 1 September;
- ET (Enterotoxaemia) on 1 May;
- PPR and Goat Pox together on 15 December;
- HS, CCPP and Anthrax on 1 May, only on a farm that enables them
  (CONDITIONAL programmes, off by default: register Q5).

``WHOLE_HERD_SERIES`` is that table, and ``next_whole_herd_round_date`` reads
it: a herd round snapshotted on day S credits an earlier dose only while the
dose's due date reaches the programme's next series date after S, less the
reach tolerance (services/health_rounds.PRECREDIT_REACH_TOLERANCE_DAYS).
Only the whole-herd series counts as "next": never a kids' or booster round,
a growing-stock ET repeat, a catch-up, an outbreak, a programme-start or a
first-sweep round. If the growing-stock ET repeats counted, the May round's
next ET round would be four months away, it would credit ET doses up to
seven months old, and adults would go 19 months between ET doses.

A programme with no series on the farm (a CONDITIONAL one not enabled, or one
with no whole-herd round at all) has its next round one repeat interval after
S, so a round credits only its doses from the tolerance before S.

The cadence (services/cadence._CALENDAR_ROUNDS and the anniversary PPR round
of _ensure_ppr_round) does not read this table yet: herd-vaccines-01-cadence
moves the Goat Pox round from 1 November to 15 December with PPR, replaces the
anniversary PPR round with the 15 December one, and then issues every
calendar round from this table. Until then a PPR round of either kind credits
against the coming 15 December (register Q1), so it never re-lists an adult
dosed within the 3-year cycle. The table is its own module because
services/cadence imports services/health_rounds, whose credit reads it.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType

from ..utils import add_months


@dataclass(frozen=True)
class HerdSeries:
    """One programme's whole-herd rounds: (month, day) each year.

    ``conditional``: the series runs only on a farm that enables the
    programme (register Q5: HS, CCPP and Anthrax are off by default).
    """

    dates: tuple[tuple[int, int], ...]
    conditional: bool = False


# Register Q1 (decided 18 December 2026): the series table hfu-08 owns.
WHOLE_HERD_SERIES: Mapping[str, HerdSeries] = MappingProxyType(
    {
        "FMD": HerdSeries(((3, 1), (9, 1))),
        "Enterotoxaemia (ET)": HerdSeries(((5, 1),)),
        "PPR": HerdSeries(((12, 15),)),
        "Goat Pox": HerdSeries(((12, 15),)),
        "Haemorrhagic Septicaemia (HS)": HerdSeries(((5, 1),), conditional=True),
        "CCPP": HerdSeries(((5, 1),), conditional=True),
        "Anthrax": HerdSeries(((5, 1),), conditional=True),
    }
)


def has_whole_herd_series(programme: str, *, enabled: Collection[str] = ()) -> bool:
    """``programme`` has a whole-herd series on the farm: an entry of
    WHOLE_HERD_SERIES, and for a conditional one only when ``enabled``
    names it (nothing enables a conditional programme yet:
    herd-vaccines-02-conditional adds the farm's switch)."""
    series = WHOLE_HERD_SERIES.get(programme)
    return series is not None and (not series.conditional or programme in enabled)


def next_whole_herd_round_date(
    programme: str,
    after_day: date,
    repeat_months: float | None,
    *,
    enabled: Collection[str] = (),
) -> date | None:
    """The first whole-herd round of ``programme`` strictly after ``after_day``.

    A programme with a series on the farm (has_whole_herd_series): its next
    series date after ``after_day`` (a round snapshotted on a series date
    looks to the following one). Otherwise ``after_day`` plus the repeat
    interval (whole months, as add_months counts them), or None when the
    programme has no repeat interval either: such a programme is credited by
    no round.
    """
    if has_whole_herd_series(programme, enabled=enabled):
        candidates = [
            date(year, month, day)
            for year in (after_day.year, after_day.year + 1)
            for month, day in WHOLE_HERD_SERIES[programme].dates
        ]
        return min(candidate for candidate in candidates if candidate > after_day)
    if not repeat_months or repeat_months <= 0:
        return None
    return add_months(after_day, int(repeat_months))
