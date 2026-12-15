"""Independent tests for ui-bug-09, written by the tester.

The server's switched-off features (Photo screening, SMS alerts, the shared
tablet's roster) and its tablet PIN length now reach the app through
``GET /api/auth/permissions`` (``capabilities``); the switched-off roster's 404
carries ``code: FEATURE_DISABLED``; a PIN under the deployment's floor keeps
its English detail and adds ``reason: PIN_LENGTH`` with ``{min, max}``.

These tests aim at what the implementer's own tests leave out: one answer for
every caller and farm (owner, a second farm, a password worker), no answer for
a stranger, a settings change read on the next request, an MSG91 key delivered
by file (production's route), the PIN floor at its exact boundary through both
PIN routes (a leading zero included), a PIN over the longest length, the
tablet sign-in never naming the length, the switched-off roster answering
before the rate limiter and identically for every query, and the screening
503 that stays as it was (screening-07 owns its split).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.api.auth import deployment_capabilities, worker_roster_farm_limiter
from app.core.config import Settings, get_settings
from app.main import create_app
from app.ratelimit import auth_limiter
from app.schemas.auth import WORKER_PIN_MAX_LENGTH, DeploymentCapabilitiesOut, WorkerLoginIn
from app.schemas.team import WorkerCreateIn, WorkerPinResetIn

from .conftest import create_farm, owner_with_farm, provisioned_worker_login
from .settings_helpers import settings_from_input
from .type_helpers import Headers, JsonObject, json_int, json_object

WORKER_PW = "workerpass123"
DETAIL_12 = "A worker PIN must be at least 12 digits on this deployment"

# The smallest settings production boots with (test_worker_pin_auth._PROD_OVERRIDES).
PRODUCTION: dict[str, object] = {
    "environment": "production",
    "auth_rate_limit_enabled": True,
    "cookie_secure": True,
    "cors_origins": ["https://app.example.com"],
    "allowed_hosts": ["app.example.com"],
    "db_sslmode": "verify-full",
    "min_password_length": 12,
    "idempotency_request_hmac_secret": "x" * 40,
    "totp_encryption_key": "A" * 43,
}


@pytest.fixture(autouse=True)
def _clear_limiters() -> Iterator[None]:
    auth_limiter.clear()
    worker_roster_farm_limiter.clear()
    yield
    auth_limiter.clear()
    worker_roster_farm_limiter.clear()


# --- helpers ---------------------------------------------------------------


async def _capabilities(client: httpx.AsyncClient, headers: Headers) -> JsonObject:
    response = await client.get("/api/auth/permissions", headers=headers)
    assert response.status_code == 200, response.text
    return json_object(json_object(response.json())["capabilities"])


async def _tablet_role(client: httpx.AsyncClient, owner: Headers, name: str) -> int:
    role = await client.post(
        "/api/team/roles",
        json={"name": name, "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    return json_int(json_object(role.json())["id"])


async def _create_pin_worker(
    client: httpx.AsyncClient, owner: Headers, role_id: int, email: str, pin: str
) -> httpx.Response:
    return await client.post(
        "/api/team/workers",
        json={"name": "Tablet worker", "email": email, "role_id": role_id, "pin": pin},
        headers=owner,
    )


def _set_floor(monkeypatch: pytest.MonkeyPatch, floor: int) -> None:
    # Validated through the real settings model first, so a floor the model
    # refuses can never reach the routes under test.
    validated = settings_from_input(
        Settings, worker_pin_min_length=floor, worker_roster_enabled=False, env_file=None
    )
    monkeypatch.setattr(get_settings(), "worker_pin_min_length", validated.worker_pin_min_length)


# --- one deployment answer ----------------------------------------------------


async def test_every_caller_on_every_farm_reads_one_deployment_answer(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "screening_enabled", True)
    monkeypatch.setattr(settings, "notifications_enabled", True)
    monkeypatch.setattr(settings, "notifications_provider", "console")
    monkeypatch.setattr(settings, "worker_roster_enabled", False)
    _set_floor(monkeypatch, 6)
    expected = {
        "screening": True,
        "sms": True,
        "worker_roster": False,
        "worker_pin_min_length": 6,
        "worker_pin_max_length": 12,
    }

    owner = await owner_with_farm(client, email="ind09-owner@farm.in", farm_name="Home Farm")
    second_farm = await create_farm(
        client, {"Authorization": owner["Authorization"]}, "Second Farm"
    )
    team = json_object((await client.get("/api/team", headers=owner)).json())
    feeder_role = next(
        json_int(json_object(role)["id"])
        for role in team["roles"]
        if json_object(role)["code"] == "FEEDER"
    )
    created = await client.post(
        "/api/team/workers",
        json={
            "email": "ind09-feeder@farm.in",
            "name": "Feeder",
            "role_id": feeder_role,
            "password": WORKER_PW,
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    worker, _user_id = await provisioned_worker_login(client, "ind09-feeder@farm.in", WORKER_PW)
    worker_on_farm = worker | {"X-Farm-Id": owner["X-Farm-Id"]}

    for headers in (owner, second_farm, worker_on_farm):
        assert await _capabilities(client, headers) == expected

    # The worker's own grant is still the Feeder's, not the owner's.
    worker_answer = json_object(
        (await client.get("/api/auth/permissions", headers=worker_on_farm)).json()
    )
    assert worker_answer["is_owner"] is False
    assert "team.manage" not in worker_answer["permissions"]


async def test_a_stranger_reads_no_capabilities_through_another_farm(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="ind09-tenant-owner@farm.in")
    stranger = await owner_with_farm(
        client, email="ind09-stranger@farm.in", farm_name="Stranger Farm"
    )
    probe = await client.get(
        "/api/auth/permissions",
        headers={"Authorization": stranger["Authorization"], "X-Farm-Id": owner["X-Farm-Id"]},
    )
    assert probe.status_code in (403, 404), probe.text
    assert "capabilities" not in json_object(probe.json())
    unauthenticated = await client.get(
        "/api/auth/permissions", headers={"X-Farm-Id": owner["X-Farm-Id"]}
    )
    assert unauthenticated.status_code == 401, unauthenticated.text
    assert "capabilities" not in json_object(unauthenticated.json())


async def test_the_answer_follows_a_settings_change_on_the_next_request(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="ind09-live@farm.in")
    settings = get_settings()
    monkeypatch.setattr(settings, "screening_enabled", False)
    monkeypatch.setattr(settings, "notifications_enabled", False)
    monkeypatch.setattr(settings, "worker_roster_enabled", True)
    before = await _capabilities(client, owner)
    assert (before["screening"], before["sms"], before["worker_roster"]) == (False, False, True)

    monkeypatch.setattr(settings, "screening_enabled", True)
    monkeypatch.setattr(settings, "notifications_enabled", True)
    monkeypatch.setattr(settings, "notifications_provider", "console")
    monkeypatch.setattr(settings, "worker_roster_enabled", False)
    _set_floor(monkeypatch, 12)
    after = await _capabilities(client, owner)
    assert after == {
        "screening": True,
        "sms": True,
        "worker_roster": False,
        "worker_pin_min_length": 12,
        "worker_pin_max_length": 12,
    }


def test_a_file_delivered_msg91_key_turns_sms_on(tmp_path: Path) -> None:
    # Production compose delivers the MSG91 key as a read-only secret file
    # (GOATFARM_MSG91_AUTH_KEY_FILE), never as the plain variable.
    key_file = tmp_path / "msg91_auth_key"
    key_file.write_text("file-delivered-msg91-key\n", encoding="utf-8")
    msg91 = {
        "notifications_provider": "msg91",
        "msg91_auth_key_file": key_file,
        "worker_roster_enabled": False,
    }

    development_on = settings_from_input(Settings, msg91, notifications_enabled=True, env_file=None)
    assert deployment_capabilities(development_on).sms is True
    development_off = settings_from_input(
        Settings, msg91, notifications_enabled=False, env_file=None
    )
    assert deployment_capabilities(development_off).sms is False

    production = settings_from_input(
        Settings, PRODUCTION | msg91, notifications_enabled=True, env_file=None
    )
    capabilities = deployment_capabilities(production)
    assert capabilities.sms is True
    assert capabilities.worker_pin_min_length == 12
    assert capabilities.worker_pin_max_length == 12
    assert capabilities.screening is False
    assert capabilities.worker_roster is False


def test_the_console_stand_in_and_a_keyless_msg91_in_development() -> None:
    console = settings_from_input(
        Settings,
        notifications_enabled=True,
        notifications_provider="console",
        worker_roster_enabled=False,
        env_file=None,
    )
    assert deployment_capabilities(console).sms is True
    keyless = settings_from_input(
        Settings,
        notifications_enabled=True,
        notifications_provider="msg91",
        worker_roster_enabled=False,
        env_file=None,
    )
    # build_notification_provider refuses msg91 without its key, so nothing sends.
    assert deployment_capabilities(keyless).sms is False


# --- the PIN floor through both PIN routes -----------------------------------------


async def test_the_production_floor_at_its_exact_boundary(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_floor(monkeypatch, 12)
    owner = await owner_with_farm(client, email="ind09-floor12@farm.in")
    role_id = await _tablet_role(client, owner, "Tablet crew 12")

    eleven = await _create_pin_worker(client, owner, role_id, "ind09-eleven@farm.in", "0" * 11)
    assert eleven.status_code == 400, eleven.text
    assert eleven.json() == {
        "detail": DETAIL_12,
        "reason": "PIN_LENGTH",
        "params": {"min": 12, "max": 12},
    }

    # Twelve digits, leading zero kept: exactly the floor is accepted.
    twelve = await _create_pin_worker(
        client, owner, role_id, "ind09-twelve@farm.in", "012345678901"
    )
    assert twelve.status_code == 201, twelve.text
    membership = json_int(json_object(twelve.json())["id"])

    # Thirteen is over every deployment's longest PIN: the wire schema's 422,
    # never a PIN_LENGTH answer naming a range it does not fit.
    thirteen = await _create_pin_worker(client, owner, role_id, "ind09-thirteen@farm.in", "1" * 13)
    assert thirteen.status_code == 422, thirteen.text
    assert "reason" not in json_object(thirteen.json())

    short_reset = await client.post(
        f"/api/team/workers/{membership}/reset-pin", json={"pin": "9" * 11}, headers=owner
    )
    assert short_reset.status_code == 400, short_reset.text
    assert short_reset.json() == {
        "detail": DETAIL_12,
        "reason": "PIN_LENGTH",
        "params": {"min": 12, "max": 12},
    }
    good_reset = await client.post(
        f"/api/team/workers/{membership}/reset-pin", json={"pin": "987654321098"}, headers=owner
    )
    assert good_reset.status_code == 200, good_reset.text


async def test_a_range_floor_accepts_its_minimum_and_names_the_range(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_floor(monkeypatch, 6)
    owner = await owner_with_farm(client, email="ind09-floor6@farm.in")
    role_id = await _tablet_role(client, owner, "Tablet crew 6")

    five = await _create_pin_worker(client, owner, role_id, "ind09-five@farm.in", "01234")
    assert five.status_code == 400, five.text
    body = json_object(five.json())
    assert body["reason"] == "PIN_LENGTH"
    assert body["params"] == {"min": 6, "max": 12}
    # The English detail old clients read is the one it always was.
    assert body["detail"] == "A worker PIN must be at least 6 digits on this deployment"

    six = await _create_pin_worker(client, owner, role_id, "ind09-six@farm.in", "012345")
    assert six.status_code == 201, six.text
    twelve = await _create_pin_worker(
        client, owner, role_id, "ind09-twelve6@farm.in", "123456789012"
    )
    assert twelve.status_code == 201, twelve.text


async def test_a_worker_without_team_manage_learns_no_pin_length(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_floor(monkeypatch, 12)
    owner = await owner_with_farm(client, email="ind09-perm-owner@farm.in")
    team = json_object((await client.get("/api/team", headers=owner)).json())
    feeder_role = next(
        json_int(json_object(role)["id"])
        for role in team["roles"]
        if json_object(role)["code"] == "FEEDER"
    )
    created = await client.post(
        "/api/team/workers",
        json={
            "email": "ind09-perm-feeder@farm.in",
            "name": "Feeder",
            "role_id": feeder_role,
            "password": WORKER_PW,
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    worker, _user_id = await provisioned_worker_login(
        client, "ind09-perm-feeder@farm.in", WORKER_PW
    )
    refused = await client.post(
        "/api/team/workers",
        json={"email": "ind09-x@farm.in", "role_id": feeder_role, "pin": "1234"},
        headers=worker | {"X-Farm-Id": owner["X-Farm-Id"]},
    )
    assert refused.status_code == 403, refused.text
    body = json_object(refused.json())
    assert "reason" not in body
    assert "params" not in body


async def test_the_tablet_sign_in_never_names_the_pin_length(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A legacy 4-digit PIN set before the floor rose to 12 is refused at
    # sign-in exactly like a wrong PIN: the PIN door is no length oracle.
    owner = await owner_with_farm(client, email="ind09-legacy@farm.in")
    role_id = await _tablet_role(client, owner, "Legacy tablet crew")
    created = await _create_pin_worker(client, owner, role_id, "ind09-legacy-w@farm.in", "4321")
    assert created.status_code == 201, created.text
    membership = json_int(json_object(created.json())["id"])
    farm_id = int(owner["X-Farm-Id"])

    _set_floor(monkeypatch, 12)
    legacy = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership, "pin": "4321"},
    )
    wrong = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership, "pin": "123456789012"},
    )
    assert legacy.status_code == wrong.status_code == 401, (legacy.text, wrong.text)
    assert legacy.json() == wrong.json()
    assert "reason" not in json_object(legacy.json())
    assert "params" not in json_object(legacy.json())


# --- the switched-off roster --------------------------------------------------------


async def test_the_switched_off_roster_answers_before_the_rate_limiter(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="ind09-roster-limit@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_rate_limit_enabled", True)
    monkeypatch.setattr(settings, "worker_roster_enabled", False)

    # Past the per-IP (30) and per-farm (30) roster budgets: a tablet left on
    # a switched-off server keeps reading the same answer, never a 429.
    for _ in range(40):
        disabled = await client.get("/api/auth/worker-roster", params={"farm_id": farm_id})
        assert disabled.status_code == 404, disabled.text
        assert disabled.json() == {
            "detail": "Worker roster is disabled.",
            "code": "FEATURE_DISABLED",
        }
        assert "retry-after" not in disabled.headers

    # Nothing was charged while it was off: the roster opens with a full budget.
    monkeypatch.setattr(settings, "worker_roster_enabled", True)
    opened = await client.get("/api/auth/worker-roster", params={"farm_id": farm_id})
    assert opened.status_code == 200, opened.text
    assert "code" not in json_object(opened.json())


async def test_the_switched_off_roster_reads_the_same_for_every_query(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="ind09-roster-same@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    monkeypatch.setattr(get_settings(), "worker_roster_enabled", False)

    answers: list[tuple[int, object]] = []
    for params in (
        {"farm_id": farm_id},
        {"farm_id": farm_id, "after_membership_id": 5, "limit": 1},
        {"farm_id": 2_147_483_647},
        {"farm_id": farm_id + 99_999},
    ):
        response = await client.get("/api/auth/worker-roster", params=params)
        answers.append((response.status_code, response.json()))
        assert response.headers["cache-control"] == "no-store"
    assert (
        answers == [(404, {"detail": "Worker roster is disabled.", "code": "FEATURE_DISABLED"})] * 4
    )

    # A malformed query is still the validator's 422, as before.
    malformed = await client.get("/api/auth/worker-roster", params={"farm_id": 0})
    assert malformed.status_code == 422, malformed.text
    assert json_object(malformed.json())["code"] == "VALIDATION_ERROR"


async def test_other_switched_off_answers_keep_their_shape(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Screening's 503 split belongs to screening-07: with screening off a
    # Disease check start still answers exactly as it did, with no code.
    owner = await owner_with_farm(client, email="ind09-screening-503@farm.in")
    monkeypatch.setattr(get_settings(), "screening_enabled", False)
    refused = await client.post("/api/screening/batches", headers=owner)
    assert refused.status_code == 503, refused.text
    assert refused.json() == {"detail": "Screening storage is not configured on this deployment"}

    missing_route = await client.get("/api/no-such-route", headers=owner)
    assert missing_route.status_code == 404
    assert "code" not in json_object(missing_route.json())


# --- the published contract ------------------------------------------------------


def test_the_contract_requires_capabilities_with_the_pin_bounds() -> None:
    schema = create_app().openapi()
    components = json_object(json_object(schema["components"])["schemas"])
    permissions = json_object(components["PermissionsOut"])
    assert "capabilities" in permissions["required"]
    assert json_object(permissions["properties"])["capabilities"] == {
        "$ref": "#/components/schemas/DeploymentCapabilitiesOut"
    }
    capabilities = json_object(components["DeploymentCapabilitiesOut"])
    assert sorted(capabilities["required"]) == sorted(
        ["screening", "sms", "worker_roster", "worker_pin_min_length", "worker_pin_max_length"]
    )
    properties = json_object(capabilities["properties"])
    for name in ("worker_pin_min_length", "worker_pin_max_length"):
        field = json_object(properties[name])
        assert (field["type"], field["minimum"], field["maximum"]) == ("integer", 4, 12)
    for name in ("screening", "sms", "worker_roster"):
        assert json_object(properties[name])["type"] == "boolean"


# --- round 2 ------------------------------------------------------------------
#
# What round 1 left out: a production server with every optional feature set
# up (screening included, which no test boots in production), the PIN lengths
# the wire schemas accept agreeing with the lengths the app is told, and a
# tablet the roster's rate limiter has already throttled meeting the switched-
# off roster (it must learn "off", not "too many attempts").


def test_a_production_server_with_every_feature_set_up_reports_each_one() -> None:
    production = settings_from_input(
        Settings,
        PRODUCTION,
        screening_enabled=True,
        s3_bucket="goat-photos",
        s3_access_key_id="access-key",
        s3_secret_access_key="secret-key",
        screening_anthropic_api_key="provider-key",
        notifications_enabled=True,
        notifications_provider="msg91",
        msg91_auth_key="msg91-key",
        worker_roster_enabled=True,
        env_file=None,
    )
    assert deployment_capabilities(production).model_dump() == {
        "screening": True,
        "sms": True,
        "worker_roster": True,
        "worker_pin_min_length": 12,
        "worker_pin_max_length": 12,
    }

    # Each feature reads its own switch: turning one off leaves the others on.
    screening_off = settings_from_input(
        Settings,
        PRODUCTION,
        notifications_enabled=True,
        notifications_provider="msg91",
        msg91_auth_key="msg91-key",
        worker_roster_enabled=True,
        env_file=None,
    )
    assert deployment_capabilities(screening_off).model_dump() == {
        "screening": False,
        "sms": True,
        "worker_roster": True,
        "worker_pin_min_length": 12,
        "worker_pin_max_length": 12,
    }


@pytest.mark.parametrize("floor", range(4, WORKER_PIN_MAX_LENGTH + 1))
def test_every_floor_a_deployment_may_set_is_the_length_the_app_is_told(floor: int) -> None:
    settings = settings_from_input(
        Settings, worker_pin_min_length=floor, worker_roster_enabled=False, env_file=None
    )
    capabilities = deployment_capabilities(settings)
    assert (capabilities.worker_pin_min_length, capabilities.worker_pin_max_length) == (floor, 12)
    # A PIN of exactly the floor and one of exactly the longest length both
    # pass every wire schema that carries a tablet PIN.
    for pin in ("0" * floor, "9" * WORKER_PIN_MAX_LENGTH):
        WorkerCreateIn.model_validate({"email": "w@farm.in", "role_id": 1, "pin": pin})
        WorkerPinResetIn.model_validate({"pin": pin})
        WorkerLoginIn.model_validate({"farm_id": 1, "membership_id": 1, "pin": pin})


def test_no_wire_schema_takes_a_pin_longer_than_the_app_is_told() -> None:
    too_long = "1" * (WORKER_PIN_MAX_LENGTH + 1)
    with pytest.raises(ValidationError):
        WorkerCreateIn.model_validate({"email": "w@farm.in", "role_id": 1, "pin": too_long})
    with pytest.raises(ValidationError):
        WorkerPinResetIn.model_validate({"pin": too_long})
    with pytest.raises(ValidationError):
        WorkerLoginIn.model_validate({"farm_id": 1, "membership_id": 1, "pin": too_long})
    # Nor can a deployment be configured, or the answer be built, outside 4–12.
    for floor in (3, 13):
        with pytest.raises(ValidationError):
            settings_from_input(Settings, worker_pin_min_length=floor, env_file=None)
        with pytest.raises(ValidationError):
            DeploymentCapabilitiesOut(
                screening=False,
                sms=False,
                worker_roster=False,
                worker_pin_min_length=floor,
                worker_pin_max_length=WORKER_PIN_MAX_LENGTH,
            )


async def test_a_throttled_tablet_learns_that_the_roster_is_off(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="ind09-r2-throttled@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_rate_limit_enabled", True)
    monkeypatch.setattr(settings, "worker_roster_enabled", True)

    statuses: list[int] = []
    for _ in range(40):
        read = await client.get("/api/auth/worker-roster", params={"farm_id": farm_id})
        statuses.append(read.status_code)
        if read.status_code == 429:
            break
    assert statuses[-1] == 429, statuses
    assert set(statuses[:-1]) == {200}

    # The server switches tablet sign-in off: the same throttled tablet now
    # reads "off", which no wait fixes, rather than "try again later".
    monkeypatch.setattr(settings, "worker_roster_enabled", False)
    off = await client.get("/api/auth/worker-roster", params={"farm_id": farm_id})
    assert off.status_code == 404, off.text
    assert off.json() == {"detail": "Worker roster is disabled.", "code": "FEATURE_DISABLED"}
    assert "retry-after" not in off.headers
