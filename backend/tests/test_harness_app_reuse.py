"""tests-speed-01: canaries for the app each test client gets (TM-03b, TM-44).

FastAPI 0.141 builds each included router's route contexts lazily, on an
app's first request, from the shared module-level route objects. These
canaries hold on today's fresh app per test and would catch any reuse that
served a route context built from a different state of those shared objects:

- TM-03b: a route endpoint patched before a test's first request is served
  by that test only; the next tests get the real endpoint again.
- TM-44: a brand-new app answers about twenty concurrent first requests
  exactly as a second new app answers them one at a time.
"""

import asyncio
from typing import Any

import httpx
import pytest
from fastapi import Request
from fastapi.responses import PlainTextResponse
from fastapi.routing import APIRoute

from app.main import create_app

_REAL: dict[str, Any] = {}


def _metrics_route() -> APIRoute:
    from app.api import operational_metrics

    routes = [r for r in operational_metrics.router.routes if isinstance(r, APIRoute)]
    (route,) = [r for r in routes if r.path == "/metrics"]
    return route


async def _fake_metrics(request: Request) -> PlainTextResponse:
    return PlainTextResponse("fake-metrics-tm03b")


def _shape(response: httpx.Response) -> tuple[int, str, bool]:
    """Status, content type and whether the fake answered. The real /metrics
    body carries live counters, so two real answers never match byte for byte."""
    fake = response.content == b"fake-metrics-tm03b"
    return response.status_code, response.headers.get("content-type", ""), fake


async def _fresh_answer(path: str) -> tuple[int, str, bool]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(), raise_app_exceptions=False),
        base_url="http://test",
    ) as fresh:
        return _shape(await fresh.get(path))


async def test_route_patch_canary_t1_plain_request(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    _REAL["metrics"] = await _fresh_answer("/metrics")
    assert _REAL["metrics"][2] is False


async def test_route_patch_canary_t2_patched_before_the_first_request(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_metrics_route(), "endpoint", _fake_metrics)
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert response.content == b"fake-metrics-tm03b"


async def test_route_patch_canary_t3_gets_the_real_endpoint_again(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/metrics")
    assert _shape(response) == _REAL["metrics"]
    assert _shape(response) == await _fresh_answer("/metrics")


async def test_route_patch_canary_t4_a_patch_after_the_first_request_changes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await client.get("/metrics")
    monkeypatch.setattr(_metrics_route(), "endpoint", _fake_metrics)
    second = await client.get("/metrics")
    assert _shape(first) == _REAL["metrics"]
    assert _shape(second) == _REAL["metrics"]


_COLD_REQUESTS: list[tuple[str, str, dict[str, str]]] = [
    ("GET", "/healthz", {}),
    ("GET", "/readyz", {}),
    ("GET", "/openapi.json", {}),
    ("GET", "/no/such/path", {}),
    ("GET", "/api/auth/me", {}),
    ("GET", "/api/animals", {}),
    ("GET", "/api/health/events", {}),
    ("GET", "/api/tasks", {}),
    ("GET", "/api/feeding/inventory", {}),
    ("GET", "/api/finance", {}),
    ("GET", "/api/team/members", {}),
    ("GET", "/api/dashboard", {}),
    ("GET", "/api/screening/sessions", {}),
    ("GET", "/api/owner/farms", {}),
    ("GET", "/api/planner/plans", {}),
    ("GET", "/api/breeding", {}),
    ("GET", "/api/kidding", {}),
    ("GET", "/api/purchases", {}),
    ("GET", "/api/simulation/defaults", {}),
    ("GET", "/api/health/medicines/products", {}),
]


def _comparable(response: httpx.Response) -> tuple[int, bytes, list[tuple[str, str]]]:
    headers = sorted(
        (k.lower(), v)
        for k, v in response.headers.items()
        if k.lower() not in {"date", "x-request-id"}
    )
    return response.status_code, response.content, headers


async def test_concurrent_cold_first_requests_answer_like_sequential_ones() -> None:
    async def run(concurrently: bool) -> list[tuple[int, bytes, list[tuple[str, str]]]]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(), raise_app_exceptions=False),
            base_url="http://test",
        ) as cold:
            calls = [cold.request(m, p, headers=h) for m, p, h in _COLD_REQUESTS]
            if concurrently:
                responses = await asyncio.gather(*calls)
            else:
                responses = [await call for call in calls]
            return [_comparable(r) for r in responses]

    concurrent = await run(concurrently=True)
    sequential = await run(concurrently=False)
    assert len(concurrent) == len(_COLD_REQUESTS)
    for request, a, b in zip(_COLD_REQUESTS, concurrent, sequential, strict=True):
        assert a == b, request
