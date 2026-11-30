from datetime import UTC, datetime, timedelta

import jwt
from fastapi.testclient import TestClient

from app.core.config import get_settings

PASSWORD = "test-password"


def test_token_endpoint_rejects_invalid_password(
    client: TestClient,
    app_password: None,
) -> None:
    response = client.post(
        "/api/v1/auth/token",
        json={"password": "wrong"},
    )

    assert response.status_code == 401


def test_token_endpoint_grants_api_access(
    client: TestClient,
    app_password: None,
) -> None:
    response = client.post(
        "/api/v1/auth/token",
        json={"password": PASSWORD},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["token_type"] == "bearer"
    assert payload["expires_in"] > 0

    products = client.get(
        "/api/v1/products",
        headers={"Authorization": f"Bearer {payload['access_token']}"},
    )
    assert products.status_code == 200


def test_api_requires_bearer_token(
    client: TestClient,
    app_password: None,
) -> None:
    response = client.get("/api/v1/products")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_api_rejects_invalid_token(
    client: TestClient,
    app_password: None,
) -> None:
    response = client.get(
        "/api/v1/products",
        headers={"Authorization": "Bearer not-a-jwt"},
    )

    assert response.status_code == 401


def test_api_rejects_expired_token(
    client: TestClient,
    app_password: None,
) -> None:
    settings = get_settings()
    issued_at = datetime.now(UTC) - timedelta(hours=2)
    token = jwt.encode(
        {
            "sub": "frontend",
            "iat": issued_at,
            "exp": issued_at + timedelta(seconds=1),
        },
        settings.api_jwt_secret,
        algorithm="HS256",
    )

    response = client.get(
        "/api/v1/products",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
