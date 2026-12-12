"""Notification delivery providers.

One seam, two implementations today: a console/log provider (dev and the
default when notifications are enabled without MSG91 outside production) and
an MSG91 SMS adapter. Adapters translate transport only — dedupe, caps and
quiet hours live in ``service.py`` so every provider shares them.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Protocol

import httpx

from ...core.config import Settings, _has_nonblank_secret

logger = logging.getLogger(__name__)

MSG91_SEND_URL = "https://control.msg91.com/api/v5/flow/"
MSG91_TIMEOUT_SECONDS = 10.0

_PHONE_LIKE_DIGITS = re.compile(r"\+?\d{10,}")


def redact_phone_numbers(text: str) -> str:
    """Strip phone-shaped digit runs from provider error text before storage.

    MSG91 error payloads can echo the recipient's mobile number; the log only
    needs enough of the message for diagnosis. Short ids and codes survive."""
    return _PHONE_LIKE_DIGITS.sub("<redacted>", text)


@dataclass(frozen=True)
class DeliveryResult:
    """One attempted delivery. ``message_id`` present exactly on success."""

    ok: bool
    message_id: str | None = None
    error: str | None = None


class NotificationDeliveryError(Exception):
    """A failed attempt; retry only when no request could have been accepted."""

    def __init__(self, message: str, *, safe_to_retry: bool = False) -> None:
        super().__init__(message)
        self.safe_to_retry = safe_to_retry


class NotificationProvider(Protocol):
    name: str

    async def send_sms(self, phone: str, message: str) -> DeliveryResult: ...


class ConsoleNotificationProvider:
    """Logs instead of sending — the dev default and the test double."""

    name = "console"

    async def send_sms(self, phone: str, message: str) -> DeliveryResult:
        # Dev sink: the message text is the point of the console provider, but the recipient's
        # number is PII and stays redacted even here.
        logger.info("notification (console) to=%s text=%r", redact_phone_numbers(phone), message)
        return DeliveryResult(ok=True, message_id="console")


class Msg91Provider:
    """MSG91 SMS over its flow API. One template-free text per send.

    ``template_id`` (optional) selects a registered DLT template instead of
    the template-free ``dlt_manual`` route.
    """

    name = "msg91"

    def __init__(
        self,
        auth_key: str,
        sender_id: str,
        template_id: str | None = None,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._auth_key = auth_key
        self._sender_id = sender_id
        self._template_id = template_id
        self._client = client or httpx.AsyncClient(timeout=MSG91_TIMEOUT_SECONDS)
        # aclose() below must never close a caller-owned client (tests share
        # one transport across providers).
        self._owns_client = client is None

    async def aclose(self) -> None:
        """Close the owned httpx transport (notifications loop shutdown)."""
        if self._owns_client:
            await self._client.aclose()

    async def send_sms(self, phone: str, message: str) -> DeliveryResult:
        body: dict[str, object] = {
            "sender": self._sender_id,
            "route": "dlt_manual",
            "recipients": [{"mobiles": phone, "MESSAGE": message}],
        }
        if self._template_id:
            body["template_id"] = self._template_id
        try:
            response = await self._client.post(
                MSG91_SEND_URL,
                headers={"authkey": self._auth_key},
                json=body,
            )
            response.raise_for_status()
            payload = response.json()
            # MSG91 answers {"type": "success", "message": "..."} on accept.
            if str(payload.get("type", "")).lower() != "success":
                return DeliveryResult(ok=False, error=str(payload)[:500])
            return DeliveryResult(ok=True, message_id=str(payload.get("message", ""))[:64])
        except httpx.HTTPError as exc:
            raise NotificationDeliveryError(
                str(exc),
                safe_to_retry=isinstance(
                    exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
                ),
            ) from exc


def sms_alerts_configured(settings: Settings) -> bool:
    """Whether this deployment sends the owner's SMS alert classes (ui-bug-09).

    Notifications must be on and their provider buildable: msg91 needs its auth
    key (build_notification_provider below refuses it otherwise, so nothing
    would ever send), while the console provider is development's stand-in and
    always builds. Production's settings validator already refuses
    notifications without msg91 and its key, so there this is the flag itself.
    The app shows the Team page's phone, alert-class and verified controls
    only when this is true.
    """
    if not settings.notifications_enabled:
        return False
    if settings.notifications_provider == "msg91":
        return _has_nonblank_secret(settings.msg91_auth_key)
    return True


def build_notification_provider(settings: Settings) -> NotificationProvider:
    if settings.notifications_provider == "msg91":
        auth_key = settings.msg91_auth_key
        if not _has_nonblank_secret(auth_key):
            raise ValueError("notifications_provider=msg91 requires GOATFARM_MSG91_AUTH_KEY")
        return Msg91Provider(
            auth_key.get_secret_value() if auth_key is not None else "",
            settings.msg91_sender_id,
            settings.msg91_template_id,
        )
    return ConsoleNotificationProvider()
