from __future__ import annotations

from httpx import AsyncClient


async def test_healthz_is_public_and_reports_the_environment(client: AsyncClient) -> None:
    response = await client.get("/healthz")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "pourcast-api"
    assert body["env"] == "local"


async def test_readyz_checks_the_database(client: AsyncClient) -> None:
    response = await client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok"}}


async def test_every_response_carries_a_request_id(client: AsyncClient) -> None:
    response = await client.get("/healthz")

    assert response.headers["X-Request-ID"]


async def test_supplied_request_id_is_echoed_back(client: AsyncClient) -> None:
    response = await client.get("/healthz", headers={"X-Request-ID": "trace-me"})

    assert response.headers["X-Request-ID"] == "trace-me"
