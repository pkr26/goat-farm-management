"""ops-03: the edge templates under a real nginx, and the CI steps that check them.

nginx refused docker/edge-proxy.production.conf.template. Its auth-flood map
entry was an unquoted regex with spaces in its character classes; nginx ends an
unquoted argument at a space, so the entry became five arguments, and
ngx_http_map takes exactly two. The production edge, the only published
listener, restarted in a loop and every request got 502, while every text check
of the template passed. The key is now quoted.

* Real nginx (skipped when no nginx 1.19.5 or later is installed, as on a
  machine without the nginx package; CI's docker job checks the built image
  either way): both templates, rendered by the real entrypoint in its
  config-test mode, pass
  ``nginx -t``; the unquoted entry is refused; and the production edge, started
  from its rendered template, serves both upstream routes and limits a login
  flood by the rightmost X-Forwarded-For address. The flood checks are
  .github/scripts/edge_smoke.py, the script CI's docker job runs.
* CI's docker job (Docker is not available to this suite): its edge steps run
  as written against a stand-in ``docker``. Each edge container must get the
  Compose edge service's runtime flags, template, entrypoint and production
  environment. The stand-in runs the mounted entrypoint on the mounted
  template, and the real ``nginx -t`` where one is installed.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest
import yaml

from .nginx_grammar import nginx_statements

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKER_DIR = REPO_ROOT / "docker"
ENTRYPOINT = DOCKER_DIR / "edge-entrypoint.sh"
DEV_TEMPLATE = DOCKER_DIR / "edge-proxy.dev.conf.template"
PRODUCTION_TEMPLATE = DOCKER_DIR / "edge-proxy.production.conf.template"
DEV_COMPOSE = REPO_ROOT / "docker-compose.yml"
PRODUCTION_COMPOSE = REPO_ROOT / "docker-compose.production.yml"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
EDGE_SMOKE = REPO_ROOT / ".github" / "scripts" / "edge_smoke.py"
EDGE_IMAGE = "goatfarm-edge:ci"
BUILD_STEP = "Build edge image"
CONFIG_TEST_STEP = "Check both edge templates with nginx -t in the built edge image"
SMOKE_STEP = "Smoke-test the production edge from the built edge image"
QUOTED_FLOOD_KEY_ENTRY = '"~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$" $client_addr;'
UNQUOTED_FLOOD_KEY_ENTRY = "~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$ $client_addr;"
# `nginx -e` (the error log path) arrived in 1.19.5.
MINIMUM_NGINX = (1, 19, 5)


@pytest.fixture(scope="session", autouse=True)
def _database() -> None:
    """No database: these tests read files and run nginx."""


@pytest.fixture(autouse=True)
def _clean_tables() -> None:
    """Override the global per-test truncation fixture for this database-free module."""


def _write_executable(path: Path, source: str) -> None:
    path.write_text(source)
    path.chmod(0o755)


def _nginx_version(binary: str) -> tuple[int, ...] | None:
    try:
        probe = subprocess.run(
            [binary, "-v"], capture_output=True, text=True, check=False, timeout=10
        )
    except OSError:
        return None
    match = re.search(r"nginx/(\d+)\.(\d+)\.(\d+)", probe.stderr + probe.stdout)
    return tuple(int(part) for part in match.groups()) if match else None


def _find_nginx() -> Path | None:
    for candidate in (
        shutil.which("nginx"),
        "/usr/sbin/nginx",
        "/opt/homebrew/bin/nginx",
        "/usr/local/bin/nginx",
        "/usr/local/sbin/nginx",
    ):
        if candidate and os.access(candidate, os.X_OK):
            version = _nginx_version(candidate)
            if version is not None and version >= MINIMUM_NGINX:
                return Path(candidate)
    return None


@pytest.fixture(scope="module")
def real_nginx() -> Path:
    """An installed nginx that can log to stderr, or skip."""
    found = _find_nginx()
    if found is None:
        pytest.skip(
            "needs nginx 1.19.5 or later on this machine; "
            "CI's docker job runs nginx -t in the built edge image"
        )
    return found


IMAGE_LIKE_NGINX_CONF = """\
# Laid out like the edge image's /etc/nginx/nginx.conf: the rendered template
# is included inside http {{}}, where the image's
# `include /etc/nginx/conf.d/*.conf;` puts it. Every path nginx writes stays
# inside this private prefix.
worker_processes 1;
error_log stderr warn;
pid nginx.pid;

events {{
    worker_connections 64;
}}

http {{
    default_type application/octet-stream;
    access_log off;
{temp_paths}
    include conf.d/*.conf;
}}
"""


def _nginx_prefix(root: Path, nginx: Path) -> tuple[Path, Path]:
    """A private nginx prefix, and a bin directory whose ``nginx`` runs ``nginx`` on it.

    The entrypoint renders into ``<prefix>/conf.d/default.conf``, as it does
    into the image's /etc/nginx/conf.d tmpfs.
    """
    prefix = root / "nginx-prefix"
    (prefix / "conf.d").mkdir(parents=True)
    (prefix / "temp").mkdir()
    build = subprocess.run(
        [str(nginx), "-V"], capture_output=True, text=True, check=True, timeout=10
    ).stderr
    temp_paths = ["client_body_temp_path temp/client_body;", "proxy_temp_path temp/proxy;"]
    temp_paths += [
        f"{module}_temp_path temp/{module};"
        for module in ("fastcgi", "uwsgi", "scgi")
        if f"--without-http_{module}_module" not in build
    ]
    (prefix / "nginx.conf").write_text(
        IMAGE_LIKE_NGINX_CONF.format(temp_paths="\n".join(f"    {line}" for line in temp_paths))
    )
    bin_dir = root / "nginx-bin"
    bin_dir.mkdir()
    # Only ever a configuration test: an entrypoint that wrongly starts nginx
    # must fail here, not leave a server running on the container's port.
    _write_executable(
        bin_dir / "nginx",
        "#!/bin/sh\n"
        'case " $* " in *" -t "*) ;; *) echo "harness: nginx started without -t: $*" >&2; '
        "exit 97 ;; esac\n"
        f'exec "{nginx}" -p "{prefix}/" -c "{prefix}/nginx.conf" -e stderr "$@"\n',
    )
    return prefix, bin_dir


def _entrypoint_env(**settings: str) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GOATFARM_", "EDGE_"))
    }
    env.update(settings)
    return env


def _config_test(
    root: Path, nginx: Path, template: str, **settings: str
) -> subprocess.CompletedProcess[str]:
    """Render ``template`` with the real entrypoint in config-test mode; nginx -t judges it."""
    prefix, bin_dir = _nginx_prefix(root, nginx)
    template_path = root / "edge-proxy.template"
    template_path.write_text(template)
    env = _entrypoint_env(
        PATH=f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}",
        GOATFARM_EDGE_BIND_HOST="127.0.0.1",
        GOATFARM_EDGE_CONFIG_TEST="true",
        EDGE_TEMPLATE_PATH=str(template_path),
        EDGE_RENDERED_CONFIG_PATH=str(prefix / "conf.d" / "default.conf"),
        **settings,
    )
    return subprocess.run(
        ["/bin/sh", str(ENTRYPOINT)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


# ---------------------------------------------------------------------------
# Real nginx
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("template", "environment", "scheme"),
    [
        (DEV_TEMPLATE, "development", "http"),
        # docker-compose.yml with production settings: a staging host.
        (DEV_TEMPLATE, "production", "https"),
        (PRODUCTION_TEMPLATE, "production", "https"),
    ],
    ids=["dev-template", "dev-template-staging", "production-template"],
)
def test_real_nginx_accepts_each_edge_template_rendered_by_the_entrypoint(
    tmp_path: Path, real_nginx: Path, template: Path, environment: str, scheme: str
) -> None:
    result = _config_test(
        tmp_path,
        real_nginx,
        template.read_text(),
        GOATFARM_ENVIRONMENT=environment,
        GOATFARM_EDGE_PUBLIC_SCHEME=scheme,
    )
    assert result.returncode == 0, result.stderr
    assert "test is successful" in result.stderr


@pytest.mark.parametrize(
    "knobs",
    [
        {"GOATFARM_EDGE_AUTH_RATE": "30r/m", "GOATFARM_EDGE_AUTH_BURST": "1"},
        {"GOATFARM_EDGE_AUTH_RATE": "50r/s", "GOATFARM_EDGE_AUTH_BURST": "200"},
        {"GOATFARM_EDGE_MAX_BODY_SIZE": "25m"},
        {"GOATFARM_EDGE_MAX_BODY_SIZE": "1048576"},
        {
            "GOATFARM_SCREENING_ENABLED": "true",
            "GOATFARM_CSP_CONNECT_ORIGINS": "https://bucket.s3.example.test",
            "GOATFARM_CSP_IMG_ORIGINS": "https://bucket.s3.example.test",
        },
    ],
    ids=["slow-rate-burst-1", "fast-rate-big-burst", "body-25m", "body-bytes", "screening"],
)
def test_real_nginx_accepts_operator_tuned_production_edges(
    tmp_path: Path, real_nginx: Path, knobs: dict[str, str]
) -> None:
    """Operator-tuned knobs render into a configuration nginx accepts.

    The validators still admit a few values nginx refuses (a burst of 0,
    zero-padded or overflowing numbers); ops-13 tightens them, so they are not
    listed here.
    """
    result = _config_test(
        tmp_path,
        real_nginx,
        PRODUCTION_TEMPLATE.read_text(),
        GOATFARM_ENVIRONMENT="production",
        GOATFARM_EDGE_PUBLIC_SCHEME="https",
        **knobs,
    )
    assert result.returncode == 0, result.stderr


def test_real_nginx_refuses_the_unquoted_flood_key_entry(tmp_path: Path, real_nginx: Path) -> None:
    """The entry as it shipped before ops-03 is the failure the edge crash-looped on."""
    template = PRODUCTION_TEMPLATE.read_text()
    assert template.count(QUOTED_FLOOD_KEY_ENTRY) == 1
    result = _config_test(
        tmp_path,
        real_nginx,
        template.replace(QUOTED_FLOOD_KEY_ENTRY, UNQUOTED_FLOOD_KEY_ENTRY),
        GOATFARM_ENVIRONMENT="production",
        GOATFARM_EDGE_PUBLIC_SCHEME="https",
    )
    assert result.returncode == 1
    assert "invalid number of the map parameters" in result.stderr


class _StubUpstream(ThreadingHTTPServer):
    """Answers every request; records (method, path, X-Forwarded-For)."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _StubHandler)
        self.requests: list[tuple[str, str, str]] = []
        self.login_status = 200
        self.login_headers: dict[str, str] = {}

    @property
    def port(self) -> int:
        return int(self.server_address[1])


class _StubHandler(BaseHTTPRequestHandler):
    def _answer(self) -> None:
        stub = cast(_StubUpstream, self.server)
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        stub.requests.append((self.command, self.path, self.headers.get("X-Forwarded-For") or ""))
        status, headers = 200, {}
        if self.command == "POST" and self.path == "/api/auth/login":
            status, headers = stub.login_status, stub.login_headers
        body = f"stub {self.command} {self.path}\n".encode()
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self._answer()

    def do_POST(self) -> None:
        self._answer()

    def log_message(self, format: str, *args: Any) -> None:
        """Keep the test output quiet."""


@pytest.fixture
def stub_upstream() -> Iterator[_StubUpstream]:
    server = _StubUpstream()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _load_edge_smoke() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ops03_edge_smoke", EDGE_SMOKE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve the module's annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _serve_locally(config: str, *, edge_port: int, upstream_port: int) -> str:
    """Point the rendered edge at this machine; everything else stays as rendered.

    Only the listener and the two upstream addresses change: the container's
    port 3000 becomes a free loopback port, and Docker's ``backend:8000`` and
    ``frontend:3000`` (resolved through 127.0.0.11) become the stub upstream.
    The map, the flood zone, the locations and their headers are untouched.
    """
    replacements = {
        "    listen 3000;\n": (1, f"    listen 127.0.0.1:{edge_port};\n"),
        "set $backend_upstream backend;": (2, "set $backend_upstream 127.0.0.1;"),
        "set $frontend_upstream frontend;": (1, "set $frontend_upstream 127.0.0.1;"),
        "http://$backend_upstream:8000$request_uri;": (
            2,
            f"http://$backend_upstream:{upstream_port}$request_uri;",
        ),
        "http://$frontend_upstream:3000$request_uri;": (
            1,
            f"http://$frontend_upstream:{upstream_port}$request_uri;",
        ),
    }
    for old, (count, new) in replacements.items():
        assert config.count(old) == count, old
        config = config.replace(old, new)
    return config


@contextlib.contextmanager
def _running_nginx(nginx: Path, prefix: Path, port: int) -> Iterator[None]:
    log = prefix / "nginx-stderr.log"
    with log.open("w") as stderr:
        process = subprocess.Popen(
            [
                str(nginx),
                "-p",
                f"{prefix}/",
                "-c",
                str(prefix / "nginx.conf"),
                "-e",
                "stderr",
                "-g",
                "daemon off;",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr,
        )
    try:
        deadline = time.monotonic() + 15
        while True:
            if process.poll() is not None:
                raise AssertionError(f"nginx exited with {process.returncode}:\n{log.read_text()}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                if time.monotonic() > deadline:
                    raise AssertionError(
                        f"nginx never listened on port {port}:\n{log.read_text()}"
                    ) from None
                time.sleep(0.05)
        yield
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def test_production_edge_serves_and_limits_login_floods_by_the_rightmost_address(
    tmp_path: Path,
    real_nginx: Path,
    stub_upstream: _StubUpstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rendered production template, run by nginx, does what CI's smoke checks.

    The entrypoint renders the production template exactly as the container
    does (a stand-in takes the place of its final ``exec nginx``), with the
    Compose defaults: 5r/s and a burst of 20.
    """
    prefix, _ = _nginx_prefix(tmp_path, real_nginx)
    rendered = prefix / "conf.d" / "default.conf"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    _write_executable(fake_bin / "nginx", "#!/bin/sh\nexit 0\n")
    subprocess.run(
        ["/bin/sh", str(ENTRYPOINT)],
        env=_entrypoint_env(
            PATH=f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}",
            GOATFARM_ENVIRONMENT="production",
            GOATFARM_EDGE_PUBLIC_SCHEME="https",
            GOATFARM_EDGE_BIND_HOST="127.0.0.1",
            EDGE_TEMPLATE_PATH=str(PRODUCTION_TEMPLATE),
            EDGE_RENDERED_CONFIG_PATH=str(rendered),
        ),
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    container_config = rendered.read_text()
    assert "limit_req_zone $auth_flood_key zone=auth_flood:10m rate=5r/s;" in container_config
    burst_match = re.search(r"burst=(\d+) nodelay;", container_config)
    assert burst_match is not None
    burst = int(burst_match.group(1))
    assert burst == 20

    smoke = _load_edge_smoke()
    host = "127.0.0.1"
    edge_port = _free_port()
    rendered.write_text(
        _serve_locally(container_config, edge_port=edge_port, upstream_port=stub_upstream.port)
    )
    with _running_nginx(real_nginx, prefix, edge_port):
        # nginx answers its own health check; no upstream is involved.
        healthz = smoke.send(host, edge_port, "GET", "/edge-healthz")
        assert (healthz.status, healthz.body) == (200, b"ok\n")
        assert stub_upstream.requests == []

        smoke.check_routes(host, edge_port)
        assert [request[:2] for request in stub_upstream.requests] == [
            ("GET", "/"),
            ("GET", "/api/"),
        ]

        replies = smoke.check_auth_flood(host, edge_port, attempts=30, burst=burst)
        statuses = [reply.status for reply in replies]
        assert statuses[: burst + 1] == [200] * (burst + 1)
        limited = [reply for reply in replies if reply.status == 429]
        assert limited
        for reply in limited:
            # The edge's own rejection, with the edge header policy.
            assert reply.headers["retry-after"] == "300"
            assert reply.headers["strict-transport-security"] == (
                "max-age=63072000; includeSubDomains"
            )
            assert reply.headers["x-content-type-options"] == "nosniff"
            assert reply.body == b"rate limited\n"
        # Only the logins the edge let through reached the API, each with the
        # client's chain and the address nginx saw appended.
        logins = [request for request in stub_upstream.requests if request[0] == "POST"]
        assert len(logins) == statuses.count(200)
        assert logins[0][2] == "198.51.100.1, 203.0.113.7, 127.0.0.1"

        smoke.check_rightmost_key(host, edge_port)

        # The script exactly as CI runs it, on addresses this edge has not
        # seen (a fresh bucket).
        monkeypatch.setattr(smoke, "THROTTLED_ADDRESS", "203.0.113.99")
        monkeypatch.setattr(smoke, "FRESH_ADDRESS", "192.0.2.99")
        assert smoke.main([f"http://{host}:{edge_port}", "--burst", str(burst)]) == 0


def test_edge_smoke_fails_an_edge_that_does_not_limit_the_flood(
    stub_upstream: _StubUpstream, capsys: pytest.CaptureFixture[str]
) -> None:
    """The smoke script fails, rather than passes, on an edge that misbehaves."""
    smoke = _load_edge_smoke()
    origin = f"http://127.0.0.1:{stub_upstream.port}"
    assert smoke.main([origin, "--burst", "20"]) == 1
    assert "were never limited" in capsys.readouterr().err

    stub_upstream.login_status = 429
    assert smoke.main([origin, "--burst", "20"]) == 1
    assert "Retry-After ''" in capsys.readouterr().err

    stub_upstream.login_headers = {"Retry-After": "300"}
    assert smoke.main([origin, "--burst", "20"]) == 1
    assert "the first 21 logins must pass" in capsys.readouterr().err

    stub_upstream.login_status = 502
    assert smoke.main([origin, "--burst", "20"]) == 1
    assert "returned 502" in capsys.readouterr().err

    closed = f"http://127.0.0.1:{_free_port()}"
    assert smoke.main([closed, "--burst", "20"]) == 1
    assert "edge smoke failed" in capsys.readouterr().err

    for arguments in (
        [origin],
        ["https://127.0.0.1:1", "--burst", "20"],
        ["http://127.0.0.1:1/api", "--burst", "20"],
        ["http://127.0.0.1:port", "--burst", "20"],
        ["http://127.0.0.1:99999", "--burst", "20"],
        [origin, "--burst", "20", "--attempts", "21"],
        [origin, "--burst", "-1"],
    ):
        with pytest.raises(SystemExit) as exited:
            smoke.main(arguments)
        assert exited.value.code == 2, arguments


# ---------------------------------------------------------------------------
# CI's docker job, run as written against a stand-in docker
# ---------------------------------------------------------------------------
FAKE_DOCKER = r'''#!{python}
"""Stand-in for the docker CLI in CI's edge steps (ops-03 tests)."""
import json
import os
import subprocess
import sys
from pathlib import Path

VALUED = {{
    "--name", "--network", "--network-alias", "--publish", "--tmpfs", "--cap-drop",
    "--cap-add", "--security-opt", "--memory", "--cpus", "-v", "-e", "--entrypoint",
}}
FLAGS = {{"--rm", "--detach", "--read-only"}}


def log(record):
    with open(os.environ["FAKE_DOCKER_LOG"], "a") as stream:
        stream.write(json.dumps(record) + "\n")


args = sys.argv[1:]
record = {{"argv": args}}
status = 0
if args[:1] == ["run"]:
    options = []
    index = 1
    while index < len(args) and args[index].startswith("-"):
        if args[index] in FLAGS:
            options.append([args[index]])
            index += 1
        elif args[index] in VALUED and index + 1 < len(args):
            options.append([args[index], args[index + 1]])
            index += 2
        else:
            record.update(error="unknown docker run option " + args[index], status=125)
            log(record)
            sys.exit(125)
    image, command = args[index], args[index + 1:]
    mounts = {{}}
    env = {{}}
    for option in options:
        if option[0] == "-v":
            source, target, mode = option[1].split(":")
            path = Path(source)
            mounts[target] = {{
                "source": source,
                "mode": mode,
                "content": path.read_text() if path.is_file() else None,
            }}
        elif option[0] == "-e":
            name, _, value = option[1].partition("=")
            env[name] = value
    record.update(options=options, image=image, command=command, mounts=mounts, env=env)
    if image != os.environ["FAKE_DOCKER_IMAGE"]:
        status = 125
    elif command == ["/bin/sh", "/edge-entrypoint.sh"]:
        # The edge container: run the mounted entrypoint on the mounted
        # template, rendering into the conf.d tmpfs. A detached edge "starts"
        # a recording nginx; a foreground one runs the test nginx.
        detached = ["--detach"] in options
        nginx_dir = os.environ[
            "FAKE_DOCKER_STARTED_NGINX" if detached else "FAKE_DOCKER_TEST_NGINX"
        ]
        rendered = Path(os.environ["FAKE_DOCKER_RENDERED"])
        rendered.unlink(missing_ok=True)
        run_env = {{"PATH": nginx_dir + os.pathsep + "/usr/bin:/bin"}}
        run_env.update(env)
        run_env["EDGE_TEMPLATE_PATH"] = mounts["/edge-proxy.template"]["source"]
        run_env["EDGE_RENDERED_CONFIG_PATH"] = str(rendered)
        run_env["FAKE_NGINX_ARGV"] = os.environ["FAKE_NGINX_ARGV"]
        Path(os.environ["FAKE_NGINX_ARGV"]).unlink(missing_ok=True)
        completed = subprocess.run(
            ["/bin/sh", mounts["/edge-entrypoint.sh"]["source"]],
            env=run_env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        status = completed.returncode
        argv_file = Path(os.environ["FAKE_NGINX_ARGV"])
        record.update(
            stderr=completed.stderr,
            rendered=rendered.read_text() if rendered.exists() else None,
            nginx_argv=argv_file.read_text().splitlines() if argv_file.exists() else None,
        )
        sys.stderr.write(completed.stderr)
elif args[:1] == ["exec"]:
    status = int(os.environ.get("FAKE_DOCKER_EXEC_STATUS", "0"))
record["status"] = status
log(record)
sys.exit(status)
'''

FAKE_PYTHON3 = r"""#!{python}
import json
import os
import sys

args = sys.argv[1:]
if args[:1] == [".github/scripts/edge_smoke.py"]:
    with open(os.environ["FAKE_DOCKER_LOG"], "a") as stream:
        stream.write(json.dumps({{"argv": ["python3", *args], "status": 0}}) + "\n")
    sys.exit(0)
os.execv(sys.executable, [sys.executable, *args])
"""

RECORDING_NGINX = '#!/bin/sh\nprintf \'%s\\n\' "$@" > "$FAKE_NGINX_ARGV"\nexit 0\n'


def _docker_steps() -> list[dict[str, Any]]:
    workflow = yaml.load(CI_WORKFLOW.read_text(), Loader=yaml.BaseLoader)
    job = workflow["jobs"]["docker"]
    assert "defaults" not in job and "if" not in job
    steps: list[dict[str, Any]] = job["steps"]
    return steps


def _docker_step(name: str) -> dict[str, Any]:
    (step,) = [step for step in _docker_steps() if step.get("name") == name]
    return step


def _recording_nginx_dir(root: Path) -> Path:
    directory = root / "recording-nginx"
    directory.mkdir(parents=True)
    _write_executable(directory / "nginx", RECORDING_NGINX)
    return directory


def _run_ci_step(
    tmp_path: Path,
    name: str,
    *,
    test_nginx: Path,
    rendered: Path,
    cwd: Path = REPO_ROOT,
    exec_status: int = 0,
) -> tuple[subprocess.CompletedProcess[str], list[dict[str, Any]]]:
    """Run one CI step's shell text the way GitHub does (``bash -e``), docker stood in."""
    step = _docker_step(name)
    # GitHub runs a `run` step with `bash -e`; nothing may skip or soften it.
    assert not {"if", "continue-on-error", "shell", "working-directory"} & set(step)
    fake_bin = tmp_path / "ci-bin"
    fake_bin.mkdir()
    _write_executable(fake_bin / "docker", FAKE_DOCKER.format(python=sys.executable))
    _write_executable(fake_bin / "python3", FAKE_PYTHON3.format(python=sys.executable))
    # The readiness loops sleep between attempts; nothing to wait for here.
    _write_executable(fake_bin / "sleep", "#!/bin/sh\nexit 0\n")
    script = tmp_path / "step.sh"
    script.write_text(step["run"])
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    log = tmp_path / "docker.log"
    bash = shutil.which("bash")
    assert bash is not None
    env = {
        "PATH": os.pathsep.join([str(fake_bin), "/usr/bin", "/bin"]),
        "HOME": str(tmp_path),
        "RUNNER_TEMP": str(runner_temp),
        "FAKE_DOCKER_LOG": str(log),
        "FAKE_DOCKER_IMAGE": EDGE_IMAGE,
        "FAKE_DOCKER_TEST_NGINX": str(test_nginx),
        "FAKE_DOCKER_STARTED_NGINX": str(_recording_nginx_dir(tmp_path / "started")),
        "FAKE_DOCKER_RENDERED": str(rendered),
        "FAKE_DOCKER_EXEC_STATUS": str(exec_status),
        "FAKE_NGINX_ARGV": str(tmp_path / "nginx-argv"),
    }
    result = subprocess.run(
        [bash, "-e", str(script)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return result, calls


def _option_values(options: list[list[str]], flag: str) -> list[str]:
    return [option[1] for option in options if len(option) == 2 and option[0] == flag]


def _assert_compose_edge_runtime(options: list[list[str]], service: dict[str, Any]) -> None:
    """The docker run options carry the Compose edge service's runtime hardening."""
    assert service["read_only"] is True and ["--read-only"] in options
    assert sorted(_option_values(options, "--tmpfs")) == sorted(service["tmpfs"])
    assert _option_values(options, "--cap-drop") == service["cap_drop"] == ["ALL"]
    assert sorted(_option_values(options, "--cap-add")) == sorted(service["cap_add"])
    assert _option_values(options, "--security-opt") == service["security_opt"]
    assert _option_values(options, "--memory") == [service["mem_limit"]]
    assert [float(value) for value in _option_values(options, "--cpus")] == [service["cpus"]]


def _compose_edge(compose: Path) -> dict[str, Any]:
    edge: dict[str, Any] = yaml.safe_load(compose.read_text())["services"]["edge"]
    return edge


def _compose_template(compose: Path) -> Path:
    configs = yaml.safe_load(compose.read_text())["configs"]
    template = str(configs["edge_proxy"]["file"])
    return (REPO_ROOT / template).resolve()


def _effective_edge_env(env: dict[str, str]) -> dict[str, str]:
    """What the entrypoint reads: ``env``, else the entrypoint's own defaults."""
    defaults = dict(re.findall(r"\$\{(GOATFARM_[A-Z0-9_]+):-([^}]*)\}", ENTRYPOINT.read_text()))
    return {**defaults, **env}


def _compose_default(value: object) -> str:
    """A Compose environment value with no deployment override."""
    text = str(value).lower() if isinstance(value, bool) else str(value)
    match = re.fullmatch(r"\$\{[A-Z0-9_]+:-([^}]*)\}", text)
    return match.group(1) if match else text


def _real_or_recording_nginx(tmp_path: Path) -> tuple[Path, Path, bool]:
    """(nginx bin dir, rendered path, is real): the real nginx -t where installed."""
    found = _find_nginx()
    if found is None:
        rendered = tmp_path / "rendered" / "default.conf"
        rendered.parent.mkdir()
        return _recording_nginx_dir(tmp_path), rendered, False
    prefix, bin_dir = _nginx_prefix(tmp_path, found)
    return bin_dir, prefix / "conf.d" / "default.conf", True


def test_ci_docker_job_builds_the_edge_image_before_testing_it() -> None:
    steps = _docker_steps()
    names = [step.get("name") for step in steps]
    build = steps[names.index(BUILD_STEP)]
    backend_build = steps[names.index("Build backend image")]
    assert build["uses"] == backend_build["uses"]
    # The release and security workflows build the edge the same way.
    assert build["with"] == {
        "context": ".",
        "file": "docker/edge/Dockerfile",
        "push": "false",
        "load": "true",
        "tags": EDGE_IMAGE,
    }
    assert names.index(BUILD_STEP) < names.index(CONFIG_TEST_STEP) < names.index(SMOKE_STEP)
    bash = shutil.which("bash")
    assert bash is not None
    for name in (CONFIG_TEST_STEP, SMOKE_STEP):
        syntax = subprocess.run(
            [bash, "-n", "-c", _docker_step(name)["run"]],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        assert syntax.returncode == 0, (name, syntax.stderr)
    # The job grows by the edge build and its checks.
    workflow = yaml.load(CI_WORKFLOW.read_text(), Loader=yaml.BaseLoader)
    assert int(workflow["jobs"]["docker"]["timeout-minutes"]) >= 20


def test_ci_nginx_t_step_checks_both_templates_like_the_compose_edge(tmp_path: Path) -> None:
    test_nginx, rendered, real = _real_or_recording_nginx(tmp_path)
    result, calls = _run_ci_step(
        tmp_path, CONFIG_TEST_STEP, test_nginx=test_nginx, rendered=rendered
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert [call["argv"][0] for call in calls] == ["run", "run", "run"]

    production_edge = _compose_edge(PRODUCTION_COMPOSE)
    dev_edge = _compose_edge(DEV_COMPOSE)
    checked = set()
    for call in calls:
        options = call["options"]
        assert ["--rm"] in options
        assert _option_values(options, "--network") == ["none"]
        assert ["--detach"] not in options
        _assert_compose_edge_runtime(options, production_edge)
        _assert_compose_edge_runtime(options, dev_edge)
        assert call["image"] == EDGE_IMAGE
        assert call["command"] == production_edge["command"] == dev_edge["command"]
        mounts = call["mounts"]
        assert set(mounts) == {"/edge-proxy.template", "/edge-entrypoint.sh"}
        assert {mount["mode"] for mount in mounts.values()} == {"ro"}
        assert Path(mounts["/edge-entrypoint.sh"]["source"]).resolve() == ENTRYPOINT.resolve()
        env = call["env"]
        assert env["GOATFARM_EDGE_CONFIG_TEST"] == "true"
        assert env["GOATFARM_EDGE_BIND_HOST"] == "127.0.0.1"
        template = Path(mounts["/edge-proxy.template"]["source"]).resolve()
        checked.add((template, env["GOATFARM_ENVIRONMENT"], env["GOATFARM_EDGE_PUBLIC_SCHEME"]))
        assert call["status"] == 0, call["stderr"]
        assert call["rendered"] is not None and "__GOATFARM_EDGE_" not in call["rendered"]
        if real:
            assert "test is successful" in call["stderr"]
        else:
            assert call["nginx_argv"] == ["-t", "-g", "daemon off;"]
    production_template = _compose_template(PRODUCTION_COMPOSE)
    dev_template = _compose_template(DEV_COMPOSE)
    assert production_template == PRODUCTION_TEMPLATE.resolve()
    assert dev_template == DEV_TEMPLATE.resolve()
    assert checked == {
        (dev_template, "development", "http"),
        (dev_template, "production", "https"),
        (
            production_template,
            production_edge["environment"]["GOATFARM_ENVIRONMENT"],
            production_edge["environment"]["GOATFARM_EDGE_PUBLIC_SCHEME"],
        ),
    }


def test_ci_nginx_t_step_fails_on_the_unquoted_flood_key(tmp_path: Path, real_nginx: Path) -> None:
    """The CI check fails the build on the template that crash-looped production."""
    checkout = tmp_path / "checkout"
    (checkout / "docker").mkdir(parents=True)
    shutil.copy2(ENTRYPOINT, checkout / "docker" / ENTRYPOINT.name)
    shutil.copy2(DEV_TEMPLATE, checkout / "docker" / DEV_TEMPLATE.name)
    (checkout / "docker" / PRODUCTION_TEMPLATE.name).write_text(
        PRODUCTION_TEMPLATE.read_text().replace(QUOTED_FLOOD_KEY_ENTRY, UNQUOTED_FLOOD_KEY_ENTRY)
    )
    prefix, bin_dir = _nginx_prefix(tmp_path, real_nginx)
    result, calls = _run_ci_step(
        tmp_path,
        CONFIG_TEST_STEP,
        test_nginx=bin_dir,
        rendered=prefix / "conf.d" / "default.conf",
        cwd=checkout,
    )
    assert result.returncode != 0
    assert "invalid number of the map parameters" in result.stderr
    assert [call["status"] for call in calls][-1] == 1


def test_ci_smoke_step_starts_the_production_edge_like_compose(tmp_path: Path) -> None:
    rendered = tmp_path / "rendered" / "default.conf"
    rendered.parent.mkdir()
    result, calls = _run_ci_step(
        tmp_path,
        SMOKE_STEP,
        test_nginx=_recording_nginx_dir(tmp_path),
        rendered=rendered,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    commands = [call["argv"] for call in calls]
    kinds = [" ".join(argv[:2]) for argv in commands]

    # A user-defined network, so Docker's resolver at 127.0.0.11 answers.
    assert commands[0][:2] == ["network", "create"]
    network = commands[0][2]
    upstream, edge = (call for call in calls if call["argv"][0] == "run")
    production = yaml.safe_load(PRODUCTION_COMPOSE.read_text())
    service = production["services"]["edge"]
    template = PRODUCTION_TEMPLATE.read_text()
    statements = nginx_statements(template)

    # One stub answers for the backend and the frontend, on the ports the
    # production template proxies to.
    upstream_ports = {
        int(port)
        for port in re.findall(r"proxy_pass http://\$\w+_upstream:(\d+)\$request_uri;", template)
    }
    assert upstream_ports == {8000, 3000}
    upstream_options = upstream["options"]
    assert ["--detach"] in upstream_options
    assert _option_values(upstream_options, "--network") == [network]
    assert sorted(_option_values(upstream_options, "--network-alias")) == ["backend", "frontend"]
    assert _option_values(upstream_options, "--entrypoint") == ["nginx"]
    assert upstream["image"] == EDGE_IMAGE
    assert upstream["command"] == ["-g", "daemon off;"]
    stub_mount = upstream["mounts"]["/etc/nginx/conf.d/default.conf"]
    assert stub_mount["mode"] == "ro"
    stub = nginx_statements(stub_mount["content"])
    assert {int(args[1]) for args, _ in stub if args[:1] == ["listen"]} == upstream_ports
    assert ["return", "200", "stub upstream\n"] in [args for args, _ in stub]

    # The edge: the Compose production service's flags, files and env.
    options = edge["options"]
    assert ["--detach"] in options
    assert _option_values(options, "--network") == [network]
    (listen,) = [args[1] for args, _ in statements if args[:1] == ["listen"]]
    (publish,) = _option_values(options, "--publish")
    host_address, host_port, container_port = publish.split(":")
    assert (host_address, container_port) == ("127.0.0.1", listen)
    _assert_compose_edge_runtime(options, service)
    assert edge["image"] == EDGE_IMAGE
    assert edge["command"] == service["command"]
    mounts = edge["mounts"]
    assert set(mounts) == {"/edge-proxy.template", "/edge-entrypoint.sh"}
    assert {mount["mode"] for mount in mounts.values()} == {"ro"}
    assert Path(mounts["/edge-proxy.template"]["source"]).resolve() == _compose_template(
        PRODUCTION_COMPOSE
    )
    assert Path(mounts["/edge-entrypoint.sh"]["source"]).resolve() == ENTRYPOINT.resolve()
    assert "GOATFARM_EDGE_CONFIG_TEST" not in edge["env"]
    effective = _effective_edge_env(edge["env"])
    for name, value in service["environment"].items():
        assert effective[name] == _compose_default(value), name
    # The real entrypoint accepted that environment, rendered the template
    # and started nginx in the foreground, as the container does.
    assert edge["status"] == 0, edge["stderr"]
    assert edge["nginx_argv"] == ["-g", "daemon off;"]
    assert "__GOATFARM_EDGE_" not in edge["rendered"]
    assert "proxy_set_header X-Forwarded-Proto https;" in edge["rendered"]

    # Ready means the Compose health check passes inside the edge, and the
    # stub answers on both upstream ports.
    execs = [argv for argv in commands if argv[0] == "exec"]
    health = service["healthcheck"]["test"]
    assert health[0] == "CMD"
    assert ["exec", "goatfarm-edge-smoke", *health[1:]] in execs
    for port in upstream_ports:
        assert [
            "exec",
            "goatfarm-edge-smoke-upstream",
            "wget",
            "-q",
            "-O",
            "/dev/null",
            f"http://127.0.0.1:{port}/",
        ] in execs

    # Then the smoke script, through the published port, with the burst the
    # production edge runs with by default.
    burst = _compose_default(service["environment"]["GOATFARM_EDGE_AUTH_BURST"])
    smoke = ["python3", ".github/scripts/edge_smoke.py", f"http://127.0.0.1:{host_port}"]
    assert [*smoke, "--burst", burst] in commands
    smoke_at = commands.index([*smoke, "--burst", burst])
    assert kinds.index("exec goatfarm-edge-smoke") < smoke_at

    # Cleanup runs last, whatever happened.
    assert commands[smoke_at + 1 :] == [
        ["logs", "goatfarm-edge-smoke"],
        ["rm", "--force", "goatfarm-edge-smoke", "goatfarm-edge-smoke-upstream"],
        ["network", "rm", network],
    ]


def test_ci_smoke_step_fails_and_cleans_up_when_the_edge_never_turns_healthy(
    tmp_path: Path,
) -> None:
    rendered = tmp_path / "rendered" / "default.conf"
    rendered.parent.mkdir()
    result, calls = _run_ci_step(
        tmp_path,
        SMOKE_STEP,
        test_nginx=_recording_nginx_dir(tmp_path),
        rendered=rendered,
        exec_status=1,
    )
    assert result.returncode != 0
    assert "never passed" in result.stderr
    commands = [call["argv"] for call in calls]
    assert not any(argv[0] == "python3" for argv in commands)
    network = commands[0][2]
    assert commands[-3:] == [
        ["logs", "goatfarm-edge-smoke"],
        ["rm", "--force", "goatfarm-edge-smoke", "goatfarm-edge-smoke-upstream"],
        ["network", "rm", network],
    ]
