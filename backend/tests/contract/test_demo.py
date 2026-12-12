import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient, Response
from redis.asyncio import from_url
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from src.core.config import get_settings
from src.features.auth.models import User
from src.features.demo.repository import DemoRepository
from src.features.workspaces.models import Workspace, WorkspaceMember
from src.main import app

DEMO_PATH = "/api/v1/demo/sessions"


async def _run_in_db[T](work: Callable[[AsyncSession], Awaitable[T]]) -> T:
    engine = create_async_engine(get_settings().database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            result = await work(session)
            await session.commit()
            return result
    finally:
        await engine.dispose()


@pytest.fixture
async def created_workspaces() -> AsyncGenerator[list[uuid.UUID], None]:
    """Testes de contrato gravam no banco de verdade, sem rollback: sem apagar os
    sandboxes no fim, cada execução da suíte somaria sandboxes ativos por 24h e uma
    hora o teto (`DEMO_MAX_ACTIVE_SANDBOXES`) derrubaria a própria suíte."""
    workspace_ids: list[uuid.UUID] = []
    yield workspace_ids

    async def purge(session: AsyncSession) -> None:
        await DemoRepository(session).purge(workspace_ids)

    await _run_in_db(purge)


async def _create_demo(client: AsyncClient, created: list[uuid.UUID]) -> Response:
    response = await client.post(DEMO_PATH)
    if response.status_code == 201:
        created.append(uuid.UUID(response.json()["data"]["workspace"]["id"]))
    return response


def _auth(response: Response) -> dict[str, str]:
    return {"Authorization": f"Bearer {response.json()['data']['access_token']}"}


def _cookie(response: Response, name: str) -> str | None:
    for set_cookie in response.headers.get_list("set-cookie"):
        key, _, value = set_cookie.split(";")[0].partition("=")
        if key == name:
            return value
    return None


async def test_create_demo_session_returns_a_logged_in_populated_sandbox(
    client: AsyncClient, created_workspaces: list[uuid.UUID]
) -> None:
    response = await _create_demo(client, created_workspaces)

    assert response.status_code == 201
    data = response.json()["data"]
    assert data["access_token"]
    assert data["user"]["name"] == "Visitante"
    assert data["user"]["email"].endswith(".flowdesk.invalid")
    expires_at = datetime.fromisoformat(data["user"]["demo_expires_at"])
    hours_left = (expires_at - datetime.now(UTC)).total_seconds() / 3600
    assert 23.9 < hours_left <= 24
    assert data["workspace"]["name"] == "Pulso"
    assert data["workspace"]["owner_id"] == data["user"]["id"]
    assert _cookie(response, "refresh_token")
    assert _cookie(response, "csrf_token")
    assert _cookie(response, "remember_me") == "1"

    workspace_id = data["workspace"]["id"]
    me = await client.get("/api/v1/users/me", headers=_auth(response))
    issues = await client.get(f"/api/v1/workspaces/{workspace_id}/issues", headers=_auth(response))
    notifications = await client.get("/api/v1/notifications", headers=_auth(response))
    assert me.json()["data"]["demo_expires_at"] == data["user"]["demo_expires_at"]
    assert issues.json()["meta"]["total"] > 20
    assert notifications.json()["meta"]["total"] > 0


async def test_regular_account_has_no_demo_expiry(client: AsyncClient) -> None:
    email = f"user-{uuid.uuid4().hex[:10]}@example.com"
    await client.post(
        "/api/v1/auth/register",
        json={"name": "Ada Lovelace", "email": email, "password": "Str0ng!Passw0rd"},
    )
    login = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "Str0ng!Passw0rd"}
    )

    assert login.json()["data"]["user"]["demo_expires_at"] is None


async def test_each_visit_gets_its_own_sandbox(
    client: AsyncClient, created_workspaces: list[uuid.UUID]
) -> None:
    first = await _create_demo(client, created_workspaces)
    second = await _create_demo(client, created_workspaces)

    first_workspace = first.json()["data"]["workspace"]["id"]
    cross = await client.get(f"/api/v1/workspaces/{first_workspace}", headers=_auth(second))
    assert first_workspace != second.json()["data"]["workspace"]["id"]
    assert cross.status_code == 404


async def test_demo_visitor_can_work_on_issues(
    client: AsyncClient, created_workspaces: list[uuid.UUID]
) -> None:
    demo = await _create_demo(client, created_workspaces)
    workspace_id = demo.json()["data"]["workspace"]["id"]

    created = await client.post(
        f"/api/v1/workspaces/{workspace_id}/issues",
        headers=_auth(demo),
        json={"title": "Testar a demo"},
    )

    assert created.status_code == 201
    assert created.json()["data"]["identifier"].startswith("FD-")


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/workspaces/{workspace_id}/invitations"),
        ("DELETE", "/api/v1/workspaces/{workspace_id}"),
        ("GET", "/api/v1/workspaces/{workspace_id}/integrations/github"),
        ("POST", "/api/v1/workspaces"),
        ("POST", "/api/v1/invitations/any-token/accept"),
    ],
)
async def test_restricted_actions_return_demo_action_not_allowed(
    client: AsyncClient, created_workspaces: list[uuid.UUID], method: str, path: str
) -> None:
    demo = await _create_demo(client, created_workspaces)
    workspace_id = demo.json()["data"]["workspace"]["id"]
    body = {"email": "someone@example.com", "role": "MEMBER", "name": "Outro workspace"}

    response = await client.request(
        method,
        path.format(workspace_id=workspace_id),
        headers=_auth(demo),
        json=body if method == "POST" else None,
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "demo_action_not_allowed"


async def test_attachment_upload_is_blocked_in_the_sandbox(
    client: AsyncClient, created_workspaces: list[uuid.UUID]
) -> None:
    demo = await _create_demo(client, created_workspaces)
    workspace_id = demo.json()["data"]["workspace"]["id"]
    issues = await client.get(f"/api/v1/workspaces/{workspace_id}/issues", headers=_auth(demo))
    issue_id = issues.json()["data"][0]["id"]

    response = await client.post(
        f"/api/v1/workspaces/{workspace_id}/issues/{issue_id}/attachments",
        headers=_auth(demo),
        files={"file": ("nota.txt", b"conteudo", "text/plain")},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "demo_action_not_allowed"


async def test_expired_sandbox_loses_access_and_is_purged_by_the_next_visit(
    client: AsyncClient, created_workspaces: list[uuid.UUID]
) -> None:
    demo = await _create_demo(client, created_workspaces)
    workspace_id = uuid.UUID(demo.json()["data"]["workspace"]["id"])
    long_ago = datetime(2000, 1, 1, tzinfo=UTC)

    async def expire(session: AsyncSession) -> None:
        user_ids = select(WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id == workspace_id
        )
        await session.execute(
            update(User).where(User.id.in_(user_ids)).values(demo_expires_at=long_ago)
        )
        await session.execute(
            update(Workspace).where(Workspace.id == workspace_id).values(demo_expires_at=long_ago)
        )

    await _run_in_db(expire)

    me = await client.get("/api/v1/users/me", headers=_auth(demo))
    csrf = _cookie(demo, "csrf_token")
    refreshed = await client.post(
        "/api/v1/auth/refresh",
        headers={
            "Cookie": f"refresh_token={_cookie(demo, 'refresh_token')}; csrf_token={csrf}",
            "X-CSRF-Token": csrf or "",
        },
    )
    assert me.status_code == 401
    assert me.json()["error"]["code"] == "invalid_token"
    assert refreshed.status_code == 401
    assert refreshed.json()["error"]["code"] == "invalid_refresh_token"

    next_visit = await _create_demo(client, created_workspaces)

    async def find_workspace(session: AsyncSession) -> Workspace | None:
        found: Workspace | None = await session.get(Workspace, workspace_id)
        return found

    assert next_visit.status_code == 201
    assert await _run_in_db(find_workspace) is None


async def test_demo_capacity_reached_returns_429(
    client: AsyncClient, created_workspaces: list[uuid.UUID]
) -> None:
    disabled = get_settings().model_copy(update={"demo_max_active_sandboxes": 0})
    app.dependency_overrides[get_settings] = lambda: disabled
    try:
        response = await _create_demo(client, created_workspaces)
    finally:
        app.dependency_overrides.pop(get_settings, None)

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "demo_capacity_reached"
    assert _cookie(response, "refresh_token") is None


async def test_demo_sessions_are_rate_limited_per_ip_per_hour(
    client: AsyncClient, created_workspaces: list[uuid.UUID]
) -> None:
    """Enche a janela direto no Redis em vez de criar 20 sandboxes de verdade."""
    first = await _create_demo(client, created_workspaces)
    redis = from_url(get_settings().redis_url, decode_responses=True)  # type: ignore[no-untyped-call]
    try:
        [key] = [key async for key in redis.scan_iter(f"ratelimit:ip:*:{DEMO_PATH}")]
        now = time.time()
        await redis.zadd(key, {f"filler-{index}": now for index in range(19)})

        blocked = await client.post(DEMO_PATH)
    finally:
        await redis.aclose()

    assert first.status_code == 201
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert blocked.headers["Retry-After"] == "3600"
