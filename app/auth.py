"""Token authentication helpers (fail-closed when KWISATZ_AUTH_TOKEN is unset)."""

from __future__ import annotations

import secrets
import time
from fastapi import Header, HTTPException, Request, status

from app.config import get_settings


def verify_token(candidate: str | None) -> bool:
    expected = get_settings().auth_token
    if not expected or not candidate:
        return False
    return secrets.compare_digest(candidate.strip(), expected.strip())


MAX_FAILURES = 10
WINDOW_SECONDS = 60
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
    allowed = check_token(client, token)
    if allowed is None:
        raise HTTPException(status_code=429, detail="Muitas tentativas. Aguarde um minuto.")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido ou ausente.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token or ""


def check_token(client: str, token: str | None) -> bool | None:
    """Valida contando falhas por IP (HTTP e WebSocket). None = bloqueado."""
    recent = [t for t in _failures.get(client, []) if time.monotonic() - t < WINDOW_SECONDS]
    if len(recent) >= MAX_FAILURES:
        return None
    if verify_token(token):
        return True
    if token:
        _failures[client] = [*recent, time.monotonic()]
    return False
