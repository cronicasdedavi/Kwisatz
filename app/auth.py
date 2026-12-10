"""Token authentication helpers (fail-closed when KWISATZ_AUTH_TOKEN is unset)."""

from __future__ import annotations

import secrets
from fastapi import Header, HTTPException, Query, status

from app.config import get_settings


def verify_token(candidate: str | None) -> bool:
    expected = get_settings().auth_token
    if not expected or not candidate:
        return False
    return secrets.compare_digest(candidate.strip(), expected.strip())


def require_auth(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> str:
    token: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif x_api_key:
        token = x_api_key.strip()

    if not verify_token(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido ou ausente.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token or ""


def verify_ws_token(token: str | None = Query(default=None)) -> bool:
    return verify_token(token)
