"""quarantine-v2 round A: the step table and the schedule (models/helpers).

QV-P01-P08 (round A's parts). Protocol v2 replaces the v1 45-day table
outright (greenfield): day 1 the arrival check, the pooled dung sample and
the rest; day 4 the four-group drench and ET + TT dose 1; day 5 the liver
tonic; day 11 PPR, goat pox and FMD dose 1; day 18 the post-drench counts
(and HS dose 1 where HS is in the protocol); day 25 the ET + TT booster; day
30 the vet visit (a batch of females or breeding sires only); day 39 the FMD
booster (and HS dose 2); day 45 the release. No step on days 10, 13, 20 or
40. Day 4 and later count from the protocol anchor.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.db import get_sessionmaker
from app.models import (
    MAX_TASK_TITLE_LENGTH,
    QUARANTINE_PROTOCOL,
    QUARANTINE_PROTOCOL_TITLE_KEYS,
    QUARANTINE_STEPS,
    PurchaseBatch,
    QuarantineStepKind,
    quarantine_schedule,
    quarantine_step_spec,
)
from app.models.helpers import (
    LIVE_VACCINE_STEP_KEYS,
    QUARANTINE_GOAT_LIST_PHRASES,
    QUARANTINE_HANDLING_DAYS,
    QUARANTINE_RELEASE_DAY,
)
from app.services.health import (
    canonical_target_for_task,
    combined_product_components,
    programmes_given_by_task,
    template_names_for_task,
)
from app.services.health_rounds import quarantine_protocol_programmes

from .quarantine_v2_helpers import buy, farm, pin, steps

MARCH_1 = date(2027, 3, 1)


def _batch(
    *,
    bought: date = MARCH_1,
    sex: str = "F",
    purpose: str = "FATTENING",
    hs: bool = False,
    anchor: date | None = None,
    transport_hours: int | None = None,
    batch_id: int = 12,
) -> PurchaseBatch:
    return PurchaseBatch(
        id=batch_id,
        farm_id=1,
        date=bought,
        count=3,
        sex=sex,
        purpose=purpose,
        hs_in_protocol=hs,
        protocol_anchor_date=anchor,
        transport_hours=transport_hours,
    )


def _dates(batch: PurchaseBatch) -> dict[str, date]:
    return {item["title_key"]: item["due_date"] for item in quarantine_schedule(batch)}


def test_qv_p01_a_female_batch_bought_on_1_march_2027() -> None:
    """QV-P01 (R1, R12-R21): the keys and dates of a female batch's v2
    protocol, and no step on days 10, 13, 20 or 40, no open-female goat pox
    step and no HS step."""
    assert _dates(_batch()) == {
        "quarantine_arrival_inspection": date(2027, 3, 1),
        "quarantine_dung_sample": date(2027, 3, 1),
        "quarantine_rest": date(2027, 3, 1),
        "quarantine_deworm": date(2027, 3, 4),
        "quarantine_et_dose1": date(2027, 3, 4),
        "quarantine_liver_tonic": date(2027, 3, 5),
        "quarantine_ppr_vaccine": date(2027, 3, 11),
        "quarantine_goat_pox_vaccine": date(2027, 3, 11),
        "quarantine_fmd_vaccine": date(2027, 3, 11),
        "quarantine_dung_counts": date(2027, 3, 18),
        "quarantine_et_booster": date(2027, 3, 25),
        "quarantine_vet_visit": date(2027, 3, 30),
        "quarantine_fmd_booster": date(2027, 4, 8),
        "quarantine_release": date(2027, 4, 14),
    }
    days = {item["title_args"]["day"] for item in quarantine_schedule(_batch())}
    assert not days & {10, 13, 20, 40}
    keys = set(_dates(_batch()))
    assert "quarantine_goat_pox_open_females" not in keys
    assert not {key for key in keys if "hs" in key.split("_")}


def test_qv_p02_hs_steps_only_where_the_protocol_gives_hs() -> None:
    """QV-P02 (R23, Q7): with hs_in_protocol the HS doses fall on days 18 and
    39; the protocol's programmes then include HS, and without it they do
    not."""
    with_hs = _dates(_batch(hs=True))
    assert with_hs["quarantine_hs_vaccine"] == date(2027, 3, 18)
    assert with_hs["quarantine_hs_booster"] == date(2027, 4, 8)
    assert "Haemorrhagic Septicaemia (HS)" in quarantine_protocol_programmes(_batch(hs=True))
    assert "Haemorrhagic Septicaemia (HS)" not in quarantine_protocol_programmes(_batch())
    assert quarantine_protocol_programmes(_batch()) == {
        "Deworming",
        "Enterotoxaemia (ET)",
        "Tetanus (TT)",
        "PPR",
        "Goat Pox",
        "FMD",
    }


async def test_qv_p02_a_created_batch_is_bought_without_hs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-P02: the per-farm HS switch is herd-vaccines-02's, so a batch is
    bought with hs_in_protocol false and has no HS step."""
    pin(monkeypatch, date(2026, 12, 1))
    headers, _farm_id = await farm(client)
    batch_id, _goats = await buy(client, headers, date(2026, 12, 1))
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        assert batch.hs_in_protocol is False
    keys = {task.title_key for task in await steps(batch_id)}
    assert "quarantine_hs_vaccine" not in keys and "quarantine_hs_booster" not in keys


def test_qv_p03_day_4_and_later_count_from_the_anchor() -> None:
    """QV-P03 (R53): days 1-3 stay on the purchase date; a 3 March anchor puts
    the drench on 6 March and the release on 16 April, a 4 March anchor on
    7 March and 17 April."""
    third = _dates(_batch(anchor=date(2027, 3, 3)))
    assert third["quarantine_arrival_inspection"] == MARCH_1
    assert third["quarantine_rest"] == MARCH_1
    assert third["quarantine_deworm"] == date(2027, 3, 6)
    assert third["quarantine_release"] == date(2027, 4, 16)
    fourth = _dates(_batch(anchor=date(2027, 3, 4)))
    assert fourth["quarantine_dung_sample"] == MARCH_1
    assert fourth["quarantine_deworm"] == date(2027, 3, 7)
    assert fourth["quarantine_release"] == date(2027, 4, 17)


async def test_qv_p03_the_check_refuses_an_anchor_more_than_3_days_late(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-P03: ck_purchase_batches_protocol_anchor keeps the anchor from the
    purchase date to 3 days after it."""
    bought = date(2026, 12, 1)
    pin(monkeypatch, bought)
    headers, _farm_id = await farm(client)
    batch_id, _goats = await buy(client, headers, bought)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(PurchaseBatch)
            .where(PurchaseBatch.id == batch_id)
            .values(protocol_anchor_date=bought + timedelta(days=3))
        )
        await db.commit()
    for late in (bought + timedelta(days=4), bought - timedelta(days=1)):
        async with get_sessionmaker()() as db:
            with pytest.raises(IntegrityError):
                await db.execute(
                    update(PurchaseBatch)
                    .where(PurchaseBatch.id == batch_id)
                    .values(protocol_anchor_date=late)
                )
                await db.commit()


def test_qv_p04_every_title_fits_and_names_its_programme() -> None:
    """QV-P04 (R1, R33, R81): every step's English title fits the column, a
    goat-list title with 60 tags ends '+N more' while its args keep every
    tag, and the title rule maps each vaccine and drench step to its
    programme (a tag naming a disease never decides it)."""
    batch = _batch(batch_id=2_147_483_647, hs=True)
    for item in quarantine_schedule(batch):
        assert len(item["title"]) <= MAX_TASK_TITLE_LENGTH, item["title_key"]
    tags = [f"PPR-{number:03d}" for number in range(60)]
    animals = [(number + 1, tag) for number, tag in enumerate(tags)]
    expected = {
        "quarantine_deworm": ("Deworming",),
        "quarantine_fluke_drench": ("Deworming",),
        "quarantine_redrench": ("Deworming",),
        "quarantine_drench_catch_up": ("Deworming",),
        "quarantine_et_dose1": ("Enterotoxaemia (ET)",),
        "quarantine_et_booster": ("Enterotoxaemia (ET)",),
        "quarantine_catch_up_et": ("Enterotoxaemia (ET)",),
        "quarantine_catch_up_et_booster": ("Enterotoxaemia (ET)",),
        "quarantine_et_follow_up": ("Enterotoxaemia (ET)",),
        "quarantine_tt_follow_up": ("Tetanus (TT)",),
        "quarantine_ppr_vaccine": ("PPR",),
        "quarantine_catch_up_ppr": ("PPR",),
        "quarantine_goat_pox_vaccine": ("Goat Pox",),
        "quarantine_catch_up_goat_pox": ("Goat Pox",),
        "quarantine_fmd_vaccine": ("FMD",),
        "quarantine_fmd_booster": ("FMD",),
        "quarantine_catch_up_fmd": ("FMD",),
        "quarantine_catch_up_fmd_booster": ("FMD",),
        "quarantine_hs_vaccine": ("Haemorrhagic Septicaemia (HS)",),
        "quarantine_hs_booster": ("Haemorrhagic Septicaemia (HS)",),
        "quarantine_catch_up_hs": ("Haemorrhagic Septicaemia (HS)",),
    }
    for step in QUARANTINE_STEPS:
        if step.kind == QuarantineStepKind.SCHEDULED:
            title = next(
                (
                    item["title"]
                    for item in quarantine_schedule(batch)
                    if item["title_key"] == step.title_key
                ),
                f"[Batch #{batch.id}] {step.title}",
            )
        else:
            spec = quarantine_step_spec(batch, step.title_key, date(2027, 3, 25), animals=animals)
            title = spec["title"]
            assert len(title) <= MAX_TASK_TITLE_LENGTH, step.title_key
            if step.kind == QuarantineStepKind.GOAT_LIST:
                assert title.endswith(" more"), title
                assert spec["title_args"]["tags"] == tags
                assert spec["title_args"]["animal_ids"] == list(range(1, 61))
        names = template_names_for_task(title, step.category.value)
        if step.category.value in ("VACCINE", "DEWORMING"):
            assert names == expected[step.title_key], (step.title_key, names)
        else:
            assert programmes_given_by_task(title, step.category.value) == ()
    # The combined ET + TT steps are one dose of both; the follow-ups one each.
    for key in ("quarantine_et_dose1", "quarantine_et_booster", "quarantine_catch_up_et"):
        title = f"[Batch #1] {next(s.title for s in QUARANTINE_STEPS if s.title_key == key)}"
        assert combined_product_components(title, "VACCINE") == (
            "Enterotoxaemia (ET)",
            "Tetanus (TT)",
        )
        assert canonical_target_for_task(title, "VACCINE") == "Enterotoxaemia (ET) + Tetanus (TT)"
    for key in ("quarantine_et_follow_up", "quarantine_tt_follow_up"):
        title = f"[Batch #1] {next(s.title for s in QUARANTINE_STEPS if s.title_key == key)}: G-1"
        assert combined_product_components(title, "VACCINE") == ()


def test_qv_p05_every_step_key_is_a_protocol_key() -> None:
    """QV-P05 (R86, R1): every step key, and the male release, is a protocol
    title key; the live-vaccine step keys are the PPR and Goat Pox steps;
    the goat-list phrases are the goat-list steps' titles."""
    assert {step.title_key for step in QUARANTINE_STEPS} | {
        "quarantine_release_males"
    } == QUARANTINE_PROTOCOL_TITLE_KEYS
    live = {
        step.title_key
        for step in QUARANTINE_STEPS
        if template_names_for_task(f"[Batch #1] {step.title}: G-1", step.category.value)
        in (("PPR",), ("Goat Pox",))
    }
    assert live == LIVE_VACCINE_STEP_KEYS
    assert set(QUARANTINE_GOAT_LIST_PHRASES) == {
        step.title for step in QUARANTINE_STEPS if step.kind == QuarantineStepKind.GOAT_LIST
    }
    assert QUARANTINE_HANDLING_DAYS == (11, 18, 25, 30, 32, 39, 53)
    assert QUARANTINE_RELEASE_DAY not in QUARANTINE_HANDLING_DAYS


@pytest.mark.parametrize(
    ("bought", "hours", "rider"),
    [
        (date(2027, 5, 10), 8, True),
        (date(2027, 5, 10), 5, False),
        (date(2027, 11, 10), 8, False),
        (date(2027, 4, 1), 7, True),
    ],
)
def test_qv_p06_a_long_hot_journey_adds_the_vets_two_checks(
    bought: date, hours: int, rider: bool
) -> None:
    """QV-P06 (R66, round A's part): a journey over 6 hours in April-June puts
    'vet to check on days 4 and 11' on the arrival duty (the advisories on
    the purchase itself come with the pre-purchase checks)."""
    item = next(
        item
        for item in quarantine_schedule(_batch(bought=bought, transport_hours=hours))
        if item["title_key"] == "quarantine_arrival_inspection"
    )
    assert bool(item["title_args"].get("long_hot_journey")) is rider
    assert ("vet on days 4 and 11" in item["title"]) is rider
    assert len(item["title"]) <= MAX_TASK_TITLE_LENGTH


@pytest.mark.parametrize(
    ("sex", "purpose", "visit"),
    [("M", "FATTENING", False), ("M", "BREEDING_SIRE", True), ("F", "FATTENING", True)],
)
def test_qv_p07_the_vet_visit_is_for_females_and_breeding_sires(
    sex: str, purpose: str, visit: bool
) -> None:
    """QV-P07 (R19, round A's part): only a batch of females, or one bought as
    breeding sires, gets the day-30 vet visit; a male batch's release is the
    male key."""
    keys = set(_dates(_batch(sex=sex, purpose=purpose)))
    assert ("quarantine_vet_visit" in keys) is visit
    assert ("quarantine_release_males" in keys) is (sex == "M")


def test_qv_p08_the_simulation_runs_the_scheduled_steps_without_hs() -> None:
    """QV-P08 (R87): the simulation's protocol is the v2 scheduled steps that
    need no switch, the release on day 45."""
    scheduled = [
        (step.day, step.category, step.title)
        for step in QUARANTINE_STEPS
        if step.kind == QuarantineStepKind.SCHEDULED and step.enabled_by is None
    ]
    assert scheduled == QUARANTINE_PROTOCOL
    assert QUARANTINE_PROTOCOL[-1][0] == QUARANTINE_RELEASE_DAY == 45
    assert not any("HS" in title for _day, _category, title in QUARANTINE_PROTOCOL)
    assert not {10, 13, 20, 40} & {day for day, _category, _title in QUARANTINE_PROTOCOL}
