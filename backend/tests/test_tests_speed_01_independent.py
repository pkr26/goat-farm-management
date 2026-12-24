"""tests-speed-01, independent tester (round 1).

The cluster speeds the backend suite up with test-only levers in
tests/harness_speed.py: the JWT key memo (K) caches PyJWT's parsed RSA key per
PEM text, and the checkpoint pacer (CK) issues CHECKPOINT on the maintenance
database from a background thread. The per-test reset stays today's TRUNCATE
and now also runs once at session start. These tests attack what the
implementer's own tests leave open:

- K must answer exactly as PyJWT's original prepare_key for every key shape,
  refuse exactly what it refuses, never hand out another PEM's key, keep
  answering correctly under concurrent callers, and never hide a test's patch
  that changes the original's outcome (a flag, a narrowed key-type tuple, a
  subclass, a loader that now fails);
- tokens the API issues or verifies through the memo must be interchangeable
  with today's path, and a forged signature must still be refused;
- CK must never fail a test, whatever its connection does, and a follower must
  never checkpoint;
- the harness guard must accept exactly the database names conftest accepts,
  conftest must still refuse a real database with its own message before the
  levers load, and an unknown knob must stop the run before any test;
- the session database is still built by the alembic chain (C4), and the
  per-test reset is idempotent and leaves empty tenant tables and restarted
  sequences (C2).
"""

from __future__ import annotations

import asyncio
import functools
import os
import random
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import jwt
import jwt.algorithms
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from .conftest import ADMIN_URL, TEST_DB, TEST_DIRECT_URL, create_farm, register

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent

_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")
RsaKeys = tuple[rsa.RSAPrivateKey, rsa.RSAPrivateKey, rsa.RSAPrivateKey]


# --- helpers -----------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def rsa_keys() -> RsaKeys:
    """Three distinct 2048-bit keys, generated once for the module."""
    return (
        rsa.generate_private_key(public_exponent=65537, key_size=2048),
        rsa.generate_private_key(public_exponent=65537, key_size=2048),
        rsa.generate_private_key(public_exponent=65537, key_size=2048),
    )


def _pkcs8(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _traditional(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )


def _public_pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def _ssh_public(key: rsa.RSAPrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    )


def _numbers(prepared: object) -> tuple[str, object]:
    """A value-level fingerprint of a prepared RSA key (private or public)."""
    if isinstance(prepared, rsa.RSAPrivateKey):
        return ("private", prepared.private_numbers())
    if isinstance(prepared, rsa.RSAPublicKey):
        return ("public", prepared.public_numbers())
    raise AssertionError(f"not an RSA key: {prepared!r}")


def _original() -> Callable[..., Any]:
    from tests import harness_speed

    return harness_speed.ORIGINAL_PREPARE_KEY


def _rs256() -> Any:
    return jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)


def _raised_by(call: Callable[[], object]) -> Exception:
    try:
        call()
    except Exception as exc:  # whatever the original raises is the expectation
        return exc
    raise AssertionError("expected the call to raise")


def _same_refusal(expected: Exception, actual: Exception) -> None:
    assert type(actual) is type(expected), (type(actual), type(expected), actual)
    assert _ADDRESS.sub("", str(actual)) == _ADDRESS.sub("", str(expected))


@pytest.fixture
def memo() -> Iterator[Any]:
    """A private memo installed for the test, whatever the suite-wide state."""
    from tests import harness_speed

    with harness_speed.temporary_jwt_memo() as installed:
        yield installed


def _child_env(**extra: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"PYTEST_ADDOPTS", "PYTEST_VERSION", "PYTEST_CURRENT_TEST"}
        and not k.startswith(("COV_", "HERDLY_TEST_"))
    }
    env.update(extra)
    return env


# --- K: the memo answers exactly as the original ----------------------------------------------


def test_memo_answers_like_the_original_for_every_key_shape(memo: Any, rsa_keys: RsaKeys) -> None:
    key = rsa_keys[0]
    shapes: list[tuple[str, str | bytes]] = [
        ("pkcs8 bytes", _pkcs8(key)),
        ("pkcs8 str", _pkcs8(key).decode()),
        ("traditional bytes", _traditional(key)),
        ("public bytes", _public_pem(key)),
        ("public str", _public_pem(key).decode()),
        ("openssh bytes", _ssh_public(key)),
        ("openssh str", _ssh_public(key).decode()),
    ]
    algorithm = _rs256()
    for label, value in shapes:
        expected = _original()(algorithm, value)
        first = algorithm.prepare_key(value)
        second = algorithm.prepare_key(value)
        assert type(first) is type(expected), label
        assert _numbers(first) == _numbers(expected), label
        if label.startswith("openssh"):
            # OpenSSH lines are never cached: every call is a fresh parse.
            assert second is not first, f"{label}: an OpenSSH key must not be cached"
        else:
            assert second is first, f"{label}: the second call must be a memo hit"
    stats = memo.stats()
    # str and bytes of one PEM share an entry: three distinct PEM byte strings.
    assert stats == {"hit": 2 * (len(shapes) - 2) - 3, "miss": 3, "bypass": 0, "size": 3}, stats


def test_memo_refuses_what_the_original_refuses_and_caches_nothing(
    memo: Any, rsa_keys: RsaKeys
) -> None:
    pkcs8 = _pkcs8(rsa_keys[0])
    ec_private = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    ed_public = (
        ed25519.Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    refused: list[tuple[str, object]] = [
        ("bytearray", bytearray(pkcs8)),
        ("memoryview", memoryview(pkcs8)),
        ("none", None),
        ("empty", b""),
        ("ec private pem", ec_private),
        ("ed25519 public pem", ed_public),
        ("truncated pem", pkcs8[: len(pkcs8) // 2]),
        ("ssh garbage", b"ssh-rsa not-base64"),
    ]
    algorithm = _rs256()
    for label, value in refused:
        expected = _raised_by(functools.partial(_original(), algorithm, value))
        for _ in range(2):
            _same_refusal(expected, _raised_by(functools.partial(algorithm.prepare_key, value)))
        assert memo.stats()["size"] == 0, label
    assert memo.stats()["hit"] == 0


def test_memo_never_answers_with_another_pems_key(memo: Any, rsa_keys: RsaKeys) -> None:
    key_a, key_b = rsa_keys[0], rsa_keys[1]
    claims = {"sub": "42", "kind": "access"}
    token_a = jwt.encode(claims, _pkcs8(key_a), algorithm="RS256")
    token_b = jwt.encode(claims, _pkcs8(key_b), algorithm="RS256")
    public_a, public_b = _public_pem(key_a), _public_pem(key_b)
    for _ in range(2):  # the second round is served from the memo
        assert jwt.decode(token_a, public_a, algorithms=["RS256"]) == claims
        assert jwt.decode(token_b, public_b, algorithms=["RS256"]) == claims
        with pytest.raises(jwt.exceptions.InvalidSignatureError):
            jwt.decode(token_b, public_a, algorithms=["RS256"])
        with pytest.raises(jwt.exceptions.InvalidSignatureError):
            jwt.decode(token_a, public_b, algorithms=["RS256"])
    algorithm = _rs256()
    assert _numbers(algorithm.prepare_key(_pkcs8(key_a))) == _numbers(key_a)
    assert _numbers(algorithm.prepare_key(_pkcs8(key_b))) == _numbers(key_b)
    assert memo.stats()["hit"] > 0


def test_pss_and_pkcs1_algorithms_keep_separate_entries_and_interoperate(
    memo: Any, rsa_keys: RsaKeys
) -> None:
    from tests import harness_speed

    pem = _pkcs8(rsa_keys[2])
    public = _public_pem(rsa_keys[2])
    pkcs1 = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    pss = jwt.algorithms.RSAPSSAlgorithm(jwt.algorithms.RSAPSSAlgorithm.SHA256)
    pkcs1.prepare_key(pem)
    pss.prepare_key(pem)
    assert memo.stats()["miss"] == 2, "one entry per algorithm class"
    claims = {"sub": "7"}
    # PS256 signatures are randomised: each path must verify the other's tokens.
    signed_with_memo = jwt.encode(claims, pem, algorithm="PS256")
    with harness_speed.jwt_key_memo_disabled():
        assert jwt.decode(signed_with_memo, public, algorithms=["PS256"]) == claims
        signed_without = jwt.encode(claims, pem, algorithm="PS256")
        rs256_without = jwt.encode(claims, pem, algorithm="RS256")
    assert jwt.decode(signed_without, public, algorithms=["PS256"]) == claims
    # RS256 (PKCS#1 v1.5) is deterministic: byte-identical tokens on both paths.
    assert jwt.encode(claims, pem, algorithm="RS256") == rs256_without


def test_the_cold_path_restores_whatever_was_installed(memo: Any) -> None:
    from tests import harness_speed

    installed = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
    assert getattr(installed, harness_speed.JWT_MEMO_MARKER) is memo
    with harness_speed.cold_path():
        assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is _original()
    assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is installed


def test_uninstalling_the_memo_removes_only_a_memo_wrapper(memo: Any) -> None:
    """pytest_unconfigure's uninstall touches only a memo's own wrapper: while an
    unmarked prepare_key is installed (the original, inside jwt_key_memo_disabled)
    it changes nothing; with a memo installed it puts the original back."""
    from tests import harness_speed

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(harness_speed, "JWT_MEMO", harness_speed.JWT_MEMO)  # restored on exit
        with harness_speed.jwt_key_memo_disabled():
            harness_speed.uninstall_jwt_memo()
            assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is _original()
        current = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
        assert getattr(current, harness_speed.JWT_MEMO_MARKER) is memo
        harness_speed.uninstall_jwt_memo()
        assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is _original()


# --- K: a patch that changes the original's outcome is never hidden ---------------------------


def _patch_has_crypto(patch: pytest.MonkeyPatch) -> None:
    patch.setattr(jwt.algorithms, "has_crypto", False)


def _patch_key_types(patch: pytest.MonkeyPatch) -> None:
    patch.setattr(jwt.algorithms.RSAAlgorithm, "_crypto_key_types", (rsa.RSAPublicKey,))


def _refusing_loader(data: bytes, password: bytes | None = None) -> object:
    raise ValueError("tests-speed-01: the private loader refuses")


def _patch_private_loader(patch: pytest.MonkeyPatch) -> None:
    patch.setattr(jwt.algorithms, "load_pem_private_key", _refusing_loader)


def _rewritten_bytes(value: object) -> bytes:
    return b"not a key at all"


def _patch_force_bytes(patch: pytest.MonkeyPatch) -> None:
    patch.setattr(jwt.algorithms, "force_bytes", _rewritten_bytes)


_OUTCOME_PATCHES: dict[str, Callable[[pytest.MonkeyPatch], None]] = {
    "class key types narrowed": _patch_key_types,
    "force_bytes rewrites the key": _patch_force_bytes,
    "has_crypto flag off": _patch_has_crypto,
    "private loader refuses": _patch_private_loader,
}


@pytest.mark.parametrize("patch_name", sorted(_OUTCOME_PATCHES))
def test_a_patch_that_makes_the_original_refuse_is_never_hidden_by_a_cached_key(
    memo: Any, rsa_keys: RsaKeys, patch_name: str
) -> None:
    algorithm = _rs256()
    pem = _pkcs8(rsa_keys[0])
    cached = algorithm.prepare_key(pem)
    assert algorithm.prepare_key(pem) is cached
    with pytest.MonkeyPatch.context() as patch:
        _OUTCOME_PATCHES[patch_name](patch)
        expected = _raised_by(functools.partial(_original(), algorithm, pem))
        before = memo.stats()
        for _ in range(2):
            _same_refusal(expected, _raised_by(functools.partial(algorithm.prepare_key, pem)))
        during = memo.stats()
    assert during["bypass"] == before["bypass"] + 2, (before, during)
    assert during["hit"] == before["hit"]
    assert algorithm.prepare_key(pem) is cached
    assert memo.stats()["hit"] == during["hit"] + 1


def test_a_subclass_with_its_own_key_types_is_judged_by_the_original(
    memo: Any, rsa_keys: RsaKeys
) -> None:
    class PublicOnly(jwt.algorithms.RSAAlgorithm):
        _crypto_key_types = (rsa.RSAPublicKey,)

    pem = _pkcs8(rsa_keys[1])
    assert isinstance(_rs256().prepare_key(pem), rsa.RSAPrivateKey)  # cached for the base class
    narrowed = PublicOnly(PublicOnly.SHA256)
    expected = _raised_by(functools.partial(_original(), narrowed, pem))
    assert isinstance(expected, jwt.exceptions.InvalidKeyError)
    for _ in range(2):
        _same_refusal(expected, _raised_by(functools.partial(narrowed.prepare_key, pem)))
    public = narrowed.prepare_key(_public_pem(rsa_keys[1]))
    assert _numbers(public) == _numbers(rsa_keys[1].public_key())


def test_concurrent_callers_get_their_own_pems_key_and_consistent_counts(
    rsa_keys: RsaKeys,
) -> None:
    from tests import harness_speed

    pems = [_pkcs8(key) for key in rsa_keys]
    expected = [_numbers(key) for key in rsa_keys]
    order = [index for index in range(len(pems)) for _ in range(40)]
    random.Random(20261223).shuffle(order)
    errors: list[BaseException] = []
    lock = threading.Lock()
    with harness_speed.temporary_jwt_memo(maxsize=2) as bounded:
        algorithm = _rs256()

        def call(index: int) -> None:
            try:
                assert _numbers(algorithm.prepare_key(pems[index])) == expected[index]
            except BaseException as exc:
                with lock:
                    errors.append(exc)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(call, order))
        stats = bounded.stats()
    assert errors == []
    assert stats["hit"] + stats["miss"] == len(order), stats
    assert stats["bypass"] == 0
    assert stats["size"] <= 2


# --- K end to end: API tokens are interchangeable with today's path ---------------------------


async def test_api_tokens_verify_across_the_memo_and_the_original(
    client: httpx.AsyncClient, rsa_keys: RsaKeys
) -> None:
    from tests import harness_speed

    with harness_speed.temporary_jwt_memo() as memo:
        issued_by_memo = await register(client, "memo-issued@farm.in")
        assert memo.stats()["miss"] + memo.stats()["hit"] >= 1
    with harness_speed.jwt_key_memo_disabled():
        me = await client.get("/api/auth/me", headers=issued_by_memo)
        assert me.status_code == 200, me.text
        assert me.json()["email"] == "memo-issued@farm.in"
        issued_by_original = await register(client, "original-issued@farm.in")
        farm_headers = await create_farm(client, issued_by_original, "Original Farm")
    with harness_speed.temporary_jwt_memo() as memo:
        me = await client.get("/api/auth/me", headers=issued_by_original)
        assert me.status_code == 200, me.text
        assert me.json()["email"] == "original-issued@farm.in"
        animals = await client.get("/api/animals", headers=farm_headers)
        assert animals.status_code == 200, animals.text
        assert memo.stats()["miss"] + memo.stats()["hit"] >= 2

    # The same claims re-signed with a foreign key under the app's own kid: refused on both paths.
    token = issued_by_original["Authorization"].removeprefix("Bearer ")
    header = jwt.get_unverified_header(token)
    claims = jwt.decode(token, options={"verify_signature": False})
    forged = jwt.encode(
        claims, _pkcs8(rsa_keys[0]), algorithm="RS256", headers={"kid": header["kid"]}
    )
    forged_headers = {"Authorization": f"Bearer {forged}"}
    with harness_speed.temporary_jwt_memo():
        for _ in range(2):
            assert (await client.get("/api/auth/me", headers=forged_headers)).status_code == 401
    with harness_speed.jwt_key_memo_disabled():
        assert (await client.get("/api/auth/me", headers=forged_headers)).status_code == 401


# --- CK: the pacer never fails a test ---------------------------------------------------------


class _FakeConnection:
    def __init__(self, *, leader: bool, fail_on_checkpoint: int | None = None) -> None:
        self.leader = leader
        self.fail_on_checkpoint = fail_on_checkpoint
        self.statements: list[str] = []
        self.checkpoints = 0

    async def fetchval(self, sql: str, *args: object) -> bool:
        self.statements.append(sql)
        return self.leader

    async def execute(self, sql: str) -> str:
        self.statements.append(sql)
        if sql == "CHECKPOINT":
            self.checkpoints += 1
            if self.fail_on_checkpoint is not None and self.checkpoints >= self.fail_on_checkpoint:
                raise asyncpg.exceptions.ConnectionDoesNotExistError("connection was closed")
        return "CHECKPOINT"

    async def close(self) -> None:
        self.statements.append("<close>")


def _wait(predicate: Callable[[], bool], timeout: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def _fake_pacer(connect: Callable[..., Any], counters: Counter[str]) -> Any:
    from tests import harness_speed

    # The fake connections never reach the server, so the lock key is never taken.
    return harness_speed.CheckpointPacer(
        ADMIN_URL, interval=0.02, lock_key=718_204_799, counters=counters, connect=connect
    )


async def test_a_pacer_that_cannot_connect_stops_without_raising() -> None:
    async def connect(url: str, **kwargs: Any) -> Any:
        raise OSError("tests-speed-01: connection refused")

    counters: Counter[str] = Counter()
    pacer = _fake_pacer(connect, counters)
    pacer.start()
    assert await asyncio.to_thread(_wait, lambda: not pacer.alive)
    assert counters["checkpoints_refused"] == 1
    assert counters["checkpoints_paced"] == 0
    assert pacer.problem is not None and "connection refused" in pacer.problem
    assert await asyncio.to_thread(pacer.stop, 30.0) is True
    assert await asyncio.to_thread(pacer.stop, 30.0) is True  # stopping twice is harmless


async def test_a_pacer_whose_connection_breaks_stops_quietly_and_closes_it() -> None:
    conn = _FakeConnection(leader=True, fail_on_checkpoint=3)

    async def connect(url: str, **kwargs: Any) -> Any:
        return conn

    counters: Counter[str] = Counter()
    pacer = _fake_pacer(connect, counters)
    pacer.start()
    assert await asyncio.to_thread(_wait, lambda: not pacer.alive)
    assert counters["checkpoints_paced"] == 2
    assert counters["checkpoints_refused"] == 1
    assert conn.statements == [
        "SELECT pg_try_advisory_lock($1)",
        "CHECKPOINT",
        "CHECKPOINT",
        "CHECKPOINT",
        "<close>",
    ]


async def test_a_follower_never_checkpoints_and_a_stopped_pacer_sends_nothing() -> None:
    follower_conn = _FakeConnection(leader=False)

    async def follower_connect(url: str, **kwargs: Any) -> Any:
        return follower_conn

    counters: Counter[str] = Counter()
    follower = _fake_pacer(follower_connect, counters)
    follower.start()
    try:
        assert await asyncio.to_thread(_wait, lambda: counters["checkpoints_deferred"] >= 3)
        assert follower.leader is False
    finally:
        assert await asyncio.to_thread(follower.stop, 30.0) is True
    assert "CHECKPOINT" not in follower_conn.statements
    assert counters["checkpoints_paced"] == 0
    assert follower_conn.statements[-1] == "<close>"

    stopped_conn = _FakeConnection(leader=True)

    async def stopped_connect(url: str, **kwargs: Any) -> Any:
        return stopped_conn

    stopped = _fake_pacer(stopped_connect, Counter())
    assert stopped.stop() is True  # before start: nothing to join
    stopped.start()
    assert await asyncio.to_thread(_wait, lambda: not stopped.alive)
    assert stopped_conn.statements == ["<close>"]


async def test_no_pacer_on_the_server_sits_in_a_test_database() -> None:
    from tests import harness_speed

    conn = await asyncpg.connect(ADMIN_URL)
    try:
        rows = await conn.fetch(
            "SELECT datname FROM pg_stat_activity WHERE application_name = $1",
            harness_speed.PACER_APPLICATION_NAME,
        )
    finally:
        await conn.close()
    names = [str(row["datname"]) for row in rows]
    assert TEST_DB not in names
    assert [name for name in names if name.endswith("_test") or "_test_" in name] == []


# --- the guard, the knobs and conftest's own refusal ------------------------------------------


def _conftest_accepts(name: str) -> bool:
    """conftest.py's throwaway-database rule, as written there."""
    return name.endswith("_test") or "_test_" in name


@pytest.mark.parametrize(
    "name",
    [
        "goatfarm_test",
        "goatfarm_x_test",
        "goatfarm_test_ops",
        "goatfarm_tests_speed_01_test1_s0_test",
        "goatfarm_test_",
        "_test",
        "goatfarm",
        "goatfarm_testing",
        "goatfarm-test",
        "goatfarmtest",
        "goatfarm_TEST",
        "test",
        "goatfarm_test ",
        "production_tester",
    ],
)
def test_the_guard_accepts_exactly_the_databases_conftest_accepts(name: str) -> None:
    from tests import harness_guard

    accepted = harness_guard.problem({"PYTEST_VERSION": "9.1.1", "GOATFARM_TEST_DB": name}) is None
    assert accepted is _conftest_accepts(name), name


def _collect_only(**env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/test_harness_reset.py",
        ],
        cwd=BACKEND,
        env=_child_env(**env),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def test_a_misspelt_knob_stops_pytest_before_any_test_is_collected() -> None:
    result = _collect_only(
        GOATFARM_TEST_DB="goatfarm_tests_speed_01_tst1_knob_test",
        HERDLY_TEST_HARNES_OFF="all",
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0, output[-3000:]
    assert "unknown test-harness knob(s) ['HERDLY_TEST_HARNES_OFF']" in output, output[-3000:]
    assert "test_harness_reset.py::" not in result.stdout


def test_conftest_refuses_a_real_database_with_its_own_message_before_the_levers_load() -> None:
    result = _collect_only(GOATFARM_TEST_DB="goatfarm")
    output = result.stdout + result.stderr
    assert result.returncode != 0, output[-3000:]
    assert "Refusing to run the test suite against database 'goatfarm'" in output, output[-3000:]
    assert "refusing to load the test harness speed levers" not in output
    assert "test_harness_reset.py::" not in result.stdout


# --- C4 and C2: the session database and the per-test reset -----------------------------------


async def test_the_session_database_is_built_by_the_alembic_chain_and_stays_at_head() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from app.db import Base

    # The script directory alembic.ini names (script_location = alembic), read without
    # the ini file so no logging or sys.path option of the migration run applies here.
    config = Config()
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    heads = list(ScriptDirectory.from_config(config).get_heads())
    assert len(heads) == 1, heads
    # The per-test reset truncates metadata tables only; alembic's own table is never one.
    assert "alembic_version" not in Base.metadata.tables
    conn = await asyncpg.connect(TEST_DIRECT_URL)
    try:
        rows = await conn.fetch("SELECT version_num FROM alembic_version")
    finally:
        await conn.close()
    assert [row["version_num"] for row in rows] == heads


_SEQUENCES = """
SELECT s.relname AS seq, ps.start_value, t.relname AS owner
FROM pg_class s
JOIN pg_namespace n ON n.oid = s.relnamespace
JOIN pg_sequences ps ON ps.schemaname = n.nspname AND ps.sequencename = s.relname
LEFT JOIN pg_depend d ON d.objid = s.oid AND d.classid = 'pg_class'::regclass
     AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')
LEFT JOIN pg_class t ON t.oid = d.refobjid
WHERE s.relkind = 'S' AND n.nspname = current_schema()
"""


async def _database_state(conn: asyncpg.Connection[asyncpg.Record]) -> dict[str, Any]:
    from app.db import Base

    tables: dict[str, tuple[int, int]] = {}
    rows: dict[str, list[tuple[str, str]]] = {}
    for table in Base.metadata.sorted_tables:
        count = int(await conn.fetchval(f'SELECT count(*) FROM "{table.name}"'))
        size = int(await conn.fetchval("SELECT pg_relation_size($1::regclass)", table.name))
        tables[table.name] = (count, size)
        if count:
            rows[table.name] = [
                (r["ctid"], r["row"])
                for r in await conn.fetch(
                    f'SELECT ctid::text AS ctid, to_jsonb(t)::text AS row FROM "{table.name}" t '
                    "ORDER BY ctid"
                )
            ]
    sequences: dict[str, tuple[str | None, int, int, bool]] = {}
    for record in await conn.fetch(_SEQUENCES):
        state = await conn.fetchrow(f'SELECT last_value, is_called FROM "{record["seq"]}"')
        assert state is not None
        sequences[record["seq"]] = (
            record["owner"],
            int(record["start_value"]),
            int(state["last_value"]),
            bool(state["is_called"]),
        )
    return {"tables": tables, "rows": rows, "sequences": sequences}


async def test_the_reset_is_idempotent_and_leaves_empty_tenant_tables_and_fresh_sequences(
    client: httpx.AsyncClient,
) -> None:
    from tests import harness_speed

    headers = await create_farm(client, await register(client, "reset-idem@farm.in"))
    created = await client.post(
        "/api/animals",
        json={
            "tag_number": "RESET-1",
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "FOUNDATION",
            "historical_import_reason": "tests-speed-01 independent",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    await harness_speed.reset_database()
    conn = await asyncpg.connect(TEST_DIRECT_URL)
    try:
        first = await _database_state(conn)
        await harness_speed.reset_database(force_full=True)
        second = await _database_state(conn)
    finally:
        await conn.close()
    assert first == second
    seeded = {name for name, (count, _size) in first["tables"].items() if count}
    assert seeded, "the reference seed filled no table"
    assert not seeded & {"users", "farms", "animals", "farm_memberships"}, seeded
    leftovers = {
        name: state
        for name, state in first["tables"].items()
        if name not in seeded and state != (0, 0)
    }
    assert leftovers == {}, leftovers
    for name, (owner, start, last_value, is_called) in first["sequences"].items():
        assert owner is not None, f"{name} is owned by no table; RESTART IDENTITY never resets it"
        if owner not in seeded:
            assert (last_value, is_called) == (start, False), name


# --- the summary line and the docs ------------------------------------------------------------


def test_the_summary_line_carries_pacing_and_unaudited_parts_and_matches_no_parser() -> None:
    from tests import harness_speed

    line = harness_speed.summary_line(
        counters={"checkpoints_paced": 3, "checkpoints_refused": 1},
        unaudited={"jwt_memo": "x", "checkpoint_pacing": "y"},
    )
    assert line is not None
    assert line.startswith("harness: jwt key memo hit=0 miss=0 bypass=0; ")
    assert "; checkpoints paced=3 deferred=0 refused=1" in line
    assert line.endswith("; unaudited=checkpoint_pacing,jwt_memo")
    summary = re.compile(
        r"^=+ .*(passed|failed|error).* in [0-9.]+s.*=+$|^[0-9]+ (passed|failed)|[0-9]+ passed"
    )
    assert not summary.search(line)
    assert not re.match(r"^(FAILED|ERROR) ", line)
    assert "::" not in line
    assert harness_speed.summary_line(counters={"resets_full": 9}, unaudited={}) is None


def test_the_development_docs_name_every_lever_and_knob() -> None:
    from tests import harness_speed

    docs = (REPO / "docs" / "development.md").read_text()
    for name in (*harness_speed.LEVERS, *harness_speed.KNOB_NAMES):
        assert name in docs, name
    assert "tests/harness_speed.py" in docs
    assert "/private/tmp" not in docs


# --- round 2 (independent tester, verification round 2) ---------------------------------------
#
# Round 1's census is retired, so the foreign-patch test it forced into a weaker shape is
# restored. The rest covers what neither the implementer's nor round 1's tests reach:
# pytest_unconfigure's real uninstall path (uninstall_all) with a foreign patch and a
# running pacer, PEM inputs on the cached domain that fail late or differ only in line
# endings, the context managers when their body raises, and the suite-wide memo wired to
# the app's own token path in this very process.


def test_uninstalling_the_memo_never_removes_a_foreign_patch() -> None:
    """Restored round-1 test: with a foreign prepare_key installed (a test's own patch),
    uninstall_jwt_memo, pytest_unconfigure's K step, leaves it in place."""
    from tests import harness_speed

    def foreign(self: object, key: object) -> object:
        return _original()(self, key)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(harness_speed, "JWT_MEMO", harness_speed.JWT_MEMO)  # restored on exit
        patch.setattr(jwt.algorithms.RSAAlgorithm, "prepare_key", foreign)
        harness_speed.uninstall_jwt_memo()
        assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is foreign
        assert harness_speed.JWT_MEMO is None


_UNCONFIGURE_PROBE = """
import json
import time
from collections import Counter

import jwt.algorithms

from tests import harness_speed as H


class Connection:
    def __init__(self):
        self.statements = []

    async def fetchval(self, sql, *args):
        self.statements.append(sql)
        return True

    async def execute(self, sql):
        self.statements.append(sql)
        return "CHECKPOINT"

    async def close(self):
        self.statements.append("<close>")


connection = Connection()


async def connect(url, **kwargs):
    return connection


def wait(predicate, timeout=60.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def foreign(self, key):
    return H.ORIGINAL_PREPARE_KEY(self, key)


rsa_class = jwt.algorithms.RSAAlgorithm
report = {}
H.install_default_levers()
memo = H.JWT_MEMO
report["unaudited"] = dict(H.UNAUDITED)
report["memo_installed"] = memo is not None and (
    getattr(rsa_class.__dict__["prepare_key"], H.JWT_MEMO_MARKER, None) is memo
)
counters = Counter()
pacer = H.CheckpointPacer(
    "postgresql://unused.invalid/postgres",
    interval=0.01,
    lock_key=718204798,
    counters=counters,
    connect=connect,
)
H.PACER = pacer
pacer.start()
report["paced"] = wait(lambda: counters["checkpoints_paced"] >= 2)
rsa_class.prepare_key = foreign
H.uninstall_all()
report["foreign_kept"] = rsa_class.__dict__["prepare_key"] is foreign
report["memo_cleared"] = H.JWT_MEMO is None
report["pacer_cleared"] = H.PACER is None
report["pacer_stopped"] = not pacer.alive
report["closed_last"] = connection.statements[-1:] == ["<close>"]
report["installed_after"] = sorted(H.INSTALLED)
H.uninstall_all()
report["second_call_kept_foreign"] = rsa_class.__dict__["prepare_key"] is foreign
rsa_class.prepare_key = H.ORIGINAL_PREPARE_KEY
report["reinstalled"] = H.install_lever("jwt_memo", H.install_jwt_memo, H.uninstall_jwt_memo)
report["wrapper_back"] = H.JWT_MEMO is not None and (
    getattr(rsa_class.__dict__["prepare_key"], H.JWT_MEMO_MARKER, None) is H.JWT_MEMO
)
H.uninstall_all()
report["original_back"] = rsa_class.__dict__["prepare_key"] is H.ORIGINAL_PREPARE_KEY
print(json.dumps(report))
"""


def test_the_unconfigure_uninstall_keeps_a_foreign_patch_and_stops_a_running_pacer() -> None:
    """pytest_unconfigure calls uninstall_all(): it stops the pacer (closing its
    connection), never removes a foreign prepare_key, is harmless when called twice,
    and puts the original back when the memo's own wrapper is installed. Run in a
    python -c child so this process's levers stay as they are."""
    import json

    env = _child_env(
        PYTEST_VERSION="9.1.1", GOATFARM_TEST_DB="goatfarm_tests_speed_01_test2_unconf_test"
    )
    result = subprocess.run(
        [sys.executable, "-c", _UNCONFIGURE_PROBE],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    report: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    audited = "jwt_memo" not in report["unaudited"]
    assert report["memo_installed"] is audited, report
    assert report["paced"] is True, report
    assert report["foreign_kept"] is True, report
    assert report["memo_cleared"] is True, report
    assert report["pacer_cleared"] is True, report
    assert report["pacer_stopped"] is True, report
    assert report["closed_last"] is True, report
    assert report["installed_after"] == [], report
    assert report["second_call_kept_foreign"] is True, report
    assert report["reinstalled"] is audited, report
    assert report["wrapper_back"] is audited, report
    assert report["original_back"] is True, report


def _certificate_pem(key: rsa.RSAPrivateKey) -> bytes:
    from datetime import UTC, datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.x509.oid import NameOID

    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "tests-speed-01")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(20261223)
        .not_valid_before(datetime(2026, 1, 1, tzinfo=UTC))
        .not_valid_after(datetime(2027, 1, 1, tzinfo=UTC))
        .sign(key, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.PEM)


def test_memo_answers_like_the_original_for_encrypted_certificate_crlf_and_bundled_pems(
    memo: Any, rsa_keys: RsaKeys
) -> None:
    """PEM text on the cached domain that the original refuses late (an encrypted
    private key: TypeError from the loader; a certificate: InvalidKeyError after both
    loaders refuse) is refused identically and never cached; PEM that differs only in
    line endings, or carries another key's PEM after it, answers with the original's
    key and is cached under its own bytes."""
    key = rsa_keys[2]
    pkcs8 = _pkcs8(key)
    encrypted = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(b"tests-speed-01"),
    )
    crlf = pkcs8.replace(b"\n", b"\r\n")
    bundle = pkcs8 + _public_pem(rsa_keys[0])
    algorithm = _rs256()
    assert isinstance(_raised_by(functools.partial(_original(), algorithm, encrypted)), TypeError)
    assert isinstance(
        _raised_by(functools.partial(_original(), algorithm, _certificate_pem(key))),
        jwt.exceptions.InvalidKeyError,
    )
    shapes: list[tuple[str, str | bytes]] = [
        ("encrypted pkcs8", encrypted),
        ("certificate", _certificate_pem(key)),
        ("crlf pkcs8 bytes", crlf),
        ("crlf pkcs8 str", crlf.decode()),
        ("bundle", bundle),
    ]
    refused: list[str] = []
    for label, value in shapes:
        try:
            expected = _original()(algorithm, value)
        except Exception as exc:  # whatever the original raises is the expectation
            before = memo.stats()
            for _ in range(2):
                _same_refusal(exc, _raised_by(functools.partial(algorithm.prepare_key, value)))
            after = memo.stats()
            assert (after["size"], after["hit"]) == (before["size"], before["hit"]), label
            refused.append(label)
            continue
        first = algorithm.prepare_key(value)
        second = algorithm.prepare_key(value)
        assert type(first) is type(expected), label
        assert _numbers(first) == _numbers(expected), label
        assert second is first, f"{label}: PEM text must be a memo hit the second time"
    assert {"encrypted pkcs8", "certificate"} <= set(refused), refused
    assert "crlf pkcs8 bytes" not in refused and "crlf pkcs8 str" not in refused
    # The CRLF str and bytes share one entry, apart from the LF PEM's (never parsed here).
    crlf_key = algorithm.prepare_key(crlf)
    assert algorithm.prepare_key(crlf.decode()) is crlf_key
    assert algorithm.prepare_key(pkcs8) is not crlf_key
    assert _numbers(algorithm.prepare_key(pkcs8)) == _numbers(crlf_key) == _numbers(key)
    assert memo.stats()["bypass"] == 0


def test_the_memo_contexts_put_back_whatever_was_installed_when_the_body_raises() -> None:
    from tests import harness_speed

    before = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
    with (
        pytest.raises(RuntimeError, match="disabled body"),
        harness_speed.jwt_key_memo_disabled(),
    ):
        assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is _original()
        raise RuntimeError("disabled body")
    assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is before
    with (
        pytest.raises(RuntimeError, match="temporary body"),
        harness_speed.temporary_jwt_memo() as private,
    ):
        installed = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
        assert getattr(installed, harness_speed.JWT_MEMO_MARKER) is private
        raise RuntimeError("temporary body")
    assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is before
    with pytest.raises(RuntimeError, match="cold body"), harness_speed.cold_path():
        assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is _original()
        raise RuntimeError("cold body")
    assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is before


async def test_the_suite_memo_serves_the_apps_own_tokens_and_the_cold_path_never_consults_it(
    client: httpx.AsyncClient,
) -> None:
    """The memo this process installed at conftest import (not a private one) is the
    one the app's token path goes through, and inside cold_path() the same requests
    never consult it. With the lever off or unaudited, the app runs on the original."""
    from tests import harness_speed

    memo = harness_speed.JWT_MEMO
    installed = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
    if memo is None or harness_speed.is_cold(__name__):
        assert installed is _original()
        assert memo is not None or (
            not harness_speed.KNOBS.enabled("jwt_memo") or "jwt_memo" in harness_speed.UNAUDITED
        )
        headers = await register(client, "suite-memo-off@farm.in")
        assert (await client.get("/api/auth/me", headers=headers)).status_code == 200
        return
    assert getattr(installed, harness_speed.JWT_MEMO_MARKER) is memo
    before = memo.stats()
    headers = await register(client, "suite-memo@farm.in")
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    during = memo.stats()
    assert during["hit"] + during["miss"] >= before["hit"] + before["miss"] + 2, (before, during)
    assert during["bypass"] == before["bypass"], (before, during)
    with harness_speed.cold_path():
        cold = await client.get("/api/auth/me", headers=headers)
        assert cold.status_code == 200, cold.text
        assert cold.json()["email"] == "suite-memo@farm.in"
    assert memo.stats() == during
