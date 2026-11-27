"""Authentication: bcrypt password hashing, signed session tokens, and the `current_user` dependency.

A token is accepted from either:
  * the `po_session` HttpOnly cookie (set by /api/auth/login, used by the browser UI), or
  * an `Authorization: Bearer <token>` header (handy for curl/Postman testing).

Requests without a valid token get 401. Cookie-authenticated requests that change data must also
carry the `X-Requested-With` header: a cross-site form cannot set it, which blocks CSRF.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import User

log = logging.getLogger(__name__)

COOKIE_NAME = "po_session"
CSRF_HEADER = "x-requested-with"
_ALGORITHM = "HS256"
# Compared against when the username does not exist, so a wrong username and a wrong password
# take the same time (no user enumeration by timing).
_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt()).decode()


def hash_password(password: str) -> str:
    pw = password.encode("utf-8")
    if len(pw) > 72:  # bcrypt's hard input limit
        raise ValueError("password too long (max 72 bytes)")
    return bcrypt.hashpw(pw, bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, password_hash: str) -> bool:
    pw = password.encode("utf-8")
    if len(pw) > 72:
        return False
    try:
        return bcrypt.checkpw(pw, password_hash.encode())
    except ValueError:
        return False


def authenticate(db: Session, username: str, password: str) -> User | None:
    user = db.query(User).filter(User.username == username.strip().lower()).one_or_none()
    if user is None or not user.is_active:
        verify_password(password, _DUMMY_HASH)
        return None
    return user if verify_password(password, user.password_hash) else None


def create_token(user: User) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user.id), "iat": now, "exp": now + timedelta(hours=settings.session_hours)}
    return jwt.encode(payload, settings.jwt_secret, algorithm=_ALGORITHM)


def _decode(token: str) -> int | None:
    try:
        payload = jwt.decode(token, get_settings().jwt_secret, algorithms=[_ALGORITHM])
        return int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def _unauthorized(msg: str = "Please log in to continue.") -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=msg,
                         headers={"WWW-Authenticate": "Bearer"})


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Rule 1: every API route depends on this; no valid login -> 401."""
    token = None
    from_cookie = False
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    elif COOKIE_NAME in request.cookies:
        token = request.cookies[COOKIE_NAME]
        from_cookie = True
    if not token:
        raise _unauthorized()

    user_id = _decode(token)
    if user_id is None:
        raise _unauthorized("Your session has expired. Please log in again.")
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized()

    if from_cookie and request.method not in ("GET", "HEAD", "OPTIONS") and not request.headers.get(CSRF_HEADER):
        raise HTTPException(status_code=403, detail="Request blocked (missing X-Requested-With header).")
    return user
