from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timezone
from fastapi import Depends, HTTPException, Request, Response, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import User

SESSION_COOKIE_NAME = "papertrack_session"


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt.encode("utf-8"),
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt, expected_hex = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt.encode("utf-8"),
            n=2**14,
            r=8,
            p=1,
            dklen=32,
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().effective_secret_key, salt="papertrack-auth-v1")


def create_session_token(user_id: str) -> str:
    return _serializer().dumps({"uid": user_id})


def decode_session_token(token: str) -> str | None:
    try:
        data = _serializer().loads(token, max_age=get_settings().session_max_age_seconds)
        return data.get("uid")
    except (BadSignature, SignatureExpired):
        return None


def set_session_cookie(response: Response, user_id: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=create_session_token(user_id),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.session_max_age_seconds,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")


def generate_invite_code() -> str:
    # Human-friendly, high-entropy invite token
    return f"PT-{secrets.token_urlsafe(9)}"


def generate_api_token() -> str:
    return f"ptk_{secrets.token_urlsafe(32)}"


def bootstrap_admin_if_needed(db: Session) -> None:
    """Create initial admin user from env vars if the database has zero users."""
    existing = db.query(User).first()
    if existing:
        return
    settings = get_settings()
    admin = User(
        email=settings.admin_email.strip().lower(),
        display_name=settings.admin_name.strip() or "Admin",
        password_hash=hash_password(settings.admin_password),
        role="admin",
        api_token=generate_api_token(),
    )
    db.add(admin)
    db.commit()


def get_optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    # 1. Check Bearer / X-API-Token header (for local CLI sync)
    api_token = request.headers.get("X-API-Token")
    if not api_token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            api_token = auth_header[7:].strip()
    if api_token:
        user = db.query(User).filter(User.api_token == api_token).first()
        if user:
            return user

    # 2. Check signed HttpOnly session cookie
    cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
    if not cookie_val:
        return None
    user_id = decode_session_token(cookie_val)
    if not user_id:
        return None
    return db.query(User).filter(User.id == user_id).first()


def get_current_user(user: User | None = Depends(get_optional_user)) -> User:
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
        )
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required.",
        )
    return user


def is_invite_valid(invite) -> tuple[bool, str]:
    if not invite:
        return False, "Invalid invite code."
    if invite.is_revoked:
        return False, "This invite code has been revoked."
    if invite.use_count >= invite.max_uses:
        return False, "This invite code has reached its usage limit."
    if invite.expires_at:
        exp = invite.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > exp:
            return False, "This invite code has expired."
    return True, ""
