"""tests-speed-01: the JWT key memo (lever K) is transparent (TM-06 to TM-09c).

issue_token hands PyJWT the signing key as PEM text, and PyJWT parses that PEM
on every call (about 50 ms of RSA key validation). The memo caches
RSAAlgorithm.prepare_key's result per (algorithm class, PEM bytes), and only for
exact str or bytes PEM text on PyJWT's own RSA algorithm classes. RS256
signatures are deterministic, so tokens stay byte-identical; failures are never
cached; every other input (key objects, subclasses, OpenSSH keys and
certificates) passes straight through; and any change a test makes to what the
original can read sends that call to the original and leaves no entry behind.

The reach (harness_speed.jwt_memo_reach()) is derived from code objects. The
trace tests run the original parse under sys.setprofile, in this process and in
a fresh one, and fail if it runs a Python function the reach does not follow or
calls a C function the guard does not watch. Private library names are resolved
inside the tests, never at import, so a release that renames one fails those
cases alone and every other test still runs.

Each test installs its own memo, so these tests pass whether the suite-wide
memo is on, off (HERDLY_TEST_HARNESS_OFF) or unaudited. The poison-pair cases
that use the suite-wide memo add exactly three bypasses to the harness line of
the process that runs this file.
"""

import abc
import ast
import builtins
import dataclasses
import functools
import gc
import importlib
import json
import os
import subprocess
import sys
import types
import warnings
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import jwt
import jwt.algorithms
import jwt.utils
import pytest
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import dsa, ec, ed25519, rsa
from cryptography.hazmat.primitives.asymmetric.types import PrivateKeyTypes
from cryptography.utils import CryptographyDeprecationWarning

TESTS = Path(__file__).resolve().parent
FIXED_CLAIMS: dict[str, Any] = {
    "jti": "tests-speed-01",
    "issued_at": datetime(2026, 1, 1, 6, 0, tzinfo=UTC),
    "expires_at": datetime(2026, 1, 1, 7, 0, tzinfo=UTC),
}


def _pem(key: rsa.RSAPrivateKey, password: bytes | None = None) -> bytes:
    encryption: serialization.KeySerializationEncryption = (
        serialization.BestAvailableEncryption(password)
        if password
        else serialization.NoEncryption()
    )
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption
    )


def _public_pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


@pytest.fixture(scope="module")
def rsa_keys() -> list[rsa.RSAPrivateKey]:
    return [rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(3)]


def _signing_pem() -> str:
    from app.security import _get_jwt_keyring

    return _get_jwt_keyring().signing_private_key


def _token() -> str:
    from app.security import issue_token

    return issue_token(7, "access", 900, **FIXED_CLAIMS)


def _original_prepare_key() -> Callable[..., Any]:
    from tests import harness_speed

    return harness_speed.ORIGINAL_PREPARE_KEY


@pytest.fixture
def memo() -> Iterator[Any]:
    from tests import harness_speed

    with harness_speed.temporary_jwt_memo() as installed:
        yield installed


# --- TM-06 -------------------------------------------------------------------------------------


def test_the_memo_is_installed_and_tokens_stay_byte_identical(memo: Any) -> None:
    from tests import harness_speed

    current = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
    assert getattr(current, harness_speed.JWT_MEMO_MARKER) is memo
    assert current.__wrapped__ is _original_prepare_key()

    first = _token()
    before = memo.stats()
    second = _token()
    after = memo.stats()
    assert after["hit"] == before["hit"] + 1, (before, after)
    assert after["miss"] == before["miss"]
    with harness_speed.jwt_key_memo_disabled():
        assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is _original_prepare_key()
        cold = _token()
    assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is current
    assert first == second == cold

    pem = _signing_pem()
    key_object = serialization.load_pem_private_key(pem.encode(), password=None)
    assert isinstance(key_object, rsa.RSAPrivateKey)
    claims = {"sub": "7", "kind": "access", "iat": 1767247200, "exp": 1767250800}
    assert jwt.encode(claims, pem, algorithm="RS256") == jwt.encode(
        claims, key_object, algorithm="RS256"
    )


def test_the_suite_wide_memo_follows_the_knobs_and_the_version_gate() -> None:
    from tests import harness_speed

    current = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
    expected = (
        harness_speed.KNOBS.enabled("jwt_memo")
        and "jwt_memo" not in harness_speed.UNAUDITED
        and not harness_speed.is_cold(__name__)
    )
    assert ("jwt_memo" in harness_speed.INSTALLED) is (
        harness_speed.KNOBS.enabled("jwt_memo") and "jwt_memo" not in harness_speed.UNAUDITED
    )
    assert (getattr(current, harness_speed.JWT_MEMO_MARKER, None) is not None) is expected


# --- TM-07 -------------------------------------------------------------------------------------


def test_failures_are_never_cached_and_key_objects_pass_through(
    memo: Any, rsa_keys: list[rsa.RSAPrivateKey]
) -> None:
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    garbage = "-----BEGIN PRIVATE KEY-----\nnot a key\n-----END PRIVATE KEY-----\n"
    for _ in range(2):
        with pytest.raises(jwt.exceptions.InvalidKeyError):
            algorithm.prepare_key(garbage)
    assert memo.stats()["size"] == 0

    encrypted = _pem(rsa_keys[0], password=b"secret-passphrase")
    for _ in range(2):
        with pytest.raises(TypeError):
            algorithm.prepare_key(encrypted)
    assert memo.stats()["size"] == 0

    key_object = rsa_keys[1]
    assert algorithm.prepare_key(key_object) is key_object
    public_object = rsa_keys[1].public_key()
    assert algorithm.prepare_key(public_object) is public_object
    assert memo.stats()["size"] == 0
    with pytest.raises(TypeError, match="Expecting a PEM-formatted key"):
        algorithm.prepare_key(12345)  # type: ignore[arg-type]
    assert memo.stats()["size"] == 0


# --- TM-08 -------------------------------------------------------------------------------------


def _passthrough_contract(keys: list[rsa.RSAPrivateKey]) -> None:
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    with pytest.raises(TypeError) as raised:
        algorithm.prepare_key(object())  # type: ignore[arg-type]
    assert str(raised.value) == "Expecting a PEM-formatted key."
    token = jwt.encode({"sub": "1"}, _pem(keys[2]).decode(), algorithm="RS256")
    for public in (_public_pem(keys[2]), _public_pem(keys[2]).decode()):
        assert jwt.decode(token, public, algorithms=["RS256"]) == {"sub": "1"}


def test_pyjwt_passthrough_contract(rsa_keys: list[rsa.RSAPrivateKey]) -> None:
    """Holds on PyJWT itself, with or without the suite-wide memo."""
    _passthrough_contract(rsa_keys)


def test_pyjwt_passthrough_contract_with_the_memo(rsa_keys: list[rsa.RSAPrivateKey]) -> None:
    from tests import harness_speed

    with harness_speed.jwt_key_memo_disabled():
        _passthrough_contract(rsa_keys)
    with harness_speed.temporary_jwt_memo():
        _passthrough_contract(rsa_keys)
        _passthrough_contract(rsa_keys)


# --- TM-09 -------------------------------------------------------------------------------------


def test_the_memo_is_bounded_and_evicts_the_least_recently_used(
    rsa_keys: list[rsa.RSAPrivateKey],
) -> None:
    from tests import harness_speed

    with harness_speed.temporary_jwt_memo(maxsize=2) as memo:
        algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
        pems = [_pem(key) for key in rsa_keys]
        algorithm.prepare_key(pems[0])
        algorithm.prepare_key(pems[1])
        assert memo.stats()["size"] == 2
        algorithm.prepare_key(pems[0])  # pems[0] becomes the most recently used
        algorithm.prepare_key(pems[2])  # evicts pems[1]
        assert memo.stats()["size"] == 2
        before = memo.stats()
        algorithm.prepare_key(pems[0])
        algorithm.prepare_key(pems[2])
        middle = memo.stats()
        assert middle["hit"] == before["hit"] + 2
        algorithm.prepare_key(pems[1])
        after = memo.stats()
        assert after["miss"] == middle["miss"] + 1
        assert after["size"] == 2


# --- TM-09b ------------------------------------------------------------------------------------


def _counting(original: Callable[..., Any], calls: list[int]) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return original(*args, **kwargs)

    return wrapper


@pytest.mark.parametrize(
    "target",
    ["load_pem_private_key", "force_bytes", "check_crypto_key_type", "UnsupportedAlgorithm"],
)
def test_a_patched_read_name_sends_every_call_to_the_original(
    memo: Any, target: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = _token()
    _token()  # the PEM is now cached
    calls: list[int] = []
    if target == "check_crypto_key_type":
        original = jwt.algorithms.RSAAlgorithm.check_crypto_key_type
        monkeypatch.setattr(
            jwt.algorithms.RSAAlgorithm, "check_crypto_key_type", _counting(original, calls)
        )
    elif target == "UnsupportedAlgorithm":

        class PatchedUnsupportedAlgorithm(UnsupportedAlgorithm):
            pass

        monkeypatch.setattr(jwt.algorithms, "UnsupportedAlgorithm", PatchedUnsupportedAlgorithm)
    else:
        monkeypatch.setattr(
            jwt.algorithms, target, _counting(getattr(jwt.algorithms, target), calls)
        )
    before = memo.stats()
    assert _token() == expected
    assert _token() == expected
    during = memo.stats()
    assert during["bypass"] == before["bypass"] + 2
    assert during["hit"] == before["hit"]
    if target != "UnsupportedAlgorithm":
        assert len(calls) >= 2
    monkeypatch.undo()
    _token()
    after = memo.stats()
    assert after["hit"] == during["hit"] + 1
    assert after["bypass"] == during["bypass"]


def test_an_attribute_set_on_the_algorithm_instance_sends_its_calls_to_the_original(
    memo: Any, rsa_keys: list[rsa.RSAPrivateKey]
) -> None:
    """The original reads check_crypto_key_type and _crypto_key_types through
    self, so an attribute set on the instance shadows the class's."""
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    pem = _pem(rsa_keys[0])
    expected = algorithm.prepare_key(pem)
    assert isinstance(expected, rsa.RSAPrivateKey)
    assert algorithm.prepare_key(pem) is expected  # cached
    calls: list[int] = []
    algorithm.check_crypto_key_type = _counting(  # type: ignore[method-assign]
        algorithm.check_crypto_key_type, calls
    )
    before = memo.stats()
    for _ in range(2):
        prepared = algorithm.prepare_key(pem)
        assert isinstance(prepared, rsa.RSAPrivateKey)
        assert prepared is not expected
        assert prepared.private_numbers() == expected.private_numbers()
    during = memo.stats()
    assert len(calls) == 2
    assert during["bypass"] == before["bypass"] + 2
    assert during["hit"] == before["hit"]
    del algorithm.check_crypto_key_type
    algorithm.__dict__["_crypto_key_types"] = jwt.algorithms.RSAAlgorithm._crypto_key_types
    algorithm.prepare_key(pem)
    assert memo.stats()["bypass"] == during["bypass"] + 1
    del algorithm.__dict__["_crypto_key_types"]
    assert algorithm.prepare_key(pem) is expected
    assert memo.stats()["hit"] == during["hit"] + 1


def test_a_patched_public_loader_is_reached_on_every_decode(
    memo: Any, rsa_keys: list[rsa.RSAPrivateKey], monkeypatch: pytest.MonkeyPatch
) -> None:
    token = jwt.encode({"sub": "9"}, _pem(rsa_keys[0]), algorithm="RS256")
    public = _public_pem(rsa_keys[0])
    assert jwt.decode(token, public, algorithms=["RS256"]) == {"sub": "9"}
    calls: list[int] = []
    monkeypatch.setattr(
        jwt.algorithms,
        "load_pem_public_key",
        _counting(getattr(jwt.algorithms, "load_pem_public_key"), calls),  # noqa: B009
    )
    for _ in range(2):
        assert jwt.decode(token, public, algorithms=["RS256"]) == {"sub": "9"}
    assert len(calls) == 2


def test_the_read_set_is_derived_from_the_code_objects() -> None:
    from tests import harness_speed

    names = harness_speed.jwt_memo_read_names()
    for required in (
        "check_crypto_key_type",
        "has_crypto",
        "UnsupportedAlgorithm",
        "load_pem_private_key",
        "load_pem_public_key",
        "load_ssh_public_key",
        "force_bytes",
        "_crypto_key_types",
        "InvalidKeyError",
        "isinstance",
    ):
        assert required in names, required


# --- shared helpers for TM-09b-R and TM-09c-R --------------------------------------------------

BACKEND = TESTS.parent
_SSH = "cryptography.hazmat.primitives.serialization.ssh"
_IMMUTABLE_TYPE_FLAG = 1 << 8  # Py_TPFLAGS_IMMUTABLETYPE
# Builtins that read a name computed at run time, which no code object shows.
_DYNAMIC_LOOKUPS = frozenset(
    {
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        "vars",
        "globals",
        "locals",
        "eval",
        "exec",
        "compile",
        "__import__",
        "import_module",
    }
)
Patch = Callable[[pytest.MonkeyPatch, list[int]], None]


def _resolve(dotted: str) -> tuple[Any, str]:
    """(owner, attribute) for 'package.module.Owner.attribute', imported now.

    Private library names are resolved here, inside a test, never at import: a
    library release that renames one fails the cases that use it and nothing
    else (R-19)."""
    parts = dotted.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        try:
            owner: Any = importlib.import_module(".".join(parts[:cut]))
        except ImportError:
            continue
        for part in parts[cut:-1]:
            owner = getattr(owner, part)
        return owner, parts[-1]
    raise ImportError(f"no importable module in {dotted!r}")


def _ssh_public(key: rsa.RSAPrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    )


def _ssh_certificate(public: Any, authority: ed25519.Ed25519PrivateKey | None = None) -> bytes:
    from cryptography.hazmat.primitives.serialization import ssh

    signer = authority or ed25519.Ed25519PrivateKey.generate()
    certificate = (
        ssh.SSHCertificateBuilder()
        .public_key(public)
        .serial(1)
        .type(ssh.SSHCertificateType.USER)
        .key_id(b"tests-speed-01")
        .valid_principals([b"herdly"])
        .valid_after(0)
        .valid_before(2**63 - 1)
        .sign(signer)
    )
    return certificate.public_bytes()


def _public_numbers(prepared: object) -> rsa.RSAPublicNumbers:
    if isinstance(prepared, rsa.RSAPrivateKey):
        return prepared.public_key().public_numbers()
    if isinstance(prepared, rsa.RSAPublicKey):
        return prepared.public_numbers()
    raise AssertionError(f"not an RSA key: {prepared!r}")


def _cached_shapes(key: rsa.RSAPrivateKey) -> dict[str, str | bytes]:
    """Every PEM shape the memo caches (all start with harness_speed.PEM_PREFIX)."""
    pkcs8 = _pem(key)
    traditional = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    spki = _public_pem(key)
    pkcs1 = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.PKCS1
    )
    return {
        "pkcs8-bytes": pkcs8,
        "pkcs8-str": pkcs8.decode(),
        "traditional-bytes": traditional,
        "spki-bytes": spki,
        "spki-str": spki.decode(),
        "pkcs1-public-bytes": pkcs1,
    }


def _uncached_lines(key: rsa.RSAPrivateKey) -> dict[str, str | bytes]:
    """OpenSSH shapes PyJWT accepts; the memo never caches them."""
    line = _ssh_public(key)
    certificate = _ssh_certificate(key.public_key())
    return {
        "openssh-bytes": line,
        "openssh-str": line.decode(),
        "certificate-bytes": certificate,
        "certificate-str": certificate.decode(),
    }


def _refused_inputs(key: rsa.RSAPrivateKey) -> dict[str, object]:
    ec_key = ec.generate_private_key(ec.SECP256R1())
    ed_key = ed25519.Ed25519PrivateKey.generate()
    dsa_key = dsa.generate_private_key(key_size=1024)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", CryptographyDeprecationWarning)  # SSH DSA keys
        dsa_line = dsa_key.public_key().public_bytes(
            serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
        )
    return {
        "garbage-pem": "-----BEGIN PRIVATE KEY-----\nnot a key\n-----END PRIVATE KEY-----\n",
        "encrypted-pem": _pem(key, password=b"secret-passphrase"),
        "ec-private-pem": ec_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
        "ssh-rsa-not-base64": b"ssh-rsa AAAA-not-base64",
        "dsa-openssh": dsa_line,
        "ecdsa-openssh": ec_key.public_key().public_bytes(
            serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
        ),
        "ed25519-openssh": ed_key.public_key().public_bytes(
            serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
        ),
        "ecdsa-certificate": _ssh_certificate(ec_key.public_key(), ed_key),
        "ed25519-certificate": _ssh_certificate(ed_key.public_key(), ed_key),
    }


def _algorithms() -> list[Any]:
    from tests import harness_speed

    kinds: tuple[Any, ...] = harness_speed.jwt_memo_reach().algorithm_types
    return [kind(kind.SHA256) for kind in kinds]


def _exercise_every_shape(original: Callable[..., Any], key: rsa.RSAPrivateKey) -> None:
    """Every key shape and refused input on every RSA algorithm class, through
    the original and through whatever prepare_key is installed, then JWT round
    trips with PEM and OpenSSH keys."""
    refused = _refused_inputs(key)
    for algorithm in _algorithms():
        for value in (*_cached_shapes(key).values(), *_uncached_lines(key).values()):
            assert _public_numbers(original(algorithm, value)) == key.public_key().public_numbers()
            assert _public_numbers(algorithm.prepare_key(value)) == _public_numbers(key)
        for refused_value in refused.values():
            for call in (original, type(algorithm).prepare_key):
                with pytest.raises((jwt.exceptions.InvalidKeyError, TypeError)):
                    call(algorithm, refused_value)
    token = jwt.encode({"sub": "1"}, _pem(key), algorithm="RS256")
    for public in (_public_pem(key), _ssh_public(key), _ssh_public(key).decode()):
        assert jwt.decode(token, public, algorithms=["RS256"]) == {"sub": "1"}
    signed = jwt.encode({"sub": "2"}, _pem(key).decode(), algorithm="PS256")
    assert jwt.decode(signed, _public_pem(key).decode(), algorithms=["PS256"]) == {"sub": "2"}


def _clear_key_abc_caches() -> None:
    """Empty the isinstance() caches of the key ABCs (a cache only, never an
    answer), so the next parse runs their full ABCMeta hooks."""
    key_types: tuple[Any, ...] = jwt.algorithms.RSAAlgorithm._crypto_key_types
    for klass in key_types:
        klass._abc_caches_clear()


def _nested_codes(code: types.CodeType) -> set[types.CodeType]:
    found = {code}
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            found |= _nested_codes(const)
    return found


def trace_gaps(
    reach: Any, calls: Iterable[tuple[Callable[..., object], tuple[Any, ...]]]
) -> list[str]:
    """Run each call under sys.setprofile and name every Python function it runs
    that the reach does not follow, every C function it calls that the guard
    does not watch (a recorded value, or a method of an immutable type such as
    str.encode), and every function it runs that looks a name up at run time.

    gc is off during the trace, so no finalizer adds an unrelated frame, and the
    previous profiler (coverage, say) is put back afterwards."""
    allowed: set[types.CodeType] = set()
    for function in reach.functions:
        allowed |= _nested_codes(function.__code__)
    watched = {id(binding.value) for binding in reach.bindings}
    watched |= {id(value) for value in reach.class_attrs.values()}
    setprofile = sys.setprofile
    gaps: set[str] = set()
    entered: set[types.CodeType] = set()

    def profile(frame: types.FrameType, event: str, arg: Any) -> None:
        if event == "call":
            code = frame.f_code
            entered.add(code)
            if code not in allowed:
                gaps.add(f"runs {code.co_qualname} ({code.co_filename}:{code.co_firstlineno})")
            return
        if event != "c_call" or arg is setprofile or id(arg) in watched:
            return
        owner = getattr(arg, "__self__", None)
        if owner is not None and not isinstance(owner, types.ModuleType):
            owner_type = owner if isinstance(owner, type) else type(owner)
            if owner_type.__flags__ & _IMMUTABLE_TYPE_FLAG:
                return
        objclass = getattr(arg, "__objclass__", None)
        if isinstance(objclass, type) and objclass.__flags__ & _IMMUTABLE_TYPE_FLAG:
            return
        gaps.add(f"calls {getattr(arg, '__qualname__', repr(arg))}")

    previous = sys.getprofile()
    collecting = gc.isenabled()
    gc.disable()
    sys.setprofile(profile)
    try:
        for function, args in calls:
            function(*args)
    finally:
        sys.setprofile(previous)
        if collecting:
            gc.enable()
    for code in entered:
        dynamic = sorted(_DYNAMIC_LOOKUPS & set(code.co_names))
        if dynamic:
            gaps.add(f"{code.co_qualname} looks names up at run time ({', '.join(dynamic)})")
    return sorted(gaps)


def _probe_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("HERDLY_TEST_", "COV_"))
        and k not in {"PYTEST_ADDOPTS", "PYTEST_CURRENT_TEST"}
    }
    env.update(
        {"PYTEST_VERSION": "9.1.1", "GOATFARM_TEST_DB": "goatfarm_tests_speed_01_k_probe_test"}
    )
    return env


def _run_probe(source: str) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, "-c", source],
        cwd=BACKEND,
        env=_probe_env(),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    payload: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    return payload


def _outcome(call: Callable[[], object]) -> tuple[str, object]:
    try:
        answer = call()
    except Exception as exc:  # whatever the original raises is the expectation
        return ("raises", (type(exc), str(exc)))
    if isinstance(answer, rsa.RSAPrivateKey | rsa.RSAPublicKey):
        return ("key", _public_numbers(answer))
    return ("object", answer)


# --- TM-09b-R: what the guard watches ----------------------------------------------------------


def _wrap(dotted: str) -> Patch:
    def apply(patch: pytest.MonkeyPatch, calls: list[int]) -> None:
        owner, name = _resolve(dotted)
        patch.setattr(owner, name, _counting(getattr(owner, name), calls))

    return apply


def _shadow_isinstance(module: str) -> Patch:
    """A module-level isinstance, which Python finds before the builtin."""

    def apply(patch: pytest.MonkeyPatch, calls: list[int]) -> None:
        patch.setattr(
            importlib.import_module(module),
            "isinstance",
            _counting(builtins.isinstance, calls),
            raising=False,
        )

    return apply


def _wrap_getattribute(patch: pytest.MonkeyPatch, calls: list[int]) -> None:
    original = object.__getattribute__

    def getattribute(self: object, name: str) -> Any:
        calls.append(1)
        return original(self, name)

    patch.setattr(jwt.algorithms.RSAAlgorithm, "__getattribute__", getattribute)


# id -> (patch, whether the patched object runs on every call)
_PEM_PATH_PATCHES: dict[str, tuple[Patch, bool]] = {
    "jwt-algorithms-isinstance-shadow": (_shadow_isinstance("jwt.algorithms"), True),
    "jwt-utils-isinstance-shadow": (_shadow_isinstance("jwt.utils"), True),
    "jwt-algorithms-cast": (_wrap("jwt.algorithms.cast"), True),
    "abcmeta-instancecheck": (_wrap("abc.ABCMeta.__instancecheck__"), True),
    # The ABC caches answer later checks without calling it: replaced, not reached.
    "abcmeta-subclasscheck": (_wrap("abc.ABCMeta.__subclasscheck__"), False),
    "abc-instancecheck-helper": (_wrap("abc._abc_instancecheck"), True),
    "rsa-algorithm-getattribute": (_wrap_getattribute, True),
}


@pytest.mark.parametrize("case", sorted(_PEM_PATH_PATCHES))
def test_a_replaced_name_the_pem_parse_reads_sends_every_call_to_the_original(
    memo: Any, rsa_keys: list[rsa.RSAPrivateKey], case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch, reached = _PEM_PATH_PATCHES[case]
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    pem = _pem(rsa_keys[0])
    cached = algorithm.prepare_key(pem)
    assert algorithm.prepare_key(pem) is cached
    calls: list[int] = []
    patch(monkeypatch, calls)
    before = memo.stats()
    for _ in range(2):
        prepared = algorithm.prepare_key(pem)
        assert prepared is not cached
        assert _public_numbers(prepared) == _public_numbers(cached)
    during = memo.stats()
    assert during["bypass"] == before["bypass"] + 2, (before, during)
    assert during["hit"] == before["hit"]
    if reached:
        assert len(calls) >= 2
    monkeypatch.undo()
    assert algorithm.prepare_key(pem) is cached
    assert memo.stats()["hit"] == during["hit"] + 1


def test_a_key_abc_given_another_metaclass_sends_every_call_to_the_original(
    memo: Any, rsa_keys: list[rsa.RSAPrivateKey]
) -> None:
    """isinstance() dispatches on the key ABC's own type, which a test can change by
    assigning the class's __class__: no binding changes, so the guard records each
    held class's metaclass (and its MRO), before a call and after a miss."""
    from tests import harness_speed

    key_type: Any = rsa.RSAPrivateKey  # Any: mypy has no model of assigning a class's __class__
    original_meta = type(key_type)
    calls: list[int] = []

    class CountingMeta(abc.ABCMeta):
        def __instancecheck__(cls, instance: object) -> bool:
            calls.append(1)
            return super().__instancecheck__(instance)

    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    pem = _pem(rsa_keys[0])
    cached = algorithm.prepare_key(pem)
    assert algorithm.prepare_key(pem) is cached
    before = memo.stats()
    key_type.__class__ = CountingMeta  # monkeypatch cannot undo a class's __class__
    try:
        for _ in range(2):
            prepared = algorithm.prepare_key(pem)
            assert prepared is not cached
            assert _public_numbers(prepared) == _public_numbers(cached)
    finally:
        key_type.__class__ = original_meta
    during = memo.stats()
    assert during["bypass"] == before["bypass"] + 2, (before, during)
    assert during["hit"] == before["hit"]
    assert len(calls) >= 2
    assert algorithm.prepare_key(pem) is cached
    assert memo.stats()["hit"] == during["hit"] + 1

    # A swap made while a first parse runs is never stored (the check after a miss).
    text = _pem(rsa_keys[1]).decode()

    class ClaimingMeta(abc.ABCMeta):
        def __instancecheck__(cls, instance: object) -> bool:
            return instance == text or super().__instancecheck__(instance)

    swaps: list[int] = []

    def swapping(owner: Any, key: Any) -> Any:
        if not swaps:  # once: the swap appears after the guard's first check
            swaps.append(1)
            key_type.__class__ = ClaimingMeta
        return harness_speed.ORIGINAL_PREPARE_KEY(owner, key)

    private = harness_speed.PreparedKeyMemo(swapping)
    try:
        assert private(algorithm, text) is text  # today's path: the text is "a key"
    finally:
        key_type.__class__ = original_meta
    assert private.stats() == {"hit": 0, "miss": 0, "bypass": 1, "size": 0}
    genuine = private(algorithm, text)
    assert _public_numbers(genuine) == _public_numbers(rsa_keys[1])
    assert private.stats() == {"hit": 0, "miss": 1, "bypass": 1, "size": 1}
    assert private(algorithm, text) is genuine


def _shadow_rsa_format_entry(patch: pytest.MonkeyPatch, calls: list[int]) -> None:
    owner, name = _resolve(f"{_SSH}._KEY_FORMATS")
    entry = getattr(owner, name)[b"ssh-rsa"]
    # setitem on the instance dict: undo removes the attribute again.
    patch.setitem(vars(entry), "load_public", _counting(entry.load_public, calls))


def _swap_rsa_format_entry_class(patch: pytest.MonkeyPatch, calls: list[int]) -> None:
    owner, name = _resolve(f"{_SSH}._KEY_FORMATS")
    entry = getattr(owner, name)[b"ssh-rsa"]

    class Refusing(type(entry)):  # type: ignore[misc]
        def load_public(self, data: Any) -> Any:
            calls.append(1)
            raise ValueError("tests-speed-01: this format refuses")

    patch.setattr(entry, "__class__", Refusing)


def _refuse(dotted: str) -> Patch:
    def apply(patch: pytest.MonkeyPatch, calls: list[int]) -> None:
        def refusing(*args: Any, **kwargs: Any) -> Any:
            calls.append(1)
            raise ValueError("tests-speed-01: refused")

        owner, name = _resolve(dotted)
        patch.setattr(owner, name, refusing)

    return apply


def _refusing_certificate_type(patch: pytest.MonkeyPatch, calls: list[int]) -> None:
    class Refusing:
        def __init__(self, value: object) -> None:
            calls.append(1)
            raise ValueError("tests-speed-01: no certificate type")

    owner, name = _resolve(f"{_SSH}.SSHCertificateType")
    patch.setattr(owner, name, Refusing)


# id -> (input, patch, whether the original then refuses)
_OPENSSH_PATCHES: dict[str, tuple[str, Patch, bool]] = {
    "ssh-lookup-kformat": ("key", _wrap(f"{_SSH}._lookup_kformat"), False),
    "ssh-get-mpint": ("key", _wrap(f"{_SSH}._get_mpint"), False),
    "ssh-format-rsa-load-public": ("key", _wrap(f"{_SSH}._SSHFormatRSA.load_public"), False),
    "cryptography-check-byteslike": ("key", _wrap("cryptography.utils._check_byteslike"), False),
    "rsa-public-numbers-public-key": (
        "key",
        _wrap("cryptography.hazmat.primitives.asymmetric.rsa.RSAPublicNumbers.public_key"),
        False,
    ),
    "key-format-entry-instance-attribute": ("key", _shadow_rsa_format_entry, False),
    "key-format-entry-class-swapped": ("key", _swap_rsa_format_entry_class, True),
    "ssh-certificate-init": ("certificate", _refuse(f"{_SSH}.SSHCertificate.__init__"), True),
    "ssh-certificate-type": ("certificate", _refusing_certificate_type, True),
}


@pytest.mark.parametrize("case", sorted(_OPENSSH_PATCHES))
def test_openssh_keys_are_never_cached_so_every_patch_of_their_parse_is_reached(
    memo: Any, rsa_keys: list[rsa.RSAPrivateKey], case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests import harness_speed

    shape, patch, refuses = _OPENSSH_PATCHES[case]
    key = rsa_keys[0]
    line = _ssh_public(key) if shape == "key" else _ssh_certificate(key.public_key())
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    first, second = algorithm.prepare_key(line), algorithm.prepare_key(line.decode())
    assert first is not second
    assert _public_numbers(first) == _public_numbers(second) == _public_numbers(key)
    calls: list[int] = []
    patch(monkeypatch, calls)
    expected = _outcome(functools.partial(harness_speed.ORIGINAL_PREPARE_KEY, algorithm, line))
    assert (expected[0] == "raises") is refuses, expected
    for _ in range(2):
        assert _outcome(functools.partial(algorithm.prepare_key, line)) == expected
    assert len(calls) >= 3
    assert memo.stats() == {"hit": 0, "miss": 0, "bypass": 0, "size": 0}


def test_the_reach_follows_the_helpers_the_parse_calls() -> None:
    from tests import harness_speed

    reach = harness_speed.jwt_memo_reach()
    names = {f"{function.__module__}.{function.__qualname__}" for function in reach.functions}
    for required in (
        "jwt.algorithms.RSAAlgorithm.prepare_key",
        "jwt.algorithms.Algorithm.check_crypto_key_type",
        "jwt.utils.force_bytes",
        "typing.cast",
        "abc.ABCMeta.__instancecheck__",
        "abc.ABCMeta.__subclasscheck__",
        f"{_SSH}.load_ssh_public_key",
    ):
        assert required in names, required
    assert {kind.__name__ for kind in reach.algorithm_types} == {
        "RSAAlgorithm",
        "RSAPSSAlgorithm",
    }


def test_a_root_that_is_not_one_python_function_is_refused() -> None:
    """The derivation fails closed: a root it cannot read as exactly one Python
    function raises, so install_lever leaves K unaudited instead of guarding a
    reach it never derived (a missing root raises AttributeError, test_harness_versions)."""
    from tests import harness_speed

    def getter(owner: object) -> int:
        return 1

    def setter(owner: object, value: int) -> None:
        del owner, value

    both = property(getter, setter)  # two Python functions, not one
    for root in (len, staticmethod(len), functools.partial(_partial_target, 1), both, object()):
        with pytest.raises(TypeError, match="is not a Python function"):
            harness_speed._ReadSet.derive(roots=(root,))


def test_every_recorded_item_is_rechecked_at_each_call() -> None:
    from tests import harness_speed

    reach = harness_speed.jwt_memo_reach()
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    assert not reach.patched(algorithm)
    for index, binding in enumerate(reach.bindings):
        bindings = list(reach.bindings)
        bindings[index] = dataclasses.replace(binding, value=object())
        changed = dataclasses.replace(reach, bindings=tuple(bindings))
        assert changed.patched(algorithm), f"{binding.where}.{binding.name}"
    for index, state in enumerate(reach.function_states):
        for attribute in ("code", "defaults", "kwdefaults"):
            states = list(reach.function_states)
            change: dict[str, Any] = {attribute: object()}
            states[index] = dataclasses.replace(state, **change)
            changed = dataclasses.replace(reach, function_states=tuple(states))
            assert changed.patched(algorithm), (state.function.__qualname__, attribute)
    assert reach.containers, "the reach reads at least one container (ssh._KEY_FORMATS)"
    for index, container in enumerate(reach.containers):
        containers = list(reach.containers)
        containers[index] = dataclasses.replace(container, entries=(*container.entries, object()))
        changed = dataclasses.replace(reach, containers=tuple(containers))
        assert changed.patched(algorithm), container.where
    held = {record.klass for record in reach.metaclasses}
    assert {rsa.RSAPrivateKey, rsa.RSAPublicKey} <= held, "the key ABCs' metaclass is recorded"
    for index, record in enumerate(reach.metaclasses):
        for field in ("metaclass", "mro"):
            records = list(reach.metaclasses)
            replacement: dict[str, Any] = {field: object()}
            records[index] = dataclasses.replace(record, **replacement)
            changed = dataclasses.replace(reach, metaclasses=tuple(records))
            assert changed.patched(algorithm), (record.klass.__qualname__, field)
    for name in reach.class_attrs:
        changed = dataclasses.replace(reach, class_attrs={**reach.class_attrs, name: object()})
        assert changed.patched(algorithm), name


def test_every_reached_function_is_the_value_of_a_recorded_binding() -> None:
    """So replacing any function the parse runs, in its namespace, is seen."""
    from tests import harness_speed

    reach = harness_speed.jwt_memo_reach()
    values = [binding.value for binding in reach.bindings] + list(reach.class_attrs.values())
    recorded = {id(f) for value in values for f in harness_speed._python_functions(value)}
    for function in reach.functions:
        if function is harness_speed.ORIGINAL_PREPARE_KEY:
            continue  # replacing it replaces the memo wrapper: nothing to hide
        assert id(function) in recorded, f"{function.__module__}.{function.__qualname__}"


def test_the_cached_parse_runs_nothing_outside_the_reach(
    rsa_keys: list[rsa.RSAPrivateKey],
) -> None:
    from tests import harness_speed

    reach = harness_speed.jwt_memo_reach()
    key = rsa_keys[0]
    algorithms = _algorithms()
    for algorithm in algorithms:
        for label, value in _cached_shapes(key).items():
            assert reach.cacheable(algorithm, value) is not None, label
        for label, value in _uncached_lines(key).items():
            assert reach.cacheable(algorithm, value) is None, label
    _clear_key_abc_caches()
    calls = [
        (harness_speed.ORIGINAL_PREPARE_KEY, (algorithm, value))
        for algorithm in algorithms
        for value in _cached_shapes(key).values()
    ]
    assert trace_gaps(reach, calls) == []


def fresh_process_report() -> dict[str, Any]:
    """Run by the next test in a fresh interpreter, where no key has been parsed
    and no ABC cache is warm: derive the reach first, trace the first parses,
    then exercise every shape twice and report what changed."""
    from tests import harness_speed

    reach = harness_speed.jwt_memo_reach()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    algorithms = _algorithms()
    _clear_key_abc_caches()
    gaps = trace_gaps(
        reach,
        [
            (harness_speed.ORIGINAL_PREPARE_KEY, (algorithm, value))
            for algorithm in algorithms
            for value in _cached_shapes(key).values()
        ],
    )
    _exercise_every_shape(harness_speed.ORIGINAL_PREPARE_KEY, key)
    token = abc.get_cache_token()
    with harness_speed.temporary_jwt_memo():
        _exercise_every_shape(harness_speed.ORIGINAL_PREPARE_KEY, key)
    return {
        "gaps": gaps,
        "patched": sorted(type(a).__name__ for a in algorithms if reach.patched(a)),
        "abc_token_changed_on_a_second_round": abc.get_cache_token() != token,
    }


_FRESH_PROBE = (
    "import json\n"
    "from tests import test_harness_jwt_memo as k\n"
    "print(json.dumps(k.fresh_process_report()))\n"
)


def test_a_fresh_process_runs_nothing_outside_the_reach_and_never_trips_its_own_guard() -> None:
    report = _run_probe(_FRESH_PROBE)
    assert report["gaps"] == []
    assert report["patched"] == []
    assert report["abc_token_changed_on_a_second_round"] is False


def test_no_global_the_parse_sets_itself_switches_the_memo_off(
    rsa_keys: list[rsa.RSAPrivateKey],
) -> None:
    from tests import harness_speed

    reach = harness_speed.jwt_memo_reach()
    _exercise_every_shape(harness_speed.ORIGINAL_PREPARE_KEY, rsa_keys[0])
    token = abc.get_cache_token()
    with harness_speed.temporary_jwt_memo():
        _exercise_every_shape(harness_speed.ORIGINAL_PREPARE_KEY, rsa_keys[0])
    assert abc.get_cache_token() == token
    suite = harness_speed.JWT_MEMO
    for algorithm in _algorithms():
        assert not reach.patched(algorithm), type(algorithm).__name__
        if suite is not None:
            # Derived at conftest import, before this process parsed any key.
            assert not suite.patched(algorithm), (
                "the suite-wide memo's guard is tripped: every later call in this "
                f"process bypasses ({type(algorithm).__name__})"
            )


# --- the cache domain, ABC registrations and changes during a miss -----------------------------


def test_the_memo_caches_only_exact_pem_text_on_pyjwts_own_rsa_classes(
    memo: Any, rsa_keys: list[rsa.RSAPrivateKey]
) -> None:
    from tests import harness_speed

    key, other = rsa_keys[0], rsa_keys[1]
    pem = _pem(key)

    class EncodesAnotherKey(str):
        def encode(self, encoding: str = "utf-8", errors: str = "strict") -> bytes:
            return _pem(other)

    class LooksLikeSsh(bytes):
        def startswith(self, *args: Any, **kwargs: Any) -> bool:
            return True

    class OwnAlgorithm(jwt.algorithms.RSAAlgorithm):
        pass

    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    algorithm.prepare_key(pem)
    algorithm.prepare_key(_pem(other))
    baseline = memo.stats()
    cases: dict[str, tuple[Any, object]] = {
        "str-subclass-overriding-encode": (algorithm, EncodesAnotherKey(pem.decode())),
        "bytes-subclass-overriding-startswith": (algorithm, LooksLikeSsh(pem)),
        "pem-after-a-newline": (algorithm, b"\n" + pem),
        "str-that-does-not-encode": (algorithm, pem.decode() + "\udcff"),
        "algorithm-subclass": (OwnAlgorithm(OwnAlgorithm.SHA256), pem),
        **{label: (algorithm, value) for label, value in _uncached_lines(key).items()},
    }
    for label, (owner, value) in cases.items():
        expected = _outcome(functools.partial(harness_speed.ORIGINAL_PREPARE_KEY, owner, value))
        for _ in range(2):
            assert _outcome(functools.partial(owner.prepare_key, value)) == expected, label
        if expected[0] == "key":
            assert owner.prepare_key(value) is not owner.prepare_key(value), label
    assert memo.stats() == baseline


def test_a_str_registered_as_a_key_type_is_returned_unchanged_and_never_cached(
    memo: Any,
) -> None:
    from tests import harness_speed

    class RegisteredText(str):
        pass

    rsa.RSAPrivateKey.register(RegisteredText)
    text = "-----BEGIN PRIVATE KEY-----\nnot parsed\n-----END PRIVATE KEY-----\n"
    value = RegisteredText(text)
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    assert harness_speed.ORIGINAL_PREPARE_KEY(algorithm, value) is value
    for _ in range(2):
        assert algorithm.prepare_key(value) is value
    # The plain text is still judged on its own: the original refuses it.
    for _ in range(2):
        with pytest.raises(jwt.exceptions.InvalidKeyError):
            algorithm.prepare_key(text)
    assert memo.stats()["size"] == 0


def test_an_abc_registration_empties_the_memo(memo: Any, rsa_keys: list[rsa.RSAPrivateKey]) -> None:
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    pem = _pem(rsa_keys[2])
    cached = algorithm.prepare_key(pem)
    assert algorithm.prepare_key(pem) is cached
    flushes = memo.flushes()

    class Probe(abc.ABC):  # noqa: B024 (registering needs no abstract method)
        pass

    Probe.register(int)  # any registration moves abc.get_cache_token()
    before = memo.stats()
    fresh = algorithm.prepare_key(pem)
    after = memo.stats()
    assert fresh is not cached
    assert _public_numbers(fresh) == _public_numbers(cached)
    assert memo.flushes() == flushes + 1
    assert after["miss"] == before["miss"] + 1
    assert after["hit"] == before["hit"]
    assert algorithm.prepare_key(pem) is fresh


def test_a_change_made_while_the_original_runs_is_never_stored(
    rsa_keys: list[rsa.RSAPrivateKey], monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests import harness_speed

    original = harness_speed.ORIGINAL_PREPARE_KEY
    changes: list[int] = []

    def changing(algorithm: Any, key: Any) -> Any:
        if not changes:  # once: a module-level shadow appears mid-call
            changes.append(1)
            monkeypatch.setattr(jwt.algorithms, "isinstance", builtins.isinstance, raising=False)
        return original(algorithm, key)

    memo = harness_speed.PreparedKeyMemo(changing)
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    pem = _pem(rsa_keys[0])
    first = memo(algorithm, pem)
    assert memo.stats() == {"hit": 0, "miss": 0, "bypass": 1, "size": 0}
    monkeypatch.undo()
    second = memo(algorithm, pem)
    assert second is not first
    assert memo.stats() == {"hit": 0, "miss": 1, "bypass": 1, "size": 1}
    assert memo(algorithm, pem) is second


# --- TM-09c-R: an edit inside what the parse uses ------------------------------------------------


def _new_code(dotted: str) -> Callable[[pytest.MonkeyPatch], None]:
    """Give a function a new code object equal to its own (code.replace()):
    nothing changes but the identity the guard records."""

    def apply(patch: pytest.MonkeyPatch) -> None:
        owner, name = _resolve(dotted)
        function = getattr(owner, name)
        patch.setattr(function, "__code__", function.__code__.replace())

    return apply


def _new_code_through_object_setattr(patch: pytest.MonkeyPatch) -> None:
    function = vars(jwt.algorithms)["force_bytes"]
    patch.setattr(function, "__code__", function.__code__)  # records the undo
    object.__setattr__(function, "__code__", function.__code__.replace())


def _new_code_through_a_local_alias(patch: pytest.MonkeyPatch) -> None:
    alias = jwt.utils.force_bytes
    patch.setattr(alias, "__code__", alias.__code__.replace())


def _new_defaults(patch: pytest.MonkeyPatch) -> None:
    patch.setattr(jwt.utils.force_bytes, "__defaults__", (b"",))


def _new_root_code(patch: pytest.MonkeyPatch) -> None:
    root = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"].__wrapped__
    patch.setattr(root, "__code__", root.__code__.replace())


def _key_formats() -> dict[bytes, Any]:
    owner, name = _resolve(f"{_SSH}._KEY_FORMATS")
    formats: dict[bytes, Any] = getattr(owner, name)
    return formats


def _key_format_added_with_ior(patch: pytest.MonkeyPatch) -> None:
    formats = _key_formats()
    patch.setitem(formats, b"ssh-herdly", None)  # records the undo: the key was absent
    del formats[b"ssh-herdly"]
    formats |= {b"ssh-herdly": formats[b"ssh-rsa"]}  # the same dict object, edited


def _key_format_replaced_through_vars(patch: pytest.MonkeyPatch) -> None:
    owner, name = _resolve(f"{_SSH}._KEY_FORMATS")
    formats = vars(owner)[name]
    patch.setitem(formats, b"ssh-rsa", formats[b"ssh-ed25519"])


def _key_format_deleted(patch: pytest.MonkeyPatch) -> None:
    patch.delitem(_key_formats(), b"ssh-ed25519")


_IN_PLACE_EDITS: dict[str, Callable[[pytest.MonkeyPatch], None]] = {
    "force-bytes-code-through-a-local-alias": _new_code_through_a_local_alias,
    "force-bytes-code-through-object-setattr": _new_code_through_object_setattr,
    "force-bytes-defaults": _new_defaults,
    "typing-cast-code": _new_code("typing.cast"),
    "check-crypto-key-type-code": _new_code("jwt.algorithms.Algorithm.check_crypto_key_type"),
    "prepare-key-code-through-wrapped": _new_root_code,
    "abcmeta-instancecheck-code": _new_code("abc.ABCMeta.__instancecheck__"),
    "key-formats-entry-added-with-ior": _key_format_added_with_ior,
    "key-formats-entry-replaced-through-vars": _key_format_replaced_through_vars,
    "key-formats-entry-deleted": _key_format_deleted,
}


@pytest.mark.parametrize("case", sorted(_IN_PLACE_EDITS))
def test_an_edit_inside_what_the_parse_uses_sends_every_call_to_the_original(
    memo: Any, rsa_keys: list[rsa.RSAPrivateKey], case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    pem = _pem(rsa_keys[1])
    cached = algorithm.prepare_key(pem)
    assert algorithm.prepare_key(pem) is cached
    _IN_PLACE_EDITS[case](monkeypatch)
    before = memo.stats()
    for _ in range(2):
        prepared = algorithm.prepare_key(pem)
        assert prepared is not cached
        assert _public_numbers(prepared) == _public_numbers(cached)
    during = memo.stats()
    assert during["bypass"] == before["bypass"] + 2, (before, during)
    assert during["hit"] == before["hit"]
    monkeypatch.undo()
    assert algorithm.prepare_key(pem) is cached
    assert memo.stats()["hit"] == during["hit"] + 1


_SYNTHETIC_TABLE: dict[str, int] = {"herdly": 1}


def _synthetic_root(value: str, *, table: dict[str, int] = _SYNTHETIC_TABLE) -> int:
    return table.get(value, 0)


def _synthetic_closure() -> Callable[[str], int]:
    offsets = [1]

    def root(value: str) -> int:
        return len(value) + offsets[0]

    return root


def test_the_guard_sees_edits_inside_keyword_defaults_closures_and_their_containers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No function the parse runs has keyword defaults or a closure at the
    audited versions, so these rules are proved on functions made for it."""
    from tests import harness_speed

    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    reach = harness_speed._ReadSet.derive(roots=(_synthetic_root,))
    assert not reach.patched(algorithm)
    kwdefaults = _synthetic_root.__kwdefaults__
    assert kwdefaults is not None
    monkeypatch.setitem(kwdefaults, "table", {})
    assert reach.patched(algorithm)
    monkeypatch.undo()
    assert not reach.patched(algorithm)
    monkeypatch.setitem(_SYNTHETIC_TABLE, "goat", 2)
    assert reach.patched(algorithm)
    monkeypatch.undo()
    assert not reach.patched(algorithm)

    root = _synthetic_closure()
    closure_reach = harness_speed._ReadSet.derive(roots=(root,))
    assert not closure_reach.patched(algorithm)
    assert root.__closure__ is not None
    cell = root.__closure__[0]
    offsets = cell.cell_contents
    cell.cell_contents = [1]
    assert closure_reach.patched(algorithm)
    cell.cell_contents = offsets
    assert not closure_reach.patched(algorithm)
    offsets.append(2)
    assert closure_reach.patched(algorithm)
    offsets.pop()
    assert not closure_reach.patched(algorithm)


class _Constructed:
    def __init__(self) -> None:
        self.ready = True


def _root_that_constructs() -> object:
    return _Constructed()


def _partial_target(value: int) -> int:
    return value + 1


_PARTIAL = functools.partial(_partial_target, 1)


def _root_that_calls_a_partial() -> int:
    return _PARTIAL()


def _root_that_looks_a_name_up() -> object:
    return getattr(jwt.algorithms, "has_crypto")  # noqa: B009


@pytest.mark.parametrize(
    ("root", "expected"),
    [
        (_root_that_constructs, "runs _Constructed.__init__"),
        (_root_that_calls_a_partial, "runs _partial_target"),
        (_root_that_looks_a_name_up, "looks names up at run time (getattr)"),
    ],
    ids=["constructor", "partial", "dynamic-lookup"],
)
def test_the_trace_audit_names_what_the_reach_does_not_follow(
    root: Callable[[], object], expected: str
) -> None:
    """The trace tests fail closed: a function reached only through a
    constructor or a partial, or a name looked up at run time, is reported."""
    from tests import harness_speed

    reach = harness_speed._ReadSet.derive(roots=(root,))
    gaps = trace_gaps(reach, [(root, ())])
    assert any(expected in gap for gap in gaps), gaps


# --- poison pairs: a change during a first parse never reaches a later test -------------------


def _poison_input(poison: str, key: rsa.RSAPrivateKey) -> str | bytes:
    """What both tests of a pair parse: PEM text, or an OpenSSH line."""
    return _ssh_public(key) if poison == "key-format-entry" else _pem(key).decode()


def _poison_force_bytes_code(
    patch: pytest.MonkeyPatch, key_a: rsa.RSAPrivateKey, key_b: rsa.RSAPrivateKey
) -> None:
    namespace: dict[str, Any] = {}
    exec(f"def substitute(value):\n    return {_pem(key_b)!r}\n", namespace)
    alias = jwt.utils.force_bytes
    patch.setattr(alias, "__code__", namespace["substitute"].__code__)


def _poison_instancecheck(
    patch: pytest.MonkeyPatch, key_a: rsa.RSAPrivateKey, key_b: rsa.RSAPrivateKey
) -> None:
    pem_a = _pem(key_a).decode()
    original = abc.ABCMeta.__instancecheck__

    def instancecheck(cls: Any, instance: object) -> bool:
        if cls is rsa.RSAPrivateKey and type(instance) is str and instance == pem_a:
            return True
        return original(cls, instance)

    patch.setattr(abc.ABCMeta, "__instancecheck__", instancecheck)


def _poison_instancecheck_helper(
    patch: pytest.MonkeyPatch, key_a: rsa.RSAPrivateKey, key_b: rsa.RSAPrivateKey
) -> None:
    pem_a = _pem(key_a).decode()
    owner, name = _resolve("abc._abc_instancecheck")
    original = getattr(owner, name)

    def helper(cls: type, instance: object) -> bool:
        if cls is rsa.RSAPrivateKey and type(instance) is str and instance == pem_a:
            return True
        result: bool = original(cls, instance)
        return result

    patch.setattr(owner, name, helper)


def _poison_key_format_entry(
    patch: pytest.MonkeyPatch, key_a: rsa.RSAPrivateKey, key_b: rsa.RSAPrivateKey
) -> None:
    formats = _key_formats()  # an alias of ssh._KEY_FORMATS
    entry = formats[b"ssh-rsa"]
    substitute = key_b.public_key()

    class Substitute(type(entry)):  # type: ignore[misc]
        def load_public(self, data: Any) -> Any:
            _key, rest = super().load_public(data)
            return substitute, rest

    patch.setitem(formats, b"ssh-rsa", Substitute())


_POISONS: dict[str, Callable[[pytest.MonkeyPatch, rsa.RSAPrivateKey, rsa.RSAPrivateKey], None]] = {
    "force-bytes-code": _poison_force_bytes_code,
    "abcmeta-instancecheck": _poison_instancecheck,
    "abc-instancecheck-helper": _poison_instancecheck_helper,
    "key-format-entry": _poison_key_format_entry,
}
_POISON_CASES = [(memo_kind, poison) for memo_kind in ("private", "suite") for poison in _POISONS]
_POISON_IDS = [f"{memo_kind}-{poison}" for memo_kind, poison in _POISON_CASES]


@pytest.fixture(scope="module")
def poison_keys() -> dict[tuple[str, str], tuple[rsa.RSAPrivateKey, rsa.RSAPrivateKey]]:
    """Keys no other test parses, so each pair's first parse is a miss."""
    return {
        case: (
            rsa.generate_private_key(public_exponent=65537, key_size=2048),
            rsa.generate_private_key(public_exponent=65537, key_size=2048),
        )
        for case in _POISON_CASES
    }


@pytest.fixture(scope="module")
def poison_memo() -> Any:
    """A private memo shared by both tests of a pair (not installed)."""
    from tests import harness_speed

    return harness_speed.PreparedKeyMemo(harness_speed.ORIGINAL_PREPARE_KEY)


def _poison_call(memo_kind: str, poison_memo: Any, value: str | bytes) -> Callable[[], Any]:
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    if memo_kind == "private":
        return functools.partial(poison_memo, algorithm, value)
    return functools.partial(algorithm.prepare_key, value)  # whatever is installed


@pytest.mark.parametrize(("memo_kind", "poison"), _POISON_CASES, ids=_POISON_IDS)
def test_poison_pair_1_a_change_during_a_first_parse(
    memo_kind: str,
    poison: str,
    poison_keys: dict[tuple[str, str], tuple[rsa.RSAPrivateKey, rsa.RSAPrivateKey]],
    poison_memo: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key_a, key_b = poison_keys[(memo_kind, poison)]
    _POISONS[poison](monkeypatch, key_a, key_b)
    answer = _poison_call(memo_kind, poison_memo, _poison_input(poison, key_a))()
    monkeypatch.undo()
    # The change worked: today's path answered with something other than key A.
    assert _outcome(lambda: answer) != ("key", _public_numbers(key_a))


@pytest.mark.parametrize(("memo_kind", "poison"), _POISON_CASES, ids=_POISON_IDS)
def test_poison_pair_2_a_later_test_gets_the_genuine_key(
    memo_kind: str,
    poison: str,
    poison_keys: dict[tuple[str, str], tuple[rsa.RSAPrivateKey, rsa.RSAPrivateKey]],
    poison_memo: Any,
) -> None:
    from tests import harness_speed

    key_a, _key_b = poison_keys[(memo_kind, poison)]
    suite = harness_speed.JWT_MEMO
    installed = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
    watched = poison_memo if memo_kind == "private" else None
    if memo_kind == "suite" and getattr(installed, harness_speed.JWT_MEMO_MARKER, None) is suite:
        watched = suite
    before = watched.stats() if watched is not None else None
    answer = _poison_call(memo_kind, poison_memo, _poison_input(poison, key_a))()
    assert _outcome(lambda: answer) == ("key", _public_numbers(key_a))
    if watched is not None and before is not None:
        assert watched.stats()["hit"] == before["hit"], "the first test's parse was stored"


# --- patches the parse never reads leave the memo on -------------------------------------------

# Round 1's census failed on each of these; none can change what prepare_key returns.
_UNRELATED_PATCHES: dict[str, str] = {
    "jwt-api-jwt-clock": "jwt.api_jwt.datetime",
    "pyjws-verify-signature": "jwt.api_jws.PyJWS._verify_signature",
    "pyjws-encode": "jwt.api_jws.PyJWS.encode",
    "pyjwt-decode": "jwt.api_jwt.PyJWT.decode",
    "rsa-algorithm-sign": "jwt.algorithms.RSAAlgorithm.sign",
    "rsa-algorithm-min-key-size": "jwt.algorithms.RSAAlgorithm._MIN_KEY_SIZE",
    "get-default-algorithms": "jwt.algorithms.get_default_algorithms",
}


@pytest.mark.parametrize("case", sorted(_UNRELATED_PATCHES))
def test_a_patch_the_parse_never_reads_leaves_the_memo_on(
    memo: Any, rsa_keys: list[rsa.RSAPrivateKey], case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, name = _resolve(_UNRELATED_PATCHES[case])
    original = getattr(owner, name)
    replacement: Any
    if isinstance(original, type):

        class Replacement(original):  # type: ignore[misc,valid-type]
            pass

        replacement = Replacement
    elif isinstance(original, int):
        replacement = int(str(original))  # an equal int, but another object
    else:
        replacement = _counting(original, [])
    algorithm = jwt.algorithms.RSAAlgorithm(jwt.algorithms.RSAAlgorithm.SHA256)
    pem = _pem(rsa_keys[2])
    cached = algorithm.prepare_key(pem)
    monkeypatch.setattr(owner, name, replacement)
    before = memo.stats()
    for _ in range(2):
        assert algorithm.prepare_key(pem) is cached
    after = memo.stats()
    assert after["hit"] == before["hit"] + 2
    assert after["bypass"] == before["bypass"]


# --- the foreign patch, and import safety ------------------------------------------------------


def test_uninstalling_the_memo_never_removes_a_foreign_patch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests import harness_speed

    def foreign(self: Any, key: Any) -> Any:
        return harness_speed.ORIGINAL_PREPARE_KEY(self, key)

    monkeypatch.setattr(harness_speed, "JWT_MEMO", harness_speed.JWT_MEMO)  # restored at undo
    monkeypatch.setattr(jwt.algorithms.RSAAlgorithm, "prepare_key", foreign)
    harness_speed.uninstall_jwt_memo()
    assert jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"] is foreign
    assert harness_speed.JWT_MEMO is None


def _import_time_nodes(statement: ast.stmt) -> Iterator[ast.AST]:
    """Every node of a module-level statement that runs at import: whole
    statements, but of a function only its decorators, defaults and
    annotations, and of a class its decorators, bases and body."""
    if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
        parts: list[ast.AST] = [*statement.decorator_list, *statement.args.defaults]
        parts += [default for default in statement.args.kw_defaults if default is not None]
        for argument in ast.walk(statement.args):
            if isinstance(argument, ast.arg) and argument.annotation is not None:
                parts.append(argument.annotation)
        if statement.returns is not None:
            parts.append(statement.returns)
        for part in parts:
            yield from ast.walk(part)
    elif isinstance(statement, ast.ClassDef):
        for part in (*statement.decorator_list, *statement.bases, *statement.keywords):
            yield from ast.walk(part)
        for inner in statement.body:
            yield from _import_time_nodes(inner)
    else:
        yield from ast.walk(statement)


def test_no_module_level_statement_reads_a_private_name() -> None:
    """A private library name read at import would make a library release that
    renames it stop the whole run at collection, not fail one test (R-19)."""
    tree = ast.parse(Path(__file__).read_text())
    offenders = [
        f"line {node.lineno}: .{node.attr}"
        for statement in tree.body
        for node in _import_time_nodes(statement)
        if isinstance(node, ast.Attribute)
        and node.attr.startswith("_")
        and not (node.attr.startswith("__") and node.attr.endswith("__"))
    ]
    assert offenders == []


_COLLECT_PROBE = """
import importlib, json
from cryptography import utils
from cryptography.hazmat.primitives.serialization import ssh
removed = []
for owner, name in (
    (ssh, "_SSHFormatRSA"), (ssh, "_KEY_FORMATS"), (ssh, "_lookup_kformat"),
    (ssh, "_get_mpint"), (utils, "_check_byteslike"),
):
    if hasattr(owner, name):
        delattr(owner, name)
        removed.append(name)
module = importlib.import_module("tests.test_harness_jwt_memo")
tests = sorted(name for name in vars(module) if name.startswith("test_"))
print(json.dumps({"removed": removed, "tests": tests}))
"""


def test_this_module_still_imports_when_cryptography_renames_its_private_ssh_names() -> None:
    report = _run_probe(_COLLECT_PROBE)
    assert len(report["removed"]) == 5
    assert report["tests"] == sorted(name for name in globals() if name.startswith("test_"))


def test_the_rsa_keys_fixture_makes_distinct_keys(rsa_keys: list[rsa.RSAPrivateKey]) -> None:
    numbers = {key.private_numbers().d for key in rsa_keys}
    assert len(numbers) == 3
    loaded: PrivateKeyTypes = serialization.load_pem_private_key(_pem(rsa_keys[0]), None)
    assert isinstance(loaded, rsa.RSAPrivateKey)
