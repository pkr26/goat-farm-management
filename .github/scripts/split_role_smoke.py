#!/usr/bin/env python3
"""Exercise a running API, served as its own database login, where the old grants broke.

ops-01 (be-migrations-1): production runs the API as a login that only reads
and writes rows. The only grant recipe used to be a one-shot GRANT, which
covers the tables of its moment, so the first release that added a table broke
the flows below with "permission denied". CI's split-role-topology job migrates
as the NOSUPERUSER owner (which grants the runtime logins), starts uvicorn with
GOATFARM_DATABASE_URL naming the API login, and runs this script against it.
backend/tests/test_db_privileges.py runs it the same way against a local
uvicorn.

The checks, in order; each must answer exactly the status shown:

1. GET /readyz: 200. The API started, so its boot privilege check passed and it
   seeded reference data as the API login.
2. POST /api/auth/register: 201 (users, refresh_sessions, security_events).
3. POST /api/auth/farms: 201. The farms trigger writes farm_owner_history with
   the caller's rights.
4. POST /api/auth/change-password: 200 (security_events, refresh_sessions).
5. POST /api/team/roles, then POST /api/team/workers with a PIN: 201 each.
6. POST /api/auth/worker-login with that PIN: 200, a tablet PIN sign-in.
7. POST /api/team/tablets: 201, enrolling a shared tablet (tablet_devices).
8. GET /api/team: 200, read back as the owner.

Standard library only: CI runs this with the runner's own python3.
"""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

PASSWORD = "split-role-owner-pass-1"
PIN = "4321"


class SmokeFailure(Exception):
    """The API, served as its own login, did not do what the release promises."""


@dataclass(frozen=True)
class Reply:
    status: int
    body: Any


@dataclass(frozen=True)
class Api:
    host: str
    port: int

    def call(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        expect: int,
    ) -> Reply:
        connection = http.client.HTTPConnection(self.host, self.port, timeout=30)
        try:
            payload = None if body is None else json.dumps(body).encode()
            request_headers = {"Connection": "close", **(headers or {})}
            if payload is not None:
                request_headers["Content-Type"] = "application/json"
            connection.request(method, path, body=payload, headers=request_headers)
            response = connection.getresponse()
            raw = response.read()
        finally:
            connection.close()
        try:
            decoded: Any = json.loads(raw) if raw else None
        except ValueError:
            decoded = raw.decode(errors="replace")
        if response.status != expect:
            raise SmokeFailure(
                f"{method} {path} answered {response.status}, expected {expect}: {decoded!r}"
            )
        return Reply(response.status, decoded)


def _field(reply: Reply, name: str) -> Any:
    if not isinstance(reply.body, dict) or name not in reply.body:
        raise SmokeFailure(f"response has no {name!r}: {reply.body!r}")
    return reply.body[name]


def run(base_url: str) -> list[str]:
    """Run every check; return one line per passed check."""
    parts = urlsplit(base_url)
    if parts.scheme != "http" or parts.hostname is None:
        raise SmokeFailure(f"expected an http:// base URL, got {base_url!r}")
    api = Api(parts.hostname, parts.port or 80)
    passed: list[str] = []
    suffix = uuid.uuid4().hex[:8]

    api.call("GET", "/readyz", expect=200)
    passed.append("readyz: ready (the boot privilege check passed)")

    registered = api.call(
        "POST",
        "/api/auth/register",
        body={"email": f"split-owner-{suffix}@example.com", "password": PASSWORD},
        expect=201,
    )
    owner = {"Authorization": f"Bearer {_field(registered, 'access_token')}"}
    passed.append("register: 201")

    farm = api.call(
        "POST",
        "/api/auth/farms",
        body={"name": f"Split role farm {suffix}"},
        headers={**owner, "Idempotency-Key": f"split-farm-{suffix}"},
        expect=201,
    )
    farm_id = int(_field(farm, "id"))
    passed.append("create farm: 201 (farm_owner_history trigger)")

    changed = api.call(
        "POST",
        "/api/auth/change-password",
        body={"current_password": PASSWORD, "new_password": PASSWORD + "-2"},
        headers=owner,
        expect=200,
    )
    owner = {
        "Authorization": f"Bearer {_field(changed, 'access_token')}",
        "X-Farm-Id": str(farm_id),
    }
    passed.append("change password: 200 (security_events)")

    role = api.call(
        "POST",
        "/api/team/roles",
        body={"name": f"Shed tablet {suffix}", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
        expect=201,
    )
    worker = api.call(
        "POST",
        "/api/team/workers",
        body={
            "name": "Lakshmi",
            "email": f"split-worker-{suffix}@example.com",
            "role_id": _field(role, "id"),
            "pin": PIN,
        },
        headers={**owner, "Idempotency-Key": f"split-worker-{suffix}"},
        expect=201,
    )
    passed.append("create a PIN worker: 201")

    api.call(
        "POST",
        "/api/auth/worker-login",
        body={"farm_id": farm_id, "membership_id": _field(worker, "id"), "pin": PIN},
        expect=200,
    )
    passed.append("tablet PIN sign-in: 200")

    api.call("POST", "/api/team/tablets", body={}, headers=owner, expect=201)
    passed.append("enrol a shared tablet: 201 (tablet_devices)")

    api.call("GET", "/api/team", headers=owner, expect=200)
    passed.append("read the team back: 200")
    return passed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url", help="the API's base URL, e.g. http://127.0.0.1:8000")
    args = parser.parse_args(argv)
    try:
        for line in run(str(args.base_url)):
            print(f"ok: {line}")
    except (SmokeFailure, OSError) as exc:
        print(f"split-role smoke failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
