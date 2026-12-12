import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from src.core.config import Settings
from src.core.logging import get_logger
from src.features.auth.service import AuthService, LoginResult
from src.features.demo.exceptions import DemoCapacityReachedError
from src.features.demo.repository import DemoRepositoryProtocol
from src.features.demo.seed import build_sandbox
from src.features.workspaces.models import Workspace

logger = get_logger(__name__)

DEMO_TTL = timedelta(hours=24)
# Quantos sandboxes expirados cada criação apaga antes de criar o seu (ADR-078,
# Decisão 6). Com o teto padrão de 200 ativos, 20 por criação esvazia o acúmulo de um
# dia inteiro em poucas visitas, sem deixar nenhuma requisição lenta.
PURGE_BATCH_SIZE = 20
# 32 bits bastam: o token só separa sandboxes vivos ao mesmo tempo (no máximo o teto),
# não protege nada. Quem dá acesso ao sandbox é o refresh token da sessão.
_TOKEN_BYTES = 4


@dataclass(frozen=True)
class DemoSessionResult:
    login: LoginResult
    workspace: Workspace


class DemoService:
    def __init__(
        self, demo_repo: DemoRepositoryProtocol, auth_service: AuthService, settings: Settings
    ) -> None:
        """`auth_service` é o service público da feature de auth, não seus
        repositories: a sessão da demo é uma sessão comum, aberta pelo mesmo
        `open_session` do login (ADR-078, Decisão 9)."""
        self._demo_repo = demo_repo
        self._auth_service = auth_service
        self._settings = settings

    async def create_session(
        self, *, user_agent: str | None, ip_address: str | None
    ) -> DemoSessionResult:
        now = datetime.now(UTC)
        expired_ids = await self._demo_repo.claim_expired(now, limit=PURGE_BATCH_SIZE)
        if expired_ids:
            await self._demo_repo.purge(expired_ids)
            logger.info("demo_sandboxes_purged", count=len(expired_ids))

        active = await self._demo_repo.count_active(now)
        if active >= self._settings.demo_max_active_sandboxes:
            logger.warning(
                "demo_capacity_reached",
                active=active,
                limit=self._settings.demo_max_active_sandboxes,
            )
            raise DemoCapacityReachedError()

        sandbox = build_sandbox(
            now=now, token=secrets.token_hex(_TOKEN_BYTES), expires_at=now + DEMO_TTL
        )
        await self._demo_repo.insert_sandbox(sandbox)
        login = await self._auth_service.open_session(
            sandbox.visitor, user_agent=user_agent, ip_address=ip_address
        )
        logger.info(
            "demo_session_created",
            user_id=str(sandbox.visitor.id),
            workspace_id=str(sandbox.workspace.id),
            expires_at=sandbox.workspace.demo_expires_at.isoformat()
            if sandbox.workspace.demo_expires_at
            else None,
        )
        return DemoSessionResult(login=login, workspace=sandbox.workspace)
