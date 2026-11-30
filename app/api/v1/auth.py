from fastapi import APIRouter, HTTPException, status

from app.api.v1.schemas import TokenRequest, TokenResponse
from app.core.security import create_access_token, verify_password

router = APIRouter(prefix="/auth", tags=["api-auth"])


@router.post("/token", response_model=TokenResponse)
def issue_token(payload: TokenRequest) -> TokenResponse:
    if not verify_password(payload.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token, expires_in = create_access_token()
    return TokenResponse(access_token=token, expires_in=expires_in)
