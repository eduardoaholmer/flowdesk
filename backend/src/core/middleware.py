import time
import uuid
from collections.abc import Awaitable, Callable

from redis.exceptions import RedisError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from src.core.config import get_settings
from src.core.exceptions import InvalidTokenError, error_response
from src.core.logging import get_logger, request_id_ctx, user_id_ctx
from src.core.metrics import record_request
from src.core.rate_limit import check_rate_limit
from src.core.security import decode_access_token, hash_refresh_token

logger = get_logger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"

_API_PREFIX = "/api/v1"
_LOGIN_REGISTER_PATHS = {f"{_API_PREFIX}/auth/login", f"{_API_PREFIX}/auth/register"}
_REFRESH_PATH = f"{_API_PREFIX}/auth/refresh"
_PASSWORD_RESET_PATHS = {
    f"{_API_PREFIX}/auth/password-reset/request",
    f"{_API_PREFIX}/auth/password-reset/confirm",
}
_OAUTH_LOGIN_PATHS = {
    f"{_API_PREFIX}/auth/google/login",
    f"{_API_PREFIX}/auth/github/login",
}
_OAUTH_CALLBACK_PATHS = {
    f"{_API_PREFIX}/auth/google/callback",
    f"{_API_PREFIX}/auth/github/callback",
    f"{_API_PREFIX}/integrations/github/setup",
}
_GITHUB_WEBHOOK_PATH = f"{_API_PREFIX}/webhooks/github"
_DEMO_SESSIONS_PATH = f"{_API_PREFIX}/demo/sessions"
_LOGIN_REGISTER_LIMIT = 5
_REFRESH_LIMIT = 10
_PASSWORD_RESET_LIMIT = 5
_OAUTH_CALLBACK_LIMIT = 10
_GITHUB_WEBHOOK_LIMIT = 300
_GENERAL_LIMIT = 300
_UNAUTHENTICATED_LIMIT = 60
_WINDOW_SECONDS = 60
# Demo pública (ADR-078, Decisão 7): o que se limita é o volume de sandboxes criados,
# não rajadas — janela de uma hora. Folgado de propósito: em produção o IP visto ainda
# é o do proxy (ADR-063/067), e um limite apertado barraria visitantes reais juntos.
_DEMO_SESSIONS_LIMIT = 20
_DEMO_SESSIONS_WINDOW_SECONDS = 60 * 60

# Sondas de orquestrador/monitor (Render, UptimeRobot) chegam a cada poucos segundos,
# 24/7: registrá-las em `/metrics` gastava ~6 comandos Redis por sonda e esgotou a cota
# mensal do Upstash free em ~4 dias (ADR-077), sem dizer nada sobre o uso real da API.
_UNMETERED_PATHS = {"/health", "/health/ready"}


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Gera (ou propaga) um request_id e o disponibiliza para todo log da requisição.

    Aceitar um X-Request-ID já enviado pelo cliente permite rastrear uma requisição
    ponta a ponta quando o chamador é outro serviço/proxy que já gerou o seu próprio.
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = self._resolve_request_id(request.headers.get(REQUEST_ID_HEADER))
        token = request_id_ctx.set(request_id)
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response

    @staticmethod
    def _resolve_request_id(header_value: str | None) -> str:
        """Só reaproveita o request_id do cliente se for um UUID válido.

        Um valor arbitrário aceito sem validação entraria direto nos logs
        estruturados, permitindo injeção/spoofing de log por quem chama a API.
        """
        if header_value is not None:
            try:
                return str(uuid.UUID(header_value))
            except ValueError:
                pass
        return str(uuid.uuid4())


class AccessLogMiddleware(BaseHTTPMiddleware):
    """Uma linha de log por requisição (`http_request`): método, path, status, duração.

    Reseta `user_id_ctx` no início de cada requisição (mesmo racional defensivo do
    `request_id_ctx` em `RequestIDMiddleware`: um cliente de teste pode disparar várias
    requisições sequenciais na mesma task do asyncio, e sem reset o `user_id` de uma
    requisição autenticada vazaria para a próxima). `get_current_user`
    (`core/dependencies.py`) preenche o valor quando a requisição é autenticada — por
    isso este middleware precisa rodar por fora de onde a rota é de fato resolvida.
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        token = user_id_ctx.set(None)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            user_id_ctx.reset(token)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)

        log = logger.warning if response.status_code >= 500 else logger.info
        log(
            "http_request",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration_ms=duration_ms,
        )

        # `scope["route"]` só existe depois que o roteamento (dentro de `call_next`)
        # casou uma rota — é o template (`/workspaces/{workspace_id}/issues`), não o
        # path com IDs reais, o agrupamento certo para métricas por endpoint.
        if request.url.path in _UNMETERED_PATHS:
            return response

        route = request.scope.get("route")
        route_template = getattr(route, "path", None) if route is not None else None
        try:
            await record_request(
                method=request.method,
                route_template=route_template,
                status_code=response.status_code,
                duration_ms=duration_ms,
            )
        except RedisError as exc:
            # Métrica é observabilidade, não parte da resposta: com o Redis fora (ou a
            # cota do plano estourada, ADR-077), derrubar a requisição com 500 transforma
            # uma falha de telemetria em indisponibilidade total da API.
            logger.warning("metrics_record_failed", error=str(exc))
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Cabeçalhos de segurança padrão (`docs/07-security.md` §14) em toda resposta.

    HSTS só é enviado em produção — sob HTTP puro (dev local), o header não tem efeito
    protetivo e sinalizaria uma garantia que o ambiente não cumpre.
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if get_settings().is_production:
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Janela deslizante via Redis, antes de qualquer lógica de negócio
    (docs/06-backend.md §5, docs/07-security.md §6):

    - `/auth/login`, `/auth/register`: 5/min por IP (mitiga força bruta/enumeration).
    - `/auth/password-reset/request`, `/auth/password-reset/confirm`: 5/min por IP
      — mesmo racional/limite de login-register: `request` sem limite permitiria
      encher a tabela de tokens e sondar existência de e-mail por timing;
      `confirm` sem limite permitiria tentar adivinhar um token (RF-AUTH-06).
    - `/auth/refresh`: 10/min pela identidade da sessão (hash do cookie de refresh
      — a identidade do usuário só é conhecida após consulta ao banco, então
      chegar lá primeiro derrotaria o propósito de limitar antes de tocar o banco;
      ver ADR-008), com IP como fallback se o cookie não vier.
    - `/auth/{google,github}/login`: 5/min por IP — mesmo limite de login/register,
      mesmo racional (esta rota também é um passo de autenticação, só que via
      redirect em vez de formulário).
    - `/auth/{google,github}/callback`: 10/min por IP — mesmo limite de
      `/auth/refresh`: alguém tentando adivinhar/reusar um `code` de autorização
      não deveria conseguir metralhar o endpoint que faz a troca com o provedor.
      `/integrations/github/setup` (retorno da instalação do GitHub App, M10)
      entra no mesmo grupo: também troca um `code` com o GitHub.
    - `POST /webhooks/github` (Sprint 10.2): 300/min por IP, numa chave própria —
      sem ela, cairia no limite de 60/min das rotas sem Bearer, que uma rajada de
      eventos do GitHub estoura. Só um freio grosseiro: a proteção real é o HMAC.
    - `POST /demo/sessions` (Sprint 11.2): 20/hora por IP — cada chamada cria um
      sandbox inteiro. O teto global de sandboxes ativos (`DemoService`) é a proteção
      de armazenamento; este limite só impede um cliente de esgotá-lo sozinho.
    - Demais rotas de `/api/v1` com Bearer decodificável: 300/min por usuário.
    - Demais rotas de `/api/v1` sem Bearer decodificável (ausente, malformado,
      expirado): 60/min por IP — antes esta chamada simplesmente não era limitada
      (a rejeição ficava só por conta de `get_current_user`), o que deixava
      qualquer rota autenticada sondável/floodável sem token nenhum; hardening
      de rate limit por rota, Sprint 9.

    Responde 429 diretamente (não levanta `RateLimitedError`): exceções levantadas
    dentro de um `BaseHTTPMiddleware` não passam de forma confiável pelo
    `ExceptionMiddleware` do Starlette, que fica abaixo dos middlewares de usuário
    na pilha.
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        rule = self._resolve_rule(request)
        if rule is not None:
            key, limit, window_seconds = rule
            result = await check_rate_limit(key, limit=limit, window_seconds=window_seconds)
            if not result.allowed:
                response = error_response(
                    code="rate_limited",
                    message="Muitas requisições. Tente novamente mais tarde.",
                    status_code=429,
                )
                response.headers["Retry-After"] = str(result.retry_after_seconds)
                return response

        return await call_next(request)

    @staticmethod
    def _resolve_rule(request: Request) -> tuple[str, int, int] | None:
        """`(chave, limite, janela em segundos)` da regra que se aplica, ou `None`."""
        path = request.url.path
        client_ip = request.client.host if request.client else "unknown"

        if request.method == "POST" and path in _LOGIN_REGISTER_PATHS:
            return f"ip:{client_ip}:{path}", _LOGIN_REGISTER_LIMIT, _WINDOW_SECONDS

        if request.method == "POST" and path in _PASSWORD_RESET_PATHS:
            return f"ip:{client_ip}:{path}", _PASSWORD_RESET_LIMIT, _WINDOW_SECONDS

        if request.method == "POST" and path == _REFRESH_PATH:
            refresh_cookie = request.cookies.get("refresh_token")
            identity = hash_refresh_token(refresh_cookie) if refresh_cookie else client_ip
            return f"refresh:{identity}", _REFRESH_LIMIT, _WINDOW_SECONDS

        if request.method == "GET" and path in _OAUTH_LOGIN_PATHS:
            return f"ip:{client_ip}:{path}", _LOGIN_REGISTER_LIMIT, _WINDOW_SECONDS

        if request.method == "GET" and path in _OAUTH_CALLBACK_PATHS:
            return f"ip:{client_ip}:{path}", _OAUTH_CALLBACK_LIMIT, _WINDOW_SECONDS

        if request.method == "POST" and path == _GITHUB_WEBHOOK_PATH:
            return f"ip:{client_ip}:{path}", _GITHUB_WEBHOOK_LIMIT, _WINDOW_SECONDS

        if request.method == "POST" and path == _DEMO_SESSIONS_PATH:
            return f"ip:{client_ip}:{path}", _DEMO_SESSIONS_LIMIT, _DEMO_SESSIONS_WINDOW_SECONDS

        if path.startswith(_API_PREFIX):
            auth_header = request.headers.get("authorization", "")
            if auth_header.lower().startswith("bearer "):
                token = auth_header[len("bearer ") :]
                try:
                    claims = decode_access_token(token, get_settings())
                except InvalidTokenError:
                    return (
                        f"ip:{client_ip}:unauthenticated",
                        _UNAUTHENTICATED_LIMIT,
                        _WINDOW_SECONDS,
                    )
                return f"user:{claims.sub}", _GENERAL_LIMIT, _WINDOW_SECONDS
            return f"ip:{client_ip}:unauthenticated", _UNAUTHENTICATED_LIMIT, _WINDOW_SECONDS

        return None
