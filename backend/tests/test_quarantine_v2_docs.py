"""quarantine-v2 round A, repair 1: the docs state protocol v2 (step 19).

RA-24 (QV-DOC05): the sign-off page's checked quarantine-protocol table is
``QUARANTINE_STEPS`` row for row, field for field, and the page's intro counts
it with the other checked tables.

RA-25 (QV-DOC06): a census of round A's v1 phrases. No Current behaviour field
of the sign-off page, no line of domain.md or the field guide and no en or te
catalogue value (comments are not values) may still state the v1 protocol:
the refused phrases, and the literal v1 en and te values of the 9 quarantine
keys round A changed or removed. The 7 v1 keys round A left unchanged are not
refused; a guard checks the 9 and the 7 are the 16 v1 quarantine keys. The
decided Options, Deadline and Answer fields are the decision record and are
not part of the census (the Q4 deadline cell keeps its 'day-20 ET + TT').
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.models.helpers import QUARANTINE_STEPS

REPO = Path(__file__).resolve().parents[2]
DOCS = REPO / "docs"
SIGNOFF = DOCS / "clinical-signoff.md"
DOMAIN = DOCS / "domain.md"
FIELD_GUIDE = DOCS / "field-workflows.md"
EN = REPO / "frontend" / "src" / "lib" / "i18n" / "en.ts"
TE = REPO / "frontend" / "src" / "lib" / "i18n" / "te.ts"

TABLE = "quarantine-protocol"
HEADER = [
    "Key",
    "Day",
    "Category",
    "Kind",
    "Scope",
    "Close",
    "Enabled by",
    "Only for",
    "Booster of",
]

# Round A's v1 phrases (step 19 (e)), matched in whitespace-squashed text,
# case-insensitively, at word boundaries.
REFUSED_PHRASES: tuple[str, ...] = (
    "PPR on day 10",
    "day-10 PPR",
    "day-13",
    "dung exam on day 13",
    "day-20 ET",
    "ET + Tetanus on day 20",
    "day-30 Goat Pox",
    "Goat Pox to every bought animal",
    "day-40 FMD",
    "FMD on day 40",
    "Albendazole/Closantel",
    "Ivermectin SC",
    "ivermectin by injection",
    "pre-release review",
    "eleven quarantine",
    "zero grain",
)
# The v1 table as the named source of the protocol (case-sensitive).
REFUSED_SOURCE = re.compile(r"`_QUARANTINE_PROTOCOL` in `")

# A phrase allowed where it is true, each with its reason. 'Two batches in
# the ward' belongs to round C (the cohort rule) and is never refused here.
ALLOWED: dict[tuple[str, str], str] = {}

# The 16 v1 quarantine catalogue keys (taskGen.quarantine_<key>) and their
# v1 values, from the tree before round A.
V1_VALUES: dict[str, dict[str, str]] = {
    "en": {
        "arrival_inspection": (
            "Day 0–1: arrival inspection — dehydration (skin tent/gums), injuries, lameness, "
            "temperature; isolate sick immediately; handle quarantine animals LAST (dedicated "
            "boots/tools)"
        ),
        "deworm": "Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC",
        "et_tetanus_vaccine": "Day 20: vaccinate ET + Tetanus (toxoid, SC)",
        "fecal_exam": (
            "Day 13: fecal/dung sample exam — confirm day-4 deworm efficacy (record the result "
            "as a 'Fecal exam' health event)"
        ),
        "fmd_vaccine": "Day 40: vaccinate FMD (killed, SC)",
        "goat_pox_vaccine": "Day 30: vaccinate Goat Pox (live viral, SC)",
        "ppr_vaccine": "Day 10: vaccinate PPR (live viral, SC)",
        "prerelease_review": "Day 30: fecal recheck + clinical review before release",
        "rest": "Days 1–3: rest, electrolyte/jaggery water, dry roughage only, zero grain",
        "liver_tonic": "Days 5–9: liver tonic in water + Vitamin AD3E injection",
        "release": "Day 45: 10% zinc sulfate footbath → release to the {bucket} pen",
        "release_catch_up_round": (
            "Catch-up after quarantine (batch #{batch_id}): {components} — the herd had this "
            "vaccine while the batch was in quarantine; listed animals only"
        ),
        "release_exceptions": "; except: {list}",
        "release_males": "Day 45: 10% zinc sulfate footbath → release to the Male kids pen",
        "release_mixed": (
            "Day 45: 10% zinc sulfate footbath → females to the {female_bucket} pen, males to "
            "the {male_bucket} pen"
        ),
        "rest_late_pregnant": " — late pregnant: {tags}; ask the vet about concentrate",
    },
    "te": {
        "arrival_inspection": (
            "రోజు 0–1: రాక పరీక్ష — నీరు తగ్గడం (చర్మం/చిగుళ్లు), గాయాలు, కుంటి నడక, జ్వరం; "
            "అనారోగ్య మేకలను వెంటనే విడదీయండి; క్వారంటైన్ మేకల పనులు మిగతా అన్ని మేకల తర్వాత "
            "చివర్లో చేయండి (వాటికే వేరు బూట్లు/పనిముట్లు)"
        ),
        "deworm": ("రోజు 4: నులిపురుగుల మందు — ఆల్బెండజోల్/క్లోసాంటెల్ నోటి ద్వారా + ఇవెర్మెక్టిన్ ఇంజెక్షన్ చర్మం కింద"),
        "et_tetanus_vaccine": "రోజు 20: ET + ధనుర్వాతం (టాక్సాయిడ్, చర్మం కింద) టీకా",
        "fecal_exam": (
            "రోజు 13: మల/పేడ నమూనా పరీక్ష — రోజు 4 నులిపురుగుల మందు పనిచేసిందా ధృవీకరించండి "
            "(ఫలితాన్ని 'మల పరీక్ష' ఆరోగ్య నమోదుగా రాయండి)"
        ),
        "fmd_vaccine": "రోజు 40: FMD టీకా (నిష్క్రియ రకం, చర్మం కింద)",
        "goat_pox_vaccine": "రోజు 30: మేకల మశూచి (గోట్ పాక్స్) టీకా (లైవ్ వైరల్, చర్మం కింద)",
        "ppr_vaccine": "రోజు 10: PPR టీకా (లైవ్ వైరల్, చర్మం కింద)",
        "prerelease_review": "రోజు 30: విడుదలకు ముందు మళ్లీ మల పరీక్ష + క్లినికల్ సమీక్ష",
        "rest": ("రోజులు 1–3: విశ్రాంతి, ఎలక్ట్రోలైట్/బెల్లం నీళ్లు, ఎండు మేత మాత్రమే — దాణా/ధాన్యం అస్సలు పెట్టకండి"),
        "liver_tonic": "రోజులు 5–9: నీటిలో లివర్ టానిక్ + విటమిన్ AD3E ఇంజెక్షన్",
        "release": "రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → {bucket} దొడ్డికి విడుదల",
        "release_catch_up_round": (
            "క్వారంటైన్ తర్వాత మిగిలిన టీకా (బ్యాచ్ #{batch_id}): {components} — బ్యాచ్ "
            "క్వారంటైన్‌లో ఉన్నప్పుడు మందకు ఈ టీకా వేశారు; లిస్టులోని మేకలకు మాత్రమే"
        ),
        "release_exceptions": "; ఇవి తప్ప: {list}",
        "release_males": "రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → మగ పిల్లల దొడ్డికి విడుదల",
        "release_mixed": (
            "రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఆడ మేకలు {female_bucket} దొడ్డికి, "
            "మగ మేకలు {male_bucket} దొడ్డికి విడుదల"
        ),
        "rest_late_pregnant": " — చివరి దశ చూడి: {tags}; దాణా గురించి పశువైద్యుడిని అడగండి",
    },
}
# The 9 keys round A changed or removed (their v1 values are refused) and the
# 7 it left unchanged (never refused).
CHANGED_KEYS = frozenset(
    {
        "arrival_inspection",
        "deworm",
        "et_tetanus_vaccine",
        "fecal_exam",
        "fmd_vaccine",
        "goat_pox_vaccine",
        "ppr_vaccine",
        "prerelease_review",
        "rest",
    }
)
UNCHANGED_KEYS = frozenset(
    {
        "liver_tonic",
        "release",
        "release_catch_up_round",
        "release_exceptions",
        "release_males",
        "release_mixed",
        "rest_late_pregnant",
    }
)


def squash(text: str) -> str:
    return " ".join(text.split())


def checked_table(text: str, name: str) -> list[list[str]]:
    """The rows of ``<!-- checked:name -->`` (header and separator kept out),
    each cell stripped of spaces and backticks."""
    match = re.search(
        rf"<!-- checked:{re.escape(name)} -->(.*?)<!-- /checked:{re.escape(name)} -->",
        text,
        re.DOTALL,
    )
    assert match is not None, f"no <!-- checked:{name} --> table"
    lines = [line.strip() for line in match.group(1).splitlines() if line.strip().startswith("|")]
    assert len(lines) > 2, lines
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    assert header == HEADER, header
    return [
        [cell.strip().strip("`").strip() for cell in line.strip("|").split("|")]
        for line in lines[2:]
    ]


def _cell(value: object) -> str:
    if value is None:
        return "none"
    return str(getattr(value, "value", value))


def current_behaviour_fields(text: str) -> dict[str, str]:
    """Every decision's Current behaviour field, squashed, by its heading id."""
    fields: dict[str, str] = {}
    for chunk in re.split(r"^### ", text, flags=re.M)[1:]:
        heading = chunk.split("\n", 1)[0].split(".", 1)[0].strip()
        match = re.search(
            r"\*\*Current behaviour\.\*\*(.*?)(?=\*\*(?:Options|Deadline|Who decides|Answer)\.\*\*"
            r"|^#{2,3} |\Z)",
            chunk,
            re.S | re.M,
        )
        if match is not None:
            fields[heading] = squash(match.group(1))
    return fields


def catalogue_values(path: Path) -> dict[str, str]:
    """Each key's string value in an i18n catalogue (comments are not values)."""
    text = path.read_text(encoding="utf-8")
    code = "\n".join(re.sub(r"^\s*//.*$", "", line) for line in text.splitlines())
    values: dict[str, str] = {}
    for match in re.finditer(r'"([\w.]+)":\s*((?:"(?:[^"\\]|\\.)*"\s*\+?\s*)+)[,\n}]', code):
        parts = re.findall(r'"((?:[^"\\]|\\.)*)"', match.group(2))
        values[match.group(1)] = "".join(json.loads(f'"{part}"') for part in parts)
    return values


def census_hits(places: dict[str, str]) -> list[tuple[str, str]]:
    """(place, phrase) for every refused phrase or v1 value found, except an
    allowed one."""
    hits: list[tuple[str, str]] = []
    refused_values = [V1_VALUES[lang][key] for lang in ("en", "te") for key in sorted(CHANGED_KEYS)]
    for place, text in places.items():
        flat = squash(text)
        for phrase in REFUSED_PHRASES:
            pattern = rf"(?<![\w-]){re.escape(phrase)}(?![\w-])"
            if re.search(pattern, flat, re.IGNORECASE) and (place, phrase) not in ALLOWED:
                hits.append((place, phrase))
        if REFUSED_SOURCE.search(flat):
            hits.append((place, "`_QUARANTINE_PROTOCOL` as the named source"))
        for value in refused_values:
            if squash(value) in flat:
                hits.append((place, value))
    return hits


def census_places(
    signoff: str, domain: str, guide: str, en: dict[str, str], te: dict[str, str]
) -> dict[str, str]:
    places = {
        f"clinical-signoff.md {heading}": field
        for heading, field in current_behaviour_fields(signoff).items()
    }
    places["domain.md"] = domain
    places["field-workflows.md"] = guide
    places.update({f"en.ts {key}": value for key, value in en.items()})
    places.update({f"te.ts {key}": value for key, value in te.items()})
    return places


# ---------------------------------------------------------------------------
# RA-24 (QV-DOC05)
# ---------------------------------------------------------------------------
def test_ra_24_the_checked_quarantine_protocol_table_is_the_step_table() -> None:
    rows = checked_table(SIGNOFF.read_text(encoding="utf-8"), TABLE)
    expected = [
        [
            step.title_key,
            _cell(step.day),
            _cell(step.category),
            _cell(step.kind),
            _cell(step.scope),
            _cell(step.close),
            _cell(step.enabled_by),
            _cell(step.only_for),
            _cell(step.booster_of),
        ]
        for step in QUARANTINE_STEPS
    ]
    assert rows == expected


def test_ra_24_the_intro_counts_the_quarantine_protocol_table() -> None:
    from .test_clinical_signoff_doc import COUNT_WORDS

    text = SIGNOFF.read_text(encoding="utf-8")
    names = re.findall(r"<!-- checked:([\w-]+) -->", text)
    assert TABLE in names
    intro = squash(text.split("\n## ", 1)[0])
    match = re.search(r"The values in the (\w+) checked tables", intro)
    assert match is not None, intro
    assert COUNT_WORDS[match.group(1)] == len(names) == len(set(names)), (match.group(1), names)
    assert "`backend/tests/test_quarantine_v2_docs.py`" in intro


# ---------------------------------------------------------------------------
# RA-25 (QV-DOC06)
# ---------------------------------------------------------------------------
def test_ra_25_the_v1_keys_are_the_nine_changed_and_the_seven_unchanged() -> None:
    assert set(V1_VALUES["en"]) == set(V1_VALUES["te"]) == CHANGED_KEYS | UNCHANGED_KEYS
    assert len(CHANGED_KEYS) == 9 and len(UNCHANGED_KEYS) == 7
    assert not CHANGED_KEYS & UNCHANGED_KEYS
    for lang, path in (("en", EN), ("te", TE)):
        values = catalogue_values(path)
        for key in UNCHANGED_KEYS:
            # Unchanged by round A, so never refused.
            assert values[f"taskGen.quarantine_{key}"] == V1_VALUES[lang][key], (lang, key)
        for key in CHANGED_KEYS:
            assert values.get(f"taskGen.quarantine_{key}") != V1_VALUES[lang][key], (lang, key)


def test_ra_25_no_doc_or_catalogue_value_states_the_v1_protocol() -> None:
    places = census_places(
        SIGNOFF.read_text(encoding="utf-8"),
        DOMAIN.read_text(encoding="utf-8"),
        FIELD_GUIDE.read_text(encoding="utf-8"),
        catalogue_values(EN),
        catalogue_values(TE),
    )
    assert len([place for place in places if place.startswith("clinical-signoff.md")]) >= 20
    assert len([place for place in places if place.startswith("en.ts")]) > 1000
    assert census_hits(places) == []


def test_ra_25_the_v1_quarantine_comments_are_not_values() -> None:
    """A comment naming a v1 day is no catalogue value."""
    values = catalogue_values(EN)
    assert all("//" not in key for key in values)
    assert values["taskGen.quarantine_liver_tonic"] == V1_VALUES["en"]["liver_tonic"]


@pytest.mark.parametrize(
    ("where", "planted"),
    [
        ("signoff", "the day-10 PPR"),
        ("domain", "ivermectin by injection"),
        ("guide", "a pre-release review"),
        ("en", V1_VALUES["en"]["deworm"]),
        ("te", V1_VALUES["te"]["fmd_vaccine"]),
        ("signoff", "`_QUARANTINE_PROTOCOL` in `backend/app/models/helpers.py`"),
    ],
)
def test_ra_25_a_planted_v1_phrase_in_a_scratch_copy_is_caught(
    tmp_path: Path, where: str, planted: str
) -> None:
    signoff = SIGNOFF.read_text(encoding="utf-8")
    domain = DOMAIN.read_text(encoding="utf-8")
    guide = FIELD_GUIDE.read_text(encoding="utf-8")
    en = catalogue_values(EN)
    te = catalogue_values(TE)
    if where == "signoff":
        copy = tmp_path / "clinical-signoff.md"
        copy.write_text(
            signoff.replace(
                "**Current behaviour.** Built by quarantine-v2 (round A). Every purchase batch",
                f"**Current behaviour.** Built by quarantine-v2 (round A). {planted}. Every "
                "purchase batch",
                1,
            ),
            encoding="utf-8",
        )
        signoff = copy.read_text(encoding="utf-8")
        assert planted in signoff
    elif where == "domain":
        domain = f"{domain}\n{planted}\n"
    elif where == "guide":
        guide = f"{guide}\n{planted}\n"
    elif where == "en":
        en = {**en, "taskGen.planted": planted}
    else:
        te = {**te, "taskGen.planted": planted}
    hits = census_hits(census_places(signoff, domain, guide, en, te))
    assert hits, planted


def test_ra_25_the_decided_fields_are_outside_the_census() -> None:
    """The Q4 deadline keeps its 'day-20 ET + TT' (decided text); the census
    reads only the Current behaviour fields of the page."""
    text = SIGNOFF.read_text(encoding="utf-8")
    fields = current_behaviour_fields(text)
    assert "day-20 ET" not in fields["Q4"]
    assert "her quarantine day-20 ET + TT" in squash(text)
