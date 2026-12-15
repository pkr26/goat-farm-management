"""Independent tests for ops-02 (ops-containers-edge-1).

Following docs/deployment.md, the config-guard preflight refused the
production env file the guide itself prescribes: docker-compose.production.yml
requires GOATFARM_EDGE_IMAGE_REPOSITORY and GOATFARM_EDGE_IMAGE_DIGEST, but the
guard's allowlist did not know them, so migrate, the API and the worker never
started. Deleting the two lines only made Compose refuse instead.

Docker is not available to this suite, so two stand-ins are used:

* Compose's variable interpolation (``${NAME:?message}``, ``${NAME:-default}``
  and friends, shell values before --env-file values) is emulated on the
  parsed compose file; that is what ``docker compose config --quiet`` checks.
* A backend image released before the fix is emulated by running the real
  guard with the edge pair taken out of its allowlist, which is exactly the
  difference the fix made.

The CI docker job's new step runs its own shell text against a stand-in
``docker`` that runs the real guard on the bind-mounted file.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from dotenv import dotenv_values

from app.core.config import (
    NON_APP_ENV_VARS,
    MigrationSettings,
    ScreeningWorkerSettings,
    Settings,
    unknown_goatfarm_env_vars,
)
from scripts import compose_env_guard

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
GUARD = BACKEND_DIR / "scripts" / "compose_env_guard.py"
RENDERER = REPO_ROOT / ".github" / "scripts" / "render_deployment_env.py"
GUIDE = REPO_ROOT / "docs" / "deployment.md"
ROOT_ENV_EXAMPLE = REPO_ROOT / ".env.example"
PRODUCTION_COMPOSE = REPO_ROOT / "docker-compose.production.yml"
DEV_COMPOSE = REPO_ROOT / "docker-compose.yml"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"

EDGE_REPOSITORY = "GOATFARM_EDGE_IMAGE_REPOSITORY"
EDGE_DIGEST = "GOATFARM_EDGE_IMAGE_DIGEST"
EDGE_PAIR = frozenset({EDGE_REPOSITORY, EDGE_DIGEST})
IMAGE_NAMES = frozenset(
    f"GOATFARM_{image}_IMAGE_{part}"
    for image in ("BACKEND", "FRONTEND", "EDGE")
    for part in ("REPOSITORY", "DIGEST")
)
IMAGE_NAME_SHAPE = re.compile(r"^GOATFARM_[A-Z0-9]+_IMAGE_(?:REPOSITORY|DIGEST)")
GUARD_REFUSAL = "unknown GOATFARM_* environment variable(s): "
TEMPLATE_HINT = "; check the deployment template"
# Which image pair each production service runs.
SERVICE_IMAGES = {
    "config-guard": "BACKEND",
    "migrate": "BACKEND",
    "backend": "BACKEND",
    "screening-worker": "BACKEND",
    "frontend": "FRONTEND",
    "edge": "EDGE",
}

# A backend image released before ops-02: the same guard, with the edge pair
# missing from its allowlist (every earlier release shipped that allowlist).
OLDER_GUARD = textwrap.dedent(
    """
    import runpy
    import sys

    backend, env_file = sys.argv[1], sys.argv[2]
    sys.path.insert(0, backend)
    import app.core.config as config

    config.NON_APP_ENV_VARS = config.NON_APP_ENV_VARS - {
        "GOATFARM_EDGE_IMAGE_REPOSITORY",
        "GOATFARM_EDGE_IMAGE_DIGEST",
    }
    sys.argv = ["compose_env_guard.py", env_file]
    runpy.run_path(backend + "/scripts/compose_env_guard.py", run_name="__main__")
    """
)


@pytest.fixture(scope="session", autouse=True)
def _database() -> None:
    """No database: these tests read deployment artifacts and run scripts."""


@pytest.fixture(autouse=True)
def _clean_tables() -> None:
    """Nothing here writes to the database, so skip the per-test truncation."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _scrubbed_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """This process's environment without GOATFARM_* names.

    conftest exports database URLs, and the guard reads shell values ahead of
    the file (Compose's precedence), so they must not leak into its run.
    """
    env = {name: value for name, value in os.environ.items() if not name.startswith("GOATFARM_")}
    env.update(extra or {})
    return env


def _run_guard(
    env_file: Path,
    *,
    older_image: bool = False,
    shell: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run config-guard's own command on ``env_file`` (from source)."""
    argv = (
        [sys.executable, "-c", OLDER_GUARD, str(BACKEND_DIR), str(env_file)]
        if older_image
        else [sys.executable, str(GUARD), str(env_file)]
    )
    return subprocess.run(
        argv,
        cwd=BACKEND_DIR,
        env=_scrubbed_env(shell),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _refusal(*names: str) -> str:
    return f"{GUARD_REFUSAL}{', '.join(sorted(names))}{TEMPLATE_HINT}"


def _guide_dotenv_block() -> str:
    blocks = re.findall(
        r"^```dotenv\n(.*?)^```\n", GUIDE.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL
    )
    assert len(blocks) == 1, "the guide has exactly one production env-file template"
    block: str = blocks[0]
    return block


def _placeholder_value(placeholder: str) -> str:
    """A stand-in shaped like the real value (independent of CI's renderer)."""
    seed = hashlib.sha256(f"ops-02 independent {placeholder}".encode()).digest()
    if placeholder == "owner":
        return "example-farm"
    if placeholder.endswith("digest"):
        return seed.hex()
    return base64.urlsafe_b64encode(seed).decode().rstrip("=")


def _filled_guide(secure_dir: Path | None = None) -> str:
    """The guide's env-file template with every ``<placeholder>`` filled."""
    filled = re.sub(
        r"<([^<>\n]+)>", lambda match: _placeholder_value(match.group(1)), _guide_dotenv_block()
    )
    if secure_dir is not None:
        filled = filled.replace("=/secure/", f"={secure_dir}/")
    return filled


def _without(text: str, names: frozenset[str]) -> str:
    return "".join(f"{line}\n" for line in text.splitlines() if line.partition("=")[0] not in names)


def _settings(env_file: Path) -> dict[str, str]:
    return {name: value or "" for name, value in dotenv_values(env_file).items()}


# ---------------------------------------------------------------------------
# A stand-in for `docker compose config`: Compose's variable interpolation.
# ---------------------------------------------------------------------------
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_OPERATORS = (":-", ":?", ":+", "-", "?", "+")


def _closing_brace(text: str, start: int) -> int:
    depth = 1
    index = start
    while index < len(text):
        if text.startswith("$$", index):
            index += 2
            continue
        if text.startswith("${", index):
            depth += 1
            index += 2
            continue
        if text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    raise AssertionError(f"unterminated ${{ in {text!r}")


def _expand(body: str, env: Mapping[str, str], errors: list[str]) -> str:
    match = _NAME.match(body)
    assert match is not None, f"invalid interpolation ${{{body}}}"
    name, rest = match.group(0), body[match.end() :]
    value = env.get(name)
    if not rest:
        return value or ""
    operator = next((op for op in _OPERATORS if rest.startswith(op)), None)
    assert operator is not None, f"unsupported interpolation ${{{body}}}"
    word = rest[len(operator) :]
    missing = not value if operator.startswith(":") else value is None
    if operator in (":-", "-"):
        return _interpolate(word, env, errors) if missing else value or ""
    if operator in (":?", "?"):
        if missing:
            errors.append(
                f"required variable {name} is missing a value: {_interpolate(word, env, errors)}"
            )
            return ""
        return value or ""
    return "" if missing else _interpolate(word, env, errors)


def _interpolate(text: str, env: Mapping[str, str], errors: list[str]) -> str:
    """Compose's interpolation of one string value; failures go to ``errors``."""
    out: list[str] = []
    index = 0
    while index < len(text):
        if text[index] != "$":
            out.append(text[index])
            index += 1
        elif text.startswith("$$", index):
            out.append("$")
            index += 2
        elif text.startswith("${", index):
            end = _closing_brace(text, index + 2)
            out.append(_expand(text[index + 2 : end], env, errors))
            index = end + 1
        elif bare := _NAME.match(text, index + 1):
            out.append(env.get(bare.group(0), ""))
            index = bare.end()
        else:
            out.append("$")
            index += 1
    return "".join(out)


def _render_compose(
    compose_file: Path,
    file_values: Mapping[str, str],
    shell: Mapping[str, str] | None = None,
) -> tuple[Any, list[str]]:
    """The compose file as `docker compose config` resolves it, plus every
    required-variable failure. Shell values win over --env-file values."""
    env = {**file_values, **(shell or {})}
    errors: list[str] = []

    def walk(node: object) -> object:
        if isinstance(node, str):
            return _interpolate(node, env, errors)
        if isinstance(node, dict):
            return {key: walk(value) for key, value in node.items()}
        if isinstance(node, list):
            return [walk(item) for item in node]
        return node

    return walk(yaml.safe_load(compose_file.read_text(encoding="utf-8"))), errors


def _compose_references(compose_file: Path) -> tuple[set[str], set[str]]:
    """(names Compose interpolates, names it refuses to render without)."""
    names: set[str] = set()
    required: set[str] = set()

    def strings(node: object) -> list[str]:
        if isinstance(node, str):
            return [node]
        if isinstance(node, dict):
            return [text for value in node.values() for text in strings(value)]
        if isinstance(node, list):
            return [text for item in node for text in strings(item)]
        return []

    for text in strings(yaml.safe_load(compose_file.read_text(encoding="utf-8"))):
        live = text.replace("$$", "")
        names.update(re.findall(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)", live))
        required.update(re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*):?\?", live))
    return names, required


def _github_slug(heading: str) -> str:
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def _renderer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ops02_render_deployment_env", RENDERER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# The stand-ins themselves
# ---------------------------------------------------------------------------
def test_the_compose_interpolation_stand_in_follows_compose_rules() -> None:
    env = {"SET": "v", "EMPTY": ""}
    cases = {
        "$$SET": "$SET",
        "$$$SET": "$v",
        "${SET}": "v",
        "$SET-x": "v-x",
        "${UNSET}": "",
        "${UNSET:-d}": "d",
        "${EMPTY:-d}": "d",
        "${EMPTY-d}": "",
        "${UNSET-d}": "d",
        "${UNSET:-${SET}}": "v",
        "${SET:-${UNSET:?never evaluated}}": "v",
        "${SET:+r}": "r",
        "${EMPTY:+r}": "",
        "${EMPTY+r}": "r",
        "a@${SET:?x}": "a@v",
    }
    for template, expected in cases.items():
        errors: list[str] = []
        assert (_interpolate(template, env, errors), errors) == (expected, []), template
    errors = []
    _interpolate("${EMPTY:?need it}${UNSET?gone}${EMPTY?empty is set}", env, errors)
    assert errors == [
        "required variable EMPTY is missing a value: need it",
        "required variable UNSET is missing a value: gone",
    ]


def test_the_older_image_stand_in_is_the_shipped_guard_minus_the_edge_pair(
    tmp_path: Path,
) -> None:
    """The emulated older guard differs from the shipped one only on the edge pair."""
    env_file = tmp_path / "plain.env"
    env_file.write_text(_without(_filled_guide(), EDGE_PAIR))
    for older_image in (False, True):
        result = _run_guard(env_file, older_image=older_image)
        assert result.returncode == 0, result.stderr
    env_file.write_text(_filled_guide() + "GOATFARM_EDGE_IMAGE_DIGST=x\n")
    shipped = _run_guard(env_file)
    older = _run_guard(env_file, older_image=True)
    assert shipped.returncode == older.returncode == 2
    assert _refusal("GOATFARM_EDGE_IMAGE_DIGST") in shipped.stderr
    assert _refusal("GOATFARM_EDGE_IMAGE_DIGST", *EDGE_PAIR) in older.stderr


# ---------------------------------------------------------------------------
# The finding, end to end
# ---------------------------------------------------------------------------
def test_the_guides_env_file_passes_the_guard_that_older_images_refused(tmp_path: Path) -> None:
    """ops-containers-edge-1: step 1 of the documented rollout now passes.

    An older backend image's guard refuses the guide's own template with both
    edge names (exit 2), which stopped migrate, the API and the worker; the
    shipped guard accepts the same file.
    """
    env_file = tmp_path / "goatfarm.production.env"
    env_file.write_text(_filled_guide())
    assert set(_settings(env_file)) >= EDGE_PAIR

    older = _run_guard(env_file, older_image=True)
    assert older.returncode == 2
    assert _refusal(*EDGE_PAIR) in older.stderr

    shipped = _run_guard(env_file)
    assert shipped.returncode == 0, shipped.stderr
    assert GUARD_REFUSAL not in shipped.stderr

    # The same file run twice gives the same answer.
    assert _run_guard(env_file).returncode == 0


def test_compose_resolves_every_production_image_from_the_guides_env_file(
    tmp_path: Path,
) -> None:
    """`docker compose config` succeeds on the guide's file, and every service
    runs the digest-pinned image the file names (the edge included)."""
    env_file = tmp_path / "goatfarm.production.env"
    env_file.write_text(_filled_guide())
    values = _settings(env_file)

    rendered, errors = _render_compose(PRODUCTION_COMPOSE, values)
    assert errors == []
    services = rendered["services"]
    assert set(SERVICE_IMAGES) == set(services)
    for service, image in SERVICE_IMAGES.items():
        repository = values[f"GOATFARM_{image}_IMAGE_REPOSITORY"]
        digest = values[f"GOATFARM_{image}_IMAGE_DIGEST"]
        assert services[service]["image"] == f"{repository}@{digest}", service
        assert re.fullmatch(
            rf"ghcr\.io/example-farm/goatfarm-{image.lower()}@sha256:[0-9a-f]{{64}}",
            services[service]["image"],
        ), service


def test_an_env_file_without_the_edge_pair_passes_the_guard_but_compose_refuses_it(
    tmp_path: Path,
) -> None:
    """Deleting the two lines is no way round a refusal: the guard checks
    spelling, Compose requires the pair, and its message is the one the guide
    quotes."""
    env_file = tmp_path / "pre-edge-image.env"
    env_file.write_text(_without(_filled_guide(), EDGE_PAIR))

    for older_image in (False, True):
        assert _run_guard(env_file, older_image=older_image).returncode == 0

    _, errors = _render_compose(PRODUCTION_COMPOSE, _settings(env_file))
    assert errors == [
        f"required variable {EDGE_REPOSITORY} is missing a value: set the edge registry repository",
        f"required variable {EDGE_DIGEST} is missing a value: set its sha256 digest",
    ]


def test_a_misspelt_edge_image_name_is_still_refused(tmp_path: Path) -> None:
    """Only the two exact names became known: near misses still exit 2 and are
    the only names the refusal lists."""
    near_misses = (
        "GOATFARM_EDGE_IMAGE_REPO",
        "GOATFARM_EDGE_IMAGES_DIGEST",
        "GOATFARM_EDGE_IMAGE_DIGST",
        "GOATFARM_EDGE_IMAGE_TAG",
        "GOATFARM_EDGE_IMAGE_DIGEST_FILE",
        "GOATFARM_EDGE_IMAGE_REPOSITORY_FILE",
        "GOATFARM_EDGE_REPOSITORY",
        "GOATFARM_EDGE_DIGEST",
        "GOATFARM_EDGE_IMAGE",
        "GOATFARM_EDGE_IMAGE_DIGEST_",
    )
    guide = _filled_guide()
    for near_miss in near_misses:
        env_file = tmp_path / f"{near_miss.lower()}.env"
        env_file.write_text(f"{guide}{near_miss}=sha256:{'0' * 64}\n")
        assert compose_env_guard.unknown_names(env_file) == {near_miss}, near_miss

    # An operator who mistypes the guide's own line is refused end to end.
    typo = tmp_path / "typo.env"
    typo.write_text(guide.replace(f"{EDGE_DIGEST}=", "GOATFARM_EDGE_IMAGE_DIGST=", 1))
    result = _run_guard(typo)
    assert result.returncode == 2
    assert _refusal("GOATFARM_EDGE_IMAGE_DIGST") in result.stderr
    _, errors = _render_compose(PRODUCTION_COMPOSE, _settings(typo))
    assert errors == [
        f"required variable {EDGE_DIGEST} is missing a value: set its sha256 digest",
    ]


def test_every_setting_in_the_guides_template_is_spelled_as_the_guard_expects(
    tmp_path: Path,
) -> None:
    """Uncommenting any optional line of the template never trips the name check."""
    every_line = re.sub(r"^# (GOATFARM_[A-Z0-9_]+=)", r"\1", _filled_guide(), flags=re.MULTILINE)
    env_file = tmp_path / "every-line.env"
    env_file.write_text(every_line)
    names = {name for name in _settings(env_file) if name.startswith("GOATFARM_")}
    assert EDGE_PAIR | {"GOATFARM_API_SECRET_DIR", "GOATFARM_DATABASE_URL_FILE"} <= names
    assert compose_env_guard.unknown_names(env_file) == set()


def test_the_guide_sets_every_name_the_production_compose_requires(tmp_path: Path) -> None:
    env_file = tmp_path / "goatfarm.production.env"
    env_file.write_text(_filled_guide())
    values = _settings(env_file)
    _, required = _compose_references(PRODUCTION_COMPOSE)
    assert required >= EDGE_PAIR
    assert sorted(name for name in required if not values.get(name)) == []


# ---------------------------------------------------------------------------
# The allowlist is tied to both compose files
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("compose_file", [PRODUCTION_COMPOSE, DEV_COMPOSE], ids=lambda p: p.name)
def test_every_goatfarm_name_a_compose_file_interpolates_is_known_to_the_guard(
    compose_file: Path,
) -> None:
    names, _ = _compose_references(compose_file)
    goatfarm = {name for name in names if name.startswith("GOATFARM_")}
    assert len(goatfarm) > 50
    assert sorted(goatfarm - compose_env_guard.known_names()) == []


def test_the_image_pairs_are_compose_only_inputs_and_never_reach_a_process() -> None:
    """The six image names are allowlisted as Compose-only inputs: no settings
    field, no `_FILE` route, used only in `image:` and never forwarded."""
    fields = (
        frozenset(Settings.model_fields)
        | frozenset(MigrationSettings.model_fields)
        | frozenset(ScreeningWorkerSettings.model_fields)
    )
    assert not {f"GOATFARM_{field.upper()}" for field in fields} & IMAGE_NAMES
    assert IMAGE_NAMES <= NON_APP_ENV_VARS
    known_images = {
        name for name in compose_env_guard.known_names() if IMAGE_NAME_SHAPE.match(name)
    }
    assert known_images == IMAGE_NAMES

    production = yaml.safe_load(PRODUCTION_COMPOSE.read_text(encoding="utf-8"))
    images = " ".join(service["image"] for service in production["services"].values())
    assert set(re.findall(r"\$\{(GOATFARM_\w+?):\?", images)) == IMAGE_NAMES

    for compose_file in (PRODUCTION_COMPOSE, DEV_COMPOSE):
        services = yaml.safe_load(compose_file.read_text(encoding="utf-8"))["services"]
        for name, service in services.items():
            environment = json.dumps(service.get("environment") or {})
            leaked = sorted(image for image in IMAGE_NAMES if image in environment)
            assert leaked == [], (compose_file.name, name)


def test_the_api_boot_scan_tolerates_only_the_exact_edge_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NON_APP_ENV_VARS also feeds the API's own unknown-variable refusal; the
    fix must not widen it beyond the two exact names."""
    near_misses = {"GOATFARM_EDGE_IMAGE_DIGST", "GOATFARM_EDGE_IMAGE_DIGEST_FILE"}
    for name in EDGE_PAIR | near_misses:
        monkeypatch.setenv(name, "x")
    unknown = unknown_goatfarm_env_vars(frozenset(Settings.model_fields))
    assert not unknown & EDGE_PAIR
    assert near_misses <= unknown


# ---------------------------------------------------------------------------
# The root .env.example
# ---------------------------------------------------------------------------
def test_root_env_example_passes_the_guard_as_shipped_and_with_its_image_lines(
    tmp_path: Path,
) -> None:
    """The local stack's guard reads ./.env copied from .env.example; staging
    and production uncomment its release-image lines, the edge pair included."""
    example = ROOT_ENV_EXAMPLE.read_text(encoding="utf-8")
    as_shipped = tmp_path / "as-shipped.env"
    as_shipped.write_text(example)
    result = _run_guard(as_shipped)
    assert result.returncode == 0, result.stderr

    with_images, count = re.subn(
        r"^# (GOATFARM_[A-Z]+_IMAGE_(?:REPOSITORY|DIGEST)=\S+)$",
        r"\1",
        example,
        flags=re.MULTILINE,
    )
    assert count == len(IMAGE_NAMES)
    images_file = tmp_path / "with-images.env"
    images_file.write_text(with_images)
    assert set(_settings(images_file)) >= IMAGE_NAMES
    result = _run_guard(images_file)
    assert result.returncode == 0, result.stderr
    older = _run_guard(images_file, older_image=True)
    assert older.returncode == 2
    assert _refusal(*EDGE_PAIR) in older.stderr


def test_every_documented_setting_in_the_root_env_example_is_known(tmp_path: Path) -> None:
    every_line = re.sub(
        r"^# (GOATFARM_[A-Z0-9_]+=)",
        r"\1",
        ROOT_ENV_EXAMPLE.read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    )
    env_file = tmp_path / "every-line.env"
    env_file.write_text(every_line)
    assert set(_settings(env_file)) >= EDGE_PAIR
    assert compose_env_guard.unknown_names(env_file) == set()


# ---------------------------------------------------------------------------
# The documented workaround for an older backend image
# ---------------------------------------------------------------------------
def test_the_documented_workaround_lets_an_older_image_start_with_the_pinned_edge(
    tmp_path: Path,
) -> None:
    """docs/deployment.md: move the two lines out of the env file and export
    them in the shell. The older guard then sees only the file, and Compose
    still pins the edge image from the shell values."""
    guide = _filled_guide()
    full = tmp_path / "goatfarm.production.env"
    full.write_text(guide)
    exported = {name: _settings(full)[name] for name in EDGE_PAIR}

    # Exporting alone is not enough: the older guard still reads the lines.
    kept = _run_guard(full, older_image=True, shell=exported)
    assert kept.returncode == 2
    assert _refusal(*EDGE_PAIR) in kept.stderr

    moved = tmp_path / "workaround.env"
    moved.write_text(_without(guide, EDGE_PAIR))
    older = _run_guard(moved, older_image=True, shell=exported)
    assert older.returncode == 0, older.stderr

    rendered, errors = _render_compose(PRODUCTION_COMPOSE, _settings(moved), shell=exported)
    assert errors == []
    assert rendered["services"]["edge"]["image"] == (
        f"{exported[EDGE_REPOSITORY]}@{exported[EDGE_DIGEST]}"
    )
    # The production guard service is never handed the exported pair.
    guard_environment = rendered["services"]["config-guard"]["environment"]
    assert not EDGE_PAIR & set(guard_environment)

    # Once the lines are back, a value left in the shell still wins over the
    # file's newer digest: the guide's `unset` step is needed.
    stale = {**exported, EDGE_DIGEST: "sha256:" + "f" * 64}
    rendered, errors = _render_compose(PRODUCTION_COMPOSE, _settings(full), shell=stale)
    assert errors == []
    assert rendered["services"]["edge"]["image"].endswith("@sha256:" + "f" * 64)
    assert rendered["services"]["edge"]["image"] != (
        f"{_settings(full)[EDGE_REPOSITORY]}@{_settings(full)[EDGE_DIGEST]}"
    )


def test_the_guide_quotes_the_messages_the_operator_will_actually_see(tmp_path: Path) -> None:
    doc = " ".join(GUIDE.read_text(encoding="utf-8").split())
    env_file = tmp_path / "goatfarm.production.env"
    env_file.write_text(_filled_guide())
    older = _run_guard(env_file, older_image=True)
    message = older.stderr.split("error: ", 1)[1].split(TEMPLATE_HINT, 1)[0]
    assert message == f"{GUARD_REFUSAL}{EDGE_DIGEST}, {EDGE_REPOSITORY}"
    assert f"`{message}`" in doc

    _, errors = _render_compose(PRODUCTION_COMPOSE, _settings(env_file), shell=None)
    assert errors == []
    _, errors = _render_compose(
        PRODUCTION_COMPOSE, {k: v for k, v in _settings(env_file).items() if k not in EDGE_PAIR}
    )
    compose_reason = errors[0].rsplit(": ", 1)[1]
    assert compose_reason == "set the edge registry repository"
    assert f"`{compose_reason}`" in doc


def test_the_release_defect_note_sits_in_the_preflight_and_links_the_workaround() -> None:
    source = GUIDE.read_text(encoding="utf-8")
    without_code = re.sub(r"^```.*?^```", "", source, flags=re.MULTILINE | re.DOTALL)
    anchors = {_github_slug(text) for text in re.findall(r"^#{1,6} (.+)$", without_code, re.M)}

    rollout = re.search(
        r"^```bash\n(docker compose --env-file /secure/goatfarm\.production\.env.*?)^```\n",
        source,
        re.MULTILINE | re.DOTALL,
    )
    assert rollout is not None
    after_rollout = source[rollout.end() :]
    note = after_rollout[: after_rollout.index("Do not replace the digest variables")]
    assert "release defect" in note
    assert "do not delete the line" in note
    links = re.findall(r"\]\(#([\w\-]+)\)", note)
    assert "edge-image-settings-and-older-backend-images-ops-02" in links
    assert [link for link in links if link not in anchors] == []

    heading = "### Edge image settings and older backend images (ops-02)\n"
    assert source.index("\n## Upgrade notes\n") < source.index(heading)
    section = source.split(heading, 1)[1].split("\n## ", 1)[0].split("\n### ", 1)[0]
    exports = re.findall(r"^export (GOATFARM_[A-Z_]+)=", section, re.MULTILINE)
    assert sorted(exports) == sorted(EDGE_PAIR)
    unset = re.search(r"`unset ([A-Z_ ]+)`", " ".join(section.split()))
    assert unset is not None and sorted(unset.group(1).split()) == sorted(EDGE_PAIR)
    # The exports must cover every Compose command of the rollout.
    subcommands = re.findall(r"-f docker-compose\.production\.yml (\w+)", rollout.group(1))
    assert {"config", "run", "pull", "up"} <= set(subcommands)
    for subcommand in subcommands:
        assert f"`{subcommand}" in section, subcommand


# ---------------------------------------------------------------------------
# CI's renderer of the guide's env file
# ---------------------------------------------------------------------------
def test_the_renderer_keeps_every_line_and_fills_values_compose_reads_literally(
    tmp_path: Path,
) -> None:
    renderer = _renderer()
    document = GUIDE.read_text(encoding="utf-8")
    secure = (tmp_path / "secure").resolve()
    rendered: str = renderer.render(document, secure)
    assert rendered == renderer.render(document, secure), "rendering is deterministic"

    template = _guide_dotenv_block().splitlines()
    lines = rendered.splitlines()
    assert len(lines) == len(template)
    for original, filled in zip(template, lines, strict=True):
        if not original.strip() or original.startswith("#"):
            assert filled == original
        else:
            assert filled.partition("=")[0] == original.partition("=")[0]
            value = filled.partition("=")[2]
            # Compose and python-dotenv both expand `$` in unquoted values.
            assert not re.search(r"[$<>\s]", value), filled

    two_blocks = "```dotenv\nGOATFARM_A=1\n```\n\n```dotenv\nGOATFARM_B=2\n```\n"
    with pytest.raises(ValueError, match="found 2"):
        renderer.render(two_blocks)


def test_the_renderer_cli_makes_a_relative_secure_dir_absolute(tmp_path: Path) -> None:
    output = tmp_path / "out.env"
    result = subprocess.run(
        [
            sys.executable,
            str(RENDERER),
            str(GUIDE),
            "--secure-dir",
            "relative-secure",
            "--output",
            str(output),
        ],
        cwd=tmp_path,
        env=_scrubbed_env(),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    values = _settings(output)
    secure = (tmp_path / "relative-secure").resolve()
    for name in ("GOATFARM_DB_CA_FILE", "GOATFARM_JWT_SECRET_DIR", "GOATFARM_COMPOSE_ENV_FILE"):
        assert Path(values[name]).is_absolute(), name
        assert Path(values[name]).parent == secure, name

    missing = subprocess.run(
        [sys.executable, str(RENDERER), str(tmp_path / "no-such-guide.md")],
        env=_scrubbed_env(),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert missing.returncode == 2
    assert "no-such-guide.md" in missing.stderr


# ---------------------------------------------------------------------------
# CI's docker job runs the shipped guard on the guide's env file
# ---------------------------------------------------------------------------
FAKE_DOCKER = """\
#!{python}
import json
import os
import subprocess
import sys

args = sys.argv[1:]
record = {{"argv": args, "kind": "other"}}
status = 0
image = os.environ["FAKE_DOCKER_IMAGE"]
if args[:1] == ["run"] and image in args and "scripts/compose_env_guard.py" in args:
    # The built backend image's guard: run the real guard from source on the
    # host file bound at the command's path, as the image would.
    record["kind"] = "guard"
    backend = os.environ["FAKE_DOCKER_BACKEND"]
    at = args.index(image)
    mounts = [args[i + 1] for i, arg in enumerate(args[:at]) if arg == "-v"]
    command = args[at + 1 :]
    if len(mounts) != 1 or mounts[0].count(":") != 2:
        status = 97
    else:
        source, target, mode = mounts[0].split(":")
        if command != ["python", "scripts/compose_env_guard.py", target]:
            status = 98
        else:
            env = {{k: v for k, v in os.environ.items() if not k.startswith("GOATFARM_")}}
            if os.environ["FAKE_DOCKER_MODE"] == "older":
                older = os.environ["FAKE_DOCKER_OLDER_GUARD"]
                guard = [sys.executable, "-c", older, backend, source]
            else:
                guard = [sys.executable, "scripts/compose_env_guard.py", source]
            status = subprocess.run(guard, cwd=backend, env=env).returncode
elif args[:1] == ["compose"] and "config" in args:
    record["kind"] = "compose-config"
record["status"] = status
with open(os.environ["FAKE_DOCKER_LOG"], "a") as log:
    log.write(json.dumps(record) + "\\n")
sys.exit(status)
"""


def _docker_job_steps() -> list[dict[str, Any]]:
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    job = workflow["jobs"]["docker"]
    assert "defaults" not in job and "if" not in job
    steps: list[dict[str, Any]] = job["steps"]
    return steps


def _run_ci_guard_step(
    tmp_path: Path, *, older_image: bool
) -> tuple[subprocess.CompletedProcess[str], list[dict[str, Any]], Path, str]:
    steps = _docker_job_steps()
    builds = [
        index
        for index, step in enumerate(steps)
        if str((step.get("with") or {}).get("file")) == "Dockerfile"
    ]
    assert len(builds) == 1, "one backend image build"
    tag = str(steps[builds[0]]["with"]["tags"])
    checks = [
        index for index, step in enumerate(steps) if "compose_env_guard.py" in step.get("run", "")
    ]
    assert len(checks) == 1, "one config-guard step"
    step = steps[checks[0]]
    assert builds[0] < checks[0], "the guard runs from the freshly built image"
    # GitHub runs a `run` step with `bash -e`; nothing may skip or soften it.
    assert not {"if", "continue-on-error", "shell", "working-directory"} & set(step)

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text(FAKE_DOCKER.format(python=sys.executable))
    docker.chmod(0o755)
    python3 = fake_bin / "python3"
    python3.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    python3.chmod(0o755)
    script = tmp_path / "step.sh"
    script.write_text(step["run"])
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    log = tmp_path / "docker.log"
    bash = shutil.which("bash")
    assert bash is not None
    env = _scrubbed_env(
        {
            "PATH": os.pathsep.join([str(fake_bin), "/usr/bin", "/bin"]),
            "RUNNER_TEMP": str(runner_temp),
            "HOME": str(tmp_path),
            "FAKE_DOCKER_LOG": str(log),
            "FAKE_DOCKER_IMAGE": tag,
            "FAKE_DOCKER_BACKEND": str(BACKEND_DIR),
            "FAKE_DOCKER_MODE": "older" if older_image else "shipped",
            "FAKE_DOCKER_OLDER_GUARD": OLDER_GUARD,
        }
    )
    result = subprocess.run(
        [bash, "-e", str(script)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return result, calls, runner_temp, tag


def test_ci_step_runs_the_built_guard_like_production_then_compose_config(
    tmp_path: Path,
) -> None:
    result, calls, runner_temp, tag = _run_ci_guard_step(tmp_path, older_image=False)
    assert result.returncode == 0, result.stdout + result.stderr
    kinds = [call["kind"] for call in calls]
    assert kinds.count("guard") == 1 and kinds.count("compose-config") == 1, kinds
    assert kinds.index("guard") < kinds.index("compose-config")
    assert [call["status"] for call in calls] == [0] * len(calls)

    production = yaml.safe_load(PRODUCTION_COMPOSE.read_text(encoding="utf-8"))
    service = production["services"]["config-guard"]
    (mount,) = service["volumes"]
    run = calls[kinds.index("guard")]["argv"]
    image_at = run.index(tag)
    options, command = run[1:image_at], run[image_at + 1 :]
    pairs = {options[i]: options[i + 1] for i in range(len(options) - 1)}
    assert "--rm" in options and "--read-only" in options and service["read_only"] is True
    assert pairs["--network"] == service["network_mode"] == "none"
    assert [pairs["--cap-drop"]] == service["cap_drop"] == ["ALL"]
    assert [pairs["--security-opt"]] == service["security_opt"]
    assert pairs["--memory"] == service["mem_limit"]
    assert float(pairs["--cpus"]) == service["cpus"]
    env_file = runner_temp / "production-env" / "goatfarm.production.env"
    assert pairs["-v"] == f"{env_file}:{mount['target']}:ro" and mount["read_only"] is True
    assert command == service["command"]

    compose = calls[kinds.index("compose-config")]["argv"]
    files = [compose[i + 1] for i, arg in enumerate(compose[:-1]) if arg == "-f"]
    env_files = [compose[i + 1] for i, arg in enumerate(compose[:-1]) if arg == "--env-file"]
    assert files == ["docker-compose.production.yml"]
    assert env_files == [str(env_file)]
    assert compose[-2:] == ["config", "--quiet"]
    values = _settings(env_file)
    assert set(values) >= EDGE_PAIR
    rendered, errors = _render_compose(REPO_ROOT / files[0], values)
    assert errors == []
    services = rendered["services"]
    assert services["config-guard"]["volumes"][0]["source"] == str(env_file)
    assert Path(services["backend"]["volumes"][0]["source"]).is_file()
    assert Path(services["backend"]["volumes"][2]["source"]).is_dir()
    for service_name, image in SERVICE_IMAGES.items():
        assert re.fullmatch(
            rf"ghcr\.io/[a-z0-9-]+/goatfarm-{image.lower()}@sha256:[0-9a-f]{{64}}",
            services[service_name]["image"],
        ), service_name


def test_ci_step_fails_the_job_when_the_built_guard_refuses_the_guide(tmp_path: Path) -> None:
    """With an image whose guard predates the fix, the step stops at the guard
    (exit 2) before Compose runs, so the regression cannot reach a release."""
    result, calls, _, _ = _run_ci_guard_step(tmp_path, older_image=True)
    assert result.returncode == 2
    kinds = [call["kind"] for call in calls]
    assert kinds[-1] == "guard" and kinds.count("guard") == 1
    assert "compose-config" not in kinds
    assert _refusal(*EDGE_PAIR) in result.stderr
