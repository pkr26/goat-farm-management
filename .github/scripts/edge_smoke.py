#!/usr/bin/env python3
"""Smoke-test a running production edge: both upstream routes and the login flood limit.

ops-03: nginx refused docker/edge-proxy.production.conf.template, so the only
published listener restarted in a loop while every text check of the template
passed. CI's docker job therefore starts the production edge from the built
edge image, with stub upstreams on a user-defined Docker network, and runs this
script against its published port. backend/tests/test_edge_proxy_nginx.py runs
the same checks against a local nginx serving the same rendered template.

The checks, in order:

1. GET / and GET /api/ reach the frontend and the backend (the stubs answer
   200), so both variable upstreams resolve through the edge's resolver.
2. A burst of POSTs to /api/auth/login whose X-Forwarded-For headers differ in
   their left entries but share the rightmost address. The first burst + 1
   requests pass, at least one later request is refused with 429, and every
   429 carries Retry-After. Only a flood key taken from the rightmost entry
   puts these requests in one bucket.
3. A request carrying that throttled address to the LEFT of a different
   rightmost address still passes: entries a client can prepend never choose
   the bucket.

/edge-healthz is not checked here: CI runs the Compose health check command
inside the edge container, as Compose does.

Standard library only: CI runs this with the runner's own python3.
"""

from __future__ import annotations

import argparse
import http.client
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

LOGIN_PATH = "/api/auth/login"
# RFC 5737 documentation addresses: never a real client.
THROTTLED_ADDRESS = "203.0.113.7"
PREPENDED_PREFIX = "198.51.100."
FRESH_ADDRESS = "192.0.2.44"
ROUTES = ("/", "/api/")


class SmokeFailure(Exception):
    """The edge did not behave as the production template promises."""


@dataclass(frozen=True)
class Reply:
    """One response from the edge, with lower-cased header names."""

    status: int
    headers: Mapping[str, str]
    body: bytes


def send(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 10.0,
) -> Reply:
    """Send one request on its own connection and read the whole response."""
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request(
            method, path, body=body, headers={"Connection": "close", **(headers or {})}
        )
        response = connection.getresponse()
        return Reply(
            response.status,
            {name.lower(): value for name, value in response.getheaders()},
            response.read(),
        )
    finally:
        connection.close()


def login(host: str, port: int, forwarded_for: str) -> Reply:
    """POST a login attempt that arrived through the TLS terminator as ``forwarded_for``."""
    return send(
        host,
        port,
        "POST",
        LOGIN_PATH,
        headers={"Content-Type": "application/json", "X-Forwarded-For": forwarded_for},
        body=b"{}",
    )


def check_routes(host: str, port: int) -> None:
    """Both upstreams answer through the edge."""
    for path in ROUTES:
        reply = send(host, port, "GET", path)
        if reply.status != 200:
            raise SmokeFailure(
                f"GET {path} returned {reply.status}; expected 200 from the stub upstream"
            )


def check_auth_flood(host: str, port: int, *, attempts: int, burst: int) -> list[Reply]:
    """A burst sharing one rightmost X-Forwarded-For address is limited with 429."""
    allowed = burst + 1
    if burst < 0 or attempts <= allowed:
        raise ValueError(f"attempts ({attempts}) must exceed burst + 1 ({allowed})")
    replies: list[Reply] = []
    for index in range(1, attempts + 1):
        reply = login(host, port, f"{PREPENDED_PREFIX}{index}, {THROTTLED_ADDRESS}")
        replies.append(reply)
        if reply.status == 429:
            retry_after = reply.headers.get("retry-after", "")
            if not retry_after.isdigit() or int(retry_after) <= 0:
                raise SmokeFailure(
                    f"login {index} was limited with Retry-After {retry_after!r}; "
                    "expected a positive number of seconds"
                )
        elif reply.status != 200:
            raise SmokeFailure(
                f"login {index} returned {reply.status}; expected 200 from the stub "
                "upstream or 429 from the edge"
            )
    statuses = [reply.status for reply in replies]
    if statuses[:allowed] != [200] * allowed:
        raise SmokeFailure(
            f"the first {allowed} logins must pass with burst {burst}; got {statuses[:allowed]}"
        )
    if 429 not in statuses:
        raise SmokeFailure(
            f"{attempts} logins whose rightmost X-Forwarded-For address was "
            f"{THROTTLED_ADDRESS} were never limited: {statuses}"
        )
    return replies


def check_rightmost_key(host: str, port: int) -> Reply:
    """The throttled address to the left of a fresh rightmost address is not limited."""
    forwarded_for = f"{THROTTLED_ADDRESS}, {FRESH_ADDRESS}"
    reply = login(host, port, forwarded_for)
    if reply.status != 200:
        raise SmokeFailure(
            f"a login forwarded for {forwarded_for!r} returned {reply.status}; only the "
            f"rightmost address ({FRESH_ADDRESS}, never limited) may choose the bucket"
        )
    return reply


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke-test a running production edge (ops-03).")
    parser.add_argument("origin", help="the edge's published origin, e.g. http://127.0.0.1:3080")
    parser.add_argument(
        "--burst",
        type=int,
        required=True,
        help="the edge's GOATFARM_EDGE_AUTH_BURST (the extra logins it lets through)",
    )
    parser.add_argument(
        "--attempts", type=int, default=30, help="logins in the flood burst (default: 30)"
    )
    args = parser.parse_args(argv)
    origin: str = args.origin
    burst: int = args.burst
    attempts: int = args.attempts
    parts = urlsplit(origin)
    try:
        port = parts.port or 80
    except ValueError:  # a port that is not a number in range
        port = 0
    if not port or parts.scheme != "http" or not parts.hostname or parts.path not in ("", "/"):
        parser.error("origin must be an http origin such as http://127.0.0.1:3080")
    if burst < 0 or attempts <= burst + 1:
        parser.error("--attempts must exceed --burst + 1 so the burst reaches the limit")
    host = parts.hostname
    try:
        check_routes(host, port)
        replies = check_auth_flood(host, port, attempts=attempts, burst=burst)
        check_rightmost_key(host, port)
    except (SmokeFailure, OSError, http.client.HTTPException) as exc:
        print(f"edge smoke failed: {exc}", file=sys.stderr)
        return 1
    limited = sum(reply.status == 429 for reply in replies)
    print(
        f"edge smoke passed: {', '.join(ROUTES)} answered 200; {limited} of {attempts} logins "
        f"sharing the rightmost X-Forwarded-For address were limited with 429 and "
        f"Retry-After; a different rightmost address was not limited"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
