"""Shared schema validators — the Pydantic layer of v1's manual guards."""

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any

from fastapi import HTTPException
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from ..characters import FORBIDDEN_TEXT_CHARS
from ..utils import today

# SQLite-era overflow guard kept: PG bigint is also 64-bit.
MAX_ID = 2**62

# Almost every primary key is a PG INTEGER (int4): an id above this cannot exist on those tables.
# The exceptions are bigint — the screening fact tables (images/crops/runs/findings) and
# idempotency_records.id — whose routers guard with the int8 ceiling instead. BoundedId deliberately
# keeps the wider ceiling above so schema-valid but impossible ids reach the routers, which answer
# with their documented not-found/invalid-id 4xx instead of letting asyncpg raise an int32 DataError
# (500). Routers guard every int4 lookup with this bound.
MAX_INT32_ID = 2**31 - 1
# Offset pagination remains part of the current SPA contract. Bound it low:
# deep offsets are a deep-scan DoS (every page re-scans and re-sorts the rows
# it discards), and no farm view legitimately pages ten thousand rows in. The
# ceiling also stays far below PostgreSQL's bigint limit so
# arbitrary-precision query integers cannot become driver errors.
MAX_PAGE_OFFSET = 10_000
# Large enough for useful clinical/purchase narrative, small enough to avoid
# accidentally persisting an attachment-sized blob in a Text column.
MAX_FREE_TEXT_LENGTH = 4_000


class StrictInputModel(BaseModel):
    """Base class for every client-controlled request body.

    Pydantic otherwise ignores unknown keys.  That makes a misspelled field
    look accepted even though the server silently discards it — particularly
    dangerous for dates, prices, task assignments and compliance records.
    """

    model_config = ConfigDict(extra="forbid")


def _finite(value: float) -> float:
    import math

    if not math.isfinite(value):
        raise ValueError("must be a finite number")
    return value


def _not_future(value: date) -> date:
    # One day of headroom past the UTC date: users are in timezones east of
    # UTC (IST is UTC+5:30), where 00:00–05:30 local is still "tomorrow" in
    # UTC — a strict `> today()` rejected their same-day entries with a 422.
    if value > today() + timedelta(days=1):
        raise ValueError("date cannot be in the future")
    return value


def _quantity_kg_precision(value: float) -> float:
    """Normalize feed quantities to the inventory ledger's gram precision.

    Values that round below one gram are not real positive stock movements: the
    old service accepted them, rounded the balance change to zero, and still
    created a dispensing/restock record. ``ROUND_HALF_UP`` also avoids Python's
    binary-float/banker's-rounding surprises at the half-gram boundary.
    """
    rounded = Decimal(str(value)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    if rounded <= 0:
        raise ValueError("must be at least 0.001 kg after rounding")
    return float(rounded)


def _money_precision(value: float) -> float:
    """Normalize currency inputs to paise without turning a charge into free data."""
    rounded = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if value != 0 and rounded == 0:
        raise ValueError("a non-zero amount must round to at least 0.01")
    return float(rounded)


def _postgres_text(value: str) -> str:
    """Reject text bytes PostgreSQL cannot store before they reach asyncpg.

    Tabs, newlines and carriage returns remain valid narrative text. Other C0
    controls have no useful representation in these JSON forms and PostgreSQL
    rejects NUL outright, so accepting them only turns a validation mistake
    into an opaque database 500.

    Beyond C0, DEL/C1 controls, Unicode line separators (U+2028/U+2029) and
    bidirectional embedding/override/isolate marks are rejected: they are
    invisible or line-break-like in exports/log viewers and can visually
    reverse surrounding text (2026-09-16 audit, INJ-3). ZWJ/ZWNJ stay allowed
    — Telugu conjuncts require them.
    """
    allowed = "\t\n\r"
    if any(char < " " and char not in allowed for char in value):
        raise ValueError("cannot contain control characters")
    if any(char in FORBIDDEN_TEXT_CHARS for char in value):
        raise ValueError(
            "cannot contain control, line-separator, or directional formatting characters"
        )
    # A lone UTF-16 surrogate survives json.loads ('"\\ud800"' decodes to a
    # real str) and clears the control-character rule, but str.encode("utf-8")
    # — exactly what asyncpg's text codec calls on a bind parameter — raises
    # UnicodeEncodeError. That is not a DBAPI error, so SQLAlchemy never wraps
    # it and no router's `except IntegrityError` sees it: it reached the
    # catch-all handler as the opaque 500 this validator exists to prevent.
    # Encodability is the property actually being promised, so test it.
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("cannot contain unpaired surrogate characters") from None
    return value


# JSON booleans are Python ints and Pydantic's default coercion also accepts
# numeric strings. Neither is a safe wire representation for money, weights,
# quantities, or primary keys: `true` must never silently become animal/role
# id 1 and `"12.5"` must not look like a successfully recorded measurement.
FiniteFloat = Annotated[float, Field(strict=True), AfterValidator(_finite)]
StrictInt = Annotated[int, Field(strict=True)]
StrictBool = Annotated[bool, Field(strict=True)]
# "Not in the future" tolerates one day past the UTC date so client timezones
# east of UTC (e.g. IST, UTC+5:30) can submit their local "today" during the
# hours when it is still tomorrow in UTC.
PastOrTodayDate = Annotated[date, AfterValidator(_not_future)]
BoundedId = Annotated[int, Field(strict=True, ge=1, le=MAX_ID)]
PostgresText = Annotated[str, AfterValidator(_postgres_text)]

# Bounded money/quantity variants. Unbounded positives let `1e308 * 1e308`
# overflow to inf in derived values (feed-purchase qty × price) and poison
# stored rows — a single inf transaction used to break every later
# GET /api/finance on JSON serialization. Caps are far past anything the
# domain can legitimately reach: ₹1e9 (100 crore) for money, 1e6 kg for feed
# quantities, 1000 kg for a single animal's weight.
# Keep every JSON-Schema-producing constraint in the same Field metadata as
# the primitive type. Appending ``Field(le=...)`` after an AfterValidator makes
# Pydantic enforce the ceiling at runtime but emit the non-standard key ``le``
# instead of OpenAPI's ``maximum``. These aliases intentionally repeat the
# primitive constraints so the wire contract and runtime validator agree.
MoneyFloat = Annotated[
    float,
    Field(strict=True, gt=0, le=1_000_000_000),
    AfterValidator(_finite),
    AfterValidator(_money_precision),
]
NonNegativeMoneyFloat = Annotated[
    float,
    Field(strict=True, ge=0, le=1_000_000_000),
    AfterValidator(_finite),
    AfterValidator(_money_precision),
]
QuantityKgFloat = Annotated[
    float,
    Field(strict=True, gt=0, le=1_000_000),
    AfterValidator(_finite),
    AfterValidator(_quantity_kg_precision),
]
WeightKgFloat = Annotated[
    float,
    Field(strict=True, gt=0, le=1000),
    AfterValidator(_finite),
]
NonNegativeWeightKgFloat = Annotated[
    float,
    Field(strict=True, ge=0, le=1000),
    AfterValidator(_finite),
]


# Machine-readable error codes for the highest-stakes failure classes: clients map these through
# their locale catalogs instead of matching English server prose. The code is derived from the
# status only, so it is stable across wording changes; ``detail`` remains the human-readable
# (English) text and is always present.
ERROR_CODES_BY_STATUS: dict[int, str] = {
    401: "UNAUTHENTICATED",
    403: "PERMISSION_DENIED",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
}

# Conflict codes (RFC 9457-style ``code`` members): 409 covers
# several failure families the status alone cannot separate, and the A3
# convention moved every wrong-lifecycle and standing-quota answer onto it.
# Per-class codes let localized clients branch on the family instead of
# byte-pinning English ``detail`` prose (the raise-site helpers below attach
# them; see http_exception_handler).
LIFECYCLE_CONFLICT = "LIFECYCLE_CONFLICT"
STANDING_QUOTA_CONFLICT = "STANDING_QUOTA_CONFLICT"
STALE_STATE_CONFLICT = "STALE_STATE_CONFLICT"

# ui-bug-09: a 404 from a route whose feature this deployment has switched off
# (today the worker roster, GOATFARM_WORKER_ROSTER_ENABLED=false). The tablet
# then says "tablet sign-in is off on this server" instead of "something went
# wrong — check your connection", which no retry can fix. The status and the
# English detail stay as they were, so old clients read the same answer.
FEATURE_DISABLED = "FEATURE_DISABLED"


# Refusal reasons (frontend-02, UI-025 / UI-017): RFC 9457 extension members
# that say WHY a request was refused, next to the family ``code``. A family
# code alone told a localized client only "lifecycle conflict", so a sale
# blocked by a medicine withdrawal read "refresh and try again" and dropped
# the date. ``reason`` is stable across wording changes and ``params`` carries
# the values the client's sentence needs (ISO dates, pen codes, kg). The
# English ``detail`` stays byte-identical for old clients, and a refusal
# without a reason sends neither member.
WITHDRAWAL_REASON = "WITHDRAWAL"  # {until: ISO date, the last withdrawal day}
MOVEMENT_RESTRICTED_REASON = "MOVEMENT_RESTRICTED"
# {release_date: ISO date of the pending batch release duty}; without params
# for a batchless animal in the quarantine pen (it is moved out by hand).
IN_QUARANTINE_REASON = "IN_QUARANTINE"
NOT_PREGNANT_REASON = "NOT_PREGNANT"
# {from, to: pen codes; allowed: the pens a manual move from ``from`` can
# take this animal to (services.animals.manual_move_targets)}
ILLEGAL_MOVE_REASON = "ILLEGAL_MOVE"
# {recipe_code, needed_kg, available_kg}: ready-mixed stock is short (400).
FEED_SHORTAGE_REASON = "FEED_SHORTAGE"
OWNER_DELETE_BLOCKED_REASON = "OWNER_DELETE_BLOCKED"
# health-fu-03 (409): a VACCINE record giving ET for animals that had an ET
# dose within 14 days of its date. {tags: the animals' tags, dates: each one's
# ISO dose date (aligned with tags), more: how many more were not listed}.
ET_REPEAT_REASON = "ET_REPEAT"
# herd-round-deferrals-and-spacing (409): a vaccine record names a goat the
# one deferral rule leaves out on its dose day (a disease hold, the quiet
# period, the Bakrid lot, a possible pregnancy, FMD within 7 days of an ET or
# tetanus dose, a 'Not fit today' mark...), and the record does not name her
# in vaccine_deferral_given_ids ('Vaccinated anyway'). {animal_ids: the goats'
# ids as decimal strings, tags: their tags, reasons: each one's first reason,
# give_from: each one's owed-from ISO date or '' (all aligned), count: how
# many goats}.
VACCINE_DEFERRED_REASON = "VACCINE_DEFERRED"
# breeding-fu-02 (409): a dam that kidded in her purchase quarantine waits for
# her batch's pending release, which must come first: her weaning duty cannot
# be completed or skipped before it, and a new pregnancy is recorded after it.
# No params.
AWAITS_QUARANTINE_RELEASE_REASON = "AWAITS_QUARANTINE_RELEASE"
# security-04 (400): password change, account deletion or farm-ownership
# transfer on an account whose two-factor is on, sent without ``code`` (an
# authenticator code or a recovery code). No params.
SECOND_FACTOR_REQUIRED_REASON = "SECOND_FACTOR_REQUIRED"
# ui-bug-09 (400): a tablet PIN shorter than this deployment's minimum
# (GOATFARM_WORKER_PIN_MIN_LENGTH, 12 in production) on a new worker or a PIN
# reset. {min, max: the PIN lengths this deployment accepts}.
PIN_LENGTH_REASON = "PIN_LENGTH"
# platform-01 (429 RATE_LIMITED, with Retry-After): a fresh keyed save refused
# because the account made too many protected saves on this farm in the last
# hour, or holds too many still kept for replay (services/idempotency.py).
# The save did not run. {minutes: whole minutes until it may be sent again,
# the Retry-After rounded up}.
TOO_MANY_SAVES_REASON = "TOO_MANY_SAVES"

# medicine-register (register CAL-BAKRID B-D, Q18, Q14, H07-VALUES,
# CAL-DEWORMING, CAL-ECTOPARASITE). PROHIBITED_MEDICINE (422): the product,
# its text or the target names a drug banned for food animals; {substances:
# the refused reference codes}. WITHDRAWAL_BELOW_RULE (422): a typed
# withdrawal_until before the medicine rule's date without a vet's authority;
# {until: ISO date of the latest row's rule}. MEDICINE_CAUTION (409): a
# medicine caution for a goat that the request neither left out nor
# acknowledged; {tags: the animals' tags ('' for a product caution), kinds:
# each one's caution kind (aligned with tags), more: how many more were not
# listed}. MEDICINE_CONTENTS_MISMATCH (422): a product's name or composition
# names an active ingredient that is not ticked; {substances}.
# MEDICINE_ALTERNATIVES (422): a typed product names alternatives ("A/B");
# {groups: each group's reference codes joined with ","}.
PROHIBITED_MEDICINE_REASON = "PROHIBITED_MEDICINE"
WITHDRAWAL_BELOW_RULE_REASON = "WITHDRAWAL_BELOW_RULE"
MEDICINE_CAUTION_REASON = "MEDICINE_CAUTION"
MEDICINE_CONTENTS_MISMATCH_REASON = "MEDICINE_CONTENTS_MISMATCH"
MEDICINE_ALTERNATIVES_REASON = "MEDICINE_ALTERNATIVES"
# medicine-register (round-4 repair). STRENGTH_MISMATCH (422): a ticked
# ingredient's strength (mg per ml) agrees with none of the figures the
# product's composition (or, stating none, its name) states for it ("3% w/v"
# is 30 mg per ml, never 3); {substance: the reference code, typed: the strength sent, stated:
# each figure as written, mg_per_ml: each one in mg per ml, aligned with
# stated}.
STRENGTH_MISMATCH_REASON = "STRENGTH_MISMATCH"
# medicine-fu-01 (principles audit pa-22 parts 2-3). PRESCRIPTION_REQUIRED
# (409): a row gives an antibiotic, NSAID or tick fever medicine without the
# prescribing vet ('Vet') and the prescription's reference, or a reserve (AMEG
# category B) antibiotic without a culture result or the vet's written reason,
# or one that needs a culture result without it, and the record does not say
# it was already given without that paperwork (prescription_missing);
# {prescription_for, justification_for, culture_for: the reference codes each
# is missing for, in the reference's order}.
PRESCRIPTION_REQUIRED_REASON = "PRESCRIPTION_REQUIRED"
# medicine-fu-01 (pa-27 part 2, OD-7). TICK_CHECK_REQUIRED (422): a pen's or
# batch's acaricide treatment saved without the tick question's answer;
# {substances: the acaricides}. TICK_CHECK_GOATS (422): the counted goats are
# not exactly the asked number of this record's eligible goats (problem
# TOO_FEW, NOT_ON_RECORD, LATE_PREGNANT, RECENTLY_TREATED), or a recheck's
# goats are not the check's (NOT_MARKED: not one it marked or may pick;
# MISSING: a marked goat left out of the recount; DEPARTED: a count sent for
# a goat that left the herd); {problem, tags: the goats concerned}.
# TICK_RECHECK_WINDOW (422): a tick answer on a record more than 7 days after
# its treatment, or a recount outside the recheck window or after today;
# {from, to: the window's ISO dates}. TICK_FAILURE_CONFIRM (409):
# the recounts would record that the drug failed: confirm the counts and say
# whether the pen was treated by the label; {efficacy_percent, ticks_before,
# ticks_after}.
TICK_CHECK_REQUIRED_REASON = "TICK_CHECK_REQUIRED"
TICK_CHECK_GOATS_REASON = "TICK_CHECK_GOATS"
TICK_RECHECK_WINDOW_REASON = "TICK_RECHECK_WINDOW"
TICK_FAILURE_CONFIRM_REASON = "TICK_FAILURE_CONFIRM"

ErrorParamValue = str | int | float | list[str]
ErrorParams = dict[str, ErrorParamValue]


class ErrorOut(BaseModel):
    """Documented shape of every raised-error response ({"detail": ...}).

    ``code`` is present on the four status-derived classes above, on the
    coded 409 families (LIFECYCLE_CONFLICT / STANDING_QUOTA_CONFLICT /
    STALE_STATE_CONFLICT) and on the 404 of a feature this server has switched
    off (FEATURE_DISABLED) — absent otherwise — so localized clients never have
    to parse ``detail`` prose. ``reason`` and ``params`` (frontend-02) are
    present only on the refusals that name a specific, known cause; clients
    that do not know a reason fall back to ``code`` and ``detail``.
    """

    detail: str
    code: str | None = None
    reason: str | None = None
    params: dict[str, str | int | float | list[str]] | None = None


class ReasonedHTTPException(HTTPException):
    """An HTTPException that may carry a refusal ``reason`` and its ``params``.

    http_exception_handler writes them as the ErrorOut extension members;
    status, detail and headers behave exactly like a plain HTTPException, so a
    raise site moves from ``HTTPException(400, detail=...)`` without changing
    what old clients read.
    """

    reason: str | None
    params: ErrorParams | None

    def __init__(
        self,
        status_code: int,
        *,
        detail: str,
        reason: str | None = None,
        params: ErrorParams | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.reason = reason
        self.params = params


class CodedHTTPException(ReasonedHTTPException):
    """A 409 carrying its conflict-family code (2026-09-29).

    FastAPI's exception handlers receive ``Exception``, so the code rides on
    a dedicated attribute the default handler picks up; everything else
    (status, detail, headers) behaves exactly like a plain HTTPException.
    """

    conflict_code: str

    def __init__(
        self,
        conflict_code: str,
        *,
        detail: str,
        reason: str | None = None,
        params: ErrorParams | None = None,
    ) -> None:
        super().__init__(409, detail=detail, reason=reason, params=params)
        self.conflict_code = conflict_code


class FeatureDisabledHTTPException(HTTPException):
    """404 from a route whose feature this deployment has switched off (ui-bug-09).

    The code rides ``error_code``, which http_exception_handler writes as the
    ErrorOut ``code`` (FEATURE_DISABLED); status, detail and headers behave
    exactly like the plain 404 the route answered before.
    """

    error_code: str

    def __init__(self, *, detail: str) -> None:
        super().__init__(status_code=404, detail=detail)
        self.error_code = FEATURE_DISABLED


def lifecycle_conflict(
    *, detail: str, reason: str | None = None, params: ErrorParams | None = None
) -> CodedHTTPException:
    """409: the resource's lifecycle state refuses this request (a duty that
    already transitioned, a terminal animal, a batch already submitted)."""
    return CodedHTTPException(LIFECYCLE_CONFLICT, detail=detail, reason=reason, params=params)


def standing_quota(
    *, detail: str, reason: str | None = None, params: ErrorParams | None = None
) -> CodedHTTPException:
    """409: a standing per-farm capacity is full (open duties, plans,
    walkthroughs, scenarios, team seats). Idempotency claims are a write
    rate, not a standing capacity: their limits answer 429 with Retry-After
    (TOO_MANY_SAVES_REASON, platform-01)."""
    return CodedHTTPException(STANDING_QUOTA_CONFLICT, detail=detail, reason=reason, params=params)


def stale_state_conflict(
    *, detail: str, reason: str | None = None, params: ErrorParams | None = None
) -> CodedHTTPException:
    """409: optimistic-concurrency mismatch — the row changed under the
    caller's expected revision/status; reload and retry."""
    return CodedHTTPException(STALE_STATE_CONFLICT, detail=detail, reason=reason, params=params)


class RequestValidationIssueOut(BaseModel):
    """One safe, client-actionable issue from the custom 422 handler."""

    type: str
    loc: list[str | int]
    msg: str


class RequestValidationErrorOut(BaseModel):
    """422 shape emitted for malformed request bodies, paths, and queries."""

    detail: list[RequestValidationIssueOut]
    code: str | None = None


# Router-level OpenAPI response declarations: handlers systematically raise
# HTTPException(...) and global middleware emits bounded-request failures.
# APIRouter(responses=...) merges these into every route's docs. Validation
# failures have two real wire shapes: FastAPI request validation returns a
# list in ``detail``, while domain rules deliberately return ErrorOut's string
# detail. Document their disjoint union so generated clients do not discard
# legitimate business-rule messages.
# Annotated to match APIRouter's expected shape (dict[int | str, dict[str, Any]])
# so the ~14 routers passing this to APIRouter(responses=...) stay strict-clean.
COMMON_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    # 400 vs 409 vs 429 convention: 400 is the request itself being invalid against STABLE state
    # (bad values); 409 is the resource's state refusing the transition — wrong lifecycle state,
    # already-processed replay, race, or a standing quota; 429 is only ever a request-rate throttle
    # and always carries Retry-After.
    400: {"model": ErrorOut, "description": "Bad request (invalid values against stable state)"},
    401: {"model": ErrorOut, "description": "Not authenticated"},
    403: {"model": ErrorOut, "description": "Authenticated but not permitted"},
    404: {"model": ErrorOut, "description": "Not found (or belongs to another farm)"},
    409: {
        "model": ErrorOut,
        "description": "Conflict (wrong lifecycle state, replay, race, or standing quota)",
    },
    413: {"model": ErrorOut, "description": "Request body is too large"},
    414: {"model": ErrorOut, "description": "Request target is too long"},
    422: {
        "description": "Input validation failed or a business rule was rejected",
        "content": {
            "application/json": {
                "schema": {
                    "oneOf": [
                        {"$ref": "#/components/schemas/ErrorOut"},
                        {"$ref": "#/components/schemas/RequestValidationErrorOut"},
                    ]
                }
            }
        },
    },
    429: {
        "model": ErrorOut,
        "description": "Rate limited (request-rate throttle only; always carries Retry-After)",
    },
    500: {"model": ErrorOut, "description": "Internal server error"},
    503: {"model": ErrorOut, "description": "Temporarily unavailable"},
}

# Only the credential-entry operations guarded by `_require_json_content_type`
# can emit 415. Keeping this separate prevents every ordinary GET and
# authenticated JSON route from advertising an impossible response branch.
JSON_CONTENT_TYPE_ERROR_RESPONSE: dict[int | str, dict[str, Any]] = {
    415: {"model": ErrorOut, "description": "Unsupported media type"},
}
