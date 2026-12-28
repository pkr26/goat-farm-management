"""medicine-register, verification round 1 repair (test matrix M-B01 to M-B41).

Built test-first from the approved repair plan, against the register rows the
cluster covers (CAL-BAKRID, CAL-DEWORMING, LITTER-CHECKS, Q18, H07-VALUES,
CAL-ECTOPARASITE, Q14, CAL-FMD):

* the recogniser reads drugs only where the words of a text can name one
  (rule D, I22): a disease target's words never run together into a banned
  drug, while every banned spelling the crew writes is still refused;
* one programme identity (I17, I18, I19, I28, I29): a deworming record gives
  a dewormer and the anti-coccidial drench a coccidiosis medicine, a goat left
  out of one medicine keeps a giver, a vaccination never leaves a vaccine out
  for one goat, counts only for what its registered vaccines protect against
  and is never the drench, and 'No medicine was given' is never a programme's
  dose or a coccidiosis treatment;
* an archived product's name keeps its hold (I21), the check refuses what the
  write refuses (I24, I30), and the pre-write readers see a registered
  vaccine's programmes (R33);
* the date-independence of the medicine path's Bakrid reads (I26).

The Bakrid lot's caution (I20) is in test_medicine_register_repair_bakrid.py.
"""

from __future__ import annotations

import ast
import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import HealthEvent, VaccineTemplate
from app.models import medicine_reference as ref
from app.services import medicines as medicine_service
from app.services.health import _normalize
from app.utils import today

from .conftest import owner_with_farm
from .medicine_register_helpers import (
    days_ago,
    make_goat,
    reason,
    record,
    register_product,
    stored,
)
from .quarantine_v2_legacy import seed_quarantine_drench

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
CHECK = "/api/health/events/medicine-check"
DRENCH = "Anti-coccidial drench"
FRONTEND_MEDICINES = REPO / "frontend" / "src" / "lib" / "medicines.ts"
FRONTEND_REPAIR_TEST = REPO / "frontend" / "src" / "lib" / "medicines.repair.test.ts"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _jsonable(body: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value.isoformat() if isinstance(value, date) else value for key, value in body.items()
    }


async def check(client: httpx.AsyncClient, owner: dict[str, str], **body: Any) -> httpx.Response:
    return await client.post(CHECK, json=_jsonable(body), headers=owner)


def detail(resp: httpx.Response) -> str:
    """The refusal's sentence: a route's detail, or a schema's messages."""
    body = resp.json()
    value = body.get("detail") if isinstance(body, dict) else None
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " | ".join(str(item.get("msg", "")) for item in value if isinstance(item, dict))
    return ""


async def schedule_row(
    client: httpx.AsyncClient, owner: dict[str, str], animal_id: int, template: str
) -> dict[str, Any]:
    resp = await client.get(f"/api/health/schedule/{animal_id}", headers=owner)
    assert resp.status_code == 200, resp.text
    rows: list[dict[str, Any]] = resp.json()["rows"]
    (row,) = [row for row in rows if row["template_name"] == template]
    return row


async def pen_record(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    bucket: str,
    ids: list[int],
    *,
    expect: int | None = None,
    **body: Any,
) -> httpx.Response:
    return await record(
        client,
        owner,
        expect=expect,
        scope="bucket",
        bucket=bucket,
        expected_animal_ids=sorted(ids),
        **body,
    )


# medicine-fu-01: a record giving an antibiotic names the prescribing vet and
# the prescription; the records below that give one say so explicitly.
RX: dict[str, Any] = {"vet_name": "Dr. Rao", "prescription_ref": "RX-1"}


def omit(*pairs: tuple[int, int]) -> list[dict[str, int]]:
    return [{"animal_id": animal_id, "product_id": product_id} for animal_id, product_id in pairs]


def by_animal(resp: httpx.Response) -> dict[int, dict[str, Any]]:
    return {int(event["animal_id"]): event for event in resp.json()}


def plus(day: date, days: int) -> str:
    return (day + timedelta(days=days)).isoformat()


# ---------------------------------------------------------------------------
# A test-local copy of the recogniser before the repair (the subset oracle,
# M-B03 (5)): everything outside [a-z0-9] removed, aliases as substrings,
# word aliases as whole [a-z0-9]+ words. The aliases the two repairs add are
# not in it, and it reads no class stem.
# ---------------------------------------------------------------------------
NEW_ALIASES = frozenset(
    {"streptopenicillin", "furacin", "streppen", "streppenicillin", "penicillinstrep"}
)
# The round-2 repair's aliases: the refused classes' members named without a
# class stem, colistin's injectable form and the stems read as chunk aliases.
CLASS_MEMBER_ALIASES = frozenset(
    {
        "nitrovin",
        "nihydrazone",
        "furazolium",
        "furazidin",
        "nidroxyzone",
        "nimorazole",
        "delamanid",
        "pretomanid",
        "ristocetin",
        "colistimethate",
        # The class stems read as chunk aliases.
        "nidazol",
        "nifur",
        "nitrofur",
    }
)
REPAIR_ALIASES = NEW_ALIASES | CLASS_MEMBER_ALIASES


def flat_reading(text: str) -> tuple[str, ...]:
    flat = re.sub(r"[^a-z0-9]", "", text.lower())
    words = frozenset(re.findall(r"[a-z0-9]+", text.lower()))
    found: set[str] = set()
    for item in ref.SUBSTANCES:
        aliases = [alias for alias in item.substring_aliases if alias not in REPAIR_ALIASES]
        if any(alias in flat for alias in aliases) or any(
            word in words for word in item.whole_words
        ):
            found.add(item.code)
    return ref.ordered(found)


def explained(code: str, text: str) -> bool:
    """A reading beyond the flat one is explained by a word alias glued to
    digits or to a formulation suffix, by one of the repairs' aliases, or by
    a refused class's name stem (round 2)."""
    item = ref.SUBSTANCE_BY_CODE[code]
    runs, spaced = ref.text_runs(text)
    if any(ref.word_in_runs(word, runs) for word in item.whole_words):
        return True
    if any(ref.suffix_stem_in_runs(stem, runs, spaced) for stem in item.suffix_stems):
        return True
    new = [
        alias for alias in (*item.substring_aliases, *item.chunk_aliases) if alias in REPAIR_ALIASES
    ]
    return any(
        ref.alias_in_runs(alias, runs, spaced, chunk_only=alias in item.chunk_aliases)
        for alias in new
    )


# ---------------------------------------------------------------------------
# M-B01 to M-B03: the recogniser, rule D (I22)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Open streptococcal abscess", ()),
        ("E. coli stinking scours", ()),
        ("e coli stinks", ()),
        ("open strep wound", ()),
        ("Pen streptococcal", ()),
        ("Strep, pen 3", ()),
        ("strep pen 2", ()),
        ("Strep, penicillin 5 days", ("penicillin",)),
        ("Penicillin, strep suspected", ("penicillin",)),
        ("Oxytetracycline 200 mg/ml; for E. coli stinking scours", ("oxytetracycline",)),
        ("Oxytetracycline LA for open strep wound", ("oxytetracycline",)),
    ],
)
def test_m_b01_the_words_of_a_text_never_run_together_into_a_drug(
    text: str, expected: tuple[str, ...]
) -> None:
    assert ref.recognized_substances(text) == expected


REFUSED_AS_TODAY = [
    # (a) T07 and the round-1 refused list.
    "Pen Strep",
    "Pen-Strep",
    "Pen/Strep",
    "Pen & Strep",
    "Pen, Strep",
    "Pen+Strep",
    "PenStrep",
    "Inj.Penstrep",
    "Strepto-Pen",
    "Strepto pen 4",
    "Pen\nStrep",
    "Co trimoxazole",
    "Sulpha Trimethoprim",
    "Septran DS",
    "Metro gyl",
    "Metrogyl400",
    "Colistin sulphate",
    "Coli-stin",
    "Dihydro streptomycin",
    "Procaine penicillin + Streptomycin",
    # (b) Glued strengths and suffixes.
    "Co-trimoxazole480",
    "Pen-Strep2.5g",
    "Pen strep2.5g",
    "Metro gyl400",
    "Vanco mycin500",
    "Pen-StrepLA",
    "Pen StrepLA",
    "Co trimoxazoleDS",
    "InjPen Strep",
    "Pen Streps",
    "2.5gPen-Strep",
]


@pytest.mark.parametrize("text", REFUSED_AS_TODAY)
def test_m_b02_every_banned_spelling_is_refused_as_before(text: str) -> None:
    reading = ref.recognized_substances(text)
    assert reading == flat_reading(text), text
    assert ref.prohibited_in(reading), text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # (c) New readings.
        ("Strepto-Penicillin", ("penicillin", "streptomycin")),
        ("Strepto penicillin", ("penicillin", "streptomycin")),
        ("Strep-Pen", ("streptomycin",)),
        ("Strep-Penicillin", ("penicillin", "streptomycin")),
        ("Penicillin-Strep", ("penicillin", "streptomycin")),
        ("Furacin ointment", ("nitrofuran",)),
        ("Septran480", ("sulphamethoxazole",)),
        ("SeptranDS", ("sulphamethoxazole",)),
        ("BactrimDS", ("sulphamethoxazole",)),
        ("Neomec10", ("ivermectin",)),
        ("Butox250", ("deltamethrin",)),
        ("ButoxVet", ("deltamethrin",)),
        ("Ethion50", ("ethion",)),
        ("Tylan200", ("tylosin",)),
        ("Bay cox5%", ("toltrazuril",)),
        ("Clos antel10%", ("closantel",)),
        # (d) As before.
        ("Strep pen 2.5g", ()),
        # (e) Residual false refusals, on the owner's alias review.
        ("Isolation pen strep infection", ("streptomycin",)),
        ("Kid pen: strep", ("streptomycin",)),
        ("Kid pen; strep suspected", ("streptomycin",)),
        ("Open-streptococcal abscess", ("streptomycin",)),
        ("kid pen streps", ("streptomycin",)),
        ("Strep-pending", ("streptomycin",)),
        # (f) Residual miss.
        ("XPen Strep", ()),
        # (g) Never joined.
        ("pen 2 strep", ()),
        ("Pen 2 strep infection", ()),
        ("Strep, pen 3", ()),
        ("strep pen 2", ()),
    ],
)
def test_m_b02_the_pinned_readings_of_rule_d(text: str, expected: tuple[str, ...]) -> None:
    assert ref.recognized_substances(text) == expected


def _substring_aliases() -> list[tuple[str, str, bool]]:
    return [
        (item.code, alias, chunk)
        for item in ref.SUBSTANCES
        for alias, chunk in (
            *((alias, False) for alias in item.substring_aliases),
            *((alias, True) for alias in item.chunk_aliases),
        )
    ]


def test_m_b03_split_aliases_read_only_where_a_word_can_name_them() -> None:
    tails = ("400", "2.5g", "480mg", "5%", "la", "ds", "s", "vet")
    banned = refused = 0
    for code, alias, chunk in _substring_aliases():
        for k in range(1, len(alias)):
            head, rest = alias[:k], alias[k:]
            spaced = ref.text_runs(f"{head} {rest}")
            joined = ref.text_runs(f"{head}-{rest}")
            # (1) A space between whole words reads; a chunk alias only within
            # one chunk.
            assert ref.alias_in_runs(alias, *joined, chunk_only=chunk), (alias, k)
            assert ref.alias_in_runs(alias, *spaced, chunk_only=chunk) is (not chunk), (alias, k)
            # (2) Never inside other words.
            assert not ref.alias_in_runs(
                alias, *ref.text_runs(f"x{head} {rest}y"), chunk_only=chunk
            ), (alias, k)
            # (3) Separators and a glued strength or formulation suffix.
            for sep in (" ", "-", "/", "."):
                if chunk and sep == " ":
                    continue
                for tail in tails:
                    text = f"{head}{sep}{rest}{tail}"
                    assert code in ref.recognized_substances(text), text
                    if ref.PROHIBITED in ref.SUBSTANCE_BY_CODE[code].classes:
                        banned += 1
                        refused += bool(ref.prohibited_in(ref.recognized_substances(text)))
    assert banned > 0 and refused == banned


def test_m_b03_rule_d_reads_no_more_than_before_unless_explained() -> None:
    texts: list[str] = [*REFUSED_AS_TODAY]
    for _code, alias, _chunk in _substring_aliases():
        for k in range(1, len(alias)):
            for sep in (" ", "-", "/", "."):
                texts.extend(
                    f"{alias[:k]}{sep}{alias[k:]}{tail}" for tail in ("", "400", "la", "s")
                )
    texts.extend(
        [
            "Open streptococcal abscess",
            "E. coli stinking scours",
            "Oxytetracycline LA for open strep wound",
            "Strepto-Penicillin",
            "Septran480",
            "SeptranDS",
            "ButoxVet",
            "ethions",
            "Furacin ointment",
            # Round 2: the refused classes read whole.
            "Satranidazole 300 mg",
            "Nifuroxazide 200 mg",
            "Nitrofural 0.2% ointment",
            "Telavancin injection",
            "Nimorazole",
            "Colistimethate sodium",
            "Advancing foot rot",
        ]
    )
    for text in texts:
        beyond = set(ref.recognized_substances(text)) - set(flat_reading(text))
        for code in beyond:
            assert explained(code, text), (text, code)


# ---------------------------------------------------------------------------
# M-B04 to M-B06: what the records and the register read
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "target",
    [
        "Open streptococcal abscess",
        "E. coli stinking scours",
        "Strep, pen 3",
        "strep pen 2",
        "Penicillin, strep suspected",
    ],
)
async def test_m_b04_a_disease_target_never_refuses_a_legal_treatment(
    client: httpx.AsyncClient, target: str
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "RP-04")
    d = days_ago(1)
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="TREATMENT",
            date=d,
            product_name="Oxytetracycline LA",
            route="IM",
            disease_target=target,
            **RX,
        )
    ).json()
    assert event["substances"] == ["oxytetracycline"]
    assert event["withdrawal_until"] == plus(d, 28)


async def test_m_b05_banned_spellings_are_refused_and_a_scours_label_registers(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "RP-05")
    for name, route, banned in (
        ("Pen Strep", "IM", ["streptomycin"]),
        ("Pen/Strep", "IM", ["streptomycin"]),
        ("Pen strep2.5g", "IM", ["streptomycin"]),
        ("Pen StrepLA", "IM", ["streptomycin"]),
        ("Strep-Pen", "IM", ["streptomycin"]),
        ("Strep-Penicillin", "IM", ["streptomycin"]),
        ("Strepto penicillin", "IM", ["streptomycin"]),
        ("Co-trimoxazole480", "ORAL", ["sulphamethoxazole"]),
        ("Co trimoxazoleDS", "ORAL", ["sulphamethoxazole"]),
        ("SeptranDS", "ORAL", ["sulphamethoxazole"]),
    ):
        resp = await record(
            client,
            owner,
            expect=422,
            animal_id=goat["id"],
            type="TREATMENT",
            product_name=name,
            route=route,
        )
        assert reason(resp) == "PROHIBITED_MEDICINE", name
        assert resp.json()["params"]["substances"] == banned, name
    assert await stored(goat["id"]) == []
    septran = await register_product(
        client, owner, "Septran480", composition="Co-trimoxazole480mg", expect=422
    )
    assert septran["reason"] == "PROHIBITED_MEDICINE"
    oxytet = await register_product(
        client,
        owner,
        "Oxytet LA",
        route="IM",
        composition="Oxytetracycline 200 mg/ml for E. coli stinking scours",
        ingredients=[("oxytetracycline", 200)],
    )
    assert oxytet["hold"]["days"] == 28 and oxytet["hold"]["rule"] == "TABLE"


async def test_m_b06_the_orm_default_and_glued_drench_names(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await make_goat(client, owner, "RP-06")
    async with get_sessionmaker()() as db:
        db.add_all(
            [
                HealthEvent(
                    farm_id=farm_id,
                    animal_id=goat["id"],
                    date=days_ago(40),
                    type="TREATMENT",
                    product_name="Open strep wound spray",
                ),
                HealthEvent(
                    farm_id=farm_id,
                    animal_id=goat["id"],
                    date=days_ago(40),
                    type="TREATMENT",
                    product_name="Ivermectin 1% injection",
                ),
            ]
        )
        await db.commit()
    rows = {row.product_name: list(row.substances) for row in await stored(goat["id"])}
    assert rows["Open strep wound spray"] == []
    assert rows["Ivermectin 1% injection"] == ["ivermectin"]
    assert ref.gives_drench("TREATMENT", rows["Ivermectin 1% injection"])
    kid = await make_goat(client, owner, "RP-06K", age_days=40)
    (baycox,) = (
        await record(
            client,
            owner,
            animal_id=kid["id"],
            type="TREATMENT",
            product_name="Bay cox5%",
            disease_target="scours",
        )
    ).json()
    assert baycox["substances"] == ["toltrazuril"]
    assert baycox["withdrawal_until"] == plus(today(), 116)
    assert baycox["manure_heap_until"] == plus(today(), 42)
    first = days_ago(10)
    (closantel,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="DEWORMING",
            date=first,
            product_name="Clos antel10%",
        )
    ).json()
    assert closantel["substances"] == ["closantel"]
    assert closantel["withdrawal_until"] == plus(first, 56)
    again = await record(
        client,
        owner,
        expect=409,
        animal_id=goat["id"],
        type="DEWORMING",
        product_name="Clos antel10%",
    )
    assert reason(again) == "MEDICINE_CAUTION"
    assert again.json()["params"]["kinds"] == ["SALICYLANILIDE_REPEAT"]


# ---------------------------------------------------------------------------
# M-B14 to M-B17: omissions keep each goat's programme and never touch a
# vaccine (I18)
# ---------------------------------------------------------------------------
async def test_m_b14_a_vaccination_never_leaves_a_vaccine_out_for_one_goat(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    ovac = await register_product(
        client, owner, "Raksha-Ovac", kind="VACCINE", route="IM", programmes=["FMD"]
    )
    clostrivax = await register_product(
        client, owner, "Clostrivax", kind="VACCINE", route="SC", programmes=["Enterotoxaemia (ET)"]
    )
    goats = sorted([(await make_goat(client, owner, f"RP-14-{n}"))["id"] for n in range(2)])
    body: dict[str, Any] = {
        "type": "VACCINE",
        "product_ids": [ovac["id"], clostrivax["id"]],
        "omitted_products": omit((goats[1], ovac["id"])),
    }
    refused = await pen_record(client, owner, "FOUNDATION", goats, expect=422, **body)
    assert detail(refused) == medicine_service.OMISSION_VACCINE_DETAIL
    checked = await check(client, owner, scope="bucket", animal_ids=goats, **body)
    assert checked.status_code == 422, checked.text
    assert detail(checked) == medicine_service.OMISSION_VACCINE_DETAIL
    assert (await schedule_row(client, owner, goats[1], "FMD"))["last_done"] is None
    assert await stored(goats[1]) == []
    del body["omitted_products"]
    saved = await pen_record(client, owner, "FOUNDATION", goats, expect=201, **body)
    assert len(saved.json()) == 2
    assert (await schedule_row(client, owner, goats[1], "FMD"))["last_done"] == today().isoformat()


async def test_m_b15_every_kid_on_the_drench_keeps_a_coccidiosis_medicine(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    toltranil = await register_product(
        client, owner, "Toltranil 2.5%", ingredients=[("toltrazuril", 25)]
    )
    oxy = await register_product(
        client, owner, "Oxy LA", route="IM", ingredients=[("oxytetracycline", 200)]
    )
    amprolium = await register_product(
        client, owner, "Amprolium 20%", ingredients=[("amprolium", 200)]
    )
    coxi = await register_product(client, owner, "Coxi-X", composition="Coxi-X powder")
    kids = sorted(
        [
            (await make_goat(client, owner, f"RP-15-{n}", bucket="FEMALE_KIDS", age_days=40))["id"]
            for n in range(8)
        ]
    )
    # medicine-fu-01: the oxytetracycline sets name the vet and the prescription.
    drench: dict[str, Any] = {"type": "TREATMENT", "schedule_template_name": DRENCH, **RX}
    # 1. Kid A left out of the only coccidiostat.
    one = await pen_record(
        client,
        owner,
        "FEMALE_KIDS",
        kids[0:2],
        product_ids=[toltranil["id"], oxy["id"]],
        omitted_products=omit((kids[0], toltranil["id"])),
        **drench,
    )
    assert one.status_code == 422, one.text
    assert detail(one) == medicine_service.OMISSION_PROGRAMME_DETAIL
    # 2. Left out of the antibiotic: she keeps the toltrazuril, its hold, its
    # heap and the programme's credit.
    two = by_animal(
        await pen_record(
            client,
            owner,
            "FEMALE_KIDS",
            kids[0:2],
            expect=201,
            product_ids=[toltranil["id"], oxy["id"]],
            omitted_products=omit((kids[0], oxy["id"])),
            **drench,
        )
    )
    assert two[kids[0]]["substances"] == ["toltrazuril"]
    assert two[kids[0]]["withdrawal_until"] == plus(today(), 116)
    assert two[kids[0]]["manure_heap_until"] == plus(today(), 42)
    for kid in kids[0:2]:
        row = await schedule_row(client, owner, kid, DRENCH)
        assert row["last_done"] == today().isoformat(), row
    # 3. An antibiotic alone is no coccidiosis medicine.
    three = await pen_record(
        client, owner, "FEMALE_KIDS", kids[2:4], product_ids=[oxy["id"]], **drench
    )
    assert three.status_code == 422, three.text
    assert detail(three) == medicine_service.PROGRAMME_COCCIDIOSTAT_DETAIL
    # 4. A registered product of unknown ingredients may be one: the floor
    # and the heap.
    four = by_animal(
        await pen_record(
            client, owner, "FEMALE_KIDS", kids[2:4], expect=201, product_ids=[coxi["id"]], **drench
        )
    )
    assert four[kids[2]]["withdrawal_until"] == plus(today(), 116)
    assert four[kids[2]]["manure_heap_until"] == plus(today(), 42)
    # 5. Crossed omissions of two coccidiostats: each kid keeps hers.
    five = by_animal(
        await pen_record(
            client,
            owner,
            "FEMALE_KIDS",
            kids[4:6],
            expect=201,
            product_ids=[toltranil["id"], amprolium["id"]],
            omitted_products=omit((kids[4], amprolium["id"]), (kids[5], toltranil["id"])),
            **drench,
        )
    )
    assert five[kids[4]]["substances"] == ["toltrazuril"]
    assert five[kids[4]]["withdrawal_until"] == plus(today(), 116)
    assert five[kids[4]]["manure_heap_until"] == plus(today(), 42)
    assert five[kids[5]]["substances"] == ["amprolium"]
    assert five[kids[5]]["withdrawal_until"] == plus(today(), 32)
    for kid in kids[4:6]:
        assert (await schedule_row(client, owner, kid, DRENCH))["last_done"] == today().isoformat()


async def test_m_b16_every_goat_of_a_deworming_keeps_a_dewormer(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    oxy = await register_product(
        client, owner, "Oxy LA", route="IM", ingredients=[("oxytetracycline", 200)]
    )
    liver = await register_product(client, owner, "Liver tonic")
    tonic_x = await register_product(client, owner, "Tonic X")
    tonic_y = await register_product(client, owner, "Tonic Y")
    goats = sorted([(await make_goat(client, owner, f"RP-16-{n}"))["id"] for n in range(12)])
    # medicine-fu-01: the oxytetracycline sets name the vet and the prescription.
    deworm: dict[str, Any] = {"type": "DEWORMING", **RX}
    cases: list[tuple[list[int], list[int], list[dict[str, int]], int, str | None]] = [
        (goats[0:2], [fen["id"], oxy["id"]], omit((goats[0], fen["id"])), 422, "omission"),
        (goats[0:2], [fen["id"], oxy["id"]], omit((goats[0], oxy["id"])), 201, None),
        (goats[2:4], [oxy["id"]], [], 422, "dewormer"),
        (goats[4:6], [fen["id"], liver["id"]], omit((goats[4], fen["id"])), 422, "omission"),
        (goats[6:8], [tonic_x["id"], tonic_y["id"]], omit((goats[6], tonic_x["id"])), 201, None),
        (goats[8:10], [tonic_x["id"], oxy["id"]], omit((goats[8], tonic_x["id"])), 422, "omission"),
    ]
    for pen, products, omitted, status, why in cases:
        extra: dict[str, Any] = {"omitted_products": omitted} if omitted else {}
        resp = await pen_record(
            client, owner, "FOUNDATION", pen, product_ids=products, **deworm, **extra
        )
        assert resp.status_code == status, (products, omitted, resp.text)
        if why == "omission":
            assert detail(resp) == medicine_service.OMISSION_PROGRAMME_DETAIL
        elif why == "dewormer":
            assert detail(resp) == medicine_service.PROGRAMME_DEWORMER_DETAIL
    assert (await schedule_row(client, owner, goats[0], "Deworming"))["last_done"] == (
        today().isoformat()
    )


async def test_m_b17_omissions_outside_a_programme_and_the_coccidiosis_floor(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    tonic_x = await register_product(client, owner, "Tonic X")
    tonic_y = await register_product(client, owner, "Tonic Y")
    toltranil = await register_product(
        client, owner, "Toltranil 2.5%", ingredients=[("toltrazuril", 25)]
    )
    oxy = await register_product(
        client, owner, "Oxy LA", route="IM", ingredients=[("oxytetracycline", 200)]
    )
    goats = sorted([(await make_goat(client, owner, f"RP-17-{n}"))["id"] for n in range(2)])
    await pen_record(
        client,
        owner,
        "FOUNDATION",
        goats,
        expect=201,
        type="VITAMIN",
        product_ids=[tonic_x["id"], tonic_y["id"]],
        omitted_products=omit((goats[0], tonic_x["id"])),
    )
    kids = sorted(
        [
            (await make_goat(client, owner, f"RP-17K-{n}", bucket="FEMALE_KIDS", age_days=40))["id"]
            for n in range(2)
        ]
    )
    rows = by_animal(
        await pen_record(
            client,
            owner,
            "FEMALE_KIDS",
            kids,
            expect=201,
            type="TREATMENT",
            disease_target="Coccidiosis",
            product_ids=[toltranil["id"], oxy["id"]],
            omitted_products=omit((kids[1], toltranil["id"])),
            **RX,
        )
    )
    assert rows[kids[1]]["substances"] == ["oxytetracycline"]
    assert rows[kids[1]]["withdrawal_until"] == plus(today(), 116)
    assert rows[kids[1]]["manure_heap_until"] == plus(today(), 42)


# ---------------------------------------------------------------------------
# M-B19 to M-B21, M-B33, M-B38: 'No medicine was given' is never a
# programme's dose or a coccidiosis treatment (I19), one programme identity
# (I28)
# ---------------------------------------------------------------------------
async def test_m_b19_no_medicine_on_the_drench_is_refused_and_nothing_counts(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    kid = await make_goat(client, owner, "RP-19", bucket="FEMALE_KIDS", age_days=40)
    before = await schedule_row(client, owner, kid["id"], DRENCH)
    resp = await record(
        client,
        owner,
        expect=422,
        animal_id=kid["id"],
        type="TREATMENT",
        schedule_template_name=DRENCH,
        disease_target="Coccidiosis",
        no_medicine_given=True,
    )
    assert detail(resp) == medicine_service.NO_MEDICINE_PROGRAMME_DETAIL
    assert await stored(kid["id"]) == []
    assert await schedule_row(client, owner, kid["id"], DRENCH) == before


COCCIDIOSIS_TARGETS = [
    "Coccidiosis",
    "Anti-coccidial drench given",
    "2coccidiosis",
    "Anticoccidial",
    "Anticoccidial drench",
    "Coccidosis",
    "Eimeria infection",
    "కాక్సిడియోసిస్",
]


async def test_m_b20_coccidiosis_in_any_spelling_is_held_and_never_no_medicine(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "RP-20")
    for target in COCCIDIOSIS_TARGETS:
        refused = await record(
            client,
            owner,
            expect=422,
            animal_id=goat["id"],
            type="TREATMENT",
            disease_target=target,
            no_medicine_given=True,
        )
        assert detail(refused) == medicine_service.NO_MEDICINE_PROGRAMME_DETAIL, target
    (hoof,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="TREATMENT",
            disease_target="Hoof trim",
            no_medicine_given=True,
        )
    ).json()
    assert hoof["withdrawal_until"] is None
    for n, target in enumerate(COCCIDIOSIS_TARGETS):
        other = await make_goat(client, owner, f"RP-20-{n}")
        (held,) = (
            await record(
                client, owner, animal_id=other["id"], type="TREATMENT", disease_target=target
            )
        ).json()
        assert held["withdrawal_until"] == plus(today(), 116), target
        assert held["manure_heap_until"] == plus(today(), 42), target
    kid = await make_goat(client, owner, "RP-20K", bucket="FEMALE_KIDS", age_days=40)
    refused = await record(
        client,
        owner,
        expect=422,
        animal_id=kid["id"],
        type="TREATMENT",
        schedule_template_name="Anticoccidial drench",
        no_medicine_given=True,
    )
    assert detail(refused) == medicine_service.NO_MEDICINE_PROGRAMME_DETAIL
    (free,) = (
        await record(
            client,
            owner,
            animal_id=kid["id"],
            type="TREATMENT",
            schedule_template_name="Anticoccidial drench",
        )
    ).json()
    assert free["withdrawal_until"] == plus(today(), 116)
    assert free["manure_heap_until"] == plus(today(), 42)
    assert free["schedule_template_name"] == "Anticoccidial drench"
    (row,) = [event for event in await stored(kid["id"]) if event.id == free["id"]]
    assert row.schedule_template_id is None
    assert (await schedule_row(client, owner, kid["id"], DRENCH))["last_done"] is None


async def test_m_b21_the_check_refuses_no_medicine_as_the_write_does(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    kid = await make_goat(client, owner, "RP-21", bucket="FEMALE_KIDS", age_days=40)
    for body, expected in (
        ({"schedule_template_name": DRENCH}, medicine_service.NO_MEDICINE_PROGRAMME_DETAIL),
        (
            {"schedule_template_name": "anti-coccidial drench"},
            medicine_service.NO_MEDICINE_PROGRAMME_DETAIL,
        ),
        ({"disease_target": "Coccidiosis"}, medicine_service.NO_MEDICINE_PROGRAMME_DETAIL),
        ({"disease_target": "Anticoccidial"}, medicine_service.NO_MEDICINE_PROGRAMME_DETAIL),
        ({"disease_target": "Oxytetracycline"}, medicine_service.NO_MEDICINE_DETAIL),
        ({"type": "DEWORMING"}, medicine_service.NO_MEDICINE_DETAIL),
    ):
        resp = await check(
            client,
            owner,
            **{"type": "TREATMENT", "animal_ids": [kid["id"]], "no_medicine_given": True, **body},
        )
        assert resp.status_code == 422, (body, resp.text)
        assert detail(resp) == expected, body


async def _fluke_programme() -> int:
    async with get_sessionmaker()() as db:
        template = VaccineTemplate(
            name="Fluke treatment",
            event_type="TREATMENT",
            programme_tier="TRIGGERED",
            timing_note="When the vet finds fluke eggs",
        )
        db.add(template)
        await db.commit()
        return template.id


async def test_m_b33_no_medicine_is_never_a_treatment_programmes_dose(
    client: httpx.AsyncClient,
) -> None:
    from app.api._shared import ANTI_COCCIDIAL_PROGRAMME

    async with get_sessionmaker()() as db:
        seeded = set(
            (
                await db.execute(
                    select(VaccineTemplate.name).where(VaccineTemplate.event_type == "TREATMENT")
                )
            ).scalars()
        )
    assert seeded == {DRENCH}
    assert ANTI_COCCIDIAL_PROGRAMME == medicine_service.ANTI_COCCIDIAL_TEMPLATE == DRENCH
    owner = await owner_with_farm(client)
    fluke = await _fluke_programme()
    oxy = await register_product(
        client, owner, "Oxy LA", route="IM", ingredients=[("oxytetracycline", 200)]
    )
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    goats = sorted([(await make_goat(client, owner, f"RP-33-{n}"))["id"] for n in range(4)])
    # (2) Another TREATMENT programme.
    refused = await record(
        client,
        owner,
        expect=422,
        animal_id=goats[0],
        type="TREATMENT",
        schedule_template_name="Fluke treatment",
        no_medicine_given=True,
    )
    assert detail(refused) == medicine_service.NO_MEDICINE_PROGRAMME_DETAIL
    (linked,) = (
        await record(
            client,
            owner,
            animal_id=goats[0],
            type="TREATMENT",
            schedule_template_name="Fluke treatment",
            product_ids=[oxy["id"]],
            **RX,
        )
    ).json()
    assert linked["withdrawal_until"] == plus(today(), 28)
    assert linked["manure_heap_until"] is None
    (row,) = [event for event in await stored(goats[0]) if event.id == linked["id"]]
    assert row.schedule_template_id == fluke
    await pen_record(
        client,
        owner,
        "FOUNDATION",
        goats[1:3],
        expect=201,
        type="TREATMENT",
        schedule_template_name="Fluke treatment",
        product_ids=[oxy["id"], fen["id"]],
        omitted_products=omit((goats[1], oxy["id"])),
        **RX,
    )
    # (3) The same three records on the anti-coccidial drench.
    refused = await record(
        client,
        owner,
        expect=422,
        animal_id=goats[3],
        type="TREATMENT",
        schedule_template_name=DRENCH,
        no_medicine_given=True,
    )
    assert detail(refused) == medicine_service.NO_MEDICINE_PROGRAMME_DETAIL
    refused = await record(
        client,
        owner,
        expect=422,
        animal_id=goats[3],
        type="TREATMENT",
        schedule_template_name=DRENCH,
        product_ids=[oxy["id"]],
    )
    assert detail(refused) == medicine_service.PROGRAMME_COCCIDIOSTAT_DETAIL
    # No coccidiostat among the products: the record's programme rule
    # refuses it before the omissions are read (I30).
    refused = await pen_record(
        client,
        owner,
        "FOUNDATION",
        goats[1:3],
        expect=422,
        type="TREATMENT",
        schedule_template_name=DRENCH,
        product_ids=[oxy["id"], fen["id"]],
        omitted_products=omit((goats[1], oxy["id"])),
    )
    assert detail(refused) == medicine_service.PROGRAMME_COCCIDIOSTAT_DETAIL


@pytest.mark.parametrize(
    "spelling", ["anti-coccidial drench", "Anti-Coccidial Drench", "Anti-coccidial  drench"]
)
async def test_m_b38_a_treatment_names_the_drench_one_way(
    client: httpx.AsyncClient, spelling: str
) -> None:
    owner = await owner_with_farm(client)
    oxy = await register_product(
        client, owner, "Oxy LA", route="IM", ingredients=[("oxytetracycline", 200)]
    )
    toltranil = await register_product(
        client, owner, "Toltranil 2.5%", ingredients=[("toltrazuril", 25)]
    )
    kid = await make_goat(client, owner, "RP-38", bucket="FEMALE_KIDS", age_days=40)
    base: dict[str, Any] = {"type": "TREATMENT", "schedule_template_name": spelling}
    refused = await record(
        client, owner, expect=422, animal_id=kid["id"], no_medicine_given=True, **base
    )
    assert detail(refused) == medicine_service.NO_MEDICINE_PROGRAMME_DETAIL
    checked = await check(client, owner, animal_ids=[kid["id"]], no_medicine_given=True, **base)
    assert checked.status_code == 422 and detail(checked) == detail(refused)
    refused = await record(
        client, owner, expect=422, animal_id=kid["id"], product_ids=[oxy["id"]], **base
    )
    assert detail(refused) == medicine_service.PROGRAMME_COCCIDIOSTAT_DETAIL
    checked = await check(client, owner, animal_ids=[kid["id"]], product_ids=[oxy["id"]], **base)
    assert checked.status_code == 422 and detail(checked) == detail(refused)
    (event,) = (
        await record(client, owner, animal_id=kid["id"], product_ids=[toltranil["id"]], **base)
    ).json()
    assert event["schedule_template_name"] == DRENCH
    assert event["withdrawal_until"] == plus(today(), 116)
    assert event["manure_heap_until"] == plus(today(), 42)
    async with get_sessionmaker()() as db:
        drench_id = (
            await db.execute(select(VaccineTemplate.id).where(VaccineTemplate.name == DRENCH))
        ).scalar_one()
    (row,) = [item for item in await stored(kid["id"]) if item.id == event["id"]]
    assert row.schedule_template_id == drench_id
    assert (await schedule_row(client, owner, kid["id"], DRENCH))["last_done"] == (
        today().isoformat()
    )


async def test_m_b38_other_schedule_names_stay_free_text(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "RP-38F")
    for name in ("Vet follow-up", "Clinic re-check"):
        (event,) = (
            await record(
                client,
                owner,
                animal_id=goat["id"],
                type="TREATMENT",
                schedule_template_name=name,
                product_name="Oxytetracycline",
                **RX,
            )
        ).json()
        assert event["schedule_template_name"] == name
        (row,) = [item for item in await stored(goat["id"]) if item.id == event["id"]]
        assert row.schedule_template_id is None


# ---------------------------------------------------------------------------
# M-B22, M-B23: an archived product's typed name keeps its hold (I21)
# ---------------------------------------------------------------------------
async def _archive(client: httpx.AsyncClient, owner: dict[str, str], product_id: int) -> None:
    resp = await client.post(f"/api/health/medicines/{product_id}/archive", headers=owner)
    assert resp.status_code == 200, resp.text


async def test_m_b22_an_archived_vaccines_name_holds_in_the_write_and_the_check(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "RP-22")
    vaccine = await register_product(
        client, owner, "Oil HS vaccine", kind="VACCINE", route="SC", goat=21, longest=21
    )
    await _archive(client, owner, vaccine["id"])
    d = days_ago(2)
    checked = await check(
        client,
        owner,
        type="VACCINE",
        date=d,
        animal_ids=[goat["id"]],
        product_name="oil hs vaccine",
        disease_target="HS",
    )
    assert checked.status_code == 200, checked.text
    withdrawal = checked.json()["withdrawal"]
    assert (withdrawal["days"], withdrawal["rule"], withdrawal["source_product_id"]) == (
        21,
        "UNREGISTERED",
        vaccine["id"],
    )
    assert checked.json()["effective_until"] == plus(d, 21)
    (event,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="VACCINE",
            date=d,
            product_name="oil hs vaccine",
            disease_target="HS",
        )
    ).json()
    assert event["products"] == []
    assert event["withdrawal_until"] == plus(d, 21)
    assert event["withdrawal_rule"] == "UNREGISTERED"


async def test_m_b23_archived_vaccines_by_name(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goats = [(await make_goat(client, owner, f"RP-23-{n}"))["id"] for n in range(5)]
    nil = await register_product(
        client, owner, "Nil vaccine", kind="VACCINE", route="SC", goat=0, nil=True
    )
    cattle = await register_product(
        client, owner, "Cattle vaccine", kind="VACCINE", route="SC", longest=14
    )
    twice_a = await register_product(
        client, owner, "Twice vaccine", kind="VACCINE", route="SC", goat=21
    )
    await _archive(client, owner, twice_a["id"])
    twice_b = await register_product(
        client, owner, "Twice vaccine", kind="VACCINE", route="SC", goat=45
    )
    for product in (nil, cattle, twice_b):
        await _archive(client, owner, product["id"])
    shared_old = await register_product(
        client, owner, "Shared vaccine", kind="VACCINE", route="SC", goat=60
    )
    await _archive(client, owner, shared_old["id"])
    shared = await register_product(
        client, owner, "Shared vaccine", kind="VACCINE", route="SC", goat=7
    )
    fmd = await register_product(
        client, owner, "Old FMD vaccine", kind="VACCINE", route="IM", programmes=["FMD"]
    )
    await _archive(client, owner, fmd["id"])

    async def vaccinate(goat: int, name: str) -> dict[str, Any]:
        (event,) = (
            await record(client, owner, animal_id=goat, type="VACCINE", product_name=name)
        ).json()
        found: dict[str, Any] = event
        return found

    assert (await vaccinate(goats[0], "Nil vaccine"))["withdrawal_until"] is None
    assert (await vaccinate(goats[1], "Cattle vaccine"))["withdrawal_until"] == plus(today(), 28)
    assert (await vaccinate(goats[2], "Twice vaccine"))["withdrawal_until"] == plus(today(), 45)
    linked = await vaccinate(goats[3], "shared vaccine")
    assert [product["product_id"] for product in linked["products"]] == [shared["id"]]
    assert linked["withdrawal_until"] == plus(today(), 7)
    blank = await vaccinate(goats[4], "Old FMD vaccine")
    assert (blank["disease_target"] or "") == ""


# ---------------------------------------------------------------------------
# M-B24: the dose day of a seller's dose and a banned drug already given (I24)
# ---------------------------------------------------------------------------
async def test_m_b24_the_dose_day_matters_only_where_the_write_takes_one(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = await make_goat(client, owner, "RP-24B", purchase_date=days_ago(1).isoformat())
    goat = await make_goat(client, owner, "RP-24")
    d = days_ago(3)
    seller = {
        "type": "DEWORMING",
        "date": d,
        "product_name": "Closantel",
        "given_before_purchase": True,
    }
    banned = {
        "type": "TREATMENT",
        "date": d,
        "product_name": "Metronidazole",
        "prohibited_already_given": True,
    }
    plain = {"type": "DEWORMING", "date": d, "product_name": "Fenbendazole"}
    for body, animal, matters in (
        (seller, bought["id"], False),
        (banned, goat["id"], False),
        (plain, goat["id"], True),
    ):
        resp = await check(client, owner, animal_ids=[animal], **body)
        assert resp.status_code == 200, resp.text
        assert resp.json()["dose_day_matters"] is matters, body
    exam = {"type": "EXAM", "date": d, "product_name": "Eyelid check"}
    for body, animal, words in (
        (seller, bought["id"], "dosed_on does not apply to a seller's dose or a banned drug"),
        (banned, goat["id"], "dosed_on does not apply to a seller's dose or a banned drug"),
        (exam, goat["id"], "dosed_on does not apply to an exam"),
    ):
        checked = await check(client, owner, animal_ids=[animal], dosed_on=today(), **body)
        assert checked.status_code == 422, (body, checked.text)
        assert words in detail(checked), detail(checked)
        written = await record(
            client, owner, expect=422, animal_id=animal, dosed_on=today(), **body
        )
        assert words in detail(written), detail(written)


# ---------------------------------------------------------------------------
# M-B25, M-B26: the pre-write readers see a registered vaccine's programmes
# ---------------------------------------------------------------------------
async def test_m_b25_the_et_repeat_check_reads_picked_vaccines(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "RP-25")
    clostrivax = await register_product(
        client, owner, "Clostrivax", kind="VACCINE", route="SC", programmes=["Enterotoxaemia (ET)"]
    )
    tonic = await register_product(client, owner, "Tonic X")
    given = days_ago(5)
    await record(
        client,
        owner,
        animal_id=goat["id"],
        type="VACCINE",
        date=given,
        disease_target="Enterotoxaemia (ET)",
        schedule_template_name="Enterotoxaemia (ET)",
    )

    async def ask(product_ids: str) -> httpx.Response:
        return await client.get(
            "/api/health/events/et-repeat-check",
            params={"animal_id": goat["id"], "product_ids": product_ids},
            headers=owner,
        )

    found = await ask(str(clostrivax["id"]))
    assert found.status_code == 200, found.text
    assert found.json()["gives_et"] is True
    assert [dose["date"] for dose in found.json()["recent_et_doses"]] == [given.isoformat()]
    assert (await ask("999999")).status_code == 422
    assert (await ask(str(tonic["id"]))).status_code == 422
    twice = await ask(f"{clostrivax['id']},{clostrivax['id']}")
    assert twice.status_code == 200 and twice.json()["gives_et"] is False


async def test_m_b26_pen_reviews_and_the_gap_check_read_a_vaccines_programmes(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    clovax = await register_product(
        client, owner, "Clovax", kind="VACCINE", route="IM", programmes=["FMD"]
    )
    clostrivax = await register_product(
        client, owner, "Clostrivax", kind="VACCINE", route="SC", programmes=["Enterotoxaemia (ET)"]
    )
    drenched = sorted([(await make_goat(client, owner, f"RP-26D-{n}"))["id"] for n in range(2)])
    for goat in drenched:
        await record(
            client,
            owner,
            animal_id=goat,
            type="DEWORMING",
            date=days_ago(3),
            product_name="Fenbendazole",
        )
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "repeat_check": {
                "type": "VACCINE",
                "date": today().isoformat(),
                "product_ids": [clovax["id"]],
            },
        },
        headers=owner,
    )
    assert review.status_code == 200, review.text
    assert {gap["animal_id"] for gap in review.json()["drench_vaccine_gaps"]} == set(drenched)
    gap = await client.get(
        "/api/health/events/drench-gap-check",
        params={"animal_id": drenched[0], "type": "VACCINE", "product_ids": str(clovax["id"])},
        headers=owner,
    )
    assert gap.status_code == 200, gap.text
    assert [item["animal_id"] for item in gap.json()["drench_vaccine_gaps"]] == [drenched[0]]
    owner_b = await owner_with_farm(client, email="b@farm.in", farm_name="Beta Farm")
    clostrivax_b = await register_product(
        client,
        owner_b,
        "Clostrivax",
        kind="VACCINE",
        route="SC",
        programmes=["Enterotoxaemia (ET)"],
    )
    assert clostrivax_b["id"] != clostrivax["id"]
    given = days_ago(5)
    et_goats = sorted([(await make_goat(client, owner_b, f"RP-26E-{n}"))["id"] for n in range(2)])
    for goat in et_goats:
        await record(
            client,
            owner_b,
            animal_id=goat,
            type="VACCINE",
            date=given,
            disease_target="Enterotoxaemia (ET)",
            schedule_template_name="Enterotoxaemia (ET)",
        )
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "repeat_check": {
                "type": "VACCINE",
                "date": today().isoformat(),
                "product_ids": [clostrivax_b["id"]],
            },
        },
        headers=owner_b,
    )
    assert review.status_code == 200, review.text
    assert {dose["animal_id"] for dose in review.json()["recent_et_doses"]} == set(et_goats)


# ---------------------------------------------------------------------------
# M-B27: the stored marks follow what each goat was given
# ---------------------------------------------------------------------------
async def test_m_b27_a_goat_left_out_of_the_organophosphate_carries_no_mark(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    op = await register_product(
        client, owner, "Chlorpyrifos 20% EC", route="TOPICAL", ingredients=[("chlorpyrifos", 200)]
    )
    pyrethroid = await register_product(
        client, owner, "Cypermethrin 10% EC", route="TOPICAL", ingredients=[("cypermethrin", 100)]
    )
    goats = sorted([(await make_goat(client, owner, f"RP-27-{n}"))["id"] for n in range(3)])
    rows = by_animal(
        await pen_record(
            client,
            owner,
            "FOUNDATION",
            goats,
            expect=201,
            type="TREATMENT",
            product_ids=[op["id"], pyrethroid["id"]],
            omitted_products=omit((goats[0], op["id"])),
            medicine_cautions_acknowledged=[{"kind": "ORGANOPHOSPHATE", "animal_id": None}],
            # medicine-fu-01: a pen's acaricide treatment answers the tick
            # question (lice or mange here: NO_TICKS).
            tick_check={"answer": "NO_TICKS"},
        )
    )
    assert rows[goats[0]]["medicine_cautions"] == []
    for goat in goats[1:]:
        assert rows[goat]["medicine_cautions"] == ["ORGANOPHOSPHATE"]


# ---------------------------------------------------------------------------
# M-B34, M-B37: the programme rule reads free text part by part, the target
# and archived names, and a seller's card has a path (I18)
# ---------------------------------------------------------------------------
async def test_m_b34_the_programme_rule_on_free_text_the_target_and_archived_names(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "RP-34")
    kid = await make_goat(client, owner, "RP-34K", bucket="FEMALE_KIDS", age_days=40)
    dewormer = medicine_service.PROGRAMME_DEWORMER_DETAIL
    for body in (
        {"product_name": "Oxytetracycline LA"},
        {"product_name": "Toltrazuril"},
        {"disease_target": "Oxytetracycline"},
    ):
        resp = await record(
            client, owner, expect=422, animal_id=goat["id"], type="DEWORMING", **body
        )
        assert detail(resp) == dewormer, body
    for n, name in enumerate(
        ("Liver tonic", "Fenbendazole + Oxytetracycline", "Oxytetracycline + Nilzan")
    ):
        other = await make_goat(client, owner, f"RP-34-{n}")
        await record(
            client, owner, animal_id=other["id"], type="DEWORMING", product_name=name, **RX
        )
    alternatives = "Fenbendazole or Oxytetracycline"
    refused = await record(
        client,
        owner,
        expect=422,
        animal_id=goat["id"],
        type="DEWORMING",
        product_name=alternatives,
        alternatives_given=["oxytetracycline"],
    )
    assert detail(refused) == dewormer
    await record(
        client,
        owner,
        animal_id=goat["id"],
        type="DEWORMING",
        product_name=alternatives,
        alternatives_given=["fenbendazole"],
    )
    drench: dict[str, Any] = {"type": "TREATMENT", "schedule_template_name": DRENCH}
    refused = await record(
        client, owner, expect=422, animal_id=kid["id"], product_name="Oxytetracycline", **drench
    )
    assert detail(refused) == medicine_service.PROGRAMME_COCCIDIOSTAT_DETAIL
    (coxi,) = (
        await record(client, owner, animal_id=kid["id"], product_name="Coxi powder", **drench)
    ).json()
    assert coxi["withdrawal_until"] == plus(today(), 116)
    other_kid = await make_goat(client, owner, "RP-34K2", bucket="FEMALE_KIDS", age_days=40)
    await record(client, owner, animal_id=other_kid["id"], product_name="Bay cox5%", **drench)
    unticked = await check(
        client, owner, type="DEWORMING", animal_ids=[goat["id"]], product_name="Metronidazole"
    )
    assert unticked.status_code == 200, unticked.text
    assert unticked.json()["prohibited"] == ["nitroimidazole"]
    ticked = await check(
        client,
        owner,
        type="DEWORMING",
        animal_ids=[goat["id"]],
        product_name="Metronidazole",
        prohibited_already_given=True,
    )
    assert ticked.status_code == 422 and detail(ticked) == dewormer
    for name in ("Chloramphenicol", "Metronidazole", "Pen-Strep"):
        banned = await record(
            client, owner, expect=422, animal_id=goat["id"], type="DEWORMING", product_name=name
        )
        assert reason(banned) == "PROHIBITED_MEDICINE", name


async def test_m_b34_an_archived_name_is_read_for_the_programme(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "RP-34A")
    oxy = await register_product(
        client, owner, "Old oxy", route="IM", ingredients=[("oxytetracycline", 200)]
    )
    fen = await register_product(client, owner, "Old fen", ingredients=[("fenbendazole", 25)])
    for product in (oxy, fen):
        await _archive(client, owner, product["id"])
    refused = await record(
        client, owner, expect=422, animal_id=goat["id"], type="DEWORMING", product_name="Old oxy"
    )
    assert detail(refused) == medicine_service.PROGRAMME_DEWORMER_DETAIL
    await record(client, owner, animal_id=goat["id"], type="DEWORMING", product_name="Old fen")


async def test_m_b37_a_sellers_card_naming_a_non_dewormer(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    purchase = days_ago(5)
    goat = await make_goat(client, owner, "RP-37", purchase_date=purchase.isoformat())
    card = purchase - timedelta(days=10)
    seller: dict[str, Any] = {"type": "DEWORMING", "date": card, "given_before_purchase": True}
    refused = await record(
        client, owner, expect=422, animal_id=goat["id"], product_name="Oxytetracycline LA", **seller
    )
    assert detail(refused) == medicine_service.PROGRAMME_SELLER_DETAIL
    (treatment,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="TREATMENT",
            date=purchase,
            product_name="Oxytetracycline LA",
            notes="Seller's card",
            **RX,
        )
    ).json()
    assert treatment["withdrawal_until"] == plus(purchase, 28)
    (closantel,) = (
        await record(client, owner, animal_id=goat["id"], product_name="Closantel", **seller)
    ).json()
    assert closantel["withdrawal_until"] == plus(card, 56)
    refused = await record(
        client,
        owner,
        expect=422,
        animal_id=goat["id"],
        product_name="Metronidazole",
        prohibited_already_given=True,
        **seller,
    )
    assert detail(refused) == medicine_service.PROGRAMME_SELLER_DETAIL
    (banned,) = (
        await record(
            client,
            owner,
            animal_id=goat["id"],
            type="TREATMENT",
            date=purchase,
            product_name="Metronidazole",
            prohibited_already_given=True,
        )
    ).json()
    assert banned["withdrawal_until"] == plus(purchase, 730)
    assert banned["medicine_cautions"] == ["PROHIBITED_GIVEN"]


# ---------------------------------------------------------------------------
# M-B36: a vaccination's dose day moves only its medicine facts
# ---------------------------------------------------------------------------
async def test_m_b36_a_vaccinations_dose_day_moves_only_the_medicine_facts(
    client: httpx.AsyncClient,
) -> None:
    from .test_health_fu_03_independent import herd_round

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    clovax = await register_product(
        client, owner, "Clovax", kind="VACCINE", route="IM", programmes=["FMD"], goat=21
    )
    goats = sorted([(await make_goat(client, owner, f"RP-36-{n}"))["id"] for n in range(2)])
    d = today()
    set_day = d - timedelta(days=6)
    round_id = await herd_round(farm_id, "FMD vaccination round (test)", "VACCINE", set_day)
    rows = by_animal(
        await pen_record(
            client,
            owner,
            "FOUNDATION",
            goats,
            expect=201,
            type="VACCINE",
            date=set_day,
            dosed_on=d,
            product_ids=[clovax["id"]],
        )
    )
    assert rows[goats[0]]["withdrawal_until"] == plus(d, 21)
    sale = (await client.get(f"/api/animals/{goats[0]}/sale-check", headers=owner)).json()
    assert sale["fmd_caution_until"] == plus(d, 60)
    row = await schedule_row(client, owner, goats[0], "FMD")
    assert row["last_done"] == set_day.isoformat()
    progress = await client.get(f"/api/health/rounds/{round_id}", headers=owner)
    assert progress.status_code == 200, progress.text
    covered = {
        target["animal_id"]
        for target in progress.json()["targets"]
        if "FMD" in target["covered_components"]
    }
    assert set(goats) <= covered


# ---------------------------------------------------------------------------
# M-B39, M-B40: what a vaccination counts for (I28, I29)
# ---------------------------------------------------------------------------
async def test_m_b39_a_vaccination_counts_only_for_what_its_vaccines_protect_against(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    clostrivax = await register_product(
        client, owner, "Clostrivax", kind="VACCINE", route="SC", programmes=["Enterotoxaemia (ET)"]
    )
    clovax = await register_product(
        client, owner, "Clovax", kind="VACCINE", route="IM", programmes=["FMD"]
    )
    generic = await register_product(client, owner, "Generic vaccine", kind="VACCINE", route="SC")
    ovac = await register_product(
        client, owner, "Raksha-Ovac", kind="VACCINE", route="IM", programmes=["FMD"]
    )
    mismatch = medicine_service.VACCINE_PROGRAMME_DETAIL
    goat = await make_goat(client, owner, "RP-39")
    # 1. ET vaccine, FMD target.
    one = {"type": "VACCINE", "product_ids": [clostrivax["id"]], "disease_target": "FMD"}
    assert detail(await record(client, owner, expect=422, animal_id=goat["id"], **one)) == mismatch
    checked = await check(client, owner, animal_ids=[goat["id"]], **one)
    assert checked.status_code == 422 and detail(checked) == mismatch
    for template in ("FMD", "Enterotoxaemia (ET)"):
        assert (await schedule_row(client, owner, goat["id"], template))["last_done"] is None
    # 6. An FMD vaccine with a PPR target.
    six = {"type": "VACCINE", "product_ids": [ovac["id"]], "disease_target": "PPR"}
    assert detail(await record(client, owner, expect=422, animal_id=goat["id"], **six)) == mismatch
    checked = await check(client, owner, animal_ids=[goat["id"]], **six)
    assert checked.status_code == 422 and detail(checked) == mismatch
    # 4. Both vaccines, blank and named targets; 5. an undeclared vaccine.
    pen = sorted([(await make_goat(client, owner, f"RP-39P-{n}"))["id"] for n in range(4)])
    both = {"type": "VACCINE", "product_ids": [clovax["id"], clostrivax["id"]]}
    checked = await check(client, owner, scope="bucket", animal_ids=pen[0:2], **both)
    assert checked.status_code == 200, checked.text
    await pen_record(client, owner, "FOUNDATION", pen[0:2], expect=201, **both)
    named = {**both, "disease_target": "FMD + ET"}
    checked = await check(client, owner, scope="bucket", animal_ids=pen[2:4], **named)
    assert checked.status_code == 200, checked.text
    await pen_record(client, owner, "FOUNDATION", pen[2:4], expect=201, **named)
    unknown: dict[str, Any] = {
        "type": "VACCINE",
        "product_ids": [generic["id"], clostrivax["id"]],
        "disease_target": "FMD",
    }
    other = await make_goat(client, owner, "RP-39U")
    checked = await check(client, owner, animal_ids=[other["id"]], **unknown)
    assert checked.status_code == 200, checked.text
    await record(client, owner, animal_id=other["id"], **unknown)


async def test_m_b39_a_linked_duty_counts_for_its_programme(client: httpx.AsyncClient) -> None:
    from .test_breeding_unrecorded_service import buy_batch
    from .test_health_fu_03_independent import (
        batch_review,
        pre_kidding,
        pregnant_on_arrival,
        protocol_duty,
    )

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    mismatch = medicine_service.VACCINE_PROGRAMME_DETAIL
    clostrivax = await register_product(
        client, owner, "Clostrivax", kind="VACCINE", route="SC", programmes=["Enterotoxaemia (ET)"]
    )
    tetanus = await register_product(
        client,
        owner,
        "Tetanus toxoid vial",
        kind="VACCINE",
        route="SC",
        programmes=["Tetanus (TT)"],
    )
    # 2. The day-11 PPR duty, its target prefilled, given an ET vaccine
    # (quarantine-v2 re-baseline: after the batch's day-4 drench, R11).
    batch_id, animals = await buy_batch(client, owner, today() - timedelta(days=12), count=2)
    await seed_quarantine_drench(batch_id)
    ppr = await protocol_duty(owner, batch_id, "quarantine_ppr_vaccine")
    reviewed = await batch_review(client, owner, batch_id, ppr)
    body = {
        "type": "VACCINE",
        "task_id": ppr.id,
        "disease_target": "PPR",
        "product_ids": [clostrivax["id"]],
    }
    written = await record(
        client,
        owner,
        expect=422,
        scope="batch",
        purchase_batch_id=batch_id,
        expected_animal_ids=reviewed["target_animal_ids"],
        **body,
    )
    assert detail(written) == mismatch
    checked = await check(client, owner, scope="batch", animal_ids=animals, **body)
    assert checked.status_code == 422 and detail(checked) == mismatch
    # 3. The pre-kidding ET + TT duty with a tetanus-only vial.
    doe = await make_goat(client, owner, "RP-39D", age_days=700)
    await pregnant_on_arrival(doe["id"], gestation_day=125, recorded_on=today())
    duties = await pre_kidding(farm_id, doe["id"])
    assert duties, "the pregnancy puts a pre-kidding duty on the board"
    duty = duties[0]
    async with get_sessionmaker()() as db:
        from app.models import Task

        task = await db.get(Task, duty.id)
        assert task is not None
        task.due_date = min(task.due_date, today())
        await db.commit()
    prekidding = {
        "type": "VACCINE",
        "task_id": duty.id,
        "disease_target": "ET + TT",
        "product_ids": [tetanus["id"]],
    }
    written = await record(
        client,
        owner,
        expect=422,
        animal_id=doe["id"],
        schedule_components=["Enterotoxaemia (ET)", "Tetanus (TT)"],
        **prekidding,
    )
    assert detail(written) == mismatch
    checked = await check(client, owner, animal_ids=[doe["id"]], **prekidding)
    assert checked.status_code == 422 and detail(checked) == mismatch


async def test_m_b40_a_vaccination_is_never_the_drench(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    kid = await make_goat(client, owner, "RP-40", bucket="FEMALE_KIDS", age_days=40)
    before = await schedule_row(client, owner, kid["id"], DRENCH)
    for body, expected in (
        ({"product_name": DRENCH}, medicine_service.VACCINE_TREATMENT_PROGRAMME_DETAIL),
        (
            {"product_name": "Toltrazuril", "disease_target": DRENCH},
            medicine_service.VACCINE_TREATMENT_PROGRAMME_DETAIL,
        ),
        ({"schedule_template_name": DRENCH}, "Treatment template requires a TREATMENT event"),
    ):
        written = await record(
            client, owner, expect=422, animal_id=kid["id"], type="VACCINE", **body
        )
        assert detail(written) == expected, body
        checked = await check(client, owner, type="VACCINE", animal_ids=[kid["id"]], **body)
        assert checked.status_code == 422 and detail(checked) == expected, body
    assert await stored(kid["id"]) == []
    assert await schedule_row(client, owner, kid["id"], DRENCH) == before


@pytest.mark.parametrize("event_type", ["VACCINE", "DEWORMING"])
async def test_m_b41_the_check_refuses_a_drench_template_as_the_write_does(
    client: httpx.AsyncClient, event_type: str
) -> None:
    owner = await owner_with_farm(client)
    kid = await make_goat(client, owner, f"RP-41-{event_type}", age_days=45)
    body = {"type": event_type, "product_name": "Amprolium", "schedule_template_name": DRENCH}
    written = await record(client, owner, expect=422, animal_id=kid["id"], **body)
    checked = await check(client, owner, animal_ids=[kid["id"]], **body)
    assert checked.status_code == 422, checked.text
    assert detail(written) == detail(checked) == "Treatment template requires a TREATMENT event"


# ---------------------------------------------------------------------------
# M-B30: the docs state what the code does
# ---------------------------------------------------------------------------
def _squash(text: str) -> str:
    return " ".join(text.split())


def test_m_b30_the_docs_state_the_repair() -> None:
    signoff = _squash((REPO / "docs" / "clinical-signoff.md").read_text(encoding="utf-8"))
    for sentence in (
        "The caution judges every record that gives something, whatever names its hold, from "
        "the first dose day against each Bakrid the hold reaches; a seller's dose, a banned "
        "drug already given and an exam are not cautioned.",
        "A vaccine holds only by a registered vaccine's label, or an archived one's when its "
        "exact name is typed.",
        "A coccidiosis treatment (any spelling holding coccid, Eimeria or the Telugu word, in "
        "the target or the schedule name), or one filed under any treatment programme, is never "
        "saved as 'No medicine was given'. On the anti-coccidial drench every kid keeps a "
        "coccidiosis medicine: a pen record of toltrazuril and amprolium leaves each kid out of "
        "the one she did not get.",
        "A goat left out of one medicine keeps the record's dewormer (on the anti-coccidial "
        "drench, its coccidiosis medicine), and a vaccination never leaves a vaccine out for one "
        "goat.",
        # herd-round-deferrals-and-spacing re-baseline: the dose day is also the
        # day the record's vaccine deferrals are judged.
        "On a vaccination the dose day moves only the sale hold, the Bakrid caution, the "
        "carcass-blemish caution and the day its deferrals are judged: its dose counts, its "
        "round credit and its next due date read the record's date.",
    ):
        assert sentence in signoff, sentence
    domain = _squash((REPO / "docs" / "domain.md").read_text(encoding="utf-8"))
    assert (
        "(never on a vaccination; each goat keeps the record's dewormer, or on the "
        "anti-coccidial drench its coccidiosis medicine; a vaccination counts only for the "
        "diseases its registered vaccines protect against and is never a coccidiosis "
        "treatment)"
    ) in domain
    guide = _squash((REPO / "docs" / "field-workflows.md").read_text(encoding="utf-8"))
    assert (
        "A card naming a medicine that is not a dewormer or a vaccine: record it as a Treatment "
        "on the purchase day, with the card's date in the notes."
    ) in guide


# ---------------------------------------------------------------------------
# M-B32: the medicine path's Bakrid reads (I26)
# ---------------------------------------------------------------------------
def test_m_b32_the_medicine_path_reads_only_a_patched_calendar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    guarded = medicine_service.__dict__["guarded_bakrid"]
    assert guarded(today()) is None
    festival = today() + timedelta(days=20)
    monkeypatch.setattr(
        "app.simulation.market.BAKRID_DATES_BY_YEAR",
        {festival.year: ((festival.month, festival.day),)},
    )
    assert medicine_service.__dict__["guarded_bakrid"](today()) == festival


def _imports(path: Path) -> list[ast.ImportFrom]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]


def test_m_b32_the_medicine_path_imports_the_guard_by_one_name() -> None:
    service = BACKEND / "app" / "services" / "medicines.py"
    guard = [node for node in _imports(service) if (node.module or "").endswith("bakrid_guard")]
    assert len(guard) == 1
    assert {alias.name for alias in guard[0].names} == {
        "guarded_bakrid",
        "qurbani_cohort",
        "withdrawal_runs_into_bakrid",
        "bakrid_catch_up_day",
    }
    for path in (service, BACKEND / "app" / "api" / "health.py"):
        for node in _imports(path):
            module = node.module or ""
            assert "simulation" not in module and "market" not in module, (path, module)
            if path.name == "health.py":
                assert not module.endswith("bakrid_guard"), module
                assert "next_bakrid_date" not in {alias.name for alias in node.names}


def _names_calendar(node: ast.AST) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "BAKRID_DATES_BY_YEAR") or (
        isinstance(node, ast.Name) and node.id == "BAKRID_DATES_BY_YEAR"
    )


def test_m_b32_no_test_edits_the_calendar_in_place() -> None:
    mutators = {"update", "pop", "clear", "setdefault", "popitem", "__setitem__", "__delitem__"}
    found: list[str] = []
    for path in sorted((BACKEND / "tests").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets: list[ast.AST] = []
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
                targets = [node.target]
            elif isinstance(node, ast.Delete):
                targets = list(node.targets)
            line = getattr(node, "lineno", 0)
            if any(isinstance(t, ast.Subscript) and _names_calendar(t.value) for t in targets):
                found.append(f"{path.name}:{line}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in mutators and _names_calendar(node.func.value):
                    found.append(f"{path.name}:{line}")
                if (
                    node.func.attr in ("setitem", "delitem")
                    and node.args
                    and _names_calendar(node.args[0])
                ):
                    found.append(f"{path.name}:{line}")
    assert found == []


# ---------------------------------------------------------------------------
# M-B35: the client's mirrors of the programme rules (drift)
# ---------------------------------------------------------------------------
def _ts_const(text: str, name: str) -> str:
    match = re.search(rf"(?:export )?const {name}\b[^=]*=\s*(.*?);\s*$", text, re.M | re.S)
    assert match is not None, name
    return match.group(1)


def _ts_strings(literal: str) -> tuple[str, ...]:
    return tuple(json.loads(f"[{item}]")[0] for item in re.findall(r'"(?:[^"\\]|\\.)*"', literal))


def test_m_b35_the_client_mirrors_the_programme_rules() -> None:
    text = FRONTEND_MEDICINES.read_text(encoding="utf-8")
    block = re.search(r"export const SUBSTANCE_CLASSES[^=]*=\s*\{(.*?)\n\};", text, re.S)
    assert block is not None
    client_classes = {
        code: _ts_strings(classes)
        for code, classes in re.findall(r"^\s*(\w+): \[([^\]]*)\],?\s*$", block.group(1), re.M)
    }
    assert client_classes == {item.code: item.classes for item in ref.SUBSTANCES}
    assert _ts_strings(_ts_const(text, "DEWORMING_PROGRAMME_CLASSES")) == (
        ref.DEWORMING_PROGRAMME_CLASSES
    )
    assert _ts_strings(_ts_const(text, "ANTI_COCCIDIAL_PROGRAMME_CLASSES")) == (
        ref.ANTI_COCCIDIAL_PROGRAMME_CLASSES
    )
    assert _ts_strings(_ts_const(text, "ANTI_COCCIDIAL_PROGRAMME")) == (
        medicine_service.ANTI_COCCIDIAL_TEMPLATE,
    )
    assert _ts_strings(_ts_const(text, "COCCIDIOSIS_STEMS")) == ref.COCCIDIOSIS_STEMS
    assert _ts_strings(_ts_const(text, "COCCIDIOSIS_TELUGU_STEMS")) == ref.COCCIDIOSIS_TELUGU_STEMS
    # The shared case tables: the client's test runs its functions on them.
    cases = FRONTEND_REPAIR_TEST.read_text(encoding="utf-8")
    coccidiosis = re.findall(
        r'\["((?:[^"\\]|\\.)*)", (true|false)\]', _ts_const(cases, "COCCIDIOSIS_CASES")
    )
    assert len(coccidiosis) == 12
    for value, expected in coccidiosis:
        assert ref.coccidiosis_target(json.loads(f'"{value}"')) is (expected == "true"), value
    names = re.findall(
        r'\["((?:[^"\\]|\\.)*)", (true|false)\]', _ts_const(cases, "PROGRAMME_NAME_CASES")
    )
    assert len(names) == 4
    for value, expected in names:
        assert (_normalize(json.loads(f'"{value}"')) == _normalize(DRENCH)) is (
            expected == "true"
        ), value


def test_m_b35_the_coccidiosis_words() -> None:
    for text in (
        "Coccidiosis",
        "2coccidiosis",
        "anti-coccidial",
        "anticoccidial",
        "Anticoccidial drench",
        "Coccidosis",
        "Coccidia check",
        "Eimeria",
        "కాక్సిడియోసిస్",
    ):
        assert ref.coccidiosis_target(text), text
    absent: tuple[str | None, ...] = (
        "Streptococcal abscess",
        "Staphylococci",
        "Hoof trim",
        "",
        None,
    )
    for missing in absent:
        assert not ref.coccidiosis_target(missing), missing


def test_m_b35_the_pure_programme_rules() -> None:
    classes = ref.programme_classes("DEWORMING", anti_coccidial=False)
    assert classes == ref.ANTHELMINTIC_CLASSES
    assert ref.programme_classes("TREATMENT", anti_coccidial=True) == (ref.COCCIDIOSTAT,)
    for event_type in ("TREATMENT", "VITAMIN", "FOOTBATH", "VACCINE", "EXAM"):
        assert ref.programme_classes(event_type, anti_coccidial=False) == (), event_type
    # Givers: products with a class ingredient; only when none has one, the
    # products with no recognised ingredient.
    assert ref.programme_givers(
        {1: ("fenbendazole",), 2: (), 3: ("oxytetracycline",)}, classes
    ) == {1}
    assert ref.programme_givers({2: (), 3: ("oxytetracycline",)}, classes) == {2}
    assert ref.programme_givers({3: ("oxytetracycline",)}, classes) == frozenset()
    assert ref.text_part_substances("Oxytetracycline + Nilzan", None) == (("oxytetracycline",), ())
    assert ref.text_part_substances("Fenbendazole or Oxytetracycline", ("oxytetracycline",)) == (
        ("oxytetracycline",),
    )
    assert ref.text_part_substances("Fenbendazole or Oxytetracycline", None) == (
        ("fenbendazole", "oxytetracycline"),
    )
    assert ref.no_source_gives((("oxytetracycline",),), classes)
    assert not ref.no_source_gives((("oxytetracycline",), ()), classes)
    assert not ref.no_source_gives((), classes)
    assert not ref.no_source_gives((("fenbendazole",),), classes)
    assert set(ref.CAUTIONED_HOLD_EVENT_TYPES) == {
        "TREATMENT",
        "DEWORMING",
        "VITAMIN",
        "FOOTBATH",
        "VACCINE",
    }


# ---------------------------------------------------------------------------
# The programme rule's sources: a part naming nothing is no source (I18)
# ---------------------------------------------------------------------------
def test_a_part_of_figures_and_units_is_no_source_that_might_give_the_programme() -> None:
    """A part of free text naming no medicine (a dose amount after a comma,
    a blank part after a '+') is left out, so it never stands for an unknown
    drug that might be a dewormer; a name in Telugu is still one the
    reference cannot read."""
    assert ref.text_part_substances("Oxytetracycline, 5 ml", None) == (("oxytetracycline",),)
    assert ref.text_part_substances("Oxytetracycline + ", None) == (("oxytetracycline",),)
    assert ref.text_part_substances("Oxytetracycline + 10", None) == (("oxytetracycline",),)
    assert ref.text_part_substances("Oxytetracycline + నులిపురుగుల మందు", None) == (
        ("oxytetracycline",),
        (),
    )
    assert ref.text_part_substances("Nilzan, 5 ml", None) == ((),)
    classes = ref.programme_classes("DEWORMING", anti_coccidial=False)
    assert ref.no_source_gives(ref.text_part_substances("Oxytetracycline, 5 ml", None), classes)
    assert not ref.no_source_gives(ref.text_part_substances("Nilzan, 5 ml", None), classes)


async def test_a_deworming_naming_an_antibiotic_and_its_dose_is_refused(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goats = [(await make_goat(client, owner, f"RP-PU-{n}"))["id"] for n in range(3)]
    refused = await record(
        client,
        owner,
        expect=422,
        animal_id=goats[0],
        type="DEWORMING",
        product_name="Oxytetracycline, 5 ml",
    )
    assert detail(refused) == medicine_service.PROGRAMME_DEWORMER_DETAIL
    # An unknown name, or a Telugu one, may be the dewormer.
    await record(client, owner, animal_id=goats[1], type="DEWORMING", product_name="Nilzan, 5 ml")
    await record(
        client,
        owner,
        animal_id=goats[2],
        type="DEWORMING",
        product_name="Oxytetracycline + నులిపురుగుల మందు",
        **RX,
    )


# ---------------------------------------------------------------------------
# M-F23 parity: every refusal the repair adds reads in the worker's words
# ---------------------------------------------------------------------------
def test_every_new_refusal_is_mapped_byte_exact_on_the_client() -> None:
    source = (REPO / "frontend" / "src" / "lib" / "server-error-phrases.ts").read_text(
        encoding="utf-8"
    )
    for name, key in (
        ("OMISSION_VACCINE_DETAIL", "serverErrors.omissionVaccine"),
        ("OMISSION_PROGRAMME_DETAIL", "serverErrors.omissionProgramme"),
        ("PROGRAMME_DEWORMER_DETAIL", "serverErrors.programmeDewormer"),
        ("PROGRAMME_SELLER_DETAIL", "serverErrors.programmeSellerDose"),
        ("PROGRAMME_COCCIDIOSTAT_DETAIL", "serverErrors.programmeCoccidiostat"),
        ("NO_MEDICINE_PROGRAMME_DETAIL", "serverErrors.noMedicineProgramme"),
        ("NO_MEDICINE_DETAIL", "serverErrors.noMedicine"),
        ("VACCINE_TREATMENT_PROGRAMME_DETAIL", "serverErrors.vaccineTreatmentProgramme"),
        ("VACCINE_PROGRAMME_DETAIL", "serverErrors.vaccineProgrammeMismatch"),
    ):
        detail_text = getattr(medicine_service, name)
        assert f'{json.dumps(detail_text)}:\n    "{key}"' in source, name


async def test_a_pen_review_of_a_deworming_with_no_dewormer_is_refused_as_the_write_is(
    client: httpx.AsyncClient,
) -> None:
    """Step 10 (M-F37's server side): the pen review reads its picked products
    through the resolver, so a deworming pick list giving no dewormer answers
    the programme refusal before any goat is listed; a dewormer reviews."""
    owner = await owner_with_farm(client)
    oxy = await register_product(
        client, owner, "Oxy LA", route="IM", ingredients=[("oxytetracycline", 200)]
    )
    fen = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    await make_goat(client, owner, "RP-PR-1")

    async def review(product_ids: list[int]) -> httpx.Response:
        return await client.post(
            "/api/health/events/preview",
            json={
                "scope": "bucket",
                "bucket": "FOUNDATION",
                "repeat_check": {
                    "type": "DEWORMING",
                    "date": today().isoformat(),
                    "product_ids": product_ids,
                },
                "allow_partial": True,
            },
            headers=owner,
        )

    refused = await review([oxy["id"]])
    assert refused.status_code == 422, refused.text
    assert detail(refused) == medicine_service.PROGRAMME_DEWORMER_DETAIL
    listed = await review([oxy["id"], fen["id"]])
    assert listed.status_code == 200, listed.text
    assert len(listed.json()["target_animal_ids"]) == 1
