"""ops-03, independent tests: the edge templates under a real nginx.

The production edge crash-looped because nginx refused its own template. The
auth-flood map key was an unquoted regex with spaces in its character classes,
so nginx split the entry into five arguments and stopped with "invalid number
of the map parameters". The fix quotes the key. These tests check what a
tokenizer or a text match cannot:

* the real entrypoint's normal start now leaves a running nginx that answers
  its health check and both upstream routes, while the pre-fix entry makes the
  same start exit at once with the error production logged;
* the flood key that real nginx (PCRE) computes for each X-Forwarded-For
  shape: the rightmost entry with spaces and tabs trimmed (so the quoted
  ``\\t`` really is a tab), and the socket address when no entry is usable;
* the buckets at runtime: one per rightmost address across every /api/auth
  path, other routes never limited, rejected logins never forwarded, and the
  dev template keyed on the socket whatever the header says;
* the config-test mode keeps every entrypoint guard and never serves;
* CI's smoke script fails edges keyed or answering wrongly, and CI's stub
  upstream and nginx -t step do what the docker job needs;
* the grammar port behind the fast unit test agrees with real nginx.

Each nginx runs on loopback from a private prefix laid out like the edge
image's /etc/nginx (its nginx.conf, with paths moved into the prefix). The
tests skip without nginx 1.23 or later (repeated header lines are joined in
``$http_*`` from 1.23.0); CI's docker job runs the edge image's own nginx.
"""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest
import yaml

from .nginx_grammar import nginx_map_blocks, nginx_statements

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKER_DIR = REPO_ROOT / "docker"
ENTRYPOINT = DOCKER_DIR / "edge-entrypoint.sh"
PRODUCTION_TEMPLATE = DOCKER_DIR / "edge-proxy.production.conf.template"
DEV_TEMPLATE = DOCKER_DIR / "edge-proxy.dev.conf.template"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
EDGE_SMOKE = REPO_ROOT / ".github" / "scripts" / "edge_smoke.py"
CONFIG_TEST_STEP = "Check both edge templates with nginx -t in the built edge image"
SMOKE_STEP = "Smoke-test the production edge from the built edge image"

# The flood-key entry as it ships, and as it shipped before ops-03.
QUOTED_ENTRY = '"~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$" $client_addr;'
UNQUOTED_ENTRY = "~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$ $client_addr;"
# $binary_remote_addr for a loopback client: the map's default branch.
LOOPBACK_KEY = socket.inet_aton("127.0.0.1")
# Operator knobs (validated by the entrypoint) that refill a bucket once a
# minute: three logins per key pass, and timing never decides a result.
SLOW_FLOOD = {"GOATFARM_EDGE_AUTH_RATE": "1r/m", "GOATFARM_EDGE_AUTH_BURST": "2"}
SLOW_ALLOWED = 3
EDGE_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
}
HSTS = "max-age=63072000; includeSubDomains"
MINIMUM_NGINX = (1, 23, 0)


@pytest.fixture(scope="session", autouse=True)
def _database() -> None:
    """No database: these tests run the edge entrypoint and nginx."""


@pytest.fixture(autouse=True)
def _clean_tables() -> None:
    """Override the per-test truncation fixture; nothing here touches the database."""


# ---------------------------------------------------------------------------
# nginx on loopback, laid out like the edge image
# ---------------------------------------------------------------------------
def _nginx_version(binary: str) -> tuple[int, ...] | None:
    try:
        probe = subprocess.run(
            [binary, "-v"], capture_output=True, text=True, check=False, timeout=10
        )
    except OSError:
        return None
    match = re.search(r"nginx/(\d+)\.(\d+)\.(\d+)", probe.stderr + probe.stdout)
    return tuple(int(part) for part in match.groups()) if match else None


def _installed_nginx() -> Path | None:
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
def nginx() -> Path:
    found = _installed_nginx()
    if found is None:
        pytest.skip("needs nginx 1.23 or later; CI's docker job checks the built edge image")
    return found


# The official nginx alpine image's /etc/nginx/nginx.conf with its absolute
# paths moved into the prefix, one worker, and temp paths a non-root nginx
# can create. The rendered template lands in conf.d/default.conf, as in the
# image's /etc/nginx/conf.d tmpfs.
IMAGE_NGINX_CONF = """\
{user}worker_processes  1;

error_log  stderr notice;
pid        run/nginx.pid;

events {{
    worker_connections  1024;
}}

http {{
    include       mime.types;
    default_type  application/octet-stream;

    log_format  main  '$remote_addr - $remote_user [$time_local] "$request" '
                      '$status $body_bytes_sent "$http_referer" '
                      '"$http_user_agent" "$http_x_forwarded_for"';

    access_log  logs/access.log  main;

    sendfile        on;
    keepalive_timeout  65;
{temp_paths}
    include conf.d/*.conf;
}}
"""
MIME_TYPES = "types {\n    text/html html;\n    text/plain txt;\n    application/json json;\n}\n"


@dataclass(frozen=True)
class Prefix:
    root: Path
    bin_dir: Path
    calls: Path

    @property
    def rendered(self) -> Path:
        return self.root / "conf.d" / "default.conf"


def _prefix(base: Path, nginx: Path) -> Prefix:
    """A private nginx prefix and a ``nginx`` on PATH that runs the real one on it.

    The wrapper logs each argument list, so a test can tell whether (and how)
    the entrypoint ran nginx.
    """
    root = base / "nginx-prefix"
    for directory in ("conf.d", "run", "logs", "temp"):
        (root / directory).mkdir(parents=True)
    build = subprocess.run(
        [str(nginx), "-V"], capture_output=True, text=True, check=True, timeout=10
    ).stderr
    modules = ["client_body", "proxy"]
    modules += [
        module
        for module in ("fastcgi", "uwsgi", "scgi")
        if f"--without-http_{module}_module" not in build
    ]
    temp_paths = "".join(f"    {module}_temp_path temp/{module};\n" for module in modules)
    # As root, `user nginx;` would need that account; otherwise nginx ignores it.
    user = "user  nginx;\n" if os.geteuid() != 0 else ""
    (root / "nginx.conf").write_text(IMAGE_NGINX_CONF.format(user=user, temp_paths=temp_paths))
    (root / "mime.types").write_text(MIME_TYPES)
    bin_dir = base / "nginx-bin"
    bin_dir.mkdir()
    calls = base / "nginx-calls.log"
    wrapper = bin_dir / "nginx"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{calls}"\n'
        f'exec "{nginx}" -p "{root}/" -c "{root}/nginx.conf" -e stderr "$@"\n'
    )
    wrapper.chmod(0o755)
    return Prefix(root, bin_dir, calls)


def _edge_env(prefix: Prefix, template: Path, settings: dict[str, str]) -> dict[str, str]:
    """The production edge's Compose environment, then ``settings``."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GOATFARM_", "EDGE_"))
    }
    env.update(
        {
            "PATH": f"{prefix.bin_dir}{os.pathsep}{env.get('PATH', '/usr/bin:/bin')}",
            "GOATFARM_ENVIRONMENT": "production",
            "GOATFARM_EDGE_PUBLIC_SCHEME": "https",
            "GOATFARM_EDGE_BIND_HOST": "127.0.0.1",
            "EDGE_TEMPLATE_PATH": str(template),
            "EDGE_RENDERED_CONFIG_PATH": str(prefix.rendered),
        }
    )
    env.update(settings)
    return env


def _stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def _run_to_exit(argv: list[str], env: dict[str, str], timeout: float = 30) -> tuple[int, str]:
    """Run until the process exits; one that keeps serving fails the test (and is stopped)."""
    process = subprocess.Popen(
        argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )
    try:
        _, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop(process)
        raise AssertionError(f"{argv} was still running after {timeout}s") from None
    return process.returncode, stderr.decode()


def _config_test(
    base: Path, nginx: Path, template_text: str, **settings: str
) -> tuple[int, str, Prefix]:
    """The real entrypoint in config-test mode; the real nginx -t gives the verdict."""
    prefix = _prefix(base, nginx)
    template = base / "edge-proxy.template"
    template.write_text(template_text)
    status, stderr = _run_to_exit(
        ["/bin/sh", str(ENTRYPOINT)],
        _edge_env(prefix, template, {"GOATFARM_EDGE_CONFIG_TEST": "true", **settings}),
        timeout=60,
    )
    return status, stderr, prefix


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _on_loopback(template_text: str, *, edge_port: int, upstream_port: int) -> str:
    """Move only the listener and the two upstream addresses onto this machine.

    Docker's ``backend:8000`` and ``frontend:3000`` (resolved through
    127.0.0.11) become one stub upstream; the map, the zone, the locations and
    their headers stay exactly as rendered.
    """
    for old, count, new in (
        ("    listen 3000;\n", 1, f"    listen 127.0.0.1:{edge_port};\n"),
        ("set $backend_upstream backend;", 2, "set $backend_upstream 127.0.0.1;"),
        ("set $frontend_upstream frontend;", 1, "set $frontend_upstream 127.0.0.1;"),
        (
            "http://$backend_upstream:8000$request_uri;",
            2,
            f"http://$backend_upstream:{upstream_port}$request_uri;",
        ),
        (
            "http://$frontend_upstream:3000$request_uri;",
            1,
            f"http://$frontend_upstream:{upstream_port}$request_uri;",
        ),
    ):
        assert template_text.count(old) == count, old
        template_text = template_text.replace(old, new)
    return template_text


@dataclass(frozen=True)
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes


def _send(
    port: int,
    method: str,
    path: str,
    forwarded_for: Sequence[str] = (),
    *,
    body: bytes | None = None,
) -> Reply:
    """One request on its own connection; each ``forwarded_for`` item is one header line."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.putrequest(method, path)
        for value in forwarded_for:
            connection.putheader("X-Forwarded-For", value)
        connection.putheader("Connection", "close")
        if body is not None:
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        return Reply(
            response.status,
            {name.lower(): value for name, value in response.getheaders()},
            response.read(),
        )
    finally:
        connection.close()


def _login(port: int, *forwarded_for: str, path: str = "/api/auth/login") -> Reply:
    return _send(port, "POST", path, forwarded_for, body=b"{}")


def _answers(port: int, path: str, body_start: bytes) -> bool:
    try:
        reply = _send(port, "GET", path)
    except (OSError, http.client.HTTPException):
        return False
    return reply.status == 200 and reply.body.startswith(body_start)


@dataclass(frozen=True)
class Served:
    process: subprocess.Popen[bytes]
    prefix: Prefix
    ports: tuple[int, ...]


Attempt = Callable[[Prefix, tuple[int, ...]], tuple[list[str], dict[str, str], Callable[[], bool]]]


@contextlib.contextmanager
def _serving(base: Path, nginx: Path, port_count: int, attempt: Attempt) -> Iterator[Served]:
    """Start a foreground nginx on fresh loopback ports and wait until it answers.

    A port another process took in the meantime makes nginx exit with
    "Address already in use"; then it starts again on new ports.
    """
    for number in range(3):
        directory = base / f"serve-{number}"
        directory.mkdir()
        prefix = _prefix(directory, nginx)
        ports = tuple(_free_port() for _ in range(port_count))
        argv, env, ready = attempt(prefix, ports)
        log = directory / "stderr.log"
        with log.open("wb") as stderr:
            process = subprocess.Popen(
                argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr
            )
        try:
            deadline = time.monotonic() + 20
            while process.poll() is None and not ready():
                if time.monotonic() > deadline:
                    raise AssertionError(f"nginx never answered:\n{log.read_text()}")
                time.sleep(0.05)
            if process.poll() is not None:
                output = log.read_text()
                if "Address already in use" in output and number < 2:
                    continue
                raise AssertionError(f"nginx exited with {process.returncode}:\n{output}")
            yield Served(process, prefix, ports)
            return
        finally:
            _stop(process)
    raise AssertionError("no free loopback ports")


ECHO_SERVER = """\
# Test probe, not part of the template: report the flood key nginx computed.
server {{
    listen 127.0.0.1:{port};
    location / {{
        return 200 "[$auth_flood_key]";
    }}
}}
"""


@dataclass(frozen=True)
class Edge:
    port: int
    echo_port: int
    process: subprocess.Popen[bytes]
    prefix: Prefix


@contextlib.contextmanager
def _started_edge(
    base: Path,
    nginx: Path,
    template_text: str,
    *,
    upstream_port: int,
    echo: bool = False,
    settings: dict[str, str] | None = None,
) -> Iterator[Edge]:
    """Start the edge as its container does: the real entrypoint renders the
    template, then execs nginx in the foreground (here on loopback ports)."""

    def attempt(
        prefix: Prefix, ports: tuple[int, ...]
    ) -> tuple[list[str], dict[str, str], Callable[[], bool]]:
        edge_port, echo_port = ports
        template = prefix.root.parent / "edge-proxy.template"
        template.write_text(
            _on_loopback(template_text, edge_port=edge_port, upstream_port=upstream_port)
        )
        if echo:
            (prefix.root / "conf.d" / "zz-flood-key-echo.conf").write_text(
                ECHO_SERVER.format(port=echo_port)
            )

        def ready() -> bool:
            return _answers(edge_port, "/edge-healthz", b"ok\n") and (
                not echo or _answers(echo_port, "/", b"[")
            )

        return ["/bin/sh", str(ENTRYPOINT)], _edge_env(prefix, template, settings or {}), ready

    with _serving(base, nginx, 2, attempt) as served:
        yield Edge(served.ports[0], served.ports[1], served.process, served.prefix)


@dataclass(frozen=True)
class Seen:
    method: str
    path: str
    headers: dict[str, str]


class _Upstream(ThreadingHTTPServer):
    """The backend and the frontend: answers 200 and records what reached it."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _UpstreamHandler)
        self.seen: list[Seen] = []
        self.lock = threading.Lock()

    @property
    def port(self) -> int:
        return int(self.server_address[1])


class _UpstreamHandler(BaseHTTPRequestHandler):
    def _answer(self) -> None:
        upstream = cast(_Upstream, self.server)
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        with upstream.lock:
            upstream.seen.append(
                Seen(
                    self.command,
                    self.path,
                    {name.lower(): value for name, value in self.headers.items()},
                )
            )
        body = f"upstream {self.command} {self.path}\n".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self._answer()

    def do_POST(self) -> None:
        self._answer()

    def log_message(self, format: str, *args: Any) -> None:
        """Quiet."""


@pytest.fixture
def upstream() -> Iterator[_Upstream]:
    server = _Upstream()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _edge_smoke() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ops03_independent_edge_smoke", EDGE_SMOKE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve the module's string annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _run_smoke(argv: list[str]) -> int:
    return int(_edge_smoke().main(argv))


def _docker_step(name: str) -> dict[str, Any]:
    workflow = yaml.safe_load(CI_WORKFLOW.read_text())
    (step,) = [step for step in workflow["jobs"]["docker"]["steps"] if step.get("name") == name]
    return cast(dict[str, Any], step)


# ---------------------------------------------------------------------------
# nginx -t through the entrypoint's config-test mode
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("template", "environment", "scheme"),
    [
        (DEV_TEMPLATE, "development", "http"),
        (DEV_TEMPLATE, "production", "https"),
        (PRODUCTION_TEMPLATE, "production", "https"),
    ],
    ids=["dev", "dev-on-a-staging-host", "production"],
)
def test_config_test_mode_passes_each_template_under_the_image_nginx_conf(
    tmp_path: Path, nginx: Path, template: Path, environment: str, scheme: str
) -> None:
    """The exact template, inside the image's own http{} (mime types, log format, ...)."""
    status, stderr, prefix = _config_test(
        tmp_path,
        nginx,
        template.read_text(),
        GOATFARM_ENVIRONMENT=environment,
        GOATFARM_EDGE_PUBLIC_SCHEME=scheme,
    )
    assert status == 0, stderr
    assert "test is successful" in stderr
    assert "[emerg]" not in stderr
    # nginx ran once, as a configuration test with the start's global directives.
    assert prefix.calls.read_text().splitlines() == ["-t -g daemon off;"]
    rendered = prefix.rendered.read_text()
    assert "__GOATFARM_EDGE_" not in rendered
    assert f"proxy_set_header X-Forwarded-Proto {scheme};" in rendered


@pytest.mark.parametrize(
    "settings",
    [
        {"GOATFARM_EDGE_PUBLIC_SCHEME": "http"},
        {"GOATFARM_EDGE_PUBLIC_SCHEME": ""},
        {"GOATFARM_ENVIRONMENT": "staging"},
        {"GOATFARM_SCREENING_ENABLED": "true"},
        {"GOATFARM_EDGE_AUTH_RATE": "0r/s"},
        {"GOATFARM_EDGE_AUTH_RATE": "5r/h"},
        {"GOATFARM_EDGE_AUTH_BURST": "-1"},
        {"GOATFARM_EDGE_MAX_BODY_SIZE": "0"},
        {
            "GOATFARM_ENVIRONMENT": "development",
            "GOATFARM_EDGE_PUBLIC_SCHEME": "http",
            "GOATFARM_EDGE_BIND_HOST": "0.0.0.0",
        },
        {"GOATFARM_EDGE_CONFIG_TEST": "on"},
        {"GOATFARM_EDGE_CONFIG_TEST": "True"},
    ],
    ids=[
        "production-over-http",
        "production-scheme-empty",
        "unknown-environment",
        "screening-without-origins",
        "zero-rate",
        "hourly-rate",
        "negative-burst",
        "zero-body-size",
        "dev-public-bind",
        "config-test-on",
        "config-test-capitalised",
    ],
)
def test_config_test_mode_keeps_every_entrypoint_guard(
    tmp_path: Path, nginx: Path, settings: dict[str, str]
) -> None:
    """Testing a template never waves through settings the edge would refuse to start with."""
    status, stderr, prefix = _config_test(
        tmp_path, nginx, PRODUCTION_TEMPLATE.read_text(), **settings
    )
    assert status == 2, stderr
    assert "edge configuration error" in stderr
    assert not prefix.rendered.exists()
    assert not prefix.calls.exists()


def test_config_test_mode_exits_after_the_test_and_never_serves(
    tmp_path: Path, nginx: Path
) -> None:
    port = _free_port()
    template = _on_loopback(
        PRODUCTION_TEMPLATE.read_text(), edge_port=port, upstream_port=_free_port()
    )
    status, stderr, _prefix_used = _config_test(tmp_path, nginx, template)
    assert status == 0, stderr
    assert "test is successful" in stderr
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1).close()


# ---------------------------------------------------------------------------
# The entrypoint's normal start: what the production container does
# ---------------------------------------------------------------------------
def test_entrypoint_start_leaves_a_running_production_edge(
    tmp_path: Path, nginx: Path, upstream: _Upstream
) -> None:
    """The failure scenario, fixed: the same start now serves instead of exiting."""
    with _started_edge(
        tmp_path, nginx, PRODUCTION_TEMPLATE.read_text(), upstream_port=upstream.port
    ) as edge:
        healthz = _send(edge.port, "GET", "/edge-healthz")
        assert (healthz.status, healthz.body) == (200, b"ok\n")
        assert {name: healthz.headers.get(name) for name in EDGE_HEADERS} == EDGE_HEADERS
        assert healthz.headers["strict-transport-security"] == HSTS
        assert upstream.seen == []

        assert _send(edge.port, "GET", "/").status == 200
        assert _send(edge.port, "GET", "/api/animals?status=ACTIVE").status == 200
        assert _login(edge.port, "198.51.100.1, 203.0.113.7").status == 200
        assert [(seen.method, seen.path) for seen in upstream.seen] == [
            ("GET", "/"),
            ("GET", "/api/animals?status=ACTIVE"),
            ("POST", "/api/auth/login"),
        ]
        forwarded = upstream.seen[-1].headers
        assert forwarded["x-forwarded-for"] == "198.51.100.1, 203.0.113.7, 127.0.0.1"
        assert forwarded["x-forwarded-proto"] == "https"
        assert forwarded["host"] == f"127.0.0.1:{edge.port}"

        # Still the nginx the entrypoint exec'd, started once, still running.
        assert edge.process.poll() is None
        assert edge.prefix.calls.read_text().splitlines() == ["-g daemon off;"]


def test_pre_fix_entry_makes_the_same_start_exit_with_the_production_error(
    tmp_path: Path, nginx: Path, upstream: _Upstream
) -> None:
    """Negative control: the entry as it shipped stops nginx at once, as production logged."""
    template = PRODUCTION_TEMPLATE.read_text()
    assert template.count(QUOTED_ENTRY) == 1
    prefix = _prefix(tmp_path, nginx)
    template_path = tmp_path / "edge-proxy.template"
    template_path.write_text(
        _on_loopback(
            template.replace(QUOTED_ENTRY, UNQUOTED_ENTRY),
            edge_port=_free_port(),
            upstream_port=upstream.port,
        )
    )
    status, stderr = _run_to_exit(
        ["/bin/sh", str(ENTRYPOINT)], _edge_env(prefix, template_path, {})
    )
    assert status == 1, stderr
    rendered = prefix.rendered.read_text().splitlines()
    line = rendered.index(f"    {UNQUOTED_ENTRY}") + 1
    assert "[emerg]" in stderr
    assert re.search(
        rf"invalid number of the map parameters in \S*conf\.d/default\.conf:{line}\b", stderr
    ), stderr
    assert upstream.seen == []


# ---------------------------------------------------------------------------
# The flood key real nginx computes
# ---------------------------------------------------------------------------
FLOOD_KEY_CASES: tuple[tuple[str, tuple[str, ...], bytes], ...] = (
    ("one-address", ("203.0.113.7",), b"203.0.113.7"),
    ("client-prepended", ("198.51.100.9, 203.0.113.7",), b"203.0.113.7"),
    ("no-space-after-comma", ("198.51.100.9,203.0.113.7",), b"203.0.113.7"),
    # A tab: if nginx had kept backslash-t literally, the key would keep it.
    ("tab-after-comma", ("198.51.100.9,\t203.0.113.7",), b"203.0.113.7"),
    ("spaces-and-tabs-around", ("198.51.100.9 ,\t 203.0.113.7 \t",), b"203.0.113.7"),
    ("leading-spaces", ("  203.0.113.7",), b"203.0.113.7"),
    ("long-chain", ("10.0.0.1, 10.0.0.2, 198.51.100.9, 203.0.113.7",), b"203.0.113.7"),
    ("ipv6", ("2001:db8::7",), b"2001:db8::7"),
    ("ipv6-rightmost", ("203.0.113.7, 2001:db8::7",), b"2001:db8::7"),
    # A literal backslash-t class would refuse the letter t.
    ("name-with-letter-t", ("198.51.100.9, tablet-terminator",), b"tablet-terminator"),
    ("repeated-header-lines", ("198.51.100.9", "203.0.113.7"), b"203.0.113.7"),
    # No usable rightmost entry: the map's default, the socket address.
    ("trailing-comma", ("203.0.113.7,",), LOOPBACK_KEY),
    ("space-separated", ("198.51.100.9 203.0.113.7",), LOOPBACK_KEY),
    ("empty", ("",), LOOPBACK_KEY),
    ("blank", ("   ",), LOOPBACK_KEY),
    ("absent", (), LOOPBACK_KEY),
)


def test_real_nginx_keys_each_forwarded_shape_on_the_rightmost_address(
    tmp_path: Path, nginx: Path, upstream: _Upstream
) -> None:
    """The quoted key matches as the regex intends, under nginx's own PCRE."""
    with _started_edge(
        tmp_path,
        nginx,
        PRODUCTION_TEMPLATE.read_text(),
        upstream_port=upstream.port,
        echo=True,
    ) as edge:
        keys = {
            name: _send(edge.echo_port, "GET", "/", forwarded_for).body
            for name, forwarded_for, _ in FLOOD_KEY_CASES
        }
    assert keys == {name: b"[" + key + b"]" for name, _, key in FLOOD_KEY_CASES}
    assert upstream.seen == []


def test_one_login_bucket_per_rightmost_address_across_every_auth_path(
    tmp_path: Path, nginx: Path, upstream: _Upstream
) -> None:
    with _started_edge(
        tmp_path,
        nginx,
        PRODUCTION_TEMPLATE.read_text(),
        upstream_port=upstream.port,
        settings=SLOW_FLOOD,
    ) as edge:
        passed = [
            _login(edge.port, f"198.51.100.{index}, 203.0.113.7").status
            for index in range(1, SLOW_ALLOWED + 1)
        ]
        assert passed == [200] * SLOW_ALLOWED
        # The same rightmost address, however it is spaced and whatever the
        # client put to its left, on any /api/auth path: the edge refuses it.
        for path, forwarded in (
            ("/api/auth/login", "10.9.8.7,\t203.0.113.7"),
            ("/api/auth/login", "203.0.113.7"),
            ("/api/auth/refresh", "203.0.113.7 "),
            ("/api/auth/pin-login", "192.0.2.44, 203.0.113.7"),
            ("/api/auth", "203.0.113.7"),
        ):
            limited = _login(edge.port, forwarded, path=path)
            assert limited.status == 429, (path, forwarded)
            assert limited.body == b"rate limited\n"
            assert limited.headers["retry-after"] == "300"
            assert limited.headers["strict-transport-security"] == HSTS
            assert {name: limited.headers.get(name) for name in EDGE_HEADERS} == EDGE_HEADERS
        # Other routes are never limited; other clients keep their own bucket.
        assert _send(edge.port, "GET", "/api/animals", ("203.0.113.7",)).status == 200
        assert _send(edge.port, "GET", "/", ("203.0.113.7",)).status == 200
        assert _login(edge.port, "203.0.113.7, 192.0.2.44").status == 200
        assert _login(edge.port, "2001:db8::7").status == 200
        assert edge.process.poll() is None
    # Only the logins the edge let through reached the API.
    assert [
        (seen.path, seen.headers["x-forwarded-for"])
        for seen in upstream.seen
        if seen.path.startswith("/api/auth")
    ] == [
        ("/api/auth/login", "198.51.100.1, 203.0.113.7, 127.0.0.1"),
        ("/api/auth/login", "198.51.100.2, 203.0.113.7, 127.0.0.1"),
        ("/api/auth/login", "198.51.100.3, 203.0.113.7, 127.0.0.1"),
        ("/api/auth/login", "203.0.113.7, 192.0.2.44, 127.0.0.1"),
        ("/api/auth/login", "2001:db8::7, 127.0.0.1"),
    ]


def test_logins_without_a_usable_forwarded_address_share_the_socket_bucket(
    tmp_path: Path, nginx: Path, upstream: _Upstream
) -> None:
    """The map's default branch at runtime: no header, or none worth trusting."""
    with _started_edge(
        tmp_path,
        nginx,
        PRODUCTION_TEMPLATE.read_text(),
        upstream_port=upstream.port,
        settings=SLOW_FLOOD,
    ) as edge:
        assert [_login(edge.port).status for _ in range(SLOW_ALLOWED)] == [200] * SLOW_ALLOWED
        for forwarded in ((), ("",), ("203.0.113.7,",), ("198.51.100.9 203.0.113.7",)):
            limited = _login(edge.port, *forwarded)
            assert limited.status == 429, forwarded
            assert limited.headers["retry-after"] == "300"
        # A well-formed rightmost address is its own client, never the socket's bucket.
        assert _login(edge.port, "203.0.113.7").status == 200
    assert len([seen for seen in upstream.seen if seen.method == "POST"]) == SLOW_ALLOWED + 1


def test_dev_edge_keys_logins_on_the_socket_whatever_x_forwarded_for_says(
    tmp_path: Path, nginx: Path, upstream: _Upstream
) -> None:
    """Neighbour: the dev template (no trusted terminator) never lets a header pick the bucket."""
    with _started_edge(
        tmp_path,
        nginx,
        DEV_TEMPLATE.read_text(),
        upstream_port=upstream.port,
        settings={
            "GOATFARM_ENVIRONMENT": "development",
            "GOATFARM_EDGE_PUBLIC_SCHEME": "http",
            **SLOW_FLOOD,
        },
    ) as edge:
        healthz = _send(edge.port, "GET", "/edge-healthz")
        assert (healthz.status, healthz.body) == (200, b"ok\n")
        assert "strict-transport-security" not in healthz.headers
        statuses = [
            _login(edge.port, f"203.0.113.{index}").status for index in range(1, SLOW_ALLOWED + 1)
        ]
        assert statuses == [200] * SLOW_ALLOWED
        limited = _login(edge.port, "192.0.2.44")
        assert limited.status == 429
        assert limited.headers["retry-after"] == "300"
        assert "strict-transport-security" not in limited.headers
    assert {seen.headers["x-forwarded-proto"] for seen in upstream.seen} == {"http"}


# ---------------------------------------------------------------------------
# CI's smoke script and stub upstream against real nginx
# ---------------------------------------------------------------------------
def test_ci_smoke_command_passes_an_entrypoint_started_edge_with_compose_defaults(
    tmp_path: Path, nginx: Path, upstream: _Upstream, capsys: pytest.CaptureFixture[str]
) -> None:
    """CI's own command line, pointed at this edge's port, on Compose's 5r/s and burst 20."""
    commands = [
        line.strip()
        for line in _docker_step(SMOKE_STEP)["run"].splitlines()
        if line.strip().startswith("python3 ")
    ]
    (command,) = commands
    argv = shlex.split(command)
    assert argv[:3] == ["python3", ".github/scripts/edge_smoke.py", "http://127.0.0.1:3080"]
    with _started_edge(
        tmp_path, nginx, PRODUCTION_TEMPLATE.read_text(), upstream_port=upstream.port
    ) as edge:
        rendered = edge.prefix.rendered.read_text()
        assert "zone=auth_flood:10m rate=5r/s;" in rendered
        assert "burst=20 nodelay;" in rendered
        status = _run_smoke([f"http://127.0.0.1:{edge.port}", *argv[3:]])
    assert status == 0, capsys.readouterr().err
    assert "edge smoke passed" in capsys.readouterr().out


def test_ci_smoke_script_passes_the_edge_as_shipped_with_slow_knobs(
    tmp_path: Path, nginx: Path, upstream: _Upstream, capsys: pytest.CaptureFixture[str]
) -> None:
    """Positive control for the wrong-edge cases below (same knobs, same arguments)."""
    with _started_edge(
        tmp_path,
        nginx,
        PRODUCTION_TEMPLATE.read_text(),
        upstream_port=upstream.port,
        settings=SLOW_FLOOD,
    ) as edge:
        status = _run_smoke([f"http://127.0.0.1:{edge.port}", "--burst", "2", "--attempts", "6"])
    assert status == 0, capsys.readouterr().err


@pytest.mark.parametrize(
    ("old", "new", "complaint"),
    [
        (QUOTED_ENTRY, '"~^[ \\t]*(?<client_addr>[^, \\t]+)" $client_addr;', "never limited"),
        (
            "limit_req_zone $auth_flood_key ",
            "limit_req_zone $binary_remote_addr ",
            "only the rightmost address",
        ),
        (
            "limit_req_zone $auth_flood_key ",
            "limit_req_zone $http_x_forwarded_for ",
            "never limited",
        ),
        ("        add_header Retry-After 300 always;\n", "", "Retry-After ''"),
        ("        limit_req_status 429;\n", "", "returned 503"),
    ],
    ids=[
        "keyed-on-leftmost-entry",
        "keyed-on-socket",
        "keyed-on-whole-header",
        "no-retry-after",
        "nginx-default-503",
    ],
)
def test_ci_smoke_script_fails_an_edge_keyed_or_answering_wrongly(
    tmp_path: Path,
    nginx: Path,
    upstream: _Upstream,
    capsys: pytest.CaptureFixture[str],
    old: str,
    new: str,
    complaint: str,
) -> None:
    """The smoke proves the rightmost-entry key: every other key fails it."""
    template = PRODUCTION_TEMPLATE.read_text()
    assert template.count(old) == 1
    with _started_edge(
        tmp_path,
        nginx,
        template.replace(old, new),
        upstream_port=upstream.port,
        settings=SLOW_FLOOD,
    ) as edge:
        status = _run_smoke([f"http://127.0.0.1:{edge.port}", "--burst", "2", "--attempts", "6"])
    assert status == 1
    assert complaint in capsys.readouterr().err


def test_ci_stub_upstream_answers_every_request_the_smoke_sends(
    tmp_path: Path, nginx: Path
) -> None:
    """The heredoc config CI's stub container serves is valid and answers 200 on both ports."""
    match = re.search(r"<<'EOF'\n(.*?)\nEOF\n", _docker_step(SMOKE_STEP)["run"], re.DOTALL)
    assert match is not None
    stub = match.group(1)

    def attempt(
        prefix: Prefix, ports: tuple[int, ...]
    ) -> tuple[list[str], dict[str, str], Callable[[], bool]]:
        config = stub
        for old, port in (("listen 8000;", ports[0]), ("listen 3000;", ports[1])):
            assert config.count(old) == 1
            config = config.replace(old, f"listen 127.0.0.1:{port};")
        prefix.rendered.write_text(config)

        def ready() -> bool:
            return all(_answers(port, "/", b"stub upstream\n") for port in ports)

        return [str(prefix.bin_dir / "nginx"), "-g", "daemon off;"], dict(os.environ), ready

    with _serving(tmp_path, nginx, 2, attempt) as served:
        for port in served.ports:
            for method, path in (("GET", "/"), ("GET", "/api/"), ("POST", "/api/auth/login")):
                reply = _send(
                    port,
                    method,
                    path,
                    ("198.51.100.1, 203.0.113.7",),
                    body=b"{}" if method == "POST" else None,
                )
                assert (reply.status, reply.body) == (200, b"stub upstream\n"), (port, method)


# ---------------------------------------------------------------------------
# CI's nginx -t step, run as written with a stand-in docker
# ---------------------------------------------------------------------------
STAND_IN_DOCKER = '''#!{python}
"""Stand-in docker: runs the mounted entrypoint on the mounted template (ops-03 tests)."""
import json
import os
import subprocess
import sys

args = sys.argv[1:]
with open(os.environ["STAND_IN_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
if args[:1] != ["run"]:
    sys.exit(0)
mounts, env, index = {{}}, {{}}, 1
while args[index].startswith("-"):
    if args[index] in ("--rm", "--read-only", "--detach"):
        index += 1
        continue
    option, value = args[index], args[index + 1]
    if option == "-v":
        source, target, _mode = value.split(":")
        mounts[target] = source
    elif option == "-e":
        name, _, setting = value.partition("=")
        env[name] = setting
    index += 2
image, command = args[index], args[index + 1:]
if image != "goatfarm-edge:ci" or command != ["/bin/sh", "/edge-entrypoint.sh"]:
    sys.exit(125)
run_env = {{"PATH": os.environ["STAND_IN_NGINX_DIR"] + os.pathsep + "/usr/bin:/bin"}}
run_env.update(env)
run_env["EDGE_TEMPLATE_PATH"] = mounts["/edge-proxy.template"]
run_env["EDGE_RENDERED_CONFIG_PATH"] = os.environ["STAND_IN_RENDERED"]
completed = subprocess.run(["/bin/sh", mounts["/edge-entrypoint.sh"]], env=run_env, check=False)
sys.exit(completed.returncode)
'''
# The same class of mistake as the pre-fix entry: an unquoted regex with spaces.
BROKEN_MAP = (
    "map $http_x_forwarded_for $staging_key {\n    ~^[ \\t]*(?<first>[^, \\t]+) $first;\n}\n"
)


@pytest.mark.parametrize(
    ("broken", "calls_made"),
    [
        (None, 3),
        (DEV_TEMPLATE.name, 1),
        (PRODUCTION_TEMPLATE.name, 3),
    ],
    ids=["as-shipped", "dev-template-broken", "production-template-broken"],
)
def test_ci_nginx_t_step_gates_on_each_template(
    tmp_path: Path, nginx: Path, broken: str | None, calls_made: int
) -> None:
    """Either template failing real nginx -t fails the step, and nothing after it runs."""
    checkout = tmp_path / "checkout"
    (checkout / "docker").mkdir(parents=True)
    for source in (ENTRYPOINT, DEV_TEMPLATE, PRODUCTION_TEMPLATE):
        shutil.copy2(source, checkout / "docker" / source.name)
    if broken is not None:
        target = checkout / "docker" / broken
        target.write_text(BROKEN_MAP + target.read_text())
    prefix = _prefix(tmp_path, nginx)
    stand_in = tmp_path / "stand-in-bin"
    stand_in.mkdir()
    docker = stand_in / "docker"
    docker.write_text(STAND_IN_DOCKER.format(python=sys.executable))
    docker.chmod(0o755)
    script = tmp_path / "step.sh"
    script.write_text(_docker_step(CONFIG_TEST_STEP)["run"])
    log = tmp_path / "docker-calls.log"
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(
        [bash, "-e", str(script)],
        cwd=checkout,
        env={
            "PATH": os.pathsep.join([str(stand_in), "/usr/bin", "/bin"]),
            "HOME": str(tmp_path),
            "STAND_IN_LOG": str(log),
            "STAND_IN_NGINX_DIR": str(prefix.bin_dir),
            "STAND_IN_RENDERED": str(prefix.rendered),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(calls) == calls_made, calls
    templates = [
        next(arg for arg in call if arg.endswith(":/edge-proxy.template:ro")) for call in calls
    ]
    expected = [DEV_TEMPLATE.name, DEV_TEMPLATE.name, PRODUCTION_TEMPLATE.name][:calls_made]
    assert [Path(entry.split(":")[0]).name for entry in templates] == expected
    # nginx itself judged each template, once per check.
    assert prefix.calls.read_text().splitlines() == ["-t -g daemon off;"] * calls_made
    if broken is None:
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stderr.count("test is successful") == 3
    else:
        assert result.returncode != 0
        assert "invalid number of the map parameters" in result.stderr


# ---------------------------------------------------------------------------
# The grammar port behind the fast unit test, against real nginx
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("entry", "arguments"),
    [
        (QUOTED_ENTRY, 2),
        (UNQUOTED_ENTRY, 5),
        ("'~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$' $client_addr;", 2),
        ("~^(?:.*,)?\\s*(?<client_addr>[^,\\s]+)\\s*$ $client_addr;", 2),
        ("~^(?:.*,)?[\\ \\t]*(?<client_addr>[^,\\ \\t]+)[\\ \\t]*$ $client_addr;", 2),
        ('"~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$" "$client_addr";', 2),
        ('"~^(?:.*,)?[ \\t]*(?<client_addr>[^, \\t]+)[ \\t]*$" $client_addr extra;', 3),
    ],
    ids=[
        "double-quoted-as-shipped",
        "unquoted-before-ops-03",
        "single-quoted",
        "backslash-s-classes",
        "backslash-escaped-spaces",
        "quoted-key-and-value",
        "one-argument-too-many",
    ],
)
def test_grammar_port_and_real_nginx_agree_on_flood_key_entry_shapes(
    tmp_path: Path, nginx: Path, entry: str, arguments: int
) -> None:
    """The unit test's verdict (two arguments) is exactly nginx's verdict."""
    config = (
        "map $http_x_forwarded_for $flood_key {\n"
        "    default $binary_remote_addr;\n"
        f"    {entry}\n"
        "}\n"
    )
    (block,) = nginx_map_blocks(nginx_statements(config))
    assert [len(item) for item in block] == [2, arguments]
    prefix = _prefix(tmp_path, nginx)
    prefix.rendered.write_text(config)
    status, stderr = _run_to_exit([str(prefix.bin_dir / "nginx"), "-t"], dict(os.environ))
    assert (status == 0) == (arguments == 2), stderr
    if arguments != 2:
        assert "invalid number of the map parameters" in stderr


# ---------------------------------------------------------------------------
# The operator note
# ---------------------------------------------------------------------------
def test_deployment_note_recreates_the_production_edge_with_the_rollout_files() -> None:
    """The recreate command names the real edge service, compose file and env file."""
    runbook = (REPO_ROOT / "docs" / "deployment.md").read_text()
    note = runbook.split("\n### The production edge starts again (ops-03)\n", 1)[1]
    note = note.split("\n## ", 1)[0].split("\n### ", 1)[0]
    (block,) = re.findall(r"```bash\n(.*?)```", note, re.DOTALL)
    argv = shlex.split(block)
    assert argv[:2] == ["docker", "compose"]
    env_file = argv[argv.index("--env-file") + 1]
    compose_file = argv[argv.index("-f") + 1]
    # The same files as the rollout the note follows.
    rollout = runbook.split("\n## Upgrade notes\n", 1)[0]
    assert f"--env-file {env_file} \\\n  -f {compose_file} up -d\n" in rollout
    services = yaml.safe_load((REPO_ROOT / compose_file).read_text())["services"]
    assert argv[-1] == "edge" and argv[-1] in services
    assert argv[argv.index("-f") + 2 :] == ["up", "-d", "--no-deps", "--force-recreate", "edge"]
    configs = yaml.safe_load((REPO_ROOT / compose_file).read_text())["configs"]
    assert configs["edge_proxy"]["file"] == "./docker/edge-proxy.production.conf.template"
