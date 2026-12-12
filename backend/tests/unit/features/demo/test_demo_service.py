from datetime import UTC, datetime, timedelta

import pytest
from src.core.config import Settings
from src.core.security import decode_access_token, hash_refresh_token
from src.features.auth.service import AuthService
from src.features.demo.exceptions import DemoCapacityReachedError
from src.features.demo.seed import build_sandbox
from src.features.demo.service import DEMO_TTL, PURGE_BATCH_SIZE, DemoService

from tests.unit.features.auth.fakes import (
    FakeMailSender,
    FakeOAuthIdentityRepository,
    FakePasswordResetRepository,
    FakeSessionRepository,
    FakeUserRepository,
)
from tests.unit.features.demo.fakes import FakeDemoRepository


@pytest.fixture
def demo_repo() -> FakeDemoRepository:
    return FakeDemoRepository()


@pytest.fixture
def session_repo() -> FakeSessionRepository:
    return FakeSessionRepository()


def _service(
    demo_repo: FakeDemoRepository,
    session_repo: FakeSessionRepository,
    settings: Settings,
) -> DemoService:
    auth_service = AuthService(
        FakeUserRepository(),
        session_repo,
        settings,
        FakePasswordResetRepository(),
        FakeMailSender(),
        FakeOAuthIdentityRepository(),
        {},
    )
    return DemoService(demo_repo, auth_service, settings)


@pytest.fixture
def service(
    demo_repo: FakeDemoRepository, session_repo: FakeSessionRepository, settings: Settings
) -> DemoService:
    return _service(demo_repo, session_repo, settings)


def _seed_existing(demo_repo: FakeDemoRepository, *, expires_at: datetime, count: int) -> None:
    for index in range(count):
        sandbox = build_sandbox(
            now=expires_at - DEMO_TTL, token=f"{index:08x}", expires_at=expires_at
        )
        demo_repo.sandboxes[sandbox.workspace.id] = sandbox


async def test_create_session_builds_a_sandbox_and_logs_the_visitor_in(
    service: DemoService,
    demo_repo: FakeDemoRepository,
    session_repo: FakeSessionRepository,
    settings: Settings,
) -> None:
    before = datetime.now(UTC)

    result = await service.create_session(user_agent="pytest", ip_address="203.0.113.7")

    sandbox = demo_repo.sandboxes[result.workspace.id]
    assert result.login.user is sandbox.visitor
    assert decode_access_token(result.login.access_token, settings).sub == sandbox.visitor.id
    [session] = session_repo.sessions.values()
    assert session.user_id == sandbox.visitor.id
    assert session.ip_address == "203.0.113.7"
    [refresh_token] = session_repo.refresh_tokens.values()
    assert refresh_token.token_hash == hash_refresh_token(result.login.refresh_token)
    expires_at = result.workspace.demo_expires_at
    assert expires_at is not None
    assert before + DEMO_TTL <= expires_at <= datetime.now(UTC) + DEMO_TTL


async def test_create_session_purges_expired_sandboxes_first(
    service: DemoService, demo_repo: FakeDemoRepository
) -> None:
    _seed_existing(demo_repo, expires_at=datetime.now(UTC) - timedelta(hours=1), count=3)
    _seed_existing(demo_repo, expires_at=datetime.now(UTC) + timedelta(hours=1), count=2)

    result = await service.create_session(user_agent=None, ip_address=None)

    assert len(demo_repo.purged) == 3
    assert len(demo_repo.sandboxes) == 3
    assert result.workspace.id in demo_repo.sandboxes
    assert demo_repo.calls[:3] == ["claim_expired", "purge", "count_active"]


async def test_create_session_purges_at_most_one_batch(
    service: DemoService, demo_repo: FakeDemoRepository
) -> None:
    _seed_existing(
        demo_repo,
        expires_at=datetime.now(UTC) - timedelta(minutes=5),
        count=PURGE_BATCH_SIZE + 2,
    )

    await service.create_session(user_agent=None, ip_address=None)

    assert len(demo_repo.purged) == PURGE_BATCH_SIZE


async def test_create_session_rejects_when_capacity_is_reached(
    demo_repo: FakeDemoRepository, session_repo: FakeSessionRepository, settings: Settings
) -> None:
    service = _service(
        demo_repo, session_repo, settings.model_copy(update={"demo_max_active_sandboxes": 2})
    )
    _seed_existing(demo_repo, expires_at=datetime.now(UTC) + timedelta(hours=3), count=2)

    with pytest.raises(DemoCapacityReachedError):
        await service.create_session(user_agent=None, ip_address=None)

    assert len(demo_repo.sandboxes) == 2
    assert session_repo.sessions == {}


async def test_expired_sandboxes_do_not_count_against_capacity(
    demo_repo: FakeDemoRepository, session_repo: FakeSessionRepository, settings: Settings
) -> None:
    service = _service(
        demo_repo, session_repo, settings.model_copy(update={"demo_max_active_sandboxes": 2})
    )
    _seed_existing(demo_repo, expires_at=datetime.now(UTC) - timedelta(hours=1), count=2)
    _seed_existing(demo_repo, expires_at=datetime.now(UTC) + timedelta(hours=1), count=1)

    await service.create_session(user_agent=None, ip_address=None)

    assert len(demo_repo.sandboxes) == 2


async def test_zero_capacity_turns_the_demo_off(
    demo_repo: FakeDemoRepository, session_repo: FakeSessionRepository, settings: Settings
) -> None:
    service = _service(
        demo_repo, session_repo, settings.model_copy(update={"demo_max_active_sandboxes": 0})
    )

    with pytest.raises(DemoCapacityReachedError):
        await service.create_session(user_agent=None, ip_address=None)

    assert demo_repo.sandboxes == {}
