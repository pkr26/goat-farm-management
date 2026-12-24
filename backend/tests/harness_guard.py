"""The pure guard of the test-only speed levers (tests-speed-01, C7).

tests/harness_speed.py calls problem() first, before it imports anything from
the application, and refuses to load unless this process is a pytest run on a
throwaway database. The rule is the suite's own: GOATFARM_TEST_DB (default
goatfarm_test, as conftest.py defaults it) must end in '_test' or contain
'_test_'. Standard library only.
"""

from collections.abc import Mapping

DEFAULT_TEST_DB = "goatfarm_test"


def problem(environ: Mapping[str, str]) -> str | None:
    """Why the speed levers must not load in this process, or None."""
    if not environ.get("PYTEST_VERSION"):
        return (
            "refusing to load the test harness speed levers outside pytest "
            "(PYTEST_VERSION is not set)"
        )
    database = environ.get("GOATFARM_TEST_DB", DEFAULT_TEST_DB)
    if not database:
        return (
            "refusing to load the test harness speed levers: GOATFARM_TEST_DB is empty; "
            "it must name a throwaway database ending in '_test'"
        )
    if not (database.endswith("_test") or "_test_" in database):
        return (
            f"refusing to load the test harness speed levers against database {database!r}: "
            "GOATFARM_TEST_DB must name a throwaway database ending in '_test'"
        )
    return None
