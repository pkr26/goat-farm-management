"""Password hashing (Argon2id) and JWT issuing/verification.

Argon2id via argon2-cffi with parameters from Settings (protected — env-only).
A legacy pbkdf2 verifier keeps users migrated from the v1 SQLite database
able to log in; their hash is transparently upgraded to Argon2id on success.

JWTs are RS256 (PyJWT + cryptography). The dev keypair is generated on first
use into backend/keys/ (gitignored); production supplies real keys via
GOATFARM_JWT_PRIVATE_KEY_PATH / GOATFARM_JWT_PUBLIC_KEY_PATH. Newly issued
tokens identify that pair with a deterministic ``kid``. During rotation,
GOATFARM_JWT_PREVIOUS_PUBLIC_KEY_PATHS keeps a bounded verification-only
keyring so old tokens remain valid. Key text is read from disk once and cached
in memory (thread-safe); first-boot
generation writes temp files and os.replaces them into place so concurrent
readers never see a half-written key, and holds an flock on a sibling lock
file so two first-booting PROCESSES can't interleave writes into a
mismatched keypair (which would 401 every token).

Platform note: flock makes this module Unix-only (Linux/macOS); Windows
contributors would need an msvcrt fallback — not needed for deployment.
"""

import asyncio
import base64
import fcntl
import hashlib
import hmac
import logging
import os
import secrets
import stat
import tempfile
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import (
    Argon2Error,
    InvalidHashError,
    VerificationError,
    VerifyMismatchError,
)
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .core.config import BACKEND_DIR, decode_totp_encryption_key, get_settings

_logger = logging.getLogger(__name__)

LEGACY_PBKDF2_PREFIX = "pbkdf2_sha256"
# Explicit compatibility boundary for hashes copied verbatim from the retired
# SQLite application. The old verifier had no ceiling, while the history that
# remains in this repository exercises 2,600 and 50,000 iterations. One million
# keeps higher-cost external imports usable (and covers modern PBKDF2 costs)
# without allowing a corrupt/hostile database value to choose unbounded CPU.
# Deployers must audit imported hashes above this ceiling before rollout.
LEGACY_PBKDF2_MAX_ITERATIONS = 1_000_000

REQUIRED_JWT_CLAIMS = ("sub", "kind", "jti", "iat", "exp", "iss", "aud")
RESERVED_JWT_CLAIMS = frozenset(REQUIRED_JWT_CLAIMS)
JWT_CLOCK_SKEW_SECONDS = 60


class PasswordWorkCapacityError(RuntimeError):
    """The bounded Argon2 worker pool is already fully occupied."""


_password_worker_count = get_settings().argon2_worker_threads
_password_executor = ThreadPoolExecutor(
    max_workers=_password_worker_count,
    thread_name_prefix="goatfarm-argon2",
)
_password_slots = threading.BoundedSemaphore(_password_worker_count)
# security-05: a recovery-code mint (ten hashes in one native job) may hold at
# most all but one of the native slots, so minting can never be what turns
# away every login, PIN sign-in and password change. A one-thread pool has no
# slot to spare and lets its single mint through.
_recovery_mint_slot_count = max(1, _password_worker_count - 1)
_recovery_mint_slots = threading.BoundedSemaphore(_recovery_mint_slot_count)


async def _run_password_work[ResultT](
    work: Callable[[], ResultT],
    *,
    admission: threading.BoundedSemaphore | None = None,
) -> ResultT:
    """Run CPU/memory-hard password work off-loop with no unbounded queue.

    A cancelled HTTP request does not free its slot until the native Argon2
    call actually finishes; otherwise repeated disconnects could enqueue an
    arbitrary number of 64-MiB jobs behind the fixed worker count.

    ``admission`` is an optional narrower cap taken before the pool slot
    (recovery-code minting's). It is held and returned exactly like the slot:
    by the executor thread when the native work ends.
    """
    slots = _password_slots
    if admission is not None and not admission.acquire(blocking=False):
        raise PasswordWorkCapacityError("Password service is busy")
    if not slots.acquire(blocking=False):
        if admission is not None:
            admission.release()
        raise PasswordWorkCapacityError("Password service is busy")
    release_lock = threading.Lock()
    released = False

    def release_slot_once() -> None:
        nonlocal released
        with release_lock:
            if released:
                return
            released = True
        slots.release()
        if admission is not None:
            admission.release()

    def run_and_release() -> ResultT:
        # Release in the executor thread itself. An asyncio Future completion
        # callback needs its originating event loop to remain alive; test
        # harnesses and graceful shutdown can close that loop while native
        # Argon work is still finishing, permanently leaking a process-global
        # semaphore slot into the next loop otherwise.
        try:
            return work()
        finally:
            release_slot_once()

    try:
        future = asyncio.get_running_loop().run_in_executor(_password_executor, run_and_release)
    except BaseException:
        # Executor shutdown and loop teardown can reject a submission after
        # admission. There is no future whose callback could return the slot in
        # that path, so release synchronously or every later password request
        # eventually sees a permanently exhausted pool.
        release_slot_once()
        raise
    return await asyncio.shield(future)


def _password_hasher() -> PasswordHasher:
    s = get_settings()
    return PasswordHasher(
        time_cost=s.argon2_time_cost,
        memory_cost=s.argon2_memory_cost,
        parallelism=s.argon2_parallelism,
        hash_len=s.argon2_hash_len,
    )


def password_policy_error(password: str) -> str | None:
    """None if acceptable, else a user-facing error message."""
    minimum = get_settings().min_password_length
    if len(password or "") < minimum:
        return f"Password must be at least {minimum} characters."
    if not password.strip():
        return "Password cannot be only whitespace."
    return None


def hash_password(password: str) -> str:
    return _password_hasher().hash(password)


async def hash_password_async(password: str) -> str:
    return await _run_password_work(lambda: hash_password(password))


@lru_cache(maxsize=1)
def prime_dummy_password_hash() -> str:
    """Compute the throwaway Argon2 hash the login path uses to equalize
    unknown-email timing. Called at boot and cached so the first rejected
    login reuses the already-computed hash instead of exposing a cold-start
    timing difference."""
    return hash_password("dummy-password-for-timing-equalization")


def _legacy_pbkdf2_parts(stored: str) -> tuple[int, bytes, str] | None:
    try:
        algo, raw_iterations, salt_hex, digest_hex = stored.split("$")
        # int() tolerates the iteration spellings real importers produced
        # ('+50000', ' 50000', '50_000'); those hashes verified in the v1
        # application and must keep verifying here.
        iterations = int(raw_iterations)
        salt = bytes.fromhex(salt_hex)
        bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return None
    if algo != LEGACY_PBKDF2_PREFIX or not salt or not digest_hex:
        return None
    # The rejection-time padding budget is also the verification ceiling: verifying a hash above the
    # budget makes every rejected login's cost grow linearly with the stored count, a remote
    # account-classification oracle. Enforcing the documented invariant ("the budget must cover the
    # highest iteration count actually imported") turns over-budget hashes into the same fast,
    # full-budget rejection as any malformed hash. Deployments importing costlier hashes raise
    # rejected_login_pbkdf2_work_budget with their import audit.
    ceiling = min(
        LEGACY_PBKDF2_MAX_ITERATIONS,
        get_settings().rejected_login_pbkdf2_work_budget,
    )
    if not 1 <= iterations <= ceiling:
        # Without this signal an over-ceiling import is indistinguishable
        # from a wrong password: the account is permanently locked out and
        # nobody learns why. Log the anomaly (never the hash or identity).
        _logger.warning(
            "Rejecting legacy pbkdf2 hash outside the supported iteration "
            "range (iterations=%d, ceiling=%d, budget ceiling applies); the "
            "account cannot log in until its credential is reset or "
            "re-imported within the ceiling",
            iterations,
            ceiling,
        )
        return None
    return iterations, salt, digest_hex


def _verify_legacy_pbkdf2(password: str, stored: str) -> bool:
    """v1 hashes: 'pbkdf2_sha256$iterations$salt_hex$digest_hex'."""
    parts = _legacy_pbkdf2_parts(stored)
    if parts is None:
        return False
    iterations, salt, digest_hex = parts
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return hmac.compare_digest(digest.hex(), digest_hex)


def _pad_rejected_login_pbkdf2(password: str, stored: str) -> None:
    # Every rejected login pays this budget in addition to one Argon2
    # verification: legacy accounts spend part of it checking their real hash
    # and the remainder on padding; Argon2/unknown/malformed accounts spend
    # the whole budget on padding. The budget is a deployment setting sized
    # to the legacy corpus actually present — pegging it to the 1M validity
    # ceiling made every rejection ~20x costlier than any real hash requires
    # and handed attackers a matching executor-saturation amplifier.
    parts = _legacy_pbkdf2_parts(stored)
    used_iterations = parts[0] if parts is not None else 0
    remaining = max(get_settings().rejected_login_pbkdf2_work_budget - used_iterations, 0)
    if remaining:
        hashlib.pbkdf2_hmac(
            "sha256",
            password.encode(),
            b"goatfarm-login-timing-padding",
            remaining,
        )


def _complete_rejected_login_timing(
    password: str, stored: str, dummy_hash: str, did_argon_work: bool
) -> None:
    if not did_argon_work:
        # The initial legacy/malformed verification did no Argon2 work.
        verify_password(password, dummy_hash)
    _pad_rejected_login_pbkdf2(password, stored)


async def complete_rejected_login_timing_async(
    password: str, stored: str, dummy_hash: str, did_argon_work: bool
) -> None:
    """Finish one rejected login's fixed work in one executor submission.

    The initial real/dummy verification is submission one. This is always
    submission two, including legacy rows, so executor contention cannot
    reveal an account's hash generation through a 2-vs-3 scheduling pattern.
    """
    await _run_password_work(
        lambda: _complete_rejected_login_timing(password, stored, dummy_hash, did_argon_work)
    )


def _verify_password_with_work(password: str, stored: str) -> tuple[bool, bool, bool]:
    """Return verified, needs-rehash, and whether real Argon2 work ran."""
    if stored.startswith(LEGACY_PBKDF2_PREFIX + "$"):
        return _verify_legacy_pbkdf2(password, stored), True, False
    hasher = _password_hasher()
    try:
        ok = hasher.verify(stored, password)
    except VerifyMismatchError:
        # Reaching the password comparison proves libargon2 paid the encoded
        # memory/time cost, even though the credentials did not match.
        return False, False, True
    except (VerificationError, Argon2Error, InvalidHashError):
        # InvalidHashError (not an Argon2Error subclass) covers stored hashes
        # that aren't recognizable Argon2 at all — botched migrations, manual
        # DB edits, bcrypt leftovers. Unverifiable means invalid credentials,
        # never a 500.
        return False, False, False
    return ok, ok and hasher.check_needs_rehash(stored), True


def verify_password(password: str, stored: str) -> tuple[bool, bool]:
    """(verified, needs_rehash). Legacy hashes flag for an Argon2 upgrade."""
    verified, needs_rehash, _did_argon_work = _verify_password_with_work(password, stored)
    return verified, needs_rehash


async def verify_password_async(password: str, stored: str) -> tuple[bool, bool]:
    return await _run_password_work(lambda: verify_password(password, stored))


async def verify_password_with_work_async(password: str, stored: str) -> tuple[bool, bool, bool]:
    """Login-only verification with timing-work evidence."""
    return await _run_password_work(lambda: _verify_password_with_work(password, stored))


# --- TOTP recovery codes ----------------------
# Break-glass single-use codes for the TOTP second factor: they eliminate the
# permanent-owner-lockout failure mode without weakening the no-email-recovery
# stance. Format: 10 chars from a hand-copyable alphabet (no I/L/O/0/1) as
# XXXXX-XXXXX. Stored as Argon2 hashes — a database/backup reader cannot test
# guesses offline against plaintext codes.
TOTP_RECOVERY_CODE_COUNT = 10
TOTP_RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_totp_recovery_code() -> str:
    chars = [secrets.choice(TOTP_RECOVERY_ALPHABET) for _ in range(10)]
    return f"{''.join(chars[:5])}-{''.join(chars[5:])}"


def normalize_totp_recovery_code(raw: str) -> str:
    """Canonical form for comparison: uppercase, surrounding/space noise gone."""
    return raw.strip().replace(" ", "").upper()


def looks_like_totp_recovery_code(raw: str) -> bool:
    normalized = normalize_totp_recovery_code(raw)
    return (
        len(normalized) == 11
        and normalized[5] == "-"
        and all(char in TOTP_RECOVERY_ALPHABET for char in normalized.replace("-", ""))
    )


def _recovery_code_hasher() -> PasswordHasher:
    """Argon2id at the recovery-code profile (security-05).

    The codes are random ~49.5-bit secrets, so OWASP's minimum profile keeps
    offline search impractical while making a ten-code mint several times
    cheaper than ten password hashes. Verification needs no hasher of its
    own: an Argon2 hash carries its parameters, so verify_password checks
    codes minted under this profile and under the earlier full-cost one."""
    s = get_settings()
    return PasswordHasher(
        time_cost=s.argon2_recovery_time_cost,
        memory_cost=s.argon2_recovery_memory_cost,
        parallelism=s.argon2_recovery_parallelism,
        hash_len=s.argon2_hash_len,
    )


def hash_totp_recovery_code(code: str) -> str:
    return _recovery_code_hasher().hash(normalize_totp_recovery_code(code))


@lru_cache(maxsize=1)
def prime_dummy_recovery_code_hash() -> str:
    """A recovery-profile hash for the no-unused-codes path.

    A recovery-code check with no unused code left still pays one verify; at
    the recovery profile it costs what checking one real code costs, so the
    answer time cannot tell 'none left' from 'one left'."""
    return _recovery_code_hasher().hash(generate_totp_recovery_code())


async def hash_totp_recovery_codes_async(codes: list[str]) -> list[str]:
    """Hash a whole mint batch off the event loop (Argon2 is CPU-bound).

    The batch also takes the mint cap, so minting always leaves at least one
    native slot to sign-ins (when the pool has more than one); a full cap is
    the same retryable PasswordWorkCapacityError as a full pool."""
    return await _run_password_work(
        lambda: [hash_totp_recovery_code(c) for c in codes],
        admission=_recovery_mint_slots,
    )


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------
# Guards first-boot keypair generation and the read-once keyring below.
_key_lock = threading.RLock()
_key_cache: dict[Path, str] = {}
_MAX_JWT_KEY_BYTES = 1_048_576


class _JwtKeyring(NamedTuple):
    """Immutable process snapshot of the configured signing/verification keys."""

    configured_paths: tuple[Path, ...]
    signing_private_key: str
    active_kid: str
    verification_by_kid: dict[str, str]
    legacy_verification_keys: tuple[str, ...]


_jwt_keyring: _JwtKeyring | None = None


def _read_pinned_key_text(path: Path) -> str:
    """Read one bounded regular key-file snapshot without reopening its name.

    O_NONBLOCK lets fstat reject a raced FIFO without hanging startup. Symlinks
    remain intentional here: Kubernetes and other secret mounts commonly expose
    versioned regular files through stable symlink paths.
    """
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(f"JWT key path {path} is not a regular file")
        if before.st_size > _MAX_JWT_KEY_BYTES:
            raise ValueError(f"JWT key path {path} exceeds {_MAX_JWT_KEY_BYTES} bytes")
        raw = bytearray()
        while len(raw) <= _MAX_JWT_KEY_BYTES:
            chunk = os.read(fd, min(64 * 1024, _MAX_JWT_KEY_BYTES + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
        after = os.fstat(fd)
    finally:
        os.close(fd)
    if len(raw) > _MAX_JWT_KEY_BYTES:
        raise ValueError(f"JWT key path {path} exceeds {_MAX_JWT_KEY_BYTES} bytes")
    if (
        len(raw) != before.st_size
        or (before.st_dev, before.st_ino, before.st_size)
        != (after.st_dev, after.st_ino, after.st_size)
        or (before.st_mtime_ns, before.st_ctime_ns) != (after.st_mtime_ns, after.st_ctime_ns)
    ):
        raise ValueError(f"JWT key path {path} changed while it was read")
    try:
        return bytes(raw).decode("utf-8")
    except UnicodeError as exc:
        raise ValueError(f"JWT key path {path} is not valid UTF-8") from exc


def _write_atomic(path: Path, data: bytes, mode: int | None = None) -> None:
    """Temp file + os.replace: readers only ever see the old or the new file,
    never a half-written one.

    ``NamedTemporaryFile`` creates its inode mode 0600 before any byte is
    written.  That ordering matters for private PEM material: ``Path.write_bytes``
    would otherwise create the predictable ``.tmp`` file subject to the
    process umask (commonly 0644), leaving a short local-read window before a
    later chmod.  A caller can deliberately widen the final mode for public
    material, but private bytes are never written to such a file.
    """
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            tmp = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            if mode is not None:
                # Apply the requested final mode only after the complete
                # payload has been written; a private PEM stays 0600 here.
                os.fchmod(stream.fileno(), mode)
        Path(tmp).replace(path)
    except BaseException:
        if tmp is not None:
            # Preserve the original write/replace failure. The temporary
            # file remains 0600, so failed cleanup cannot disclose keys.
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
        raise


def _generate_keypair(priv: Path, pub: Path) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    _write_atomic(
        priv,
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
        mode=0o600,
    )
    _write_atomic(
        pub,
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ),
        mode=0o644,
    )


def _development_keypair_is_valid(priv: Path, pub: Path) -> bool:
    """Whether an application-managed development pair is complete/matching.

    A generator crash can leave both names present when one side predated the
    attempted repair. The persistent sibling lock identifies pairs managed by
    this generator, so a later boot may safely repair that torn publication;
    fully pre-provisioned pairs without the marker still fail closed in the
    ordinary keyring validator instead of being overwritten.
    """
    try:
        private_key = serialization.load_pem_private_key(
            _read_pinned_key_text(priv).encode(),
            password=None,
        )
        public_key = serialization.load_pem_public_key(_read_pinned_key_text(pub).encode())
    except (OSError, TypeError, ValueError):
        return False
    return (
        isinstance(private_key, rsa.RSAPrivateKey)
        and isinstance(public_key, rsa.RSAPublicKey)
        and private_key.key_size >= 2048
        and public_key.key_size >= 2048
        and hmac.compare_digest(
            _public_key_der(private_key.public_key()),
            _public_key_der(public_key),
        )
    )


def _ensure_keypair() -> None:
    """Generate the development keypair on first use. Production must mount
    stable key material and therefore fails closed instead of generating an
    ephemeral identity. Caller must hold _key_lock."""
    s = get_settings()
    priv, pub = s.jwt_private_key_path, s.jwt_public_key_path
    if s.environment == "production":
        if priv.exists() and pub.exists():
            return
        raise RuntimeError(
            "Production JWT keypair is missing. Mount stable private/public PEM files and set "
            "GOATFARM_JWT_PRIVATE_KEY_PATH / GOATFARM_JWT_PUBLIC_KEY_PATH."
        )
    # ``mode`` applies when this application-owned leaf is first created. Do
    # not chmod an existing configured parent: it may be a deliberately shared
    # or externally managed directory. Individual private files are still
    # created 0600 by _write_atomic.
    key_dir = priv.parent
    key_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    # The default development directory belongs to this application, so repair
    # an older world-searchable instance as well. Configured existing parents
    # are deliberately left alone: they may be shared or externally managed,
    # and private files themselves remain 0600.
    if key_dir == BACKEND_DIR / "keys":
        existing_mode = key_dir.stat().st_mode & 0o7777
        private_mode = (existing_mode | 0o700) & ~0o077
        if private_mode != existing_mode:
            key_dir.chmod(private_mode)
    # _key_lock is per-process: two first-booting PROCESSES could still
    # interleave the atomic writes and leave a mismatched pair on disk (every
    # token would then fail verification). Serialize generation across
    # processes with an exclusive flock on a sibling lock file, and re-check
    # under it so the loser adopts the winner's pair instead of regenerating.
    #
    # A completed first boot leaves the lock file in place intentionally. If a
    # process starts while another generator has published the private key but
    # not yet the matching public key (or vice versa), both target names can be
    # present briefly when one side was pre-existing. Checking only the two PEM
    # names would let that reader bypass flock and validate a torn pair. Once a
    # generation lock exists, every later development reader crosses it before
    # loading either file. A fully pre-provisioned pair with no application lock
    # remains read-only friendly and needs no generation coordination.
    lock_path = priv.parent / ".jwt_keygen.lock"
    if priv.exists() and pub.exists() and not lock_path.exists():
        return
    lock_flags = os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        lock_fd = os.open(lock_path, lock_flags, 0o600)
    except OSError as exc:
        raise RuntimeError(f"Cannot safely open JWT key-generation lock: {exc}") from exc
    try:
        opened = os.fstat(lock_fd)
        if not stat.S_ISREG(opened.st_mode):
            raise RuntimeError("JWT key-generation lock is not a regular file")
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        named = os.lstat(lock_path)
        if not stat.S_ISREG(named.st_mode) or (opened.st_dev, opened.st_ino) != (
            named.st_dev,
            named.st_ino,
        ):
            raise RuntimeError("JWT key-generation lock path changed during acquisition")
        os.fchmod(lock_fd, 0o600)
        pair_complete = priv.exists() and pub.exists()
        pair_valid = pair_complete and _development_keypair_is_valid(priv, pub)
        if pair_complete and not pair_valid:
            _logger.warning("Repairing torn application-managed development JWT keypair")
        if not pair_valid:
            _generate_keypair(priv, pub)
        named_after = os.lstat(lock_path)
        if not stat.S_ISREG(named_after.st_mode) or (opened.st_dev, opened.st_ino) != (
            named_after.st_dev,
            named_after.st_ino,
        ):
            raise RuntimeError("JWT key-generation lock path changed during generation")
    finally:
        os.close(lock_fd)


def _public_key_der(key: rsa.RSAPublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def _rsa_key_id(key: rsa.RSAPublicKey) -> str:
    """Stable, non-secret ID: base64url(SHA-256(SPKI DER)), without padding."""
    digest = hashlib.sha256(_public_key_der(key)).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _configured_key_paths() -> tuple[Path, ...]:
    s = get_settings()
    return (
        s.jwt_private_key_path,
        s.jwt_public_key_path,
        *s.jwt_previous_public_key_paths,
    )


def _load_jwt_keyring_locked() -> _JwtKeyring:
    """Read and validate the complete configured keyring.

    Caller holds ``_key_lock``. The snapshot is published only after every
    key validates, so a bad rotation configuration can never be partly used.
    """
    global _jwt_keyring

    s = get_settings()
    _ensure_keypair()
    try:
        private_text = _read_pinned_key_text(s.jwt_private_key_path)
        active_public_text = _read_pinned_key_text(s.jwt_public_key_path)
        private_key = serialization.load_pem_private_key(private_text.encode(), password=None)
        active_public_key = serialization.load_pem_public_key(active_public_text.encode())
        if not isinstance(private_key, rsa.RSAPrivateKey) or not isinstance(
            active_public_key, rsa.RSAPublicKey
        ):
            raise ValueError("RS256 requires RSA private and public keys")
        if private_key.key_size < 2048:
            raise ValueError("RSA signing key must be at least 2048 bits")
        if active_public_key.key_size < 2048:
            raise ValueError("RSA verification key must be at least 2048 bits")
        if not hmac.compare_digest(
            _public_key_der(private_key.public_key()), _public_key_der(active_public_key)
        ):
            raise ValueError("private/public keys do not match")

        verification_entries: list[tuple[Path, str, rsa.RSAPublicKey]] = [
            (s.jwt_public_key_path, active_public_text, active_public_key)
        ]
        for path in s.jwt_previous_public_key_paths:
            public_text = _read_pinned_key_text(path)
            public_key = serialization.load_pem_public_key(public_text.encode())
            if not isinstance(public_key, rsa.RSAPublicKey):
                raise ValueError(f"previous verification key {path} is not an RSA public key")
            if public_key.key_size < 2048:
                raise ValueError(f"previous RSA verification key {path} must be at least 2048 bits")
            verification_entries.append((path, public_text, public_key))

        verification_by_kid: dict[str, str] = {}
        cached_text: dict[Path, str] = {s.jwt_private_key_path: private_text}
        for path, public_text, public_key in verification_entries:
            kid = _rsa_key_id(public_key)
            if kid in verification_by_kid:
                raise ValueError(
                    f"duplicate JWT key id {kid!r}; active and previous public keys must be unique"
                )
            verification_by_kid[kid] = public_text
            cached_text[path] = public_text

        active_kid = _rsa_key_id(active_public_key)
        keyring = _JwtKeyring(
            configured_paths=_configured_key_paths(),
            signing_private_key=private_text,
            active_kid=active_kid,
            verification_by_kid=verification_by_kid,
            legacy_verification_keys=tuple(entry[1] for entry in verification_entries),
        )
    except (OSError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Invalid JWT signing keypair or rotation key: {exc}") from exc

    # Replace rather than grow the old path cache: even test/config reloads
    # retain at most one bounded keyring in memory.
    _key_cache.clear()
    _key_cache.update(cached_text)
    _jwt_keyring = keyring
    return keyring


def validate_jwt_keypair() -> None:
    """Validate and cache the active pair plus all previous public keys.

    Missing, unreadable, malformed, weak, mismatched or duplicate production
    keys fail startup before the process accepts traffic.
    """
    with _key_lock:
        _load_jwt_keyring_locked()


def _get_jwt_keyring() -> _JwtKeyring:
    """Return the read-once keyring, loading lazily for direct unit callers."""
    configured_paths = _configured_key_paths()
    cached = _jwt_keyring
    if cached is not None and cached.configured_paths == configured_paths:
        return cached
    with _key_lock:
        cached = _jwt_keyring
        if cached is None or cached.configured_paths != configured_paths:
            cached = _load_jwt_keyring_locked()
        return cached


def issue_token(
    subject: int,
    kind: str,
    ttl_seconds: int,
    jti: str | None = None,
    *,
    issued_at: datetime | None = None,
    expires_at: datetime | None = None,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    s = get_settings()
    keyring = _get_jwt_keyring()
    now = issued_at or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    expiry = expires_at or now + timedelta(seconds=ttl_seconds)
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    payload = {
        "sub": str(subject),
        "kind": kind,
        "jti": jti or uuid.uuid4().hex,
        "iat": now,
        "exp": expiry,
        "iss": s.jwt_issuer,
        "aud": s.jwt_audience,
    }
    if extra_claims:
        collision = RESERVED_JWT_CLAIMS.intersection(extra_claims)
        if collision:
            raise ValueError(
                f"extra_claims cannot override reserved JWT claims: {sorted(collision)}"
            )
        payload.update(extra_claims)
    return jwt.encode(
        payload,
        keyring.signing_private_key,
        algorithm=s.jwt_algorithm,
        headers={"kid": keyring.active_kid},
    )


class SessionScope(NamedTuple):
    """Proven origin of a session; absent legacy metadata never implies password proof."""

    origin: str = "PASSWORD"
    farm_id: int | None = None
    membership_id: int | None = None


PASSWORD_SESSION_SCOPE = SessionScope()


def _session_claims(scope: SessionScope, family_id: str | None = None) -> dict[str, Any]:
    claims: dict[str, Any] = {"scv": 2, "origin": scope.origin}
    if family_id is not None:
        claims["fid"] = family_id
    if scope.origin == "PIN":
        if scope.farm_id is None or scope.membership_id is None or not family_id:
            raise ValueError("PIN sessions require membership, farm and family scope")
        claims.update(farm=scope.farm_id, membership=scope.membership_id, fid=family_id)
    elif scope != SessionScope():
        raise ValueError("Invalid password session scope")
    return claims


def _decode_session_scope(payload: dict[str, Any]) -> SessionScope | None:
    # Cutover is intentionally fail closed for every unmarked legacy grant:
    # the old wire contract cannot prove whether a password or PIN issued it.
    if type(payload.get("scv")) is not int or payload["scv"] != 2:
        return None
    origin = payload.get("origin")
    if origin == "PASSWORD":
        if "farm" in payload or "membership" in payload:
            return None
        return SessionScope()
    if origin != "PIN":
        return None
    farm_id, membership_id = payload.get("farm"), payload.get("membership")
    family_id = payload.get("fid")
    if (
        type(farm_id) is not int
        or not 1 <= farm_id <= 2**31 - 1
        or type(membership_id) is not int
        or not 1 <= membership_id <= 2**31 - 1
        or not isinstance(family_id, str)
        or not 1 <= len(family_id) <= 64
    ):
        return None
    return SessionScope("PIN", farm_id, membership_id)


def issue_access_token(
    user_id: int,
    token_version: int = 0,
    *,
    scope: SessionScope = PASSWORD_SESSION_SCOPE,
    family_id: str | None = None,
) -> str:
    return issue_token(
        user_id,
        "access",
        get_settings().access_token_ttl_seconds,
        extra_claims={
            "ver": token_version,
            **_session_claims(scope, family_id or uuid.uuid4().hex),
        },
    )


def issue_refresh_token(
    user_id: int,
    jti: str | None = None,
    *,
    family_id: str | None = None,
    issued_at: datetime | None = None,
    expires_at: datetime | None = None,
    scope: SessionScope = PASSWORD_SESSION_SCOPE,
) -> str:
    return issue_token(
        user_id,
        "refresh",
        get_settings().refresh_token_ttl_seconds,
        jti=jti,
        issued_at=issued_at,
        expires_at=expires_at,
        extra_claims={
            **_session_claims(scope, family_id),
            **({"fid": family_id} if family_id is not None else {}),
        },
    )


class AccessClaims(NamedTuple):
    user_id: int
    token_version: int
    scope: SessionScope = SessionScope()
    family_id: str | None = None


class AccessDecodeResult(NamedTuple):
    """Access claims plus a non-abusive, signature-verified expiry signal."""

    claims: AccessClaims | None
    expired: bool


class RefreshClaims(NamedTuple):
    """Decoded, verified refresh-token claims needed for session tracking."""

    user_id: int
    jti: str
    family_id: str | None
    expires_at: datetime  # naive UTC, like every stored datetime
    scope: SessionScope = SessionScope()


def _decode_payload_result(
    token: str,
    expected_kind: str,
) -> tuple[dict[str, Any] | None, bool]:
    s = get_settings()
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        return None, False
    # Never allow the untrusted header to select an algorithm. ``kid`` is a
    # dictionary lookup only — it is never interpreted as a path or URL.
    if header.get("alg") != s.jwt_algorithm:
        return None, False

    keyring = _get_jwt_keyring()
    candidates: tuple[str, ...]
    if "kid" in header:
        kid = header["kid"]
        if not isinstance(kid, str):
            return None, False
        key = keyring.verification_by_kid.get(kid)
        if key is None:
            return None, False
        candidates = (key,)
    else:
        # Tokens issued before ``kid`` deployment remain usable during the
        # migration window. The configured previous-key cap bounds this to at
        # most four RSA verifications (active + three previous).
        candidates = keyring.legacy_verification_keys

    payload: dict[str, Any] | None = None
    for key in candidates:
        try:
            # leeway=60s: absorb reasonable clock skew between API instances.
            payload = jwt.decode(
                token,
                key,
                algorithms=[s.jwt_algorithm],
                audience=s.jwt_audience,
                issuer=s.jwt_issuer,
                leeway=JWT_CLOCK_SKEW_SECONDS,
                # Expiry is checked immediately below after every other
                # signature/claim validation succeeds. Keeping the authentic
                # expired state distinct prevents normal clients racing to
                # refresh from being charged to the attacker-invalid limiter.
                options={
                    "require": list(REQUIRED_JWT_CLAIMS),
                    "verify_exp": False,
                },
            )
            break
        except jwt.PyJWTError:
            continue
    if payload is None:
        return None, False
    if payload.get("kind") != expected_kind:
        return None, False
    subject = payload.get("sub")
    jti = payload.get("jti")
    # PyJWT verifies these registered claim types too, but keep the identity
    # contract explicit: user ids are canonical positive decimal strings and
    # session ids are non-empty bounded strings.
    if (
        not isinstance(subject, str)
        or len(subject) > 20
        or not subject.isascii()
        or not subject.isdecimal()
    ):
        return None, False
    subject_id = int(subject)
    if subject != str(subject_id) or subject_id <= 0:
        return None, False
    if not isinstance(jti, str) or not jti or len(jti) > 128:
        return None, False
    try:
        # Mirror PyJWT's registered-claim rule: it converts exp with int() and
        # expires at ``exp <= now - leeway``.
        expires_at = int(payload["exp"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, False
    expired = expires_at <= datetime.now(UTC).timestamp() - JWT_CLOCK_SKEW_SECONDS
    return payload, expired


def _decode_payload(token: str, expected_kind: str) -> dict[str, Any] | None:
    payload, expired = _decode_payload_result(token, expected_kind)
    return None if expired else payload


def decode_access_claims_result(token: str) -> AccessDecodeResult:
    """Verified access identity plus its server-checked revocation version.

    ``ver`` is mandatory so a malformed/legacy token cannot silently opt out
    of the server-side password-change and membership revocation check.
    """
    payload, expired = _decode_payload_result(token, "access")
    if payload is None:
        return AccessDecodeResult(claims=None, expired=False)
    try:
        user_id = int(payload["sub"])
        token_version = payload["ver"]
    except (KeyError, TypeError, ValueError):
        return AccessDecodeResult(claims=None, expired=False)
    if isinstance(token_version, bool) or not isinstance(token_version, int) or token_version < 0:
        return AccessDecodeResult(claims=None, expired=False)
    scope = _decode_session_scope(payload)
    family_id = payload.get("fid")
    if scope is None or not isinstance(family_id, str) or not 1 <= len(family_id) <= 64:
        return AccessDecodeResult(claims=None, expired=False)
    if expired:
        return AccessDecodeResult(claims=None, expired=True)
    return AccessDecodeResult(
        claims=AccessClaims(user_id, token_version, scope, payload.get("fid")),
        expired=False,
    )


def decode_access_claims(token: str) -> AccessClaims | None:
    """Compatibility projection for callers that need only live claims."""
    return decode_access_claims_result(token).claims


def decode_refresh_claims(token: str) -> RefreshClaims | None:
    """Refresh-token user id + jti + expiry, or None when invalid/expired.

    The shared decoder rejects expired tokens; expires_at comes back for the
    session row's expiry cross-check.
    """
    payload = _decode_payload(token, "refresh")
    if payload is None:
        return None
    try:
        user_id = int(payload["sub"])
        jti = payload["jti"]
        family_id = payload.get("fid")
        expires_at = datetime.fromtimestamp(float(payload["exp"]), UTC).replace(tzinfo=None)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    if not isinstance(jti, str) or (
        family_id is not None and (not isinstance(family_id, str) or not 1 <= len(family_id) <= 64)
    ):
        return None
    scope = _decode_session_scope(payload)
    if scope is None:
        return None
    return RefreshClaims(
        user_id=user_id,
        jti=jti,
        family_id=family_id,
        expires_at=expires_at,
        scope=scope,
    )


# --- TOTP second factor (RFC 6238) ------------
#
# No new dependency: RFC 6238 is HMAC-SHA1 over a 30-second step with a 6-digit truncation,
# expressible in a few lines of stdlib. The shared secret is a 160-bit random value (base32). New
# records are AES-GCM encrypted under an independent operator-managed AES-256 key, not JWT signing
# material. That keeps TOTP usable across a JWT signing-key rotation. Raw v1 ciphertext is retained
# only as a migration reader while its original active JWT signer is still configured; successful
# TOTP use rewraps it into the versioned format.

TOTP_STEP_SECONDS = 30
TOTP_DIGITS = 6
TOTP_DRIFT_STEPS = 1  # accept the neighbouring steps (±30 s clock skew)
TOTP_SECRET_BYTES = 20
TOTP_CHALLENGE_TTL_SECONDS = 300
TOTP_ENVELOPE_PREFIX = b"goatfarm:totp:v2:"
TOTP_ENVELOPE_AAD = b"goatfarm-totp-secret-v2"
TOTP_LEGACY_AAD = b"totp"
AESGCM_NONCE_BYTES = 12
AESGCM_TAG_BYTES = 16


class TotpSecretUnavailableError(ValueError):
    """Stored TOTP material cannot be authenticated with configured keys.

    Callers must fail closed without exposing which key/version or ciphertext
    property was wrong. This intentionally absorbs InvalidTag and malformed
    rows so an administrator sees a bounded operational failure rather than a
    user receiving an unrelated 500.
    """


class DecryptedTotpSecret(NamedTuple):
    secret: str
    needs_rewrap: bool


def generate_totp_secret_b32() -> str:
    return base64.b32encode(os.urandom(TOTP_SECRET_BYTES)).decode("ascii")


def _totp_code_for_step(secret_b32: str, step: int) -> str:
    key = base64.b32decode(secret_b32, casefold=True)
    counter = step.to_bytes(8, "big")
    digest = hmac.new(key, counter, "sha1").digest()
    offset = digest[-1] & 0x0F
    binary = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return f"{binary % (10**TOTP_DIGITS):0{TOTP_DIGITS}d}"


def verify_totp_code(
    secret_b32: str,
    code: str,
    *,
    at: datetime,
    last_used_step: int | None,
) -> int | None:
    """Return the matched time step, or None.

    Accepts the current step plus ±TOTP_DRIFT_STEPS (clock skew), rejects any
    step at or before `last_used_step` (a code an attacker replayed from a
    captured form is single-use), and compares digits in constant time. The
    return value is the step the caller should persist as the new high-water
    mark (the highest matched step, so drift backwards cannot re-open an
    older code)."""
    normalized = code.strip().replace(" ", "")
    # str.isdigit() also accepts non-ASCII digits
    # such as '٥' or '５'. Those pass the length check, then blow up inside
    # hmac.compare_digest, which tolerates only ASCII str inputs — turning a
    # malformed guess into a TypeError/500. isascii() AND isdecimal() admits
    # exactly the ASCII decimals the generator can emit.
    if len(normalized) != TOTP_DIGITS or not (normalized.isascii() and normalized.isdecimal()):
        return None
    # The app convention is naive-UTC datetimes; .timestamp() would read a
    # naive value as LOCAL time and shift the step by the server's offset.
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    current = int(at.timestamp() // TOTP_STEP_SECONDS)
    floor_step = 0 if last_used_step is None else last_used_step + 1
    matched: int | None = None
    for step in range(current - TOTP_DRIFT_STEPS, current + TOTP_DRIFT_STEPS + 1):
        if step < floor_step:
            continue
        expected = _totp_code_for_step(secret_b32, step)
        if hmac.compare_digest(expected, normalized):
            matched = step if matched is None else max(matched, step)
    return matched


# The raw v1 reader deliberately remains tied to the active signer and is
# never used for a new write once an independent TOTP key is configured. It
# exists solely to migrate legacy rows before the JWT signing cutover. Keying
# this cache on the JWT keyring object makes a signer reload self-invalidating.
_legacy_totp_aes_key_cache: tuple[object, bytes] | None = None


def _legacy_totp_encryption_key() -> bytes:
    """AES-256 key used by pre-v2 raw TOTP ciphertext only."""
    global _legacy_totp_aes_key_cache
    keyring = _get_jwt_keyring()
    if _legacy_totp_aes_key_cache is None or _legacy_totp_aes_key_cache[0] is not keyring:
        pem = keyring.signing_private_key.encode()
        _legacy_totp_aes_key_cache = (
            keyring,
            HKDF(
                algorithm=hashes.SHA256(),
                length=32,
                salt=b"goatfarm-totp-v1",
                info=b"goatfarm totp secret at rest",
            ).derive(pem),
        )
    return _legacy_totp_aes_key_cache[1]


def _totp_stable_keyring() -> tuple[bytes, tuple[bytes, ...]] | None:
    """Current independent TOTP key followed by decryption-only predecessors.

    Settings validates both syntax and production presence. There is no cache
    here: decoding a tiny base64url value is negligible beside AES-GCM and it
    means a test/deployment configuration reload cannot accidentally retain a
    removed predecessor in process memory.
    """
    settings = get_settings()
    if settings.totp_encryption_key is None:
        return None
    current = decode_totp_encryption_key(
        settings.totp_encryption_key,
        setting_name="GOATFARM_TOTP_ENCRYPTION_KEY",
    )
    previous = tuple(
        decode_totp_encryption_key(
            key,
            setting_name=f"GOATFARM_TOTP_ENCRYPTION_PREVIOUS_KEYS[{index}]",
        )
        for index, key in enumerate(settings.totp_encryption_previous_keys)
    )
    return current, previous


def _decrypt_totp_payload(key: bytes, nonce: bytes, ciphertext: bytes, aad: bytes) -> str:
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad).decode("ascii")
    except (InvalidTag, ValueError, UnicodeDecodeError) as exc:
        raise TotpSecretUnavailableError("stored TOTP secret cannot be decrypted") from exc


def _is_valid_totp_ciphertext(payload: bytes) -> bool:
    return len(payload) >= AESGCM_NONCE_BYTES + AESGCM_TAG_BYTES


def encrypt_totp_secret(secret_b32: str) -> bytes:
    """Encrypt a TOTP shared secret under the configured current key.

    The legacy write mode keeps existing development installations working
    before they set the independent key. Production cannot reach it because
    Settings refuses to start without GOATFARM_TOTP_ENCRYPTION_KEY.
    """
    nonce = os.urandom(AESGCM_NONCE_BYTES)
    keyring = _totp_stable_keyring()
    if keyring is None:
        ciphertext = AESGCM(_legacy_totp_encryption_key()).encrypt(
            nonce, secret_b32.encode("ascii"), TOTP_LEGACY_AAD
        )
        return nonce + ciphertext
    current_key, _previous = keyring
    ciphertext = AESGCM(current_key).encrypt(nonce, secret_b32.encode("ascii"), TOTP_ENVELOPE_AAD)
    return TOTP_ENVELOPE_PREFIX + nonce + ciphertext


def decrypt_totp_secret_with_metadata(encrypted: bytes) -> DecryptedTotpSecret:
    """Decrypt a versioned or legacy TOTP row and report whether to rewrap.

    A v2 row is tried against the current stable key and then its bounded
    predecessor ring. Raw v1 rows are only tried against the active JWT
    signer-derived key while it remains available. This deliberately avoids
    retaining an old JWT private key in the long-running API process.
    """
    payload = bytes(encrypted)
    if payload.startswith(TOTP_ENVELOPE_PREFIX):
        body = payload[len(TOTP_ENVELOPE_PREFIX) :]
        if not _is_valid_totp_ciphertext(body):
            raise TotpSecretUnavailableError("stored TOTP secret is malformed")
        keyring = _totp_stable_keyring()
        if keyring is None:
            raise TotpSecretUnavailableError("independent TOTP encryption key is unavailable")
        nonce, ciphertext = body[:AESGCM_NONCE_BYTES], body[AESGCM_NONCE_BYTES:]
        current, previous = keyring
        for index, key in enumerate((current, *previous)):
            try:
                secret = _decrypt_totp_payload(key, nonce, ciphertext, TOTP_ENVELOPE_AAD)
            except TotpSecretUnavailableError:
                continue
            return DecryptedTotpSecret(secret=secret, needs_rewrap=index > 0)
        raise TotpSecretUnavailableError("stored TOTP secret cannot be decrypted")

    if not _is_valid_totp_ciphertext(payload):
        raise TotpSecretUnavailableError("stored TOTP secret is malformed")
    nonce, ciphertext = payload[:AESGCM_NONCE_BYTES], payload[AESGCM_NONCE_BYTES:]
    try:
        legacy_key = _legacy_totp_encryption_key()
    except (OSError, RuntimeError, ValueError) as exc:
        raise TotpSecretUnavailableError("legacy TOTP key is unavailable") from exc
    secret = _decrypt_totp_payload(legacy_key, nonce, ciphertext, TOTP_LEGACY_AAD)
    # Raw ciphertext becomes legacy only when an independent key has been
    # configured; until then it remains the active development format.
    return DecryptedTotpSecret(secret=secret, needs_rewrap=_totp_stable_keyring() is not None)


def decrypt_totp_secret(encrypted: bytes) -> str:
    """Compatibility wrapper for callers that only need the shared secret."""
    return decrypt_totp_secret_with_metadata(encrypted).secret


def _reset_totp_key_cache_for_tests() -> None:
    """Drop the legacy signer-derived cache after a JWT test reconfiguration."""
    global _legacy_totp_aes_key_cache
    _legacy_totp_aes_key_cache = None
