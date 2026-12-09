import pytest
from httpx import AsyncClient
from redis.exceptions import ResponseError


async def test_health_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_ready_reports_all_dependencies_ok(client: AsyncClient) -> None:
    response = await client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    for check_name in ("database", "redis", "storage"):
        assert body["checks"][check_name]["status"] == "ok"


async def test_version_returns_api_version_and_environment(client: AsyncClient) -> None:
    response = await client.get("/version")

    assert response.status_code == 200
    body = response.json()
    assert "version" in body
    assert "environment" in body
    assert body["uptime_seconds"] >= 0


async def test_responses_include_security_headers(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "X-Request-ID" in response.headers


async def test_malformed_json_body_returns_standard_error_envelope(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        content="{not valid json",
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert isinstance(body["error"]["details"], list)


async def test_unknown_route_returns_standard_error_envelope(client: AsyncClient) -> None:
    response = await client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "not_found"


async def test_metrics_counts_requests_grouped_by_route_template(client: AsyncClient) -> None:
    for _ in range(3):
        await client.get("/version")

    response = await client.get("/metrics")

    assert response.status_code == 200
    endpoints = {
        f"{entry['method']} {entry['route']}": entry for entry in response.json()["endpoints"]
    }
    entry = endpoints["GET /version"]
    assert entry["request_count"] >= 3
    assert entry["latency_p95_ms"] is not None
    assert entry["latency_p95_ms"] >= 0


async def test_metrics_groups_unmatched_routes_under_a_single_label(client: AsyncClient) -> None:
    await client.get("/api/v1/does-not-exist-a")
    await client.get("/api/v1/does-not-exist-b")

    response = await client.get("/metrics")

    endpoints = response.json()["endpoints"]
    unmatched = [entry for entry in endpoints if entry["route"] == "<unmatched>"]
    assert len(unmatched) == 1
    assert unmatched[0]["request_count"] == 2


async def test_cors_rejects_arbitrary_vercel_subdomain_by_default(client: AsyncClient) -> None:
    """Qualquer conta da Vercel cria `<nome>.vercel.app` — sem `CORS_ORIGIN_REGEX`
    configurado, só as origens exatas de `CORS_ORIGINS` são aceitas (ADR-067)."""
    response = await client.get("/health", headers={"Origin": "https://attacker-site.vercel.app"})

    assert "access-control-allow-origin" not in response.headers


async def test_cors_rejects_lookalike_non_vercel_origin(client: AsyncClient) -> None:
    response = await client.get("/health", headers={"Origin": "https://evil.com/.vercel.app"})

    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE"])
async def test_cors_preflight_allows_every_method_the_api_uses(
    client: AsyncClient, method: str
) -> None:
    """`PUT` (overrides de permissão, regras do GitHub) ficou de fora da lista até a
    Sprint 10.4: o preflight dava 400 e o navegador nem enviava a requisição quando
    SPA e API estão em origens diferentes (ADR-075)."""
    response = await client.options(
        "/api/v1/workspaces/00000000-0000-0000-0000-000000000000/permission-overrides",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert method in response.headers["access-control-allow-methods"]


async def test_metrics_ignores_health_probes(client: AsyncClient) -> None:
    """Sondas do Render/UptimeRobot a cada poucos segundos esgotaram a cota do Redis
    quando eram registradas como métrica (ADR-077)."""
    await client.get("/health")
    await client.get("/health/ready")

    response = await client.get("/metrics")

    routes = {entry["route"] for entry in response.json()["endpoints"]}
    assert "/health" not in routes
    assert "/health/ready" not in routes


async def test_request_succeeds_when_metrics_recording_fails(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_record_request(**_: object) -> None:
        raise ResponseError("max requests limit exceeded")

    monkeypatch.setattr("src.core.middleware.record_request", failing_record_request)

    response = await client.get("/version")

    assert response.status_code == 200
