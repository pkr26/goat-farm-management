"""Inner cold-module canary for tests-speed-01 (TM-15, nested part).

Never collected by a normal run. The levers-at-defaults child of
tests/test_harness_isolation_canaries.py runs this module after
harness_canary_cases.py with HERDLY_TEST_COLD_MODULES naming it, so every test
here must run on today's exact path: the original PyJWT prepare_key, its own
new app, and a full reset after it.
"""

from typing import Any

import httpx
import jwt.algorithms

from .conftest import register
from .harness_canary_cases import assert_post_reset_state, raw_connection

_SEEN: dict[str, Any] = {}


async def test_cold_module_runs_on_todays_path(client: httpx.AsyncClient) -> None:
    from tests import harness_speed

    assert harness_speed.is_cold(__name__), "the child must name this module cold"
    current = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
    assert current is harness_speed.ORIGINAL_PREPARE_KEY
    await register(client, "cold-module@farm.in")
    _SEEN["resets_full"] = harness_speed.COUNTERS["resets_full"]


async def test_the_reset_after_the_cold_test_was_full() -> None:
    from tests import harness_speed

    assert harness_speed.COUNTERS["resets_full"] == _SEEN["resets_full"] + 1
    conn = await raw_connection()
    try:
        await assert_post_reset_state(conn)
    finally:
        await conn.close()
