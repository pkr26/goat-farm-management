"""ui-bug-09: the server's switched-off features and tablet PIN length reach the app.

The deployment flags ``screening_enabled``, ``notifications_enabled`` (with its
provider) and ``worker_roster_enabled`` and the PIN floor ``worker_pin_min_length``
(12 in production) never left the server, so the app offered Photo screening, SMS
alerts and tablet setup on a server that had them off, and its Team forms accepted
PINs the server then refused. ``GET /api/auth/permissions`` now carries
``capabilities``; the switched-off roster answers 404 with ``code: FEATURE_DISABLED``;
and a PIN under the deployment's floor keeps its English detail and adds
``reason: PIN_LENGTH`` with ``params: {min, max}``.
"""

from collections.abc import Iterator
from itertools import product
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.ratelimit import auth_limiter

from .conftest import owner_with_farm
from .settings_helpers import settings_from_input

# The same production overrides the PIN-floor validator test uses
# (test_worker_pin_auth._PROD_OVERRIDES): the smallest settings production boots with.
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

# notifications_enabled, provider, MSG91 key -> whether SMS can be sent.
SMS_SETUPS: dict[str, tuple[bool, str, str | None, bool]] = {
    "notifications-off": (False, "console", None, False),
    "notifications-off-msg91-keyed": (False, "msg91", "msg91-key", False),
    # Development's provider: it logs each message instead of sending it.
    "console": (True, "console", None, True),
    "msg91-keyed": (True, "msg91", "msg91-key", True),
    # build_notification_provider cannot build msg91 without its key.
    "msg91-no-key": (True, "msg91", None, False),
    "msg91-blank-key": (True, "msg91", "   ", False),
}

COMBINATIONS = [
    pytest.param(screening, sms, roster, id=f"screening-{screening}-{sms}-roster-{roster}")
    for screening, sms, roster in product((False, True), SMS_SETUPS, (False, True))
]


@pytest.fixture(autouse=True)
def _clear_limiters() -> Iterator[None]:
    from app.api.auth import worker_roster_farm_limiter

    auth_limiter.clear()
    worker_roster_farm_limiter.clear()
    yield
    auth_limiter.clear()
    worker_roster_farm_limiter.clear()


def _apply(
    monkeypatch: pytest.MonkeyPatch,
    *,
    screening: bool,
    sms: str,
    roster: bool,
    pin_min: int = 4,
) -> bool:
    """Set the live settings to one flag combination; returns the expected sms."""
    enabled, provider, key, expected_sms = SMS_SETUPS[sms]
    settings = get_settings()
    monkeypatch.setattr(settings, "screening_enabled", screening)
    monkeypatch.setattr(settings, "notifications_enabled", enabled)
    monkeypatch.setattr(settings, "notifications_provider", provider)
    monkeypatch.setattr(settings, "msg91_auth_key", None if key is None else SecretStr(key))
    monkeypatch.setattr(settings, "worker_roster_enabled", roster)
    monkeypatch.setattr(settings, "worker_pin_min_length", pin_min)
    return expected_sms


async def _permissions(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    response = await client.get("/api/auth/permissions", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _pin_worker(
    client: httpx.AsyncClient, owner: dict[str, str], email: str, pin: str
) -> int:
    role = await client.post(
        "/api/team/roles",
        json={"name": f"Tablet {email}", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={"name": "Tablet worker", "email": email, "role_id": role.json()["id"], "pin": pin},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    return int(created.json()["id"])


@pytest.mark.parametrize(("screening", "sms", "roster"), COMBINATIONS)
async def test_permissions_carry_the_capabilities_of_every_flag_combination(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    screening: bool,
    sms: str,
    roster: bool,
) -> None:
    expected_sms = _apply(monkeypatch, screening=screening, sms=sms, roster=roster)
    owner = await owner_with_farm(client, email="caps-owner@farm.in")
    body = await _permissions(client, owner)
    assert body["capabilities"] == {
        "screening": screening,
        "sms": expected_sms,
        "worker_roster": roster,
        "worker_pin_min_length": 4,
        "worker_pin_max_length": 12,
    }
    # The permission set itself is unchanged.
    assert body["is_owner"] is True
    assert body["permissions"] == sorted(body["permissions"])


@pytest.mark.parametrize("pin_min", [4, 6, 12])
async def test_permissions_report_the_deployment_pin_floor(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, pin_min: int
) -> None:
    _apply(monkeypatch, screening=False, sms="notifications-off", roster=True, pin_min=pin_min)
    owner = await owner_with_farm(client, email=f"caps-pin-{pin_min}@farm.in")
    capabilities = (await _permissions(client, owner))["capabilities"]
    assert capabilities["worker_pin_min_length"] == pin_min
    assert capabilities["worker_pin_max_length"] == 12


def test_production_reports_the_twelve_digit_floor() -> None:
    from app.api.auth import deployment_capabilities

    # Unset, the production floor tightens to 12 on its own (config validator).
    # (The suite's conftest switches the roster on through the environment.)
    production = settings_from_input(Settings, PRODUCTION, worker_roster_enabled=False)
    capabilities = deployment_capabilities(production)
    assert capabilities.worker_pin_min_length == 12
    assert capabilities.worker_pin_max_length == 12
    # Screening and SMS are off unless configured; the roster follows its flag.
    assert capabilities.screening is False
    assert capabilities.sms is False
    assert capabilities.worker_roster is False
    # Production with SMS on must name msg91 and its key, and then reports SMS on.
    with_sms = settings_from_input(
        Settings,
        PRODUCTION,
        notifications_enabled=True,
        notifications_provider="msg91",
        msg91_auth_key="msg91-key",
        worker_roster_enabled=True,
    )
    capabilities = deployment_capabilities(with_sms)
    assert capabilities.sms is True
    assert capabilities.worker_roster is True
    assert capabilities.worker_pin_min_length == 12


async def test_permissions_report_production_min_twelve_end_to_end(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    production = settings_from_input(Settings, PRODUCTION)
    monkeypatch.setattr(get_settings(), "worker_pin_min_length", production.worker_pin_min_length)
    owner = await owner_with_farm(client, email="caps-production@farm.in")
    capabilities = (await _permissions(client, owner))["capabilities"]
    assert capabilities["worker_pin_min_length"] == 12
    assert capabilities["worker_pin_max_length"] == 12


async def test_a_tablet_pin_session_reads_the_same_capabilities(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _apply(monkeypatch, screening=True, sms="console", roster=True)
    owner = await owner_with_farm(client, email="caps-tablet-owner@farm.in")
    membership = await _pin_worker(client, owner, "caps-tablet-worker@farm.in", "4321")
    login = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": int(owner["X-Farm-Id"]), "membership_id": membership, "pin": "4321"},
    )
    assert login.status_code == 200, login.text
    tablet = {
        "Authorization": f"Bearer {login.json()['access_token']}",
        "X-Farm-Id": owner["X-Farm-Id"],
    }
    body = await _permissions(client, tablet)
    assert body["is_owner"] is False
    assert body["capabilities"] == {
        "screening": True,
        "sms": True,
        "worker_roster": True,
        "worker_pin_min_length": 4,
        "worker_pin_max_length": 12,
    }


async def test_the_switched_off_roster_answers_feature_disabled(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="caps-roster-owner@farm.in")
    await _pin_worker(client, owner, "caps-roster-worker@farm.in", "4321")
    farm_id = int(owner["X-Farm-Id"])
    enabled = await client.get("/api/auth/worker-roster", params={"farm_id": farm_id})
    assert enabled.status_code == 200, enabled.text
    assert "code" not in enabled.json()

    monkeypatch.setattr(get_settings(), "worker_roster_enabled", False)
    for probe in (farm_id, farm_id + 12345):
        disabled = await client.get("/api/auth/worker-roster", params={"farm_id": probe})
        assert disabled.status_code == 404, disabled.text
        # The English detail old clients read is unchanged; the code is new.
        assert disabled.json() == {
            "detail": "Worker roster is disabled.",
            "code": "FEATURE_DISABLED",
        }


async def test_an_ordinary_not_found_carries_no_feature_code(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="caps-404-owner@farm.in")
    missing = await client.get("/api/animals/987654", headers=owner)
    assert missing.status_code == 404, missing.text
    assert "code" not in missing.json()


@pytest.fixture
def six_digit_pin_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    current = get_settings()
    validated = settings_from_input(Settings, current.model_dump(), worker_pin_min_length=6)
    monkeypatch.setattr(current, "worker_pin_min_length", validated.worker_pin_min_length)


async def test_a_short_new_pin_names_the_deployment_range(
    client: httpx.AsyncClient, six_digit_pin_floor: None
) -> None:
    owner = await owner_with_farm(client, email="caps-short-create@farm.in")
    role = await client.post(
        "/api/team/roles",
        json={"name": "Tablet reader", "permissions": ["tasks.view"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    denied = await client.post(
        "/api/team/workers",
        json={
            "name": "Short PIN",
            "email": "caps-short-create-worker@farm.in",
            "role_id": role.json()["id"],
            "pin": "01234",
        },
        headers=owner,
    )
    assert denied.status_code == 400, denied.text
    assert denied.json() == {
        "detail": "A worker PIN must be at least 6 digits on this deployment",
        "reason": "PIN_LENGTH",
        "params": {"min": 6, "max": 12},
    }


async def test_a_short_reset_pin_names_the_deployment_range(
    client: httpx.AsyncClient, six_digit_pin_floor: None
) -> None:
    owner = await owner_with_farm(client, email="caps-short-reset@farm.in")
    membership = await _pin_worker(client, owner, "caps-short-reset-worker@farm.in", "012345")
    denied = await client.post(
        f"/api/team/workers/{membership}/reset-pin", json={"pin": "0123"}, headers=owner
    )
    assert denied.status_code == 400, denied.text
    assert denied.json() == {
        "detail": "A worker PIN must be at least 6 digits on this deployment",
        "reason": "PIN_LENGTH",
        "params": {"min": 6, "max": 12},
    }
