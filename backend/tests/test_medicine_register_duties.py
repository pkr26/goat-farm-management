"""medicine-register: the duties that treat without a record form get a
'Record a treatment' link (test matrix T69).

Register CAL-BAKRID B: "Every injection or drench is recorded with its product
name so the tablet can set the 'do not sell before' date". The FAMACHA rounds,
the external-parasite checks, the two litter checks and the quarantine
liver-tonic and AD3E duty treat goats with no record form of their own: each
PENDING one links the health record form with its type preset, and its routed
role holds health.manage.
"""

from datetime import date

import httpx

from app.api._shared import task_requires_form, task_treatment_record_url
from app.db import get_sessionmaker
from app.models import Task
from app.permissions import (
    ROLE_PRESETS,
    TASK_CATEGORY_ACTION_PERMISSIONS,
    task_role_codes,
)
from app.utils import today

from .conftest import owner_with_farm


def _task(category: str, title_key: str | None = None, **extra: object) -> Task:
    task = Task(
        farm_id=1,
        title="duty",
        due_date=date(2027, 2, 1),
        category=category,
        title_key=title_key,
        status=extra.pop("status", "PENDING"),
        **extra,
    )
    task.id = 7
    return task


def test_t69_the_treatment_links() -> None:
    assert task_treatment_record_url(_task("FAMACHA", "famacha_round")) == (
        "/health/new?create=1&type=DEWORMING"
    )
    assert task_treatment_record_url(_task("SPRAYING", "ectoparasite_check_round")) == (
        "/health/new?create=1&type=TREATMENT"
    )
    assert task_treatment_record_url(_task("HEALTH_CHECK", "kid_coccidiosis_check")) == (
        "/health/new?create=1&type=TREATMENT&programme=Anti-coccidial%20drench"
    )
    assert task_treatment_record_url(_task("HEALTH_CHECK", "kid_weaning_parasite_check")) == (
        "/health/new?create=1&type=DEWORMING"
    )
    assert task_treatment_record_url(
        _task("QUARANTINE", "quarantine_liver_tonic", purchase_batch_id=12)
    ) == ("/health/new?create=1&type=VITAMIN&purchase_batch_id=12")
    assert task_treatment_record_url(_task("FAMACHA", status="DONE")) is None
    assert task_treatment_record_url(_task("VACCINE", "quarantine_ppr_vaccine")) is None
    assert task_treatment_record_url(_task("HEALTH_CHECK", "post_kidding_dam_check")) is None
    assert task_treatment_record_url(_task("QUARANTINE", "quarantine_arrival_inspection")) is None
    # requires_form is unchanged: the duty still closes with Done.
    for category, key in (
        ("FAMACHA", None),
        ("SPRAYING", None),
        ("HEALTH_CHECK", "kid_coccidiosis_check"),
        ("QUARANTINE", "quarantine_liver_tonic"),
    ):
        assert task_requires_form(_task(category, key, auto_generated=True)) is False


def test_t69_the_routed_roles_hold_health_manage() -> None:
    presets = {preset["code"]: set(preset["permissions"]) for preset in ROLE_PRESETS}
    for category in ("FAMACHA", "SPRAYING", "HEALTH_CHECK", "QUARANTINE"):
        assert "health.manage" in TASK_CATEGORY_ACTION_PERMISSIONS[category]
        for code in task_role_codes(category):
            assert "health.manage" in presets[code], (category, code)


async def test_t69_task_out_carries_the_link(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    async with get_sessionmaker()() as db:
        duty = Task(
            farm_id=int(owner["X-Farm-Id"]),
            title="FAMACHA round",
            title_key="famacha_round",
            due_date=today(),
            category="FAMACHA",
            auto_generated=True,
        )
        db.add(duty)
        await db.commit()
        duty_id = duty.id
    resp = await client.get(f"/api/tasks/{duty_id}", headers=owner)
    assert resp.status_code == 200, resp.text
    assert resp.json()["treatment_record_url"] == "/health/new?create=1&type=DEWORMING"
    assert resp.json()["requires_form"] is False
