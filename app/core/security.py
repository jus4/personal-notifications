import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import (
    Depends,
    Header,
    HTTPException,
    Request,
    WebSocketException,
    status,
)
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import get_settings

SESSION_AUTH_KEY = "authenticated"

JWT_ALGORITHM = "HS256"
JWT_SUBJECT = "frontend"

bearer_scheme = HTTPBearer(auto_error=False)


def verify_password(candidate: str) -> bool:
    expected = get_settings().app_password
    if not expected:
        return False
    return secrets.compare_digest(candidate.encode(), expected.encode())


def create_access_token() -> tuple[str, int]:
    settings = get_settings()
    expires_in = settings.api_token_ttl_seconds
    now = datetime.now(UTC)
    payload = {
        "sub": JWT_SUBJECT,
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
    }
    token = jwt.encode(
        payload,
        settings.api_jwt_secret,
        algorithm=JWT_ALGORITHM,
    )
    return token, expires_in


def require_bearer_token(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> None:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized()

    try:
        payload = jwt.decode(
            credentials.credentials,
            get_settings().api_jwt_secret,
            algorithms=[JWT_ALGORITHM],
        )
    except jwt.InvalidTokenError as exc:
        raise _unauthorized() from exc

    if payload.get("sub") != JWT_SUBJECT:
        raise _unauthorized()


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )


def is_authenticated(request: Request) -> bool:
    return request.session.get(SESSION_AUTH_KEY) is True


def require_api_key(
    x_api_key: Annotated[str | None, Header()] = None,
) -> None:
    expected = get_settings().app_password
    if (
        not expected
        or x_api_key is None
        or not secrets.compare_digest(x_api_key.encode(), expected.encode())
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
        )


def require_ws_api_key(
    x_api_key: Annotated[str | None, Header()] = None,
) -> None:
    expected = get_settings().app_password
    if (
        not expected
        or x_api_key is None
        or not secrets.compare_digest(x_api_key.encode(), expected.encode())
    ):
        raise WebSocketException(code=status.WS_1008_POLICY_VIOLATION)
