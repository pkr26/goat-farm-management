"""A valid retained recurring conflict must return its same-series winner.

The delegated native workflow (rebuilt for duties-01, whose latest-occurrence
rule means a serialized caller never reaches the conflict) runs two genuine
transactions that continue the same latest occurrence: the second waits on the
unique index and resolves the first one's committed row. It preserves actual
identities and never substitutes a getter, SQL result, clock or warning policy.
"""

import httpx
import pytest
from sqlalchemy.exc import MultipleResultsFound, NoResultFound

from . import test_mutation38_native_recurrence_return_probe as native


async def test_valid_retained_recurring_conflict_resolves_exact_existing_winner(
    client: httpx.AsyncClient,
) -> None:
    run = native.test_native_conflict_winner_is_returned_when_a_concurrent_spawn_took_the_date
    try:
        await run(client)
    except (NoResultFound, MultipleResultsFound) as exc:
        pytest.fail(
            "A valid retained recurring conflict must resolve one existing winner "
            f"with the same farm, due date and series: {exc}"
        )
