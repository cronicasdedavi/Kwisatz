"""Token authentication helpers (fail-closed when KWISATZ_AUTH_TOKEN is unset)."""

from __future__ import annotations

import secrets
import time
from fastapi import Header, HTTPException, Request, status

from app.config import get_settings


def verify_token(candidate: str | None) -> bool:
    expected = get_settings().auth_token
    if not expected or not candidate or expected.startswith("troque-"):  # o de exemplo é público
        return False
    # em bytes: compare_digest estoura com texto não ASCII, e isso virava erro 500
    return secrets.compare_digest(candidate.strip().encode(), expected.strip().encode())


MAX_FAILURES = 10
WINDOW_SECONDS = 60
MAX_CLIENTS = 1000
_failures: dict[str, list[float]] = {}


def require_auth(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> str:
    token: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif x_api_key:
        token = x_api_key.strip()

    client = request.client.host if request.client else "?"
    recent = [t for t in _failures.get(client, []) if time.monotonic() - t < WINDOW_SECONDS]
    if len(recent) >= MAX_FAILURES:
        raise HTTPException(status_code=429, detail="Muitas tentativas. Aguarde um minuto.")
    if not verify_token(token):
        _failures.pop(client, None)
        _failures[client] = [*recent, time.monotonic()]
        while len(_failures) > MAX_CLIENTS:  # o IP pode ser forjado: a tabela não cresce sem fim
            del _failures[next(iter(_failures))]
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Troque o KWISATZ_AUTH_TOKEN de exemplo no .env."
            if get_settings().auth_token.startswith("troque-") else "Token inválido ou ausente.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token or ""
