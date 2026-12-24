"""Test-only speed levers for the backend suite (tests-speed-01).

Every lever here is either transparent (it returns exactly the objects or
bytes the slow path would) or a skip that a check proves changes nothing; any
doubt falls back to today's exact path. The levers exist only under
backend/tests, which the image never ships (.dockerignore, Dockerfile), and
this module refuses to load outside a pytest run on a throwaway database
(tests/harness_guard.py), before it imports anything from the application.

Levers:
- K, ``jwt_memo``: memoises PyJWT's RSAAlgorithm.prepare_key for PEM text, so
  issue_token stops re-parsing the signing key (about 50 ms of RSA key
  validation per token). RS256 is deterministic, so tokens are byte-identical.
  It caches only exact str/bytes PEM text on PyJWT's own RSA algorithm classes;
  before every call its guard re-checks by identity everything the parse can
  read (jwt_memo_reach(): names, the insides of every function the parse runs,
  the containers it reads, class attributes read through self), so a test that
  changes any of it, in any spelling, gets the original code and leaves no
  entry behind. tests/test_harness_jwt_memo.py traces the parse to prove the
  reach covers every function it runs; the K section below lists what no
  identity check can see.
- CK, ``checkpoint_pacing``: one process at a time issues CHECKPOINT every few
  seconds from a background thread, so the files each TRUNCATE leaves for the
  next checkpoint to unlink never pile up into a minutes-long checkpoint that
  every CREATE DATABASE in the suite then waits for. It changes no setting and
  touches no test database.

Knobs (environment; each can only switch a lever off, never on):
- HERDLY_TEST_HARNESS_OFF: comma list of levers, or ``all``;
- HERDLY_TEST_COLD_MODULES: comma list of test modules (``tests.test_x``) that
  run every test on today's code path (K off). The pacer is process-wide and
  changes nothing a test can observe, so it keeps running for them.

Library version gate: a lever installs only on the exact library versions it
was audited against (AUDITED_VERSIONS, AUDITED_PYTHON). On any other version,
or if installing raises, the lever stays off, the harness summary line lists it
under ``unaudited=`` and tests/test_harness_versions.py::
test_levers_run_only_on_audited_library_versions fails until someone re-audits
it (docs/development.md, Testing > Backend).
"""

import os

from . import harness_guard

_REFUSAL = harness_guard.problem(os.environ)
if _REFUSAL is not None:
    raise RuntimeError(_REFUSAL)

import abc  # noqa: E402
import asyncio  # noqa: E402
import builtins  # noqa: E402
import functools  # noqa: E402
import importlib.metadata  # noqa: E402
import inspect  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import types  # noqa: E402
from collections import Counter, OrderedDict  # noqa: E402
from collections.abc import Callable, Iterator, Mapping  # noqa: E402
from contextlib import contextmanager, suppress  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from typing import Any  # noqa: E402

import jwt.algorithms  # noqa: E402
from sqlalchemy import text  # noqa: E402

# Bound at import, exactly as conftest.py binds them, so the reset resolves its
# session factory, metadata and seed the way today's _clean_tables did.
from app.db import Base, get_sessionmaker  # noqa: E402
from app.seed import seed_reference_data  # noqa: E402

LEVERS: tuple[str, ...] = ("jwt_memo", "checkpoint_pacing")


def require_pytest_harness(test_db: str) -> None:
    """conftest.py's second check, with the database name it resolved."""
    refusal = harness_guard.problem({**os.environ, "GOATFARM_TEST_DB": test_db})
    if refusal is not None:
        raise RuntimeError(refusal)


KNOB_PREFIX = "HERDLY_TEST_"
OFF_KNOB = "HERDLY_TEST_HARNESS_OFF"
COLD_KNOB = "HERDLY_TEST_COLD_MODULES"
KNOB_NAMES: tuple[str, ...] = (OFF_KNOB, COLD_KNOB)

_MODULE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")


class HarnessIsolationError(AssertionError):
    """A lever's own check found a test-observable difference."""


@dataclass(frozen=True)
class HarnessKnobs:
    off: frozenset[str] = field(default_factory=frozenset)
    cold_modules: frozenset[str] = field(default_factory=frozenset)

    def enabled(self, lever: str) -> bool:
        return lever not in self.off

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> "HarnessKnobs":
        unknown = sorted(k for k in environ if k.startswith(KNOB_PREFIX) and k not in KNOB_NAMES)
        if unknown:
            raise ValueError(
                f"unknown test-harness knob(s) {unknown}; the known knobs are {list(KNOB_NAMES)}"
            )
        off: set[str] = set()
        for raw in environ.get(OFF_KNOB, "").split(","):
            entry = raw.strip()
            if not entry:
                continue
            if entry == "all":
                off.update(LEVERS)
            elif entry in LEVERS:
                off.add(entry)
            else:
                raise ValueError(
                    f"{OFF_KNOB}: unknown lever {entry!r}; use 'all' or any of {list(LEVERS)}"
                )
        cold: set[str] = set()
        for raw in environ.get(COLD_KNOB, "").split(","):
            entry = raw.strip()
            if not entry:
                continue
            if not _MODULE_NAME.fullmatch(entry):
                raise ValueError(f"{COLD_KNOB}: {entry!r} is not a module name like tests.test_x")
            cold.add(entry)
        return cls(off=frozenset(off), cold_modules=frozenset(cold))


KNOBS = HarnessKnobs.from_env(os.environ)

# Test modules that always run on today's path. Any entry needs an owner report.
COLD_MODULES: frozenset[str] = frozenset()


def is_cold(module_name: str) -> bool:
    return module_name in COLD_MODULES or module_name in KNOBS.cold_modules


# --- counters and the summary line ------------------------------------------------------------

COUNTERS: Counter[str] = Counter()


def summary_line(
    counters: Mapping[str, int] | None = None, unaudited: Mapping[str, str] | None = None
) -> str | None:
    """One additive line for pytest's terminal summary, or None.

    It carries no '<digits> passed', no '::', no FAILED/ERROR prefix and
    neither the word failed nor error, so no verdict parser can read it.
    """
    values = COUNTERS if counters is None else counters
    gaps = UNAUDITED if unaudited is None else unaudited
    memo = [values.get(f"jwt_memo_{k}", 0) for k in ("hit", "miss", "bypass")]
    pacing = [values.get(f"checkpoints_{k}", 0) for k in ("paced", "deferred", "refused")]
    if not any(memo) and not any(pacing) and not gaps:
        return None
    parts = [f"jwt key memo hit={memo[0]} miss={memo[1]} bypass={memo[2]}"]
    if any(pacing):
        parts.append(f"checkpoints paced={pacing[0]} deferred={pacing[1]} refused={pacing[2]}")
    if gaps:
        parts.append("unaudited=" + ",".join(sorted(gaps)))
    return "harness: " + "; ".join(parts)


# --- library version gate ----------------------------------------------------------------------

AUDITED_PYTHON: tuple[int, int] = (3, 13)
# lever -> distribution -> the exact version its wrapped internals were audited at.
AUDITED_VERSIONS: dict[str, dict[str, str]] = {
    "jwt_memo": {"PyJWT": "2.15.1", "cryptography": "50.0.0"},
    # Wraps no library internal (public asyncpg calls only): gated on CPython alone.
    "checkpoint_pacing": {},
}
_REAUDIT: dict[str, tuple[str, str]] = {
    "checkpoint_pacing": (
        "CK",
        "re-run tests/test_harness_checkpoint_pacing.py and one full suite with the pacer on",
    ),
    "jwt_memo": (
        "K",
        "re-read PyJWT's RSAAlgorithm.prepare_key and every function the trace tests list "
        "as run on a cached input (jwt_memo_reach() must follow each one), re-run TM-06 to "
        "TM-09c (tests/test_harness_jwt_memo.py) and K's A/B",
    ),
}

UNAUDITED: dict[str, str] = {}
INSTALLED: set[str] = set()
_UNINSTALL: dict[str, Callable[[], None]] = {}


def installed_versions() -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    for packages in AUDITED_VERSIONS.values():
        for package in packages:
            try:
                found[package] = importlib.metadata.version(package)
            except importlib.metadata.PackageNotFoundError:
                found[package] = None
    return found


def lever_version_problems(
    versions: Mapping[str, str | None], python: tuple[int, int]
) -> dict[str, str]:
    """lever -> why it must stay off on these versions (pure)."""
    problems: dict[str, str] = {}
    for lever in LEVERS:
        reasons: list[str] = []
        if tuple(python) != AUDITED_PYTHON:
            reasons.append(
                f"CPython {python[0]}.{python[1]} is running "
                f"(audited {AUDITED_PYTHON[0]}.{AUDITED_PYTHON[1]})"
            )
        for package, audited in AUDITED_VERSIONS.get(lever, {}).items():
            installed = versions.get(package)
            if installed is None:
                reasons.append(f"{package} is not installed (audited {audited})")
            elif installed != audited:
                reasons.append(f"{package} {installed} is installed (audited {audited})")
        if reasons:
            problems[lever] = "; ".join(reasons)
    return problems


def reaudit_message(lever: str, reason: str) -> str:
    letter, steps = _REAUDIT.get(lever, (lever, "re-audit its wrapped internals"))
    return (
        f"re-audit {letter} for {reason}: {steps}, then update AUDITED_VERSIONS in "
        "tests/harness_speed.py (docs/development.md, Testing > Backend, library version gate)"
    )


def install_lever(name: str, install: Callable[[], None], uninstall: Callable[[], None]) -> bool:
    """Install one lever if it is switched on and audited; never raise.

    A lever switched off by HERDLY_TEST_HARNESS_OFF is simply absent. A version
    mismatch, or any exception while installing (a partial install is undone),
    leaves today's path in place and records the lever in UNAUDITED.
    """
    if not KNOBS.enabled(name):
        return False
    problem = lever_version_problems(installed_versions(), sys.version_info[:2]).get(name)
    if problem is not None:
        UNAUDITED[name] = problem
        return False
    try:
        install()
    except Exception as exc:  # any install failure means today's path
        with suppress(Exception):
            uninstall()
        UNAUDITED[name] = f"installing it raised {exc!r}"
        return False
    INSTALLED.add(name)
    _UNINSTALL[name] = uninstall
    return True


def install_default_levers() -> None:
    """Called once at conftest import."""
    install_lever("jwt_memo", install_jwt_memo, uninstall_jwt_memo)


def uninstall_all() -> None:
    """Called at pytest_unconfigure: put every original back."""
    stop_checkpoint_pacer()
    for name in sorted(INSTALLED):
        with suppress(Exception):
            _UNINSTALL[name]()
    INSTALLED.clear()
    _UNINSTALL.clear()


@contextmanager
def cold_path() -> Iterator[None]:
    """Today's exact path for one test of a cold module."""
    with jwt_key_memo_disabled():
        yield


# --- the per-test database reset -------------------------------------------------------------


async def reset_database(*, force_full: bool = False) -> None:
    """Today's per-test reset, statement for statement: SET lock_timeout,
    TRUNCATE of every metadata table RESTART IDENTITY CASCADE, the reference
    seed and a commit, in one session from get_sessionmaker() (one pool
    checkout). ``force_full`` is accepted for the session-start reset."""
    del force_full  # every reset is a full one
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    async with get_sessionmaker()() as db:
        # Bound the wait instead of hanging the whole suite: a leaked lock
        # from a crashed test used to block TRUNCATE forever (P3,
        # 2026-09-20 audit) — 5s then a loud error beats an indefinite hang.
        await db.execute(text("SET lock_timeout = '5s'"))
        await db.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))
        await seed_reference_data(db)
        await db.commit()
    COUNTERS["resets_full"] += 1


# --- K: the JWT key memo ----------------------------------------------------------------------
#
# What is cached. Only PEM text (RFC 7468: the bytes start with "-----BEGIN "), passed
# as an exact str or bytes to an exact RSA algorithm class of jwt.algorithms. On that
# domain the parse runs only RSAAlgorithm.prepare_key, jwt.utils.force_bytes,
# Algorithm.check_crypto_key_type, typing.cast, the isinstance() hooks of the key ABCs'
# metaclass (abc.ABCMeta) and cryptography's compiled PEM loaders; the trace tests in
# tests/test_harness_jwt_memo.py prove that nothing else runs. Everything else goes
# straight to the original and is never cached: key objects, subclasses of str and
# bytes, subclasses of the algorithm classes, and OpenSSH keys and certificates, whose
# parse dispatches through per-format objects, constructors and enums.
#
# The guard. At every call the memo first re-checks, by identity, everything the parse
# can read (the reach, below); any difference sends the call to the original, counted
# as a bypass, and nothing is stored. A miss is stored only if the guard still passes
# after the original returns. An ABC registration (the only change to the isinstance()
# answers that leaves every identity in place) empties the memo instead, because it
# cannot be undone.
#
# What the guard cannot see (a test that needs one of these runs cold, and undoes it
# inside the test): state read only by compiled code (OpenSSL and the Rust bindings,
# and the C helpers of abc, including the attributes they look up on a key ABC itself:
# its _abc_impl, __subclasscheck__, __subclasshook__ or __subclasses__, and the private
# _abc_registry_clear), and attributes of objects held inside a recorded container
# (the OpenSSH format objects, which only uncached inputs reach).

JWT_MEMO_MARKER = "_herdly_jwt_memo"
_MISSING = object()
PEM_PREFIX = b"-----BEGIN "
_IMMUTABLE_TYPE_FLAG = 1 << 8  # Py_TPFLAGS_IMMUTABLETYPE: no test can set its attributes
# Bound once, so a test that patches the abc module cannot hide a registration.
_abc_cache_token = abc.get_cache_token


def _unwrapped(fn: Any) -> Any:
    while getattr(fn, JWT_MEMO_MARKER, None) is not None:
        fn = fn.__wrapped__
    return fn


ORIGINAL_PREPARE_KEY: Callable[..., Any] = _unwrapped(
    jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
)


def _class_attr(klass: type, name: str) -> Any:
    for owner in klass.__mro__:
        if name in owner.__dict__:
            return owner.__dict__[name]
    return _MISSING


def _code_names(code: types.CodeType) -> frozenset[str]:
    """Every name ``code`` and its nested code objects (generator expressions,
    lambdas, inner functions) use. co_names holds global and attribute names
    alike: LOAD_GLOBAL, LOAD_ATTR and STORE_ATTR all index it."""
    names = set(code.co_names)
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            names |= _code_names(const)
    return frozenset(names)


def _python_functions(value: Any) -> tuple[types.FunctionType, ...]:
    """The Python functions behind ``value``: a function, a staticmethod's or
    classmethod's function, or a property's accessors (all read-only inside).
    Everything else gives (): builtins, C functions, classes, data and, on purpose,
    functools.partial, cached_property and bound methods, which carry state (stored
    arguments, a writable function, a bound instance) that no identity check sees.
    The trace tests fail if one of those ever runs on a cached input."""
    if isinstance(value, staticmethod | classmethod):
        value = value.__func__
    if isinstance(value, property):
        accessors = (value.fget, value.fset, value.fdel)
        return tuple(f for f in accessors if isinstance(f, types.FunctionType))
    return (value,) if isinstance(value, types.FunctionType) else ()


def _classes_held(value: Any) -> tuple[type, ...]:
    """The classes ``value`` is or holds directly (a tuple, such as _crypto_key_types)."""
    if isinstance(value, type):
        return (value,)
    if isinstance(value, tuple):
        return tuple(item for item in value if isinstance(item, type))
    return ()


def _is_immutable_type(klass: type) -> bool:
    return bool(klass.__flags__ & _IMMUTABLE_TYPE_FLAG)


_CONTAINER_TYPES = (dict, list, set, bytearray)


def _entries(container: Any) -> tuple[Any, ...]:
    if isinstance(container, dict):
        return tuple(container.items())
    if isinstance(container, bytearray):
        return (bytes(container),)
    return tuple(container)


def _entries_changed(container: Any, entries: tuple[Any, ...]) -> bool:
    if isinstance(container, dict):
        return len(container) != len(entries) or any(
            container.get(key, _MISSING) is not value for key, value in entries
        )
    if isinstance(container, bytearray):
        return bool(bytes(container) != entries[0])
    if isinstance(container, list):
        return len(container) != len(entries) or any(
            item is not recorded for item, recorded in zip(container, entries, strict=False)
        )
    # A set: membership by identity.
    return len(container) != len(entries) or {id(item) for item in container} != {
        id(item) for item in entries
    }


def _cell_value(cell: Any) -> Any:
    try:
        return cell.cell_contents
    except ValueError:  # an empty cell
        return _MISSING


@dataclass(frozen=True)
class _Binding:
    """One name the parse can read, in one live namespace, recorded by identity."""

    namespace: Mapping[str, Any]  # a module's globals dict, or a class's live mappingproxy
    name: str
    value: Any  # the object bound when the read set was derived, or _MISSING
    where: str  # the module or class, for messages


@dataclass(frozen=True)
class _FunctionState:
    """A reached function's insides, recorded by identity: an edit there (its code,
    defaults, keyword defaults or a closure cell, in any spelling) keeps every
    binding's identity, so it is checked here."""

    function: types.FunctionType
    code: types.CodeType
    defaults: tuple[Any, ...] | None
    kwdefaults: dict[str, Any] | None
    kwdefault_entries: tuple[Any, ...]
    cells: tuple[Any, ...]

    @classmethod
    def of(cls, function: types.FunctionType) -> "_FunctionState":
        kwdefaults = function.__kwdefaults__
        return cls(
            function,
            function.__code__,
            function.__defaults__,
            kwdefaults,
            _entries(kwdefaults) if kwdefaults is not None else (),
            tuple(_cell_value(cell) for cell in function.__closure__ or ()),
        )

    def changed(self) -> bool:
        function = self.function
        if (
            function.__code__ is not self.code
            or function.__defaults__ is not self.defaults
            or function.__kwdefaults__ is not self.kwdefaults
        ):
            return True
        if self.kwdefaults is not None and _entries_changed(
            self.kwdefaults, self.kwdefault_entries
        ):
            return True
        if self.cells:  # __closure__ itself is read-only; a cell's contents are not
            closure = function.__closure__ or ()
            return any(
                _cell_value(cell) is not value
                for cell, value in zip(closure, self.cells, strict=True)
            )
        return False


@dataclass(frozen=True)
class _ContainerState:
    """A dict, list, set or bytearray the reach reads (a recorded value, a default or
    a closure cell), recorded shallowly: an edit inside it keeps its identity."""

    container: Any
    entries: tuple[Any, ...]
    where: str

    def changed(self) -> bool:
        return _entries_changed(self.container, self.entries)


@dataclass(frozen=True)
class _MetaclassState:
    """A class the reach holds whose metaclass is mutable (abc.ABCMeta for the key
    ABCs). isinstance() and issubclass() dispatch on type(klass) and its MRO, which
    a test can change (by assigning the class's __class__, or the metaclass's
    __bases__) while every binding keeps its identity, so both are checked here."""

    klass: type
    metaclass: type
    mro: tuple[type, ...]

    def changed(self) -> bool:
        metaclass: type = type(self.klass)
        return metaclass is not self.metaclass or metaclass.__mro__ is not self.mro


@dataclass(frozen=True)
class _ReadSet:
    """Everything the original prepare_key can read (its reach), recorded at derive.

    Derived from code objects, never listed by hand. From RSAAlgorithm.prepare_key
    and Algorithm.check_crypto_key_type (which it calls through self), every name a
    reached function's bytecode uses is recorded in that function's module globals
    (absent names too, so a module-level shadow of a builtin is seen), in builtins,
    in each module the function reads by name (module.attr), and in each class of
    its own module that defines it. Every class the reach holds (a recorded value,
    or a class in a recorded tuple such as _crypto_key_types) adds its metaclass's
    isinstance()/issubclass() hooks, which those builtins call implicitly, and, if
    that metaclass is mutable, the metaclass itself and its MRO (metaclasses).
    Every Python function found is followed in turn. Each reached function's
    insides and each container the reach reads are recorded too. The parse reads
    its own class's attributes through self, so those (and the __getattribute__
    hook) are looked up on type(self) at each call (class_attrs).

    The reach over-approximates: it also follows the OpenSSH branch, which only
    uncached inputs run. That costs at most a bypass, never a wrong answer.
    """

    algorithm_types: tuple[type, ...]
    functions: tuple[types.FunctionType, ...]
    bindings: tuple[_Binding, ...]
    function_states: tuple[_FunctionState, ...]
    containers: tuple[_ContainerState, ...]
    metaclasses: tuple[_MetaclassState, ...]
    class_attrs: dict[str, Any]

    @classmethod
    def derive(cls, roots: tuple[Any, ...] | None = None) -> "_ReadSet":
        algorithms = jwt.algorithms
        rsa_class = algorithms.RSAAlgorithm
        if roots is None:
            # Read directly, never with a default: a missing root raises
            # AttributeError and install_lever leaves K unaudited.
            roots = (ORIGINAL_PREPARE_KEY, algorithms.Algorithm.check_crypto_key_type)
        root_functions: list[types.FunctionType] = []
        for root in roots:
            found = _python_functions(root)
            if len(found) != 1:
                raise TypeError(f"{root!r} is not a Python function")
            root_functions.extend(found)
        algorithm_types = tuple(
            value
            for value in vars(algorithms).values()
            if isinstance(value, type) and issubclass(value, rsa_class)
        )
        root_names = {"__getattribute__"}
        for function in root_functions:
            root_names |= _code_names(function.__code__)
        class_attrs: dict[str, Any] = {}
        for name in sorted(root_names):
            value = _class_attr(rsa_class, name)
            if value is not _MISSING:
                class_attrs[name] = value

        builtin_dict = vars(builtins)
        functions: dict[int, types.FunctionType] = {}
        bindings: dict[tuple[int, str], _Binding] = {}
        classes_seen: set[int] = set()
        metaclasses: list[_MetaclassState] = []
        pending_functions: list[types.FunctionType] = list(root_functions)
        pending_values: list[Any] = list(class_attrs.values())

        def record(owner: object, namespace: Mapping[str, Any], name: str, where: str) -> None:
            # Keyed by the owning dict or class: a class's mappingproxy is a new
            # object at every vars() call, but it stays a live view of the class.
            key = (id(owner), name)
            if key in bindings:
                return
            value = namespace.get(name, _MISSING)
            bindings[key] = _Binding(namespace, name, value, where)
            pending_values.append(value)

        while pending_functions or pending_values:
            while pending_values:
                value = pending_values.pop()
                pending_functions.extend(_python_functions(value))
                for klass in _classes_held(value):
                    if id(klass) in classes_seen:
                        continue
                    classes_seen.add(id(klass))
                    metaclass: type = type(klass)
                    if not _is_immutable_type(metaclass):  # else __class__ cannot be assigned
                        metaclasses.append(_MetaclassState(klass, metaclass, metaclass.__mro__))
                    for meta in inspect.getmro(metaclass):
                        if _is_immutable_type(meta):
                            continue
                        where = f"{meta.__module__}.{meta.__qualname__}"
                        for hook in ("__instancecheck__", "__subclasscheck__"):
                            record(meta, vars(meta), hook, where)
            if not pending_functions:
                continue
            function = pending_functions.pop()
            if id(function) in functions:
                continue
            functions[id(function)] = function
            names = sorted(_code_names(function.__code__))
            module_globals = function.__globals__
            module_name = str(module_globals.get("__name__", "?"))
            modules = [
                value
                for value in (module_globals.get(name) for name in names)
                if isinstance(value, types.ModuleType)
            ]
            classes = [
                value
                for value in list(module_globals.values())
                if isinstance(value, type) and value.__module__ == module_name
            ]
            for name in names:
                record(module_globals, module_globals, name, module_name)
                if name in builtin_dict:
                    record(builtin_dict, builtin_dict, name, "builtins")
                for module in modules:
                    if name in vars(module):
                        record(vars(module), vars(module), name, module.__name__)
                for klass in classes:
                    if name in vars(klass):
                        record(klass, vars(klass), name, f"{module_name}.{klass.__qualname__}")
            for value in (
                *(function.__defaults__ or ()),
                *(function.__kwdefaults__ or {}).values(),
                *(_cell_value(cell) for cell in function.__closure__ or ()),
            ):
                pending_values.append(value)

        function_states = tuple(_FunctionState.of(function) for function in functions.values())
        containers: dict[int, _ContainerState] = {}
        held: list[tuple[Any, str]] = [
            (binding.value, f"{binding.where}.{binding.name}") for binding in bindings.values()
        ]
        held += [(value, f"{rsa_class.__qualname__}.{name}") for name, value in class_attrs.items()]
        for state in function_states:
            where = f"{state.function.__module__}.{state.function.__qualname__}"
            held += [(value, f"{where} default") for value in state.defaults or ()]
            held += [(value, f"{where} default") for _key, value in state.kwdefault_entries]
            held += [(value, f"{where} closure") for value in state.cells]
        for value, where in held:
            if isinstance(value, _CONTAINER_TYPES) and id(value) not in containers:
                containers[id(value)] = _ContainerState(value, _entries(value), where)
        return cls(
            algorithm_types,
            tuple(functions.values()),
            tuple(bindings.values()),
            function_states,
            tuple(containers.values()),
            tuple(metaclasses),
            class_attrs,
        )

    def names(self) -> set[str]:
        return {binding.name for binding in self.bindings} | set(self.class_attrs)

    def patched(self, algorithm: Any) -> bool:
        for binding in self.bindings:
            if binding.namespace.get(binding.name, _MISSING) is not binding.value:
                return True
        for state in self.function_states:
            if state.changed():
                return True
        for container in self.containers:
            if container.changed():
                return True
        for metaclass in self.metaclasses:
            if metaclass.changed():
                return True
        # The original reads these through self: a patched class attribute, a new
        # __getattribute__ or an attribute set on this very instance shadows them.
        algorithm_type = type(algorithm)
        instance_dict = getattr(algorithm, "__dict__", {})
        for name, value in self.class_attrs.items():
            if name in instance_dict or _class_attr(algorithm_type, name) is not value:
                return True
        return False

    def cacheable(self, algorithm: Any, key: Any) -> bytes | None:
        """The PEM bytes the memo may cache ``key`` under, or None: exact str or
        bytes PEM text, on an exact RSA algorithm class of jwt.algorithms."""
        if not any(type(algorithm) is kind for kind in self.algorithm_types):
            return None
        if type(key) is bytes:
            data: bytes = key
        elif type(key) is str:
            try:
                data = key.encode("utf-8")
            except UnicodeEncodeError:
                return None
        else:
            return None
        return data if data.startswith(PEM_PREFIX) else None


class PreparedKeyMemo:
    """A bounded LRU of RSAAlgorithm.prepare_key results for PEM text.

    Only exact str/bytes PEM text on an exact RSA algorithm class is cached, by
    (algorithm class, PEM bytes) (_ReadSet.cacheable); every other input goes
    straight to the original. Exceptions propagate and are never cached. While a
    test has changed anything the original can read, every call goes to the
    original (counted as a bypass) and nothing is stored, so a memo hit can never
    hide a change and a change can never leave an entry behind. An ABC
    registration empties the memo (counted as a flush).
    """

    def __init__(
        self,
        original: Callable[..., Any],
        *,
        maxsize: int = 64,
        counters: Counter[str] | None = None,
    ) -> None:
        self._original = original
        self._maxsize = maxsize
        self._counters = counters
        self._read_set = _ReadSet.derive()
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[type, bytes], Any] = OrderedDict()
        self._stats: Counter[str] = Counter()
        self._token = _abc_cache_token()

    def read_names(self) -> set[str]:
        return self._read_set.names()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "hit": self._stats["hit"],
                "miss": self._stats["miss"],
                "bypass": self._stats["bypass"],
                "size": len(self._entries),
            }

    def flushes(self) -> int:
        with self._lock:
            return self._stats["flush"]

    def patched(self, algorithm: Any) -> bool:
        """Whether the guard would send a call on ``algorithm`` to the original now."""
        return self._read_set.patched(algorithm)

    def _count(self, what: str) -> None:
        self._stats[what] += 1
        if self._counters is not None:
            self._counters[f"jwt_memo_{what}"] += 1

    def __call__(self, algorithm: Any, key: Any) -> Any:
        data = self._read_set.cacheable(algorithm, key)
        if data is None:
            return self._original(algorithm, key)
        if self._read_set.patched(algorithm):
            with self._lock:
                self._count("bypass")
            return self._original(algorithm, key)
        cache_key = (type(algorithm), data)
        token = _abc_cache_token()
        with self._lock:
            if token != self._token:
                self._token = token
                if self._entries:  # entries computed before an ABC registration
                    self._entries.clear()
                    self._count("flush")
            elif cache_key in self._entries:
                self._entries.move_to_end(cache_key)
                self._count("hit")
                return self._entries[cache_key]
        prepared = self._original(algorithm, key)  # raises: nothing is cached
        unchanged = not self._read_set.patched(algorithm) and _abc_cache_token() == token
        with self._lock:
            if not unchanged:
                self._count("bypass")
                return prepared
            if self._token == token:
                self._entries[cache_key] = prepared
                self._entries.move_to_end(cache_key)
                while len(self._entries) > self._maxsize:
                    self._entries.popitem(last=False)
            self._count("miss")
        return prepared


JWT_MEMO: PreparedKeyMemo | None = None


def _memo_wrapper(memo: PreparedKeyMemo) -> Callable[..., Any]:
    @functools.wraps(ORIGINAL_PREPARE_KEY)
    def prepare_key(self: Any, key: Any) -> Any:
        return memo(self, key)

    setattr(prepare_key, JWT_MEMO_MARKER, memo)
    return prepare_key


def jwt_memo_reach() -> _ReadSet:
    """K's read set, derived now (the K tests and the re-audit read it)."""
    return _ReadSet.derive()


def jwt_memo_read_names() -> set[str]:
    return _ReadSet.derive().names()


def install_jwt_memo() -> None:
    global JWT_MEMO
    memo = PreparedKeyMemo(ORIGINAL_PREPARE_KEY, counters=COUNTERS)
    jwt.algorithms.RSAAlgorithm.prepare_key = _memo_wrapper(memo)  # type: ignore[method-assign]
    JWT_MEMO = memo


def uninstall_jwt_memo() -> None:
    global JWT_MEMO
    current = jwt.algorithms.RSAAlgorithm.__dict__.get("prepare_key")
    if getattr(current, JWT_MEMO_MARKER, None) is not None:
        jwt.algorithms.RSAAlgorithm.prepare_key = ORIGINAL_PREPARE_KEY  # type: ignore[method-assign]
    JWT_MEMO = None


@contextmanager
def jwt_key_memo_disabled() -> Iterator[None]:
    """The original prepare_key for the duration (cold modules, tests)."""
    saved = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
    jwt.algorithms.RSAAlgorithm.prepare_key = ORIGINAL_PREPARE_KEY  # type: ignore[method-assign]
    try:
        yield
    finally:
        jwt.algorithms.RSAAlgorithm.prepare_key = saved  # type: ignore[method-assign]


@contextmanager
def temporary_jwt_memo(maxsize: int = 64) -> Iterator[PreparedKeyMemo]:
    """A private memo installed for the duration, whatever the suite-wide state."""
    saved = jwt.algorithms.RSAAlgorithm.__dict__["prepare_key"]
    memo = PreparedKeyMemo(ORIGINAL_PREPARE_KEY, maxsize=maxsize)
    jwt.algorithms.RSAAlgorithm.prepare_key = _memo_wrapper(memo)  # type: ignore[method-assign]
    try:
        yield memo
    finally:
        jwt.algorithms.RSAAlgorithm.prepare_key = saved  # type: ignore[method-assign]


# --- CK: checkpoint pacing ----------------------------------------------------------------------
#
# Every TRUNCATE ... RESTART IDENTITY gives each truncated table, index, TOAST
# relation and sequence a new file (385 per reset here) and leaves the old main
# fork truncated to 0 bytes until the next checkpoint unlinks it. On PostgreSQL
# 14, CREATE DATABASE and DROP DATABASE wait for a checkpoint, and that unlink
# phase grows faster than linearly with the backlog (100 resets: 1.6 s, 800
# resets: 61 s, measured on this machine), so with four shards a test that
# creates a scratch database waited minutes. The pacer keeps the backlog small.
# Exactly one process at a time paces: it holds a session advisory lock in the
# maintenance database (where no test looks) and issues CHECKPOINT every
# PACER_INTERVAL_S from a background thread; every other process only retries
# the lock. It changes no setting and opens no connection to a test database;
# a role that may not CHECKPOINT stops the pacer and is counted as refused.

PACER_LOCK_KEY = 718204622
PACER_APPLICATION_NAME = "herdly-checkpoint-pacer"
PACER_INTERVAL_S = 3.0
PACER_STOP_TIMEOUT_S = 30.0


class CheckpointPacer:
    def __init__(
        self,
        admin_url: str,
        *,
        interval: float = PACER_INTERVAL_S,
        lock_key: int = PACER_LOCK_KEY,
        counters: Counter[str] | None = None,
        connect: Callable[..., Any] | None = None,
    ) -> None:
        self.admin_url = admin_url
        self.interval = interval
        self.lock_key = lock_key
        self.counters = COUNTERS if counters is None else counters
        self._connect = connect
        self.leader = False
        self.problem: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name="herdly-checkpoint-pacer", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = PACER_STOP_TIMEOUT_S) -> bool:
        """Stop and join; True once the thread has ended."""
        self._stop.set()
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception as exc:  # the pacer must never fail a test
            self.problem = repr(exc)
            self.counters["checkpoints_refused"] += 1

    async def _main(self) -> None:
        import asyncpg

        connect = self._connect or asyncpg.connect
        conn = await connect(
            self.admin_url, server_settings={"application_name": PACER_APPLICATION_NAME}
        )
        try:
            while not self._stop.is_set():
                if not self.leader:
                    self.leader = bool(
                        await conn.fetchval("SELECT pg_try_advisory_lock($1)", self.lock_key)
                    )
                if self.leader:
                    try:
                        await conn.execute("CHECKPOINT")
                    except asyncpg.InsufficientPrivilegeError as exc:
                        self.problem = repr(exc)
                        self.counters["checkpoints_refused"] += 1
                        return
                    self.counters["checkpoints_paced"] += 1
                else:
                    self.counters["checkpoints_deferred"] += 1
                await asyncio.to_thread(self._stop.wait, self.interval)
        finally:
            # Closing the session releases its advisory lock for the next pacer.
            await conn.close()


PACER: CheckpointPacer | None = None


def start_checkpoint_pacer(admin_url: str) -> bool:
    """Start this process's pacer (once) if the lever is on and audited."""
    global PACER
    if PACER is not None:
        return True

    def install() -> None:
        global PACER
        pacer = CheckpointPacer(admin_url)
        pacer.start()
        PACER = pacer

    return install_lever("checkpoint_pacing", install, stop_checkpoint_pacer)


def stop_checkpoint_pacer() -> None:
    global PACER
    pacer, PACER = PACER, None
    if pacer is not None:
        pacer.stop()
