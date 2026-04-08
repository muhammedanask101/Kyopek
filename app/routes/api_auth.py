from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.api.contracts import success_response
from app.services.auth import (
    authenticate_credentials,
    get_current_api_user,
    issue_auth_tokens,
    refresh_auth_tokens,
    refresh_token_from_cookie,
    revoke_refresh_token,
)


router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    model_config = {"extra": "forbid"}
    email: Optional[str] = None
    password: str = ""


@router.post("/login")
def login(payload: LoginRequest, response: Response) -> dict:
    user = None
    if payload.email and payload.password:
        user = authenticate_credentials(payload.email, payload.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    return success_response(issue_auth_tokens(response, user))


@router.post("/refresh")
def refresh(response: Response, refresh_token: Optional[str] = Depends(refresh_token_from_cookie)) -> dict:
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token missing.")
    return success_response(refresh_auth_tokens(response, refresh_token))


@router.post("/logout")
def logout(response: Response, refresh_token: Optional[str] = Depends(refresh_token_from_cookie)) -> dict:
    revoke_refresh_token(response, refresh_token)
    return success_response({"logged_out": True})


@router.get("/me")
def me(user: dict = Depends(get_current_api_user)) -> dict:
    return success_response(user)
