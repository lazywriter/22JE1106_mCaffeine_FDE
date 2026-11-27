from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import User
from app.schemas import LoginIn
from app.security import COOKIE_NAME, authenticate, create_token, current_user

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])


def user_json(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "roles": user.roles,
        "is_creator": user.is_creator,
        "is_approver": user.is_approver,
    }


@router.post("/login")
def login(body: LoginIn, response: Response, db: Session = Depends(get_db)):
    user = authenticate(db, body.username, body.password)
    if user is None:
        log.info("login failed for username=%s", body.username.strip().lower()[:64])
        raise HTTPException(status_code=401, detail="Wrong username or password.")
    token = create_token(user)
    settings = get_settings()
    response.set_cookie(
        COOKIE_NAME, token, httponly=True, secure=settings.cookie_secure, samesite="lax",
        max_age=settings.session_hours * 3600, path="/",
    )
    log.info("login ok user=%s", user.username)
    # The token is also returned so API clients (curl/Postman) can use `Authorization: Bearer <token>`.
    return {"user": user_json(user), "token": token, "token_type": "bearer"}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return {"user": user_json(user)}
