"""security-06 independent verification (be-animals-4, be-platform-7,
x-tenancy-livestock-1).

The exit narrative (``AnimalOut.status_notes``) is the free text typed with a
sale, death or cull, plus the server's advisories. security-06 shows it only
with the permission for the exit it describes: health.view for a death,
finance.view for a sale, both for a cull, and health.view for anything else.
These cases aim at what the implementer's own tests leave out:

- the audit's probe end to end with its own sentences, on every register view
  (profile, all statuses, each status filter, a search, one row per page) and
  on the refusals a Mover can provoke, scanning the whole response body so no
  other field carries the story either;
- custom roles through the API for the combinations that matter, with the
  narrative never shown where the structured facts it restates are hidden,
  and a note left on an ACTIVE animal (legacy data) failing closed;
- a server advisory with no typed note, and a typed note joined to one;
- a Telugu narrative returned byte-exact to the readers allowed it;
- the tablet: a PIN session reads the same masks as a password session;
- the author of an exit (custom roles) gets the status response and its
  Idempotency-Key replay masked by the author's own permissions;
- a role edited after the fact takes effect on the next read;
- a purchase batch read without animals.view and a dam's kid list carry no
  narrative field at all, and the ledger row a cull books does not repeat the
  cull's clinical reason to a finance-only reader;
- another farm's owner never reaches the narrative;
- the field classification also covers serialized (computed) fields and the
  published OpenAPI schema of AnimalOut.

Every status change carries an explicit date so a run across midnight cannot
make a death report predate the server's default status date.
"""

from __future__ import annotations

from datetime import timedelta

import httpx
from pydantic import BaseModel, computed_field
from sqlalchemy import update

from app.api._shared import animal_out
from app.db import get_sessionmaker
from app.main import create_app
from app.models import Animal
from app.permissions import ALL_PERMISSIONS
from app.schemas.animals import AnimalOut
from app.utils import today

from .conftest import login, owner_with_farm, provisioned_worker_login
from .test_animal_field_classification import MASKED, OPERATIONAL, REFERENCE_DATE, held_doe
from .test_animals_extended import WORKER_PW, iso, make_animal, mark_status, worker_headers
from .test_e2e_lifecycle_audit import record_kidding
from .test_kidding_gaps import _confirmed_pregnancy
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def role_worker(
    client: httpx.AsyncClient,
    owner: Headers,
    *,
    name: str,
    email: str,
    permissions: list[str],
) -> tuple[Headers, int, int]:
    """A password worker on a new custom role -> (farm headers, role id, revision)."""
    role = await client.post(
        "/api/team/roles", json={"name": name, "permissions": permissions}, headers=owner
    )
    assert role.status_code == 201, role.text
    role_body = json_object(role.json())
    worker = await client.post(
        "/api/team/workers",
        json={"name": name, "email": email, "password": WORKER_PW, "role_id": role_body["id"]},
        headers=owner,
    )
    assert worker.status_code == 201, worker.text
    headers, _user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return (
        headers | {"X-Farm-Id": owner["X-Farm-Id"]},
        json_int(role_body["id"]),
        json_int(role_body["revision"]),
    )


async def custom_reader(
    client: httpx.AsyncClient, owner: Headers, *, name: str, email: str, permissions: list[str]
) -> Headers:
    headers, _role_id, _revision = await role_worker(
        client, owner, name=name, email=email, permissions=permissions
    )
    return headers


async def pin_reader(
    client: httpx.AsyncClient, owner: Headers, *, email: str, permissions: list[str], pin: str
) -> Headers:
    """A PIN-only tablet worker on a new custom role, signed in on the tablet."""
    role = await client.post(
        "/api/team/roles",
        json={"name": f"Tablet {email}", "permissions": permissions},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Tablet worker",
            "email": email,
            "role_id": json_object(role.json())["id"],
            "pin": pin,
        },
        headers={**owner, "Idempotency-Key": f"s06-create-{email}"},
    )
    assert created.status_code == 201, created.text
    membership_id = json_int(json_object(created.json())["id"])
    farm_id = int(owner["X-Farm-Id"])
    signed_in = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": pin},
    )
    assert signed_in.status_code == 200, signed_in.text
    token = json_object(signed_in.json())["access_token"]
    return {"Authorization": f"Bearer {token}", "X-Farm-Id": str(farm_id)}


async def profile_response(
    client: httpx.AsyncClient, headers: Headers, animal_id: int
) -> httpx.Response:
    response = await client.get(f"/api/animals/{animal_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response


async def profile_animal(client: httpx.AsyncClient, headers: Headers, animal_id: int) -> JsonObject:
    response = await profile_response(client, headers, animal_id)
    return json_object(json_object(response.json())["animal"])


async def register_response(
    client: httpx.AsyncClient, headers: Headers, **params: str
) -> httpx.Response:
    response = await client.get("/api/animals", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response


async def register_rows(
    client: httpx.AsyncClient, headers: Headers, **params: str
) -> dict[int, JsonObject]:
    response = await register_response(client, headers, **params)
    return {
        json_int(row["id"]): row for row in json_objects(json_object(response.json())["animals"])
    }


def assert_untold(text: str, telltales: tuple[str, ...], context: object) -> None:
    """No word of a withheld story appears anywhere in a response body."""
    leaked = [word for word in telltales if word in text]
    assert not leaked, (context, leaked)


async def record_exit(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    status: str,
    *,
    notes: str | None,
    **facts: object,
) -> httpx.Response:
    on = iso(today())
    body: dict[str, object] = {"date": on, **facts}
    if notes is not None:
        body["notes"] = notes
    if status == "DEAD":
        body.setdefault("mortality_reported_at", on)
    return await mark_status(client, headers, animal_id, status, **body)


# ---------------------------------------------------------------------------
# 1. The audit's probe, end to end
# ---------------------------------------------------------------------------

PROBE_DEATH = "Vet suspects PPR; frothing, diarrhoea; carcass burned behind shed"
PROBE_SALE = "Cash Rs 9500 from Ramesh Traders, Bodhan market"
# Words of the two stories (and of the buyer, masked as a structured field)
# that must not appear anywhere in a masked reader's response.
PROBE_TELLTALES = ("frothing", "carcass burned", "Ramesh", "Bodhan")


async def test_audit_probe_a_mover_reads_neither_exit_story_on_any_view(
    client: httpx.AsyncClient,
) -> None:
    """x-tenancy-livestock-1's probe: a doe recorded DEAD with a scheduled-
    disease suspicion in her notes and a buck sold for cash to a named trader.
    The Animal Mover and a custom dashboard+animals role read neither story on
    the profile, the register with every status, each status filter, a search
    or page by page; the refusals they can provoke echo neither; the owner
    still reads both as typed."""
    owner = await owner_with_farm(client, "s06-probe@farm.in", "Probe Farm")
    doe = await make_animal(client, owner, tag="S06-PROBE-DOE")
    buck = await make_animal(
        client,
        owner,
        tag="S06-PROBE-BUCK",
        sex="M",
        date_of_birth=iso(today() - timedelta(days=300)),
    )
    dead_id, sold_id = json_int(doe["id"]), json_int(buck["id"])
    died = await record_exit(
        client,
        owner,
        dead_id,
        "DEAD",
        notes=PROBE_DEATH,
        mortality_cause="PPR suspected",
        disposal_method="BURNING",
    )
    assert died.status_code == 200, died.text
    sold = await record_exit(
        client,
        owner,
        sold_id,
        "SOLD",
        notes=PROBE_SALE,
        sale_price=9500,
        buyer_name="Ramesh Traders",
        sale_weight_kg=26.0,
    )
    assert sold.status_code == 200, sold.text

    mover = await worker_headers(client, owner, "MOVER", "s06-probe-mover@farm.in")
    dashboard_reader = await custom_reader(
        client,
        owner,
        name="Dashboard and animals",
        email="s06-probe-dash@farm.in",
        permissions=["dashboard.view", "animals.view"],
    )
    for reader, headers in (("MOVER", mover), ("dashboard+animals", dashboard_reader)):
        for animal_id in (dead_id, sold_id):
            response = await profile_response(client, headers, animal_id)
            seen = json_object(json_object(response.json())["animal"])
            assert seen["status_notes"] is None, (reader, animal_id)
            # The structured facts the stories restate stay hidden as before.
            assert (seen["mortality_cause"], seen["sale_price"], seen["buyer_name"]) == (
                None,
                None,
                None,
            ), (reader, animal_id)
            assert_untold(response.text, PROBE_TELLTALES, (reader, "profile", animal_id))

        views: list[dict[str, str]] = [
            {"include_all_statuses": "true"},
            {"status": "DEAD"},
            {"status": "SOLD"},
            {"include_all_statuses": "true", "q": "S06-PROBE"},
        ]
        for params in views:
            response = await register_response(client, headers, **params)
            rows = json_objects(json_object(response.json())["animals"])
            assert rows, (reader, params)
            assert all(row["status_notes"] is None for row in rows), (reader, params)
            assert_untold(response.text, PROBE_TELLTALES, (reader, params))

        # One row per page: every page is masked, not just the first.
        total = json_int(
            json_object(
                (await register_response(client, headers, include_all_statuses="true")).json()
            )["total"]
        )
        assert total == 2, reader
        for offset in range(total):
            page = await register_response(
                client, headers, include_all_statuses="true", limit="1", offset=str(offset)
            )
            (row,) = json_objects(json_object(page.json())["animals"])
            assert row["status_notes"] is None, (reader, offset)
            assert_untold(page.text, PROBE_TELLTALES, (reader, "page", offset))

    # What a Mover can provoke on an exited animal echoes neither story.
    moved = await client.post(
        f"/api/animals/{dead_id}/move", json={"to_bucket": "RESTING"}, headers=mover
    )
    assert 400 <= moved.status_code < 500, moved.text
    assert_untold(moved.text, PROBE_TELLTALES, "move refusal")
    weighed = await client.post(
        f"/api/animals/{sold_id}/weight", json={"weight_kg": 27.5}, headers=mover
    )
    assert 400 <= weighed.status_code < 500, weighed.text
    assert_untold(weighed.text, PROBE_TELLTALES, "weight refusal")

    # Masking is per reader: the stored stories are intact for the owner.
    assert (await profile_animal(client, owner, dead_id))["status_notes"] == PROBE_DEATH
    assert (await profile_animal(client, owner, sold_id))["status_notes"] == PROBE_SALE


# ---------------------------------------------------------------------------
# 2. Custom roles through the API
# ---------------------------------------------------------------------------

STORIES = {
    "SOLD": "Sold to Raju for Rs 5000 cash",
    # be-platform-7's death narrative ("vet suspects enterotoxaemia after
    # bloat") as a Telugu-speaking worker would type it; చిటుకు రోగం is the
    # app's own Telugu name for ET.
    "DEAD": "కడుపు ఉబ్బి చచ్చిపోయింది; చిటుకు రోగం అని డాక్టర్ అనుమానం",
    "CULLED": "Culled for chronic mastitis; the butcher paid Rs 4200",
    # A note on an animal still in the herd: no flow writes one today, so it
    # stands for legacy data and fails closed to health.view.
    "ACTIVE": "Legacy note: limping since the Bodhan shandy",
}
EXIT_FACTS: dict[str, dict[str, object]] = {
    "SOLD": {"sale_price": 5000, "buyer_name": "Raju"},
    "DEAD": {"mortality_cause": "Enterotoxaemia suspected"},
    "CULLED": {"sale_price": 4200, "buyer_name": "Armoor butcher"},
}
# Custom roles and the statuses whose narrative each one is shown.
ROLE_MATRIX: dict[str, tuple[list[str], set[str]]] = {
    "Animals only": (["animals.view"], set()),
    "Stock clerk": (["animals.view", "purchases.view", "breeding.view"], set()),
    "Clinic": (["animals.view", "health.view"], {"DEAD", "ACTIVE"}),
    "Clinic manager": (["animals.view", "health.view", "health.manage"], {"DEAD", "ACTIVE"}),
    "Money": (["animals.view", "finance.view"], {"SOLD"}),
    "Money manager": (["animals.view", "finance.view", "finance.manage"], {"SOLD"}),
    "Clinic and money": (
        ["animals.view", "health.view", "finance.view"],
        {"SOLD", "DEAD", "CULLED", "ACTIVE"},
    ),
}


def assert_narrative(seen: JsonObject, status: str, shown: set[str], context: object) -> None:
    assert seen["status"] == status, context
    assert seen["status_notes"] == (STORIES[status] if status in shown else None), context
    # The narrative never tells more than the structured facts it restates.
    if status in {"SOLD", "CULLED"} and seen["sale_price"] is None:
        assert seen["status_notes"] is None, context
    if status == "DEAD" and seen["mortality_cause"] is None:
        assert seen["status_notes"] is None, context


async def test_custom_roles_read_each_exit_narrative_only_with_its_permissions(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "s06-matrix@farm.in", "Matrix Farm")
    ids: dict[str, int] = {}
    for status in STORIES:
        created = await make_animal(client, owner, tag=f"S06-MX-{status}")
        ids[status] = json_int(created["id"])
    for status, animal_id in ids.items():
        if status == "ACTIVE":
            continue
        response = await record_exit(
            client, owner, animal_id, status, notes=STORIES[status], **EXIT_FACTS[status]
        )
        assert response.status_code == 200, response.text
        # Byte-exact for the author who may read it (Telugu included).
        assert json_object(response.json())["status_notes"] == STORIES[status]
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id == ids["ACTIVE"]).values(status_notes=STORIES["ACTIVE"])
        )
        await db.commit()

    readers: dict[str, tuple[Headers, set[str]]] = {
        "owner": (owner, set(STORIES)),
    }
    for index, (name, (permissions, shown)) in enumerate(ROLE_MATRIX.items()):
        headers = await custom_reader(
            client, owner, name=name, email=f"s06-matrix-{index}@farm.in", permissions=permissions
        )
        readers[name] = (headers, shown)

    for reader, (headers, shown) in readers.items():
        for status, animal_id in ids.items():
            seen = await profile_animal(client, headers, animal_id)
            assert_narrative(seen, status, shown, (reader, "profile", status))
        rows = await register_rows(client, headers, include_all_statuses="true", q="S06-MX-")
        assert set(rows) == set(ids.values()), reader
        for status, animal_id in ids.items():
            assert_narrative(rows[animal_id], status, shown, (reader, "register", status))
        for status in ("SOLD", "DEAD", "CULLED"):
            (row,) = (await register_rows(client, headers, status=status, q="S06-MX-")).values()
            assert_narrative(row, status, shown, (reader, f"status={status}"))


# ---------------------------------------------------------------------------
# 3. Server advisories
# ---------------------------------------------------------------------------

BELOW_WINDOW = "sold below the 24–28 kg market window"


async def test_a_server_advisory_is_read_like_the_sale_it_annotates(
    client: httpx.AsyncClient,
) -> None:
    """A light male sold below the market window: the server writes the
    advisory into the narrative even when nothing was typed, and joins it to a
    typed note. Both are sale narratives: finance.view reads them, the vet,
    the Procurement Officer, the Farm Manager (no Money) and the Mover do not."""
    owner = await owner_with_farm(client, "s06-advisory@farm.in", "Advisory Farm")
    dob = iso(today() - timedelta(days=300))
    quiet = await make_animal(client, owner, tag="S06-ADV-QUIET", sex="M", date_of_birth=dob)
    noted = await make_animal(client, owner, tag="S06-ADV-NOTED", sex="M", date_of_birth=dob)
    quiet_id, noted_id = json_int(quiet["id"]), json_int(noted["id"])
    typed = "Light male, sold to the Sangareddy trader"
    for animal_id, notes in ((quiet_id, None), (noted_id, typed)):
        response = await record_exit(
            client, owner, animal_id, "SOLD", notes=notes, sale_price=4000, sale_weight_kg=22.0
        )
        assert response.status_code == 200, response.text
    stored = {quiet_id: BELOW_WINDOW, noted_id: f"{typed} — {BELOW_WINDOW}"}

    readers: dict[str, tuple[Headers, bool]] = {"owner": (owner, True)}
    for code, allowed in (
        ("ACCOUNTANT", True),
        ("VIEWER", True),
        ("VET", False),
        ("BUYER", False),
        ("MANAGER", False),
        ("MOVER", False),
    ):
        readers[code] = (
            await worker_headers(client, owner, code, f"s06-adv-{code.lower()}@farm.in"),
            allowed,
        )
    for reader, (headers, allowed) in readers.items():
        rows = await register_rows(client, headers, status="SOLD", q="S06-ADV-")
        for animal_id, note in stored.items():
            expected = note if allowed else None
            assert (await profile_animal(client, headers, animal_id))["status_notes"] == (
                expected
            ), (reader, animal_id)
            assert rows[animal_id]["status_notes"] == expected, (reader, animal_id)


# ---------------------------------------------------------------------------
# 4. The tablet
# ---------------------------------------------------------------------------


async def test_a_tablet_pin_session_reads_the_same_masks(client: httpx.AsyncClient) -> None:
    """PIN sessions take their permissions from the membership's role, not the
    password path; the narrative follows them the same way."""
    owner = await owner_with_farm(client, "s06-tablet@farm.in", "Tablet Farm")
    ids: dict[str, int] = {}
    for status in ("SOLD", "DEAD", "CULLED"):
        created = await make_animal(client, owner, tag=f"S06-TAB-{status}")
        ids[status] = json_int(created["id"])
        response = await record_exit(
            client, owner, ids[status], status, notes=STORIES[status], **EXIT_FACTS[status]
        )
        assert response.status_code == 200, response.text

    shed_hand = await pin_reader(
        client,
        owner,
        email="s06-tablet-mover@farm.in",
        permissions=["animals.view", "tasks.view", "tasks.complete"],
        pin="4321",
    )
    vet_tablet = await pin_reader(
        client,
        owner,
        email="s06-tablet-vet@farm.in",
        permissions=["animals.view", "health.view", "tasks.view", "tasks.complete"],
        pin="5832",
    )
    for reader, headers, shown in (
        ("tablet shed hand", shed_hand, set[str]()),
        ("tablet vet", vet_tablet, {"DEAD"}),
    ):
        rows = await register_rows(client, headers, include_all_statuses="true", q="S06-TAB-")
        for status, animal_id in ids.items():
            expected = STORIES[status] if status in shown else None
            assert (await profile_animal(client, headers, animal_id))["status_notes"] == (
                expected
            ), (reader, status)
            assert rows[animal_id]["status_notes"] == expected, (reader, status)


# ---------------------------------------------------------------------------
# 5. The author's own status response and its replay
# ---------------------------------------------------------------------------


async def test_the_author_reads_back_only_what_the_authors_permissions_allow(
    client: httpx.AsyncClient,
) -> None:
    """Custom recorders write each exit with an Idempotency-Key. The response
    and its replay show the narrative exactly when the recorder could read it
    on the profile; what was stored is what was typed."""
    owner = await owner_with_farm(client, "s06-author@farm.in", "Author Farm")
    recorders: dict[str, tuple[list[str], set[str]]] = {
        "Bare recorder": (["animals.view", "animals.status"], set()),
        "Clinic recorder": (["animals.view", "animals.status", "health.view"], {"DEAD"}),
        "Money recorder": (["animals.view", "animals.status", "finance.view"], {"SOLD"}),
        "Full recorder": (
            ["animals.view", "animals.status", "health.view", "finance.view"],
            {"SOLD", "DEAD", "CULLED"},
        ),
    }
    for index, (name, (permissions, shown)) in enumerate(recorders.items()):
        headers = await custom_reader(
            client, owner, name=name, email=f"s06-author-{index}@farm.in", permissions=permissions
        )
        for status in ("SOLD", "DEAD", "CULLED"):
            created = await make_animal(client, owner, tag=f"S06-AU-{index}-{status}")
            animal_id = json_int(created["id"])
            keyed = headers | {"Idempotency-Key": f"s06-author-{index}-{status}"}
            body: dict[str, object] = {
                "new_status": status,
                "date": iso(today()),
                "notes": STORIES[status],
                **EXIT_FACTS[status],
            }
            if status == "DEAD":
                body["mortality_reported_at"] = iso(today())
            first = await client.post(f"/api/animals/{animal_id}/status", json=body, headers=keyed)
            assert first.status_code == 200, (name, status, first.text)
            replay = await client.post(f"/api/animals/{animal_id}/status", json=body, headers=keyed)
            assert replay.status_code == 200, (name, status, replay.text)
            assert replay.headers.get("Idempotency-Replayed") == "true", (name, status)
            expected = STORIES[status] if status in shown else None
            for label, response in (("response", first), ("replay", replay)):
                assert json_object(response.json())["status_notes"] == expected, (
                    name,
                    status,
                    label,
                )
            assert replay.json() == first.json(), (name, status)
            assert (await profile_animal(client, headers, animal_id))["status_notes"] == (
                expected
            ), (name, status)
            assert (await profile_animal(client, owner, animal_id))["status_notes"] == (
                STORIES[status]
            ), (name, status)


# ---------------------------------------------------------------------------
# 6. A role edited after the fact
# ---------------------------------------------------------------------------


async def reader_after_role_change(
    client: httpx.AsyncClient, headers: Headers, owner: Headers, email: str
) -> Headers:
    """The same worker's headers after a role edit: the session if it is still
    live, otherwise a fresh sign-in with the rotated password."""
    probe = await client.get("/api/animals", headers=headers, params={"limit": "1"})
    if probe.status_code != 401:
        return headers
    fresh = await login(client, email, f"{WORKER_PW}!r1")
    return fresh | {"X-Farm-Id": owner["X-Farm-Id"]}


async def test_a_role_edit_takes_effect_on_the_next_read(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, "s06-edit@farm.in", "Edit Farm")
    ids: dict[str, int] = {}
    for status in ("SOLD", "DEAD", "CULLED"):
        created = await make_animal(client, owner, tag=f"S06-ED-{status}")
        ids[status] = json_int(created["id"])
        response = await record_exit(
            client, owner, ids[status], status, notes=STORIES[status], **EXIT_FACTS[status]
        )
        assert response.status_code == 200, response.text
    email = "s06-edit-worker@farm.in"
    headers, role_id, revision = await role_worker(
        client,
        owner,
        name="Farm auditor",
        email=email,
        permissions=["animals.view", "health.view", "finance.view"],
    )

    async def narratives(reader: Headers) -> dict[str, object]:
        return {
            status: (await profile_animal(client, reader, animal_id))["status_notes"]
            for status, animal_id in ids.items()
        }

    assert await narratives(headers) == {status: STORIES[status] for status in ids}

    for permissions, shown in (
        (["animals.view", "health.view"], {"DEAD"}),
        (["animals.view", "finance.view"], {"SOLD"}),
        (["animals.view"], set[str]()),
        (["animals.view", "health.view", "finance.view"], {"SOLD", "DEAD", "CULLED"}),
    ):
        edited = await client.put(
            f"/api/team/roles/{role_id}",
            json={
                "name": "Farm auditor",
                "permissions": permissions,
                "expected_revision": revision,
            },
            headers=owner,
        )
        assert edited.status_code == 200, edited.text
        revision = json_int(json_object(edited.json())["revision"])
        headers = await reader_after_role_change(client, headers, owner, email)
        assert await narratives(headers) == {
            status: (STORIES[status] if status in shown else None) for status in ids
        }, permissions


# ---------------------------------------------------------------------------
# 7. Views that never carry the narrative field
# ---------------------------------------------------------------------------


async def test_a_batch_read_without_animals_view_has_no_narrative_field(
    client: httpx.AsyncClient,
) -> None:
    """Without animals.view a batch lists its goats in the quarantine-tracking
    shape, which has no narrative field at all, even for a reader who holds
    health.view or finance.view."""
    owner = await owner_with_farm(client, "s06-batch@farm.in", "Batch Farm")
    batch = await client.post(
        "/api/purchases/new",
        json={
            "date": iso(today() - timedelta(days=10)),
            "supplier": "Armoor weekly shandy",
            "count": 2,
            "sex": "F",
            "avg_age_months": 14,
            "avg_weight_kg": 24,
            "ear_tags": ["S06-B-DEAD", "S06-B-ALIVE"],
            "create_animals": True,
        },
        headers=owner,
    )
    assert batch.status_code == 201, batch.text
    batch_id = json_int(json_object(batch.json())["id"])
    detail = await client.get(f"/api/purchases/{batch_id}", headers=owner)
    assert detail.status_code == 200, detail.text
    tags = {
        row["tag_number"]: json_int(row["id"])
        for row in json_objects(json_object(detail.json())["animals"])
    }
    story = "Died on day 9 of quarantine; frothing at the mouth, PPR feared"
    died = await record_exit(
        client,
        owner,
        tags["S06-B-DEAD"],
        "DEAD",
        notes=story,
        mortality_cause="PPR suspected",
    )
    assert died.status_code == 200, died.text

    for index, permissions in enumerate(
        (
            ["purchases.view"],
            ["purchases.view", "health.view"],
            ["purchases.view", "finance.view", "health.view"],
        )
    ):
        headers = await custom_reader(
            client,
            owner,
            name=f"Batch reader {index}",
            email=f"s06-batch-{index}@farm.in",
            permissions=permissions,
        )
        response = await client.get(f"/api/purchases/{batch_id}", headers=headers)
        assert response.status_code == 200, (permissions, response.text)
        rows = json_objects(json_object(response.json())["animals"])
        assert {row["tag_number"] for row in rows} == set(tags), permissions
        for row in rows:
            assert set(row) == {"id", "tag_number", "sex", "current_bucket", "status"}, (
                permissions,
                sorted(row),
            )
        assert_untold(response.text, ("frothing", "PPR feared"), permissions)

    owner_rows = json_objects(
        json_object((await client.get(f"/api/purchases/{batch_id}", headers=owner)).json())[
            "animals"
        ]
    )
    assert {row["tag_number"]: row["status_notes"] for row in owner_rows} == {
        "S06-B-DEAD": story,
        "S06-B-ALIVE": None,
    }


async def test_a_dams_kid_list_never_carries_a_kids_exit_narrative(
    client: httpx.AsyncClient,
) -> None:
    """A kid that died after a live birth keeps 'Neonatal mortality recorded'.
    The dam's profile lists her kids in the offspring shape, without the
    narrative, for every reader; the kid's own profile follows the rule."""
    owner = await owner_with_farm(client, "s06-dam@farm.in", "Dam Farm")
    doe, breeding = await _confirmed_pregnancy(client, owner, tag="S06-DAM", bred_days_ago=150)
    litter = await record_kidding(
        client,
        owner,
        json_int(breeding["id"]),
        today() - timedelta(days=2),
        [
            {"sex": "M", "status": "ALIVE", "birth_weight": 2.6},
            {
                "sex": "F",
                "status": "DIED",
                "birth_weight": 1.8,
                "mortality_reported_at": iso(today()),
            },
        ],
    )
    (died,) = [kid for kid in json_objects(litter["kids"]) if kid["status"] == "DIED"]
    kid_id = json_int(died["animal_id"])
    neonatal = "Neonatal mortality recorded"

    mover = await worker_headers(client, owner, "MOVER", "s06-dam-mover@farm.in")
    money = await custom_reader(
        client,
        owner,
        name="Kid money",
        email="s06-dam-money@farm.in",
        permissions=["animals.view", "finance.view"],
    )
    for reader, headers in (("owner", owner), ("MOVER", mover), ("money", money)):
        dam_profile = await profile_response(client, headers, json_int(doe["id"]))
        kids = json_objects(json_object(dam_profile.json())["kids"])
        assert kid_id in {json_int(kid["id"]) for kid in kids}, reader
        for kid in kids:
            assert "status_notes" not in kid, (reader, sorted(kid))
        if reader != "owner":
            assert_untold(dam_profile.text, (neonatal,), (reader, "dam profile"))
    assert (await profile_animal(client, owner, kid_id))["status_notes"] == neonatal
    assert (await profile_animal(client, money, kid_id))["status_notes"] is None
    assert (await profile_animal(client, mover, kid_id))["status_notes"] is None


async def test_the_ledger_never_repeats_a_cull_narrative_to_a_money_only_reader(
    client: httpx.AsyncClient,
) -> None:
    """The cull's narrative needs health.view as well as finance.view. A cull
    books an income row in the ledger, which a finance-only reader sees; that
    row is written from the structured sale facts and must not carry the
    clinical reason typed with the cull."""
    owner = await owner_with_farm(client, "s06-ledger@farm.in", "Ledger Farm")
    doe = await make_animal(client, owner, tag="S06-LEDGER-CULL")
    culled = await record_exit(
        client,
        owner,
        json_int(doe["id"]),
        "CULLED",
        notes="Culled: chronic mastitis, both halves hard",
        sale_price=4200,
        buyer_name="Armoor butcher",
    )
    assert culled.status_code == 200, culled.text
    ledger_reader = await custom_reader(
        client,
        owner,
        name="Ledger only",
        email="s06-ledger-reader@farm.in",
        permissions=["finance.view"],
    )
    ledger = await client.get("/api/finance", headers=ledger_reader)
    assert ledger.status_code == 200, ledger.text
    rows = json_objects(json_object(ledger.json())["transactions"])
    assert any(row["amount"] == 4200 for row in rows), rows
    assert_untold(ledger.text, ("mastitis", "both halves"), "ledger")
    forbidden = await client.get(f"/api/animals/{doe['id']}", headers=ledger_reader)
    assert forbidden.status_code == 403, forbidden.text


# ---------------------------------------------------------------------------
# 8. Tenancy
# ---------------------------------------------------------------------------


async def test_another_farms_owner_never_reaches_the_narrative(
    client: httpx.AsyncClient,
) -> None:
    farm_a = await owner_with_farm(client, "s06-farm-a@farm.in", "Farm A")
    farm_b = await owner_with_farm(client, "s06-farm-b@farm.in", "Farm B")
    doe = await make_animal(client, farm_a, tag="S06-TEN-DEAD")
    story = "Vet suspects PPR; carcass burned behind shed"
    died = await record_exit(
        client, farm_a, json_int(doe["id"]), "DEAD", notes=story, mortality_cause="PPR"
    )
    assert died.status_code == 200, died.text

    for label, headers in (
        ("farm B header", farm_b),
        ("farm A header", farm_b | {"X-Farm-Id": farm_a["X-Farm-Id"]}),
    ):
        response = await client.get(f"/api/animals/{doe['id']}", headers=headers)
        assert response.status_code == 404, (label, response.text)
        assert_untold(response.text, ("carcass burned",), label)
    listed = await register_response(client, farm_b, include_all_statuses="true")
    assert json_object(listed.json())["animals"] == []
    assert_untold(listed.text, ("carcass burned",), "farm B register")


# ---------------------------------------------------------------------------
# 9. The classification also covers serialized fields
# ---------------------------------------------------------------------------


def serialized_unclassified(model: type[BaseModel]) -> set[str]:
    """Every key the model writes to JSON (computed fields included) that the
    classification does not list."""
    properties = model.model_json_schema(mode="serialization")["properties"]
    return set(properties) - OPERATIONAL - MASKED.keys()


def test_every_serialized_animal_out_key_is_classified() -> None:
    assert serialized_unclassified(AnimalOut) == set()
    published = create_app().openapi()["components"]["schemas"]["AnimalOut"]["properties"]
    assert set(published) == OPERATIONAL | MASKED.keys()
    animal, computed = held_doe("SOLD")
    dumped = animal_out(
        animal, REFERENCE_DATE, permissions=ALL_PERMISSIONS, computed=computed
    ).model_dump(mode="json")
    assert set(dumped) == OPERATIONAL | MASKED.keys()


def test_a_new_computed_field_is_caught_by_the_serialized_check() -> None:
    """A @computed_field is written to every response but is not in
    model_fields; the serialized check still reports it."""

    class AnimalOutWithASummary(AnimalOut):
        @computed_field  # type: ignore[prop-decorator]
        @property
        def exit_summary(self) -> str | None:
            return self.status_notes

    assert serialized_unclassified(AnimalOutWithASummary) == {"exit_summary"}
