"""tests-speed-01: the library version gate of the test-only speed levers (TM-48).

A lever that wraps a library's private internals (the JWT key memo wraps
PyJWT's RSAAlgorithm.prepare_key) installs only on the exact library versions
it was audited against. On any other version, or if installing raises, the
lever stays off, the suite runs on today's path and the named test below fails
until someone re-audits the lever and updates AUDITED_VERSIONS.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent


def test_levers_run_only_on_audited_library_versions() -> None:
    from tests import harness_speed

    problems = dict(harness_speed.UNAUDITED)
    assert not problems, "; ".join(
        harness_speed.reaudit_message(lever, reason) for lever, reason in sorted(problems.items())
    )


def test_the_audited_versions_are_the_installed_ones() -> None:
    from tests import harness_speed

    installed = harness_speed.installed_versions()
    for lever, packages in harness_speed.AUDITED_VERSIONS.items():
        for package, audited in packages.items():
            assert installed[package] == audited, (lever, package, installed[package], audited)
    assert sys.version_info[:2] == harness_speed.AUDITED_PYTHON


def _audited_mapping() -> dict[str, str | None]:
    from tests import harness_speed

    versions: dict[str, str | None] = {}
    for packages in harness_speed.AUDITED_VERSIONS.values():
        versions.update(packages)
    return versions


def test_version_problems_are_judged_per_lever() -> None:
    from tests import harness_speed

    audited = _audited_mapping()
    python = harness_speed.AUDITED_PYTHON
    assert harness_speed.lever_version_problems(audited, python) == {}

    crypto = harness_speed.lever_version_problems({**audited, "cryptography": "51.0.0"}, python)
    assert set(crypto) == {"jwt_memo"}
    assert "cryptography 51.0.0" in crypto["jwt_memo"]
    assert "audited 50.0.0" in crypto["jwt_memo"]

    missing = harness_speed.lever_version_problems({**audited, "PyJWT": None}, python)
    assert set(missing) == {"jwt_memo"}
    assert "not installed" in missing["jwt_memo"]

    every = harness_speed.lever_version_problems(audited, (3, 14))
    assert set(every) == set(harness_speed.LEVERS)
    assert all("CPython 3.14" in reason for reason in every.values())

    # A library no lever was audited against switches nothing off.
    assert harness_speed.lever_version_problems({**audited, "fastapi": "0.142.0"}, python) == {}


def test_the_reaudit_message_names_the_package_and_the_procedure() -> None:
    from tests import harness_speed

    message = harness_speed.reaudit_message(
        "jwt_memo", "PyJWT 2.16.0 is installed (audited 2.15.1)"
    )
    assert message.startswith("re-audit K for PyJWT 2.16.0 is installed (audited 2.15.1)")
    assert "TM-06" in message
    assert "AUDITED_VERSIONS" in message


_GATE_PROBE = """
import importlib.metadata as metadata
import json, os, sys

real_version = metadata.version
fake = json.loads(os.environ["HERDLY_PROBE_FAKE_VERSIONS"])

def version(name):
    for key, value in fake.items():
        if key.lower() == name.lower():
            return value
    return real_version(name)

metadata.version = version
if os.environ.get("HERDLY_PROBE_BREAK_INSTALLER"):
    import jwt.algorithms
    del jwt.algorithms.Algorithm.check_crypto_key_type

import tests.harness_speed as harness_speed
import jwt.algorithms

original = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
harness_speed.install_default_levers()
current = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
print(json.dumps({
    "unaudited": harness_speed.UNAUDITED,
    "installed": sorted(harness_speed.INSTALLED),
    "prepare_key_is_original": current is original,
    "line": harness_speed.summary_line(),
}))
"""


def _gate_probe(fake_versions: dict[str, str], **extra: str) -> dict[str, object]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("HERDLY_TEST_", "COV_")) and k != "PYTEST_ADDOPTS"
    }
    env.update(
        {
            "PYTEST_VERSION": "9.1.1",
            "GOATFARM_TEST_DB": "goatfarm_tests_speed_01_gate_test",
            "HERDLY_PROBE_FAKE_VERSIONS": json.dumps(fake_versions),
        }
    )
    env.update(extra)
    result = subprocess.run(
        [sys.executable, "-c", _GATE_PROBE],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    payload: dict[str, object] = json.loads(result.stdout.strip().splitlines()[-1])
    return payload


def _installed(payload: dict[str, object]) -> list[str]:
    installed = payload["installed"]
    assert isinstance(installed, list)
    return [str(name) for name in installed]


def test_audited_versions_install_the_levers() -> None:
    payload = _gate_probe({})
    assert payload["unaudited"] == {}
    assert "jwt_memo" in _installed(payload)
    assert payload["prepare_key_is_original"] is False


def test_a_mismatched_library_leaves_its_lever_off_and_names_it() -> None:
    payload = _gate_probe({"PyJWT": "2.16.0"})
    unaudited = payload["unaudited"]
    assert isinstance(unaudited, dict)
    assert set(unaudited) == {"jwt_memo"}
    assert "PyJWT 2.16.0" in unaudited["jwt_memo"]
    assert "jwt_memo" not in _installed(payload)
    assert payload["prepare_key_is_original"] is True
    line = payload["line"]
    assert isinstance(line, str)
    assert "unaudited=jwt_memo" in line


def test_an_install_that_raises_leaves_no_partial_wrapper() -> None:
    payload = _gate_probe({}, HERDLY_PROBE_BREAK_INSTALLER="1")
    unaudited = payload["unaudited"]
    assert isinstance(unaudited, dict)
    assert set(unaudited) == {"jwt_memo"}
    assert "AttributeError" in unaudited["jwt_memo"]
    assert payload["prepare_key_is_original"] is True
    assert "jwt_memo" not in _installed(payload)


@pytest.mark.parametrize("off", ["jwt_memo", "all"])
def test_a_lever_switched_off_on_purpose_is_not_unaudited(off: str) -> None:
    payload = _gate_probe({"PyJWT": "2.16.0"}, HERDLY_TEST_HARNESS_OFF=off)
    assert payload["unaudited"] == {}
    assert "jwt_memo" not in _installed(payload)
    if off == "all":
        assert _installed(payload) == []
    assert payload["prepare_key_is_original"] is True
    assert payload["line"] is None
