"""The quarantine shed's dips with their tick counts, for the repair-7 tests of
quarantine-v2 round B: everything goes through the routes the pages use.

``dip`` records the shed's (or a batch's) treatment on the health form: it counts
the ticks when the form asks and confirms the cautions the check marks. A dose
within 14 days of one that counts is refused there, so a test that dips what a duty
asks proves the duty kept the gap.
``recheck`` counts them again 5 to 7 days later; ``board`` is what the duties page
asks today; ``form`` what the duty's own record form lists.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from app.models import Task

from .medicine_register_helpers import register_product
from .quarantine_v2_b_world import SKIN_KEYS, World
from .quarantine_v2_helpers import listed_on
from .type_helpers import JsonObject

EVENTS = "/api/health/events"
CHECKS = "/api/health/tick-checks"
RETREAT = "tick_retreat"
DIP_KEYS = (*SKIN_KEYS, RETREAT)

_POUR_ONS: dict[str, tuple[str, float]] = {
    "deltamethrin": ("Deltamethrin 1.25% pour-on", 12.5),
    "amitraz": ("Amitraz 12.5% EC", 125),
    "fipronil": ("Fipronil 1% pour-on", 10),
    "diazinon": ("Diazinon 20% EC", 200),
    "phoxim": ("Phoxim 50% EC", 500),
    "malathion": ("Malathion 50% EC", 500),
}


class Shed:
    """A world whose shed is dipped and counted."""

    def __init__(self, world: World) -> None:
        self.w = world
        self._products: dict[str, int] = {}

    async def product(self, drug: str) -> int:
        if drug not in self._products:
            name, strength = _POUR_ONS[drug]
            made = await register_product(
                self.w.client,
                self.w.headers,
                name,
                ingredients=[(drug, strength)],
                route="TOPICAL",
            )
            self._products[drug] = int(made["id"])
        return self._products[drug]

    async def medicine_check(
        self, goats: Sequence[int], drug: str, *, scope: JsonObject | None = None
    ) -> JsonObject:
        answer = await self.w.client.post(
            f"{EVENTS}/medicine-check",
            json={
                **(scope or {"scope": "bucket", "bucket": "QUARANTINE"}),
                "type": "TREATMENT",
                "date": self.w.day.isoformat(),
                "product_ids": [await self.product(drug)],
                "animal_ids": list(goats),
            },
            headers=self.w.headers,
        )
        assert answer.status_code == 200, answer.text
        found: JsonObject = answer.json()
        return found

    async def dip(
        self,
        goats: Sequence[int],
        drug: str = "deltamethrin",
        *,
        ticks: int | None = 30,
        answer: str | None = None,
        batch: int | None = None,
        on: date | None = None,
        early: bool = False,
    ) -> int:
        """The record's entry id. ``ticks``: counted on each of up to five goats
        before the dip (None: not counted); ``answer``: another answer to the
        form's question ('TEST_DIP'); ``early``: given again within 14 days on a
        person's word."""
        scope: JsonObject = (
            {"scope": "batch", "purchase_batch_id": batch}
            if batch is not None
            else {"scope": "bucket", "bucket": "QUARANTINE"}
        )
        check = await self.medicine_check(goats, drug, scope=scope)
        body: JsonObject = {
            **scope,
            "type": "TREATMENT",
            "date": (on or self.w.day).isoformat(),
            "product_ids": [await self.product(drug)],
            "expected_animal_ids": list(goats),
        }
        ask = check["tick_check"] or {}
        if ask.get("asked"):
            can = [goat for goat in ask["eligible_animal_ids"] if goat in goats]
            counted = can[: int(ask["count_goats"])]
            if answer is not None:
                body["tick_check"] = {"answer": answer}
            elif ticks is None or not counted:
                body["tick_check"] = {"answer": "NOT_COUNTED"}
            else:
                marked = [{"animal_id": goat, "ticks": ticks} for goat in counted]
                body["tick_check"] = {"answer": "COUNTED", "marked": marked}
        asked = [
            {"kind": item["kind"], "animal_id": item["animal_id"]}
            for item in check["cautions"]
            if item["requires_ack"]
        ]
        if asked:
            body["medicine_cautions_acknowledged"] = asked
        if early:
            body["recent_dose_acknowledged"] = True
        given = await self.w.client.post(EVENTS, json=body, headers=self.w.headers)
        assert given.status_code == 201, given.text
        return int(given.json()[0]["id"])

    async def checks(self) -> list[JsonObject]:
        """The farm's tick checks, the first made first."""
        shown = await self.w.client.get(CHECKS, headers=self.w.headers)
        assert shown.status_code == 200, shown.text
        rows: list[JsonObject] = shown.json()["checks"]
        return sorted(rows, key=lambda row: int(row["id"]))

    async def recheck(
        self, treated: int, *, ticks: int = 28, counted: int | None = None
    ) -> JsonObject:
        """The ticks counted again on the goats of farm day ``treated``'s dip
        (``counted``: the farm day of the count, typed today)."""
        day = self.w.d(treated).isoformat()
        (check,) = [
            row
            for row in await self.checks()
            if row["treated_on"] == day and row["result"] is None and not row["voided"]
        ]
        shown = await self.w.client.get(f"{CHECKS}/{check['id']}", headers=self.w.headers)
        goats = [
            {"animal_id": row["animal_id"], "ticks": ticks}
            for row in shown.json()["goats"]
            if row["status"] == "ACTIVE"
        ]
        body: JsonObject = {"goats": goats, "failure_confirmed": True, "application_ok": True}
        if counted is not None:
            body["counted_on"] = self.w.d(counted).isoformat()
        saved = await self.w.client.post(
            f"{CHECKS}/{check['id']}/recheck", json=body, headers=self.w.headers
        )
        assert saved.status_code == 200, saved.text
        found: JsonObject = saved.json()
        return found

    async def void_recheck(self, check: JsonObject, *, worked: bool) -> JsonObject:
        """The owner voids a wrong recount (``worked``: the right one, no tick
        alive, is typed at once)."""
        body: JsonObject = {"reason": "Counted on the wrong goats"}
        if worked:
            goats = [{"animal_id": row["animal_id"], "ticks": 0} for row in check["goats"]]
            body["replacement"] = {"goats": goats}
        saved = await self.w.client.post(
            f"{CHECKS}/{check['id']}/recheck/void", json=body, headers=self.w.headers
        )
        assert saved.status_code == 200, saved.text
        found: JsonObject = saved.json()
        return found

    async def board(self, *views: str) -> list[JsonObject]:
        """The skin and tick duties the duties page shows (overdue or due today,
        unless other views are named)."""
        rows: list[JsonObject] = []
        for view in views or ("overdue", "today"):
            shown = await self.w.client.get(
                "/api/tasks", params={"view": view, "active_limit": 200}, headers=self.w.headers
            )
            assert shown.status_code == 200, shown.text
            rows += [row for row in shown.json()[view] if row["title_key"] in DIP_KEYS]
        return rows

    async def form(self, duty_id: int, bucket: str = "QUARANTINE") -> JsonObject:
        """The record form behind a duty's link."""
        shown = await self.w.client.post(
            f"{EVENTS}/preview",
            json={"scope": "bucket", "bucket": bucket, "treats_task_id": duty_id},
            headers=self.w.headers,
        )
        assert shown.status_code == 200, shown.text
        found: JsonObject = shown.json()
        return found


def asks(duty: Task) -> list[int]:
    """The goats a duty still asks for: named, not left out, not treated on it."""
    args = duty.title_args or {}
    out = {row["animal_id"] for row in args.get("left_out") or [] if not row.get("again_on")}
    return [goat for goat in listed_on(duty) if goat not in out | set(args.get("treated_ids", []))]


async def asked(w: World) -> list[tuple[str, int | None, list[int]]]:
    """Every open skin duty: (key, farm day due, the goats it still asks for)."""
    return [
        (str(duty.title_key), w.n(duty.due_date), asks(duty)) for duty in await w.tasks(*SKIN_KEYS)
    ]


__all__ = ["DIP_KEYS", "RETREAT", "Shed", "asked", "asks"]
