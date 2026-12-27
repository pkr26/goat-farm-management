"""The whole-herd vaccination series (hfu-08, register Q1).

The owner's research register of 18 December 2026 (Q1, Q17, CAL-FMD,
CAL-ET-HS, CAL-GOAT-POX; docs/clinical-decisions-2026-12.md) gives each
vaccine that has a whole-herd round one calendar series:

- FMD on 1 March and 1 September;
- ET (Enterotoxaemia) on 1 May;
- PPR and Goat Pox together on 15 December;
- HS, CCPP and Anthrax on 1 May, only on a farm that enables them
  (CONDITIONAL programmes, off by default: register Q5).

``WHOLE_HERD_SERIES`` is that table, and it is the one source of the
calendar (herd-vaccines-01-cadence): the cadence (services/cadence) issues a
herd round on every series date of a programme the farm runs that has a
round key (``HerdSeries.round_key``), with that programme as the round's
server-owned component, and ``next_whole_herd_round_date`` reads the same
dates for the credit: a herd round snapshotted on day S credits an earlier
dose only while the dose's due date reaches the programme's next series
date after S, less the reach tolerance
(services/health_rounds.PRECREDIT_REACH_TOLERANCE_DAYS). A conditional
series has no round key until herd-vaccines-02-conditional adds the farm's
switch, so it issues no round.

Only the whole-herd series counts as "next": never a kids' or booster round,
a growing-stock ET repeat, a catch-up, an owed-dose round, an outbreak, a
programme-start round or a farm's first PPR and Goat Pox rounds
(``FIRST_ROUND_KEYS``). If the growing-stock ET repeats counted, the May
round's next ET round would be four months away, it would credit ET doses up
to seven months old, and adults would go 19 months between ET doses.

A farm's first rounds (register Q17, CAL-GOAT-POX; services/cadence
_ensure_first_rounds): until the farm has its first 15 December round of PPR
(or of Goat Pox), each vaccination session (the 1st and the 15th) brings one
first round of that programme for the goats the first rounds do not hold
(health_rounds.first_round_hold_clause).
There is no anniversary PPR round.

A programme with no series on the farm (a CONDITIONAL one not enabled, or one
with no whole-herd round at all) has its next round one repeat interval after
S, so a round credits only its doses from the tolerance before S. The table
is its own module because services/cadence imports services/health_rounds,
whose credit reads it; it imports nothing but utils.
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
    ``round_key``: the title key of the herd round the cadence issues on
    each date (herd-vaccines-01-cadence); None issues no round.
    """

    dates: tuple[tuple[int, int], ...]
    conditional: bool = False
    round_key: str | None = None


# Register Q1 (decided 18 December 2026): the series table hfu-08 owns, and
# the cadence's calendar since herd-vaccines-01-cadence. The May round keeps
# its key, et_hs_premonsoon_round, for its identity and history: it asks ET
# only (register CAL-ET-HS, Q5).
WHOLE_HERD_SERIES: Mapping[str, HerdSeries] = MappingProxyType(
    {
        "FMD": HerdSeries(((3, 1), (9, 1)), round_key="fmd_vaccination_round"),
        "Enterotoxaemia (ET)": HerdSeries(((5, 1),), round_key="et_hs_premonsoon_round"),
        "PPR": HerdSeries(((12, 15),), round_key="ppr_vaccination_round"),
        "Goat Pox": HerdSeries(((12, 15),), round_key="goat_pox_round"),
        "Haemorrhagic Septicaemia (HS)": HerdSeries(((5, 1),), conditional=True),
        "CCPP": HerdSeries(((5, 1),), conditional=True),
        "Anthrax": HerdSeries(((5, 1),), conditional=True),
    }
)

# Register Q17, CAL-GOAT-POX (herd-vaccines-01-cadence): a farm's first PPR
# and Goat Pox rounds, issued at its vaccination sessions until its first
# 15 December round of the programme (services/cadence._ensure_first_rounds).
FIRST_ROUND_KEYS: Mapping[str, str] = MappingProxyType(
    {"PPR": "ppr_first_round", "Goat Pox": "goat_pox_first_round"}
)


def _herd_programme_round_keys() -> Mapping[str, str]:
    """title key -> programme, over every series round key and every
    first-round key; a key named twice is a table error."""
    keys: dict[str, str] = {}
    pairs = [
        (series.round_key, programme)
        for programme, series in WHOLE_HERD_SERIES.items()
        if series.round_key is not None
    ]
    pairs.extend((key, programme) for programme, key in FIRST_ROUND_KEYS.items())
    for key, programme in pairs:
        if key in keys:
            raise ValueError(f"herd round key {key!r} names two programmes")
        keys[key] = programme
    return MappingProxyType(keys)


# The herd rounds whose programme is their title key's (one component each,
# server-owned: services/health.herd_programme_round_programme).
HERD_PROGRAMME_ROUND_KEYS: Mapping[str, str] = _herd_programme_round_keys()


def series_round_programme(title_key: str | None) -> str | None:
    """The programme a series round key or a first-round key gives, or None."""
    if title_key is None:
        return None
    return HERD_PROGRAMME_ROUND_KEYS.get(title_key)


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
    no round. A farm's first rounds (FIRST_ROUND_KEYS) are never read here.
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
