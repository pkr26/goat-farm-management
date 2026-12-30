"""quarantine-v2 round B, repair 5: the forms' contracts (R81-R83, R88; IR38).

Every changed route answers another farm's ids with 404 and writes nothing, asks
the permission it asked before, and writes once for one key; a result can be
entered wherever its duty, its goat or its batch went; and the new duties stand
in every register that must know them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import (
    AnimalTestResult,
    AnimalTestSample,
    BreedingRecord,
    BreedingRecordAudit,
    HealthEvent,
    Task,
)

from .quarantine_v2_b_helpers import RESULTS, SAMPLES, goat_row, lab, sample_of
from .quarantine_v2_b_world import World
from .test_breeding_extended import worker_headers
from .type_helpers import Headers, JsonObject

REPO = Path(__file__).resolve().parents[2]
TICK_FEVER = "quarantine_tick_fever_treatment"


# ---------------------------------------------------------------------------
# Another farm, another role, the same key twice (R82, R83, R88)
# ---------------------------------------------------------------------------
async def _written(w: World) -> dict[str, int]:
    """How many rows the farm holds of everything these routes write."""
    async with get_sessionmaker()() as db:
        return {
            model.__name__: int(
                (
                    await db.execute(
                        select(func.count()).select_from(model).where(model.farm_id == w.farm_id)
                    )
                ).scalar_one()
            )
            for model in (AnimalTestSample, AnimalTestResult, BreedingRecord, HealthEvent, Task)
        }


async def _in_kid_and_lousy(w: World) -> tuple[int, int, int, int, int]:
    """(doe, her record, the shed's treatment duty, a sample, a dose)."""
    _batch, (doe, mate) = await w.buy(2, "F", 24)
    await w.arrival([goat_row(doe, findings=["LICE", "PALE"]), goat_row(mate)])
    record = await w.seller_says(doe, 60)
    smear = await w.sampled("quarantine_blood_smear", doe, "BLOOD_SMEAR")
    duty = await w.one("quarantine_skin_treatment")
    (dose,) = await w.pour_on(mate)
    return doe, int(record["id"]), duty.id, int(smear["id"]), dose


async def test_another_farms_ids_are_unknown_to_every_changed_route(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-68 (R83): 404 for each, and neither farm holds a new row."""
    w = await World.start(client, monkeypatch)
    doe, record, duty, smear, dose = await _in_kid_and_lousy(w)
    other = await World.start(client, monkeypatch, email="second@farm.example")
    _batch, (theirs, _mate) = await other.buy(2, "F", 24)
    await other.arrival([goat_row(theirs, findings=["LICE"]), goat_row(_mate)])
    their_duty = (await other.one("quarantine_skin_treatment")).id
    before = await _written(w), await _written(other)
    estimate = {
        "gestation_day": 70,
        "seen_on": w.day.isoformat(),
        "vet_name": "Dr Rao",
        "reason": "Felt her kids",
    }
    today = w.day.isoformat()
    calls: list[tuple[str, str, JsonObject | None]] = [
        ("POST", f"/api/breeding/{record}/correct-estimate", estimate),
        (
            "POST",
            f"/api/quarantine/steps/{duty}/leave-out",
            {"animal_ids": [doe], "reason": "Weak"},
        ),
        (
            "POST",
            f"/api/quarantine/steps/{their_duty}/leave-out",
            {"animal_ids": [doe], "reason": "Weak"},
        ),
        ("GET", f"{SAMPLES.rsplit('/', 1)[0]}?task_id={duty}&on={today}", None),
        ("GET", f"{SAMPLES.rsplit('/', 1)[0]}?animal_id={doe}", None),
        ("POST", SAMPLES, {"task_id": duty, "rows": [{"animal_id": doe, "kind": "SERUM"}]}),
        ("POST", RESULTS.format(sample=smear), {"results": [lab("BLOOD_SMEAR", "NEGATIVE")]}),
        ("POST", f"/api/health/events/{dose}/void-preview", {"scope": "event"}),
        (
            "POST",
            f"/api/health/events/{dose}/void",
            {"reason": "Wrong goat", "lift_withdrawal_acknowledged": True, "scope": "event"},
        ),
        (
            "POST",
            "/api/breeding/unrecorded-service",
            {
                "doe_id": doe,
                "estimated_service_date": w.d(-40).isoformat(),
                "confirmed_on": today,
                "confirmed_by": "VET",
            },
        ),
        (
            "POST",
            "/api/breeding",
            {"doe_id": doe, "buck_id": theirs, "breeding_date": today, "already_happened": True},
        ),
    ]
    for method, url, body in calls:
        answer = await client.request(
            method, url, json=body, headers=other.headers | {"Idempotency-Key": f"t-{url[-40:]}"}
        )
        assert answer.status_code == 404, (method, url, answer.status_code, answer.text)
    listed = await client.get(
        f"{SAMPLES.rsplit('/', 1)[0]}", params={"waiting": True}, headers=other.headers
    )
    assert (listed.status_code, listed.json()["samples"]) == (200, [])
    assert (await _written(w), await _written(other)) == before


async def test_the_changed_routes_ask_the_permissions_they_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-68 (R88): the vet and the manager correct an estimate, leave a goat
    out and enter a result; a mover and a buyer do none of them."""
    w = await World.start(client, monkeypatch)
    doe, record, duty, smear, _dose = await _in_kid_and_lousy(w)
    roles: dict[str, Headers] = {
        code: await worker_headers(client, w.headers, code, f"{code.lower()}@farm.example")
        for code in ("MANAGER", "VET", "MOVER", "BUYER")
    }
    today = w.day.isoformat()
    calls: list[tuple[str, JsonObject]] = [
        (
            f"/api/breeding/{record}/correct-estimate",
            {"gestation_day": 62, "seen_on": today, "vet_name": "Dr Rao", "reason": "Seen"},
        ),
        (
            f"/api/quarantine/steps/{duty}/leave-out",
            {"animal_ids": [doe], "reason": "Weak today", "again_on": w.d(3).isoformat()},
        ),
        (RESULTS.format(sample=smear), {"results": [lab("BLOOD_SMEAR", "NEGATIVE")]}),
    ]
    for code in ("MOVER", "BUYER"):
        for url, body in calls:
            refused = await client.post(
                url, json=body, headers=roles[code] | {"Idempotency-Key": f"{code}-{url[-30:]}"}
            )
            assert refused.status_code == 403, (code, url, refused.text)
    for (url, body), code in zip(calls, ("VET", "MANAGER", "VET"), strict=True):
        taken = await client.post(
            url, json=body, headers=roles[code] | {"Idempotency-Key": f"{code}-{url[-30:]}"}
        )
        assert taken.status_code == 200, (code, url, taken.text)


async def test_a_corrected_estimate_sent_twice_is_written_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-68 (R82): one key, one change, one audit row (the app sends one:
    lib/idempotent-request.ts)."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, _mate) = await w.buy(2, "F", 24)
    record = await w.seller_says(doe, 60)
    url = f"/api/breeding/{record['id']}/correct-estimate"
    body = {
        "gestation_day": 80,
        "seen_on": w.day.isoformat(),
        "vet_name": "Dr Rao",
        "reason": "Felt her kids",
    }
    keyed = w.headers | {"Idempotency-Key": "estimate-1"}
    first = await client.post(url, json=body, headers=keyed)
    second = await client.post(url, json=body, headers=keyed)
    assert (first.status_code, second.status_code) == (200, 200), first.text
    assert first.json() == second.json()
    async with get_sessionmaker()() as db:
        changes = (
            await db.execute(
                select(func.count())
                .select_from(BreedingRecordAudit)
                .where(
                    BreedingRecordAudit.farm_id == w.farm_id,
                    BreedingRecordAudit.breeding_record_id == int(record["id"]),
                )
            )
        ).scalar_one()
    assert changes == 1


# ---------------------------------------------------------------------------
# A result can always be entered (R1, IR38)
# ---------------------------------------------------------------------------
async def test_every_sample_at_the_laboratory_is_listed_wherever_its_goat_went(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-70 (R1, T8): the blood of a goat that died since, and of one released
    since, waits in one list, each with her tag, its kind and its day; the
    finished duty opens its samples too. A result entered there takes it off."""
    w = await World.start(client, monkeypatch)
    _batch, (gone, stays) = await w.buy(2, "F", 24)
    w.at(30)
    seen = await w.visit(rbpt={gone: None, stays: None})
    visit = next(
        task
        for task in await w.tasks("quarantine_vet_visit", status="DONE")
        if task.purchase_batch_id == w.batch
    )
    w.at(35)
    await w.dies(gone)

    async def waiting() -> list[tuple[str, str, str]]:
        page = await client.get(
            SAMPLES.rsplit("/", 1)[0], params={"waiting": True}, headers=w.headers
        )
        assert page.status_code == 200, page.text
        return sorted(
            (row["animal_tag"], row["kind"], row["sampled_on"]) for row in page.json()["samples"]
        )

    tags = {goat: (await w.goat(goat)).tag_number for goat in (gone, stays)}
    on = w.d(30).isoformat()
    assert await waiting() == sorted((tag, "SERUM", on) for tag in tags.values())
    form = await w.page(visit.id)
    assert {row["animal_id"] for row in form["samples"]} == {gone, stays}
    await w.results(int(sample_of(seen, gone, "SERUM")["id"]), [lab("RBPT", "NEGATIVE")])
    assert await waiting() == [(tags[stays], "SERUM", on)]


# ---------------------------------------------------------------------------
# Anaplasmosis: one dose is no course (RRm3)
# ---------------------------------------------------------------------------
async def test_the_anaplasma_duty_says_how_many_doses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-101: one long-acting oxytetracycline dose, or one daily for 3 to 5
    days. The record cannot say 'long-acting', so the Done after one dose is
    accepted."""
    w = await World.start(client, monkeypatch)
    _batch, (sick, mate) = await w.buy()
    await w.arrival([goat_row(sick, findings=["PALE"]), goat_row(mate)])
    await w.sampled(
        "quarantine_blood_smear",
        sick,
        "BLOOD_SMEAR",
        lab("BLOOD_SMEAR", "POSITIVE", smear_organism="ANAPLASMA"),
    )
    duty = await w.one(TICK_FEVER)
    assert "one long-acting dose, or one dose daily for 3 to 5 days" in duty.title
    assert (duty.title_args or {})["organism"] == "ANAPLASMA"
    await w.treat(sick, ["oxytetracycline"], product="Terramycin LA", route="IM")
    await w.finish(TICK_FEVER)
    assert await w.asked(TICK_FEVER) == []


# ---------------------------------------------------------------------------
# The registers know the new duties (ECm6, VRm12)
# ---------------------------------------------------------------------------
def _frontend(path: str) -> str:
    return (REPO / "frontend" / "src" / path).read_text(encoding="utf-8")


def _set_of(source: str, name: str) -> set[str]:
    block = re.search(rf"{name}: ReadonlySet<string> = new Set\(\[(.*?)\]\)", source, re.DOTALL)
    assert block is not None, name
    return set(re.findall(r'"([a-z0-9_]+)"', block.group(1)))


async def test_the_new_duties_stand_in_every_register(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-97: the footbath is a step of the batch (its step table, the docs
    table, the frontend's batch keys) and holds the release; the kid's scours
    visit is the vet's own duty for a goat, opens her on the batch page and
    holds nothing."""
    from app.models.helpers import QUARANTINE_STEP_BY_KEY

    assert QUARANTINE_STEP_BY_KEY["quarantine_footbath"].category == "QUARANTINE"
    assert "quarantine_kid_scours_vet" not in QUARANTINE_STEP_BY_KEY
    batch_keys = _set_of(_frontend("lib/task-title.ts"), "BATCH_DUTY_KEYS")
    assert "quarantine_footbath" in batch_keys
    assert "quarantine_kid_scours_vet" not in batch_keys
    docs = (REPO / "docs" / "domain.md").read_text(encoding="utf-8")
    assert "`quarantine_footbath`" in docs
    w = await World.start(client, monkeypatch)
    _batch, (kid, mate) = await w.buy(2, "F", 3)
    rows = [
        goat_row(kid, weight_kg="8", weight_confirmed=True, hold_signs=["DIARRHOEA"]),
        goat_row(mate, weight_kg="8", weight_confirmed=True),
    ]
    await w.arrival(rows, footbath_done=False)
    scours = next(
        task for task in await w.tasks("quarantine_kid_scours_vet") if task.animal_id == kid
    )
    assert (scours.category, scours.purchase_batch_id) == ("HEALTH_CHECK", None)
    board = (await client.get("/api/tasks", headers=w.headers)).json()
    shown = next(
        row
        for row in (*board["overdue"], *board["today"], *board["upcoming"])
        if row["id"] == scours.id
    )
    assert (
        shown["treatment_record_url"]
        == f"/health/quarantine/{w.batch}?task_id={scours.id}&goat={kid}"
    )
    footbath = await w.one("quarantine_footbath")
    w.at(45)
    async with get_sessionmaker()() as db:
        for task in (
            await db.execute(
                select(Task).where(
                    Task.purchase_batch_id == w.batch,
                    Task.status == "PENDING",
                    Task.category != "BUCKET_MOVE",
                    Task.id != footbath.id,
                )
            )
        ).scalars():
            task.status, task.completed_at = "DONE", task.created_at
        await db.commit()
    held = await w.release()
    assert held.status_code == 409, held.text
    done = await w.done(footbath.id)
    assert done.status_code == 200, done.text
    released = await w.release()
    assert released.status_code == 200, released.text
    assert [task.id for task in await w.tasks("quarantine_kid_scours_vet")] == [scours.id]


# ---------------------------------------------------------------------------
# The app says and sends what the server says and takes (P5-69; R10, T12)
# ---------------------------------------------------------------------------
def _skips_apart(never: set[str], owner: set[str]) -> list[str]:
    """Where the client's skip table and the server's skip_rule differ, over
    every duty the quarantine books."""
    from app.models.helpers import QUARANTINE_STEP_BY_KEY
    from app.services.quarantine_wants import OWNED_KEYS
    from app.services.tasks import SkipRule, skip_rule
    from app.services.test_results import HERD_TEST_SAMPLE_KEY, RESAMPLE_KEY

    # Its sample's tests decide these two, on both sides (DISEASE_TESTS below).
    by_test = {HERD_TEST_SAMPLE_KEY, RESAMPLE_KEY}
    keys = (set(QUARANTINE_STEP_BY_KEY) | set(OWNED_KEYS) | never | owner) - by_test
    apart = []
    for key in sorted(keys):
        said = "NEVER" if key in never else "OWNER" if key in owner else SkipRule.ANYONE.value
        if skip_rule(key, {})[0].value != said:
            apart.append(f"{key}: client {said}")
    return apart


def test_the_app_offers_exactly_the_skips_the_server_takes() -> None:
    from app.services.test_results import BRUCELLOSIS_TESTS, JOHNES_TESTS

    source = _frontend("lib/task-action-access.ts")
    never, owner = _set_of(source, "NEVER_SKIP_KEYS"), _set_of(source, "OWNER_SKIP_KEYS")
    assert len(never) > 20
    assert len(owner) > 20
    assert _skips_apart(never, owner) == []
    tests = re.search(r"DISEASE_TESTS: ReadonlySet<string> = new Set\(\[(.*?)\]\)", source, re.S)
    assert tests is not None
    assert set(re.findall(r'"([A-Z_]+)"', tests.group(1))) == BRUCELLOSIS_TESTS | JOHNES_TESTS
    # A planted difference is caught.
    moved = "quarantine_brucellosis_rbpt"
    assert _skips_apart(never - {moved}, owner | {moved}) == [f"{moved}: client OWNER"]


def test_every_reason_for_a_herd_goats_sample_has_its_words_in_the_app() -> None:
    """R81: a reason the app does not know would show the English title."""
    from app.services.quarantine_duties import SAMPLE_REASONS

    source = _frontend("lib/task-title.ts")
    block = re.search(r"const ASK_REASON_KEYS.*?= \{(.*?)\n\};", source, re.S)
    assert block is not None
    assert set(re.findall(r"^\s+([A-Z_]+):", block.group(1), re.M)) == set(SAMPLE_REASONS)


def test_every_reason_a_goat_is_not_listed_has_its_words_in_the_app() -> None:
    """R81: a goat a step leaves out, without saying why, reads as forgotten.
    A dose she already had has its own line."""
    from app.services.quarantine_steps import NOT_LISTED_REASONS

    source = _frontend("app/(app)/health/page.tsx")
    block = re.search(r"function notListedText\(.*?\n\}\n", source, re.S)
    assert block is not None
    said = set(re.findall(r'case "([A-Z_]+)":', block.group(0)))
    assert said == set(NOT_LISTED_REASONS) - {"ALREADY_DOSED"}


# A goat left out alone: every screen posts the list (animal_ids) since repair 5.
_NOT_SENT = {("LeaveOutIn", "animal_id")}


def _unsent_fields(spec: JsonObject, sources: dict[str, str]) -> list[str]:
    """The quarantine's write routes no screen calls, and the request fields no
    calling screen writes."""
    schemas = spec["components"]["schemas"]

    def models(node: object, found: set[str]) -> set[str]:
        if isinstance(node, dict):
            name = str(node.get("$ref", "")).rpartition("/")[2]
            if name and name not in found:
                found.add(name)
                models(schemas[name], found)
            for child in node.values():
                models(child, found)
        elif isinstance(node, list):
            for child in node:
                models(child, found)
        return found

    unsent: list[str] = []
    for path, methods in spec["paths"].items():
        if not (
            path.startswith(("/api/quarantine", "/api/health/test-results"))
            or path.endswith("/correct-estimate")
        ):
            continue
        for method, operation in methods.items():
            if method not in ("post", "put", "patch", "delete"):
                continue
            words = [word for word in operation["operationId"].split("_") if word]
            hook = "use" + "".join(word[:1].upper() + word[1:] for word in words)
            screens = "\n".join(text for text in sources.values() if f"{hook}(" in text)
            if not screens:
                unsent.append(f"{method} {path}: no screen")
                continue
            for name in sorted(models(operation.get("requestBody"), set())):
                for field in schemas[name].get("properties", {}):
                    # Written as a key, a shorthand key or an assignment.
                    written = rf"(?<![\w.]){field}\s*:|\.{field}\s*=(?!=)|[{{,]\s*{field}\s*[,}}]"
                    if (name, field) not in _NOT_SENT and not re.search(written, screens):
                        unsent.append(f"{path}: {name}.{field}")
    return unsent


def test_a_screen_sends_every_field_the_quarantine_routes_take() -> None:
    root = REPO / "frontend" / "src"
    sources = {
        str(path): path.read_text(encoding="utf-8")
        for path in root.rglob("*.tsx")
        if ".test." not in path.name and "generated" not in path.parts
    }
    spec = json.loads((REPO / "shared" / "openapi.json").read_text(encoding="utf-8"))
    assert _unsent_fields(spec, sources) == []
    # A planted field, and a planted route, are caught.
    spec["components"]["schemas"]["FindingClearIn"]["properties"]["planted_field"] = {}
    spec["paths"]["/api/quarantine/planted"] = {"post": {"operationId": "planted_route"}}
    assert _unsent_fields(spec, sources) == [
        "/api/quarantine/findings/{finding_id}/clear: FindingClearIn.planted_field",
        "post /api/quarantine/planted: no screen",
    ]
