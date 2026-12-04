"""
Author: Luke Vogel

Authentication and role checks: password hashing, short-lived access tokens, rotating refresh
tokens, registration, and role-based access. The user's identity always comes from the token,
never from a request body.

Sessions
  * Access token: a signed JWT that lasts TOKEN_MINUTES (30 by default). The web UI keeps it
    in memory only, never in localStorage.
  * Refresh token: a random opaque string that lasts REFRESH_TOKEN_DAYS (7 by default). Only
    its SHA-256 hash is stored. The web UI receives it in an HttpOnly, SameSite=Strict cookie
    scoped to /api/v1/auth, so page scripts cannot read it. Every refresh rotates the token;
    presenting a token that was already used revokes all of that user's sessions, because it
    means the token was copied.

Roles
  * customer: chat with the AI and read their own conversations.
  * agent: work tickets in their assigned queues and draft knowledge base articles.
  * admin (support lead): everything an agent can do in every queue, plus approving articles.
"""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import APIRouter, Body, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import AuthenticationError, AuthorizationError, ConflictError
from app.models import TICKET_QUEUES, RefreshToken, User
from app.rate_limit import limit_by_ip
from app.schemas import (
    LOGIN_EXAMPLES,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
    error_responses,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"], responses=error_responses(400, 401, 429))
bearer_scheme = HTTPBearer(auto_error=False)

ALGORITHM = "HS256"
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1
REFRESH_COOKIE = "tw_refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return f"scrypt${salt.hex()}${digest.hex()}"


# Checked when an email is not found, so unknown emails take as long as wrong passwords.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored_hash.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt_hex), n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P
    )
    return hmac.compare_digest(digest.hex(), digest_hex)


def create_access_token(user: User, secret_key: str, minutes: int) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": user.id,
        "role": user.role,
        "type": "access",
        "iat": now,
        "exp": now + timedelta(minutes=minutes),
    }
    return jwt.encode(claims, secret_key, algorithm=ALGORITHM)


def _hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def issue_refresh_token(db: Session, user: User, days: int) -> str:
    token = secrets.token_urlsafe(32)
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=_hash_refresh_token(token),
            expires_at=datetime.now(UTC) + timedelta(days=days),
        )
    )
    return token


def revoke_all_sessions(db: Session, user_id: str) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )


def user_queues(user: User) -> list[str]:
    """Queues a user may work. Admins see every queue."""
    if user.role == "admin":
        return list(TICKET_QUEUES)
    if user.role == "agent":
        return [queue for queue in TICKET_QUEUES if queue in (user.queues or [])]
    return []


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise AuthenticationError("Missing bearer token.")
    try:
        claims = jwt.decode(
            credentials.credentials, request.app.state.settings.secret_key, algorithms=[ALGORITHM]
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Token has expired.", code="token_expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Invalid token.") from exc

    if claims.get("type", "access") != "access":
        raise AuthenticationError("Invalid token.")
    user = db.get(User, claims.get("sub"))
    if user is None:
        raise AuthenticationError("Invalid token.")
    return user


def require_role(*roles: str):
    def check_role(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise AuthorizationError(f"This action requires the {' or '.join(roles)} role.")
        return user

    return check_role


require_customer = require_role("customer")
require_agent = require_role("agent", "admin")
require_admin = require_role("admin")


def _token_response(request: Request, response: Response, db: Session, user: User) -> TokenResponse:
    settings = request.app.state.settings
    access_token = create_access_token(user, settings.secret_key, settings.token_minutes)
    refresh_token = issue_refresh_token(db, user, settings.refresh_token_days)
    db.commit()
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        max_age=settings.refresh_token_days * 86400,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
    )
    return TokenResponse(
        access_token=access_token,
        role=user.role,
        expires_in=settings.token_minutes * 60,
        refresh_token=refresh_token,
        display_name=user.display_name,
    )


@router.post("/login", response_model=TokenResponse)
def login(
    body: Annotated[LoginRequest, Body(openapi_examples=LOGIN_EXAMPLES)],
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    limit_by_ip(request, "login", request.app.state.settings.login_rate_limit)
    user = db.scalar(select(User).where(User.email == body.email))
    # Always run one password check so response time does not reveal which emails exist.
    stored_hash = user.password_hash if user is not None else _DUMMY_HASH
    password_ok = verify_password(body.password, stored_hash)
    if user is None or not password_ok:
        raise AuthenticationError("Incorrect email or password.", code="invalid_credentials")
    return _token_response(request, response, db, user)


@router.post("/register", response_model=TokenResponse, status_code=201)
def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Create a customer account. Agent and admin accounts are created by an administrator."""
    limit_by_ip(request, "register", request.app.state.settings.register_rate_limit)
    if db.scalar(select(User).where(User.email == body.email)) is not None:
        raise ConflictError("An account with this email already exists.", code="email_taken")
    user = User(
        email=body.email,
        role="customer",
        display_name=body.display_name,
        password_hash=hash_password(body.password),
    )
    db.add(user)
    db.flush()
    return _token_response(request, response, db, user)


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    request: Request,
    response: Response,
    body: RefreshRequest | None = None,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Exchange a refresh token (cookie or body) for a new access token and refresh token."""
    raw = (body.refresh_token if body else None) or request.cookies.get(REFRESH_COOKIE)
    if not raw:
        raise AuthenticationError("Missing refresh token.")

    stored = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == _hash_refresh_token(raw))
    )
    if stored is None or _as_utc(stored.expires_at) <= datetime.now(UTC):
        raise AuthenticationError("Refresh token is invalid or expired.")
    if stored.revoked_at is not None:
        # A used token came back: someone copied it. End every session for this user.
        revoke_all_sessions(db, stored.user_id)
        db.commit()
        raise AuthenticationError("Refresh token was already used. Please log in again.")

    user = db.get(User, stored.user_id)
    if user is None:
        raise AuthenticationError("Refresh token is invalid or expired.")
    stored.revoked_at = datetime.now(UTC)
    return _token_response(request, response, db, user)


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    body: RefreshRequest | None = None,
    db: Session = Depends(get_db),
) -> Response:
    """Revoke the current refresh token and clear the cookie. Always succeeds."""
    raw = (body.refresh_token if body else None) or request.cookies.get(REFRESH_COOKIE)
    if raw:
        stored = db.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == _hash_refresh_token(raw))
        )
        if stored is not None and stored.revoked_at is None:
            stored.revoked_at = datetime.now(UTC)
            db.commit()
    response = Response(status_code=204)
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)
    return response


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut(
        user_id=user.id,
        email=user.email,
        role=user.role,
        display_name=user.display_name,
        queues=user_queues(user),
    )
