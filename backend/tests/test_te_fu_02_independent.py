"""Independent verification of te-fu-02 from the server side (no database).

te-fu-02 gives the Deworming programme a Telugu label on the herd-round
panel. The frontend keys that label (task-title.ts PROGRAMME_LABEL_KEYS) on
the exact programme names the server sends as a round's
``required_components``, its coverage lists and its double-dose markers. A
name the server sends that the frontend does not map renders in English on
the Telugu screen, silently. These checks pin the contract both ways:

- every programme a server herd round, young-stock round or batch quarantine
  protocol can ask for is a seeded template and has a frontend label key;
- the deworming round asks for exactly ``("Deworming",)``, and no other
  duty category (the Butox spray round above all) is recorded against the
  Deworming template, so the dewormer word never names the spray;
- the frontend's copy of the batch protocol's programmes (the round panel's
  quarantine overlap line) is the server's set.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.models.enums import TaskCategory
from app.seed import VACCINE_TEMPLATES
from app.services.cadence import _CALENDAR_CHECKS, _CALENDAR_ROUNDS, _INTERVAL_ROUNDS
from app.services.health import template_names_for_task
from app.services.health_rounds import QUARANTINE_PROTOCOL_PROGRAMMES
from app.services.young_stock import YOUNG_STOCK_COURSE_PROGRAMMES

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "src"
SEEDED_TEMPLATES = frozenset(row[0] for row in VACCINE_TEMPLATES)


def _object_keys(source: str, const_name: str) -> set[str]:
    """The keys of a ``const NAME ... = { key: value, ... };`` literal."""
    start = source.index(f"const {const_name}")
    body = source[source.index("{", source.index("=", start)) : source.index("};", start)]
    return {
        match.group(1) or match.group(2)
        for match in re.finditer(r'^\s*(?:"([^"]+)"|([A-Za-z_][\w]*))\s*:', body, re.M)
    }


def _frontend_programme_label_keys() -> set[str]:
    source = (FRONTEND / "lib" / "task-title.ts").read_text(encoding="utf-8")
    return _object_keys(source, "PROGRAMME_LABEL_KEYS")


def _frontend_quarantine_programmes() -> set[str]:
    source = (FRONTEND / "components" / "health-round-progress.tsx").read_text(encoding="utf-8")
    start = source.index("const QUARANTINE_PROTOCOL_PROGRAMMES")
    block = source[start : source.index("]);", start)]
    return set(re.findall(r'"([^"]+)"', block))


def _round_components() -> set[str]:
    names: set[str] = set()
    for _month, category, _key, title in _CALENDAR_ROUNDS:
        names.update(template_names_for_task(title, category.value))
    for category, _days, _key, title in _INTERVAL_ROUNDS:
        names.update(template_names_for_task(title, category.value))
    for _month, category, _key, title in _CALENDAR_CHECKS:
        names.update(template_names_for_task(title, category.value))
    return names


def test_the_frontend_label_map_is_read_from_its_real_source() -> None:
    keys = _frontend_programme_label_keys()
    # The parser found the whole map, Deworming among it (te-fu-02 D2).
    assert {"FMD", "PPR", "CCPP", "Deworming"} <= keys
    assert "Deworming" in SEEDED_TEMPLATES


def test_the_deworming_round_asks_for_the_deworming_template_only() -> None:
    deworming = [
        (key, title)
        for _month, category, key, title in _CALENDAR_ROUNDS
        if category is TaskCategory.DEWORMING
    ]
    assert deworming, "the cadence engine no longer generates a deworming round"
    for key, title in deworming:
        # health-08-worm-checks: the worm checks of June, August and October
        # and the February pre-kidding check.
        assert key in ("deworming_round", "prekidding_worm_check")
        assert template_names_for_task(title, TaskCategory.DEWORMING.value) == ("Deworming",)


def test_no_other_duty_category_is_recorded_as_deworming() -> None:
    # The interval rounds name no template.
    for category, _days, key, title in _INTERVAL_ROUNDS:
        names = template_names_for_task(title, category.value)
        assert "Deworming" not in names, key
    # health-08-worm-checks: the spray round became the external-parasite
    # check of February and October (a pyrethroid for infested goats only);
    # it is no deworming either.
    spray = [
        title
        for _month, category, _key, title in _CALENDAR_CHECKS
        if category is TaskCategory.SPRAYING
    ]
    assert spray, "the external-parasite check moved"
    assert template_names_for_task(spray[0], TaskCategory.SPRAYING.value) == ()
    # A vaccine duty whose text mentions deworming is still not the dewormer.
    assert "Deworming" not in template_names_for_task(
        "FMD vaccination round (after deworming)", "VACCINE"
    )


def test_every_programme_a_round_or_batch_can_ask_for_has_a_telugu_label_key() -> None:
    keys = _frontend_programme_label_keys()
    asked = (
        _round_components()
        | set(YOUNG_STOCK_COURSE_PROGRAMMES)
        | set(QUARANTINE_PROTOCOL_PROGRAMMES)
    )
    assert "Deworming" in asked
    assert asked <= SEEDED_TEMPLATES, sorted(asked - SEEDED_TEMPLATES)
    missing = sorted(asked - keys)
    assert missing == [], f"programmes the Telugu round panel would show in English: {missing}"


def test_the_round_panel_knows_the_batch_protocol_programmes_the_server_counts() -> None:
    assert _frontend_quarantine_programmes() == set(QUARANTINE_PROTOCOL_PROGRAMMES)
    assert "Deworming" in QUARANTINE_PROTOCOL_PROGRAMMES
