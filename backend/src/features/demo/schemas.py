from pydantic import BaseModel

from src.features.auth.schemas import UserResponse
from src.features.workspaces.schemas import WorkspaceResponse


class DemoSessionResponse(BaseModel):
    """Mesmo formato de `TokenResponse` (login), mais o workspace do sandbox, para o
    frontend abrir direto nele. `user.demo_expires_at` diz quando a demo acaba."""

    access_token: str
    user: UserResponse
    workspace: WorkspaceResponse
