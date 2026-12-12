from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import Settings, get_settings
from src.core.db import get_db_session
from src.features.auth.dependencies import get_auth_service
from src.features.auth.service import AuthService
from src.features.demo.repository import DemoRepository, DemoRepositoryProtocol
from src.features.demo.service import DemoService


def get_demo_repository(session: AsyncSession = Depends(get_db_session)) -> DemoRepository:
    return DemoRepository(session)


def get_demo_service(
    demo_repo: DemoRepositoryProtocol = Depends(get_demo_repository),
    auth_service: AuthService = Depends(get_auth_service),
    settings: Settings = Depends(get_settings),
) -> DemoService:
    return DemoService(demo_repo, auth_service, settings)
