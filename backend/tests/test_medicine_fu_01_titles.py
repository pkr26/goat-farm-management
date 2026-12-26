"""medicine-fu-01: the external-parasite check names the farm's tick drug, and
form duties never offer 'Record a treatment' (test matrix T41, T52).

The register's CAL-ECTOPARASITE title (health-08-worm-checks T25) stays
byte-identical for the pyrethroid state. After a recorded failure the check
reads 'amitraz only' (or 'vet's drug only'): the cadence stores the variant
when it issues the duty, and task_out shows the current variant on every
PENDING check (no refresh pass, so no race).
"""

from datetime import date
from typing import Any

import httpx
import pytest
from sqlalchemy import event

from app.api._shared import task_requires_form, task_treatment_record_url
from app.db import get_engine, get_sessionmaker
from app.models import MAX_TASK_TITLE_LENGTH, Task
from app.services.cadence import (
    _ECTOPARASITE_CHECK_TITLE,
    ECTOPARASITE_CHECK_ROUND_KEY,
    ectoparasite_check_title,
)

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import board, recorded_failure
from .medicine_register_helpers import make_goat
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    run_ensure,
)

BASE_TITLE = (
    "External parasite check ({month} {year}) — check every goat for ticks, lice and mange; "
    "pyrethroid only on infested goats + pen-mates, dry mild 9-11 am, not sick/thirsty; "
    "late-pregnant does: spot only"
)


def test_t41_the_base_title_is_unchanged_and_every_variant_fits() -> None:
    assert _ECTOPARASITE_CHECK_TITLE == BASE_TITLE
    for drug in ("PYRETHROID", "AMITRAZ", "VET"):
        template, acaricide = ectoparasite_check_title(drug)
        assert (acaricide is None) == (drug == "PYRETHROID")
        for month in ("February", "October", "September"):
            title = template.format(month=month, year=2027)
            assert len(title) <= MAX_TASK_TITLE_LENGTH, (drug, month, len(title))
    assert ectoparasite_check_title("PYRETHROID")[0] == BASE_TITLE
    assert "amitraz only on infested goats" in ectoparasite_check_title("AMITRAZ")[0]
    assert "vet's drug only on infested goats" in ectoparasite_check_title("VET")[0]


async def _stocked(client: httpx.AsyncClient, email: str) -> tuple[dict[str, str], int, int]:
    owner = await owner_with_farm(client, email=email)
    farm_id = int(owner["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2027, 1, 1))
    goat = (await make_goat(client, owner, f"TL-{email[:3]}"))["id"]
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    return owner, farm_id, goat


@pytest.mark.parametrize(
    ("failed", "acaricide"),
    [((), None), (("PYRETHROID",), "AMITRAZ"), (("PYRETHROID", "FORMAMIDINE"), "VET")],
)
async def test_t41_the_cadence_issues_the_states_variant(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    failed: tuple[str, ...],
    acaricide: str | None,
) -> None:
    _owner, farm_id, goat = await _stocked(client, "t41@farm.in")
    substances = {"PYRETHROID": ["cypermethrin"], "FORMAMIDINE": ["amitraz"]}
    for cls in failed:
        await recorded_failure(
            farm_id, goat, substances=substances[cls], classes=[cls], treated=date(2026, 12, 1)
        )
    freeze_business_date(monkeypatch, date(2027, 2, 1))
    await run_ensure(farm_id)
    (check,) = await farm_tasks(farm_id, "SPRAYING")
    assert check.title_key == ECTOPARASITE_CHECK_ROUND_KEY
    assert check.title_args.get("acaricide") == acaricide
    template, _ = ectoparasite_check_title(acaricide or "PYRETHROID")
    assert check.title == template.format(month="February", year=2027)


async def test_t41_a_pending_check_shows_the_current_variant_and_a_done_one_as_stored(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, farm_id, goat = await _stocked(client, "t41b@farm.in")
    freeze_business_date(monkeypatch, date(2027, 10, 1))
    await run_ensure(farm_id)
    (check,) = await farm_tasks(farm_id, "SPRAYING")
    assert "acaricide" not in check.title_args
    await recorded_failure(
        farm_id,
        goat,
        substances=["cypermethrin"],
        classes=["PYRETHROID"],
        treated=date(2026, 12, 1),
    )
    shown = next(item for item in await board(client, owner) if item["id"] == check.id)
    assert shown["title_args"]["acaricide"] == "AMITRAZ"
    assert "amitraz only" in shown["title"]
    async with get_sessionmaker()() as db:
        row = await db.get(Task, check.id)
        assert row is not None
        assert "acaricide" not in row.title_args  # the stored row is untouched
        row.status = "DONE"
        from app.utils import utcnow

        row.completed_at = utcnow()
        await db.commit()
    stored = next(item for item in await board(client, owner) if item["id"] == check.id)
    assert "acaricide" not in stored["title_args"]
    assert "pyrethroid only" in stored["title"]


async def _statements(call: Any) -> int:
    count = 0

    def before(*_args: object, **_kwargs: object) -> None:
        nonlocal count
        count += 1

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", before)
    try:
        await call()
    finally:
        event.remove(engine, "before_cursor_execute", before)
    return count


async def test_t41_the_tasks_page_reads_the_drug_only_with_a_pending_check(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])

    async def page() -> None:
        assert (await client.get("/api/tasks", headers=owner)).status_code == 200

    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=farm_id,
                title="Spray the shed",
                due_date=date(2027, 2, 1),
                category="SPRAYING",
            )
        )
        await db.commit()
    without = await _statements(page)
    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=farm_id,
                title=BASE_TITLE.format(month="February", year=2027),
                title_key=ECTOPARASITE_CHECK_ROUND_KEY,
                title_args={"month": "February", "year": 2027, "due_date": "2027-02-01"},
                due_date=date(2027, 2, 1),
                category="SPRAYING",
                auto_generated=True,
            )
        )
        await db.commit()
    with_check = await _statements(page)
    assert with_check == without + 1


async def test_t41_a_non_issuing_sweep_reads_no_tick_state(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _owner, farm_id, goat = await _stocked(client, "t41c@farm.in")
    freeze_business_date(monkeypatch, date(2027, 3, 3))
    before = await _statements(lambda: run_ensure(farm_id))
    await recorded_failure(
        farm_id,
        goat,
        substances=["cypermethrin"],
        classes=["PYRETHROID"],
        treated=date(2026, 12, 1),
    )
    after = await _statements(lambda: run_ensure(farm_id))
    assert after <= before


# ---------------------------------------------------------------------------
# T52: form duties carry no treatment link
# ---------------------------------------------------------------------------
def _task(**fields: Any) -> Task:
    values: dict[str, Any] = {
        "id": 7,
        "farm_id": 1,
        "title": "x",
        "due_date": date(2027, 2, 1),
        "category": "SPRAYING",
        "status": "PENDING",
        "auto_generated": True,
        "title_args": {},
    }
    values.update(fields)
    return Task(**values)


def test_t52_the_check_the_retreat_and_a_manual_spraying_keep_record_a_treatment() -> None:
    for task in (
        _task(title_key=ECTOPARASITE_CHECK_ROUND_KEY),
        _task(title_key="tick_retreat", title_args={"check_id": 3}),
        _task(title_key=None, auto_generated=False),
    ):
        assert task_treatment_record_url(task) == "/health/new?create=1&type=TREATMENT"
        assert task_requires_form(task) is False
    recheck = _task(title_key="tick_recheck", title_args={"check_id": 3})
    assert task_treatment_record_url(recheck) is None
    assert task_requires_form(recheck) is True
    lost_link = _task(title_key="tick_recheck", title_args={})
    assert task_requires_form(lost_link) is True
    assert task_treatment_record_url(lost_link) is None
