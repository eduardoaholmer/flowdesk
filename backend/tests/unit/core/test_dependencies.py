from datetime import UTC, datetime, timedelta

import pytest
from fastapi.security import HTTPAuthorizationCredentials
from src.core.config import get_settings
from src.core.dependencies import get_current_user
from src.core.exceptions import InvalidTokenError
from src.core.security import create_access_token
from src.features.auth.models import User

from tests.unit.features.auth.fakes import FakeUserRepository


async def _bearer_for(user_repo: FakeUserRepository, user: User) -> HTTPAuthorizationCredentials:
    await user_repo.create(user)
    token = create_access_token(user.id, get_settings())
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


async def test_active_demo_account_is_authenticated_and_flagged() -> None:
    user_repo = FakeUserRepository()
    user = User(
        name="Visitante",
        email="visitante@demo.invalid",
        demo_expires_at=datetime.now(UTC) + timedelta(hours=24),
    )
    credentials = await _bearer_for(user_repo, user)

    current_user = await get_current_user(credentials, user_repo, get_settings())

    assert current_user.id == user.id
    assert current_user.is_demo is True


async def test_expired_demo_account_is_rejected_even_with_a_valid_token() -> None:
    """ADR-078, Decisão 3: o access token ainda está nos seus 15 min, a conta não."""
    user_repo = FakeUserRepository()
    user = User(
        name="Visitante",
        email="visitante@demo.invalid",
        demo_expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    credentials = await _bearer_for(user_repo, user)

    with pytest.raises(InvalidTokenError):
        await get_current_user(credentials, user_repo, get_settings())


async def test_regular_account_is_not_flagged_as_demo() -> None:
    user_repo = FakeUserRepository()
    credentials = await _bearer_for(user_repo, User(name="Ada", email="ada@example.com"))

    current_user = await get_current_user(credentials, user_repo, get_settings())

    assert current_user.is_demo is False
