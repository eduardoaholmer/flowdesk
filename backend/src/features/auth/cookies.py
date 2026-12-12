"""Cookies da sessão (refresh token rotativo, CSRF double-submit e "lembrar de mim")
— `docs/07-security.md` §3/§4. Saíram do router de auth (ADR-078, Decisão 9) porque
a rota da demo pública (`features/demo/router.py`) entrega a mesma sessão que o login,
e duas cópias destas regras de `Secure`/`SameSite`/`Path` divergiriam com o tempo.
"""

import secrets
from typing import Literal

from fastapi import Response

from src.core.config import Settings

REFRESH_COOKIE_NAME = "refresh_token"
CSRF_COOKIE_NAME = "csrf_token"
REMEMBER_COOKIE_NAME = "remember_me"
COOKIE_PATH = "/api/v1/auth"


def set_auth_cookies(
    response: Response, *, refresh_token: str, settings: Settings, remember_me: bool
) -> None:
    # `max_age=None` produz um cookie de sessão (apagado ao fechar o navegador) —
    # é assim que "Lembrar de mim" desmarcado se traduz em cookie: o refresh token
    # continua válido no banco pelos mesmos `refresh_token_expire_days`, só o
    # navegador não retém o cookie além da sessão atual.
    max_age = settings.refresh_token_expire_days * 24 * 60 * 60 if remember_me else None
    # `secure=True` incondicional derrubava silenciosamente o cookie em dev
    # (http://localhost, sem TLS) — o navegador nunca chega a armazená-lo, então
    # todo reload perdia a sessão. Só exigimos `Secure` em produção (https real).
    secure = settings.is_production
    # `SameSite=Strict` só é seguro quando frontend e API compartilham o mesmo site
    # (mesmo domínio registrável) — em dev, `localhost:5173`/`localhost:8000` contam
    # como mesmo site, então `Strict` funciona sem restrição nenhuma. Em produção,
    # porém, o deploy real (`DEPLOY.md`) coloca o frontend em `eduardoaholmer.dev` e
    # a API em `onrender.com` — sites *diferentes* — e `SameSite=Strict`/`Lax` faz o
    # navegador simplesmente nunca enviar o cookie numa chamada cross-site (XHR do
    # SPA para a API), quebrando `/auth/refresh` sempre, não às vezes: todo reload
    # ou expiração do access token em memória (15 min) perdia a sessão silenciosamente.
    # `SameSite=None` (só permitido com `Secure`, garantido acima) é o ajuste correto
    # para esse tipo de deploy cross-site; CSRF continua mitigado pelo double-submit
    # de `csrf_token` (docs/07-security.md §4), não por `SameSite`
    # (docs/09-decision-log.md ADR-062).
    samesite: Literal["none", "strict"] = "none" if settings.is_production else "strict"
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        refresh_token,
        max_age=max_age,
        path=COOKIE_PATH,
        httponly=True,
        secure=secure,
        samesite=samesite,
    )
    # Path="/" (não COOKIE_PATH): este cookie só existe para o frontend ler via
    # `document.cookie` (docs/07-security.md §4) e ecoar no header X-CSRF-Token —
    # como o SPA vive em rotas fora de /api/v1/auth, um Path restrito o tornaria
    # invisível para o próprio JavaScript que precisa lê-lo.
    response.set_cookie(
        CSRF_COOKIE_NAME,
        secrets.token_urlsafe(32),
        max_age=max_age,
        path="/",
        httponly=False,
        secure=secure,
        samesite=samesite,
    )
    # Marcador lido em `/auth/refresh` (que não recebe o payload de login de novo)
    # para que a escolha de "Lembrar de mim" sobreviva à rotação do refresh token.
    response.set_cookie(
        REMEMBER_COOKIE_NAME,
        "1" if remember_me else "0",
        max_age=max_age,
        path=COOKIE_PATH,
        httponly=True,
        secure=secure,
        samesite=samesite,
    )


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE_NAME, path=COOKIE_PATH)
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")
    response.delete_cookie(REMEMBER_COOKIE_NAME, path=COOKIE_PATH)
