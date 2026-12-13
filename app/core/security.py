from datetime import datetime
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

import jwt
from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import Settings
from app.core.exceptions import AppError

hasher = PasswordHasher()


def unauthenticated() -> AppError:
    return AppError(
        401,
        "INVALID_AUTHENTICATION",
        "Authentication failed.",
        headers={"WWW-Authenticate": "Bearer"},
    )


class Passwords:
    def __init__(self) -> None:
        self.limiter = CapacityLimiter(2)
        self.dummy_hash = ""

    async def hash(self, password: str) -> str:
        return await to_thread.run_sync(hasher.hash, password, limiter=self.limiter)

    async def verify(self, stored: str | None, password: str) -> bool:
        try:
            await to_thread.run_sync(
                hasher.verify, stored or self.dummy_hash, password, limiter=self.limiter
            )
        except (VerificationError, InvalidHashError):
            return False
        return stored is not None


def refresh_digest(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def new_refresh() -> tuple[str, str]:
    raw = token_urlsafe(32)
    return raw, refresh_digest(raw)


def issue_access(
    settings: Settings, user_id: UUID, session_id: UUID, now: datetime, expires: datetime
) -> str:
    return jwt.encode(
        {
            "sub": str(user_id),
            "sid": str(session_id),
            "jti": str(uuid4()),
            "iat": now,
            "exp": expires,
            "iss": settings.JWT_ISSUER,
            "aud": settings.JWT_AUDIENCE,
            "token_type": "access",
        },
        settings.jwt_key(),
        algorithm="HS256",
    )


def read_access(settings: Settings, token: str) -> tuple[UUID, UUID]:
    if len(token) > 2048:
        raise unauthenticated()
    try:
        claims = jwt.decode(
            token,
            settings.jwt_key(),
            algorithms=["HS256"],
            issuer=settings.JWT_ISSUER,
            audience=settings.JWT_AUDIENCE,
            options={
                "strict_aud": True,
                "require": ["sub", "sid", "jti", "iat", "exp", "iss", "aud", "token_type"],
            },
        )
        if claims["token_type"] != "access" or claims["exp"] <= claims["iat"]:
            raise ValueError
        UUID(claims["jti"])
        return UUID(claims["sub"]), UUID(claims["sid"])
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        raise unauthenticated() from None
