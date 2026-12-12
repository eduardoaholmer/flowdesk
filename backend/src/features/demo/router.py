from fastapi import APIRouter, Depends, Request, Response, status

from src.core.config import Settings, get_settings
from src.core.schemas import DataEnvelope
from src.features.auth.cookies import set_auth_cookies
from src.features.auth.schemas import UserResponse
from src.features.demo.dependencies import get_demo_service
from src.features.demo.schemas import DemoSessionResponse
from src.features.demo.service import DemoService
from src.features.workspaces.schemas import WorkspaceResponse

router = APIRouter(prefix="/demo", tags=["demo"])


@router.post(
    "/sessions",
    status_code=status.HTTP_201_CREATED,
    response_model=DataEnvelope[DemoSessionResponse],
)
async def create_demo_session(
    request: Request,
    response: Response,
    service: DemoService = Depends(get_demo_service),
    settings: Settings = Depends(get_settings),
) -> DataEnvelope[DemoSessionResponse]:
    """Cria um sandbox populado, válido por 24h, e já abre a sessão do visitante nele.
    Público: é a porta de entrada da demo (ADR-078)."""
    result = await service.create_session(
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    # `remember_me`: o refresh token sobrevive a fechar o navegador. A sessão acaba
    # mesmo é quando o sandbox expira (`AuthService.refresh` recusa usuário expirado).
    set_auth_cookies(
        response, refresh_token=result.login.refresh_token, settings=settings, remember_me=True
    )
    return DataEnvelope(
        data=DemoSessionResponse(
            access_token=result.login.access_token,
            user=UserResponse.model_validate(result.login.user),
            workspace=WorkspaceResponse.model_validate(result.workspace),
        )
    )
