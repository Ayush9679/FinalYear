from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import (
    Passwords,
    hasher,
    issue_access,
    new_refresh,
    refresh_digest,
    unauthenticated,
)
from app.models.auth import AccountToken, AuthSession, RefreshToken, User, UserPreferences
from app.schemas.auth import Login, Registration, Tokens, UserOut


def utcnow() -> datetime:
    return datetime.now(UTC)


async def lock_user(db: AsyncSession, user_id: UUID) -> User | None:
    return await db.scalar(select(User).where(User.id == user_id).with_for_update())


def session_valid(session: AuthSession | None, now: datetime) -> bool:
    return session is not None and session.revoked_at is None and session.expires_at > now


def issue_pair(
    db: AsyncSession, settings: Settings, user: User, session: AuthSession, now: datetime
) -> Tokens:
    raw, digest = new_refresh()
    db.add(RefreshToken(session_id=session.id, token_hash=digest, expires_at=session.expires_at))
    expires = min(now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES), session.expires_at)
    return Tokens(
        access_token=issue_access(settings, user.id, session.id, now, expires),
        refresh_token=raw,
        expires_in=max(0, int(expires.timestamp()) - int(now.timestamp())),
        user=UserOut.model_validate(user),
    )


async def open_session(
    db: AsyncSession, settings: Settings, user: User, device: str | None
) -> Tokens:
    now = utcnow()
    session = AuthSession(
        id=uuid4(),
        user_id=user.id,
        device_name=device,
        created_at=now,
        last_used_at=now,
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )
    db.add(session)
    await db.flush()
    return issue_pair(db, settings, user, session, now)


async def register(
    db: AsyncSession, settings: Settings, passwords: Passwords, data: Registration
) -> Tokens:
    password_hash = await passwords.hash(data.password.get_secret_value())
    user = await db.scalar(
        insert(User)
        .values(email=data.email, full_name=data.full_name, password_hash=password_hash)
        .on_conflict_do_nothing(index_elements=[User.email])
        .returning(User)
    )
    if user is None:
        raise AppError(409, "EMAIL_UNAVAILABLE", "Unable to register with this email.")
    db.add(UserPreferences(user_id=user.id))
    pair = await open_session(db, settings, user, data.device_name)
    await db.commit()
    return pair


async def issue_account_token(db: AsyncSession, user: User, purpose: str) -> str:
    now = utcnow()
    user = await lock_user(db, user.id)
    if user is None or not user.is_active:
        raise AppError(404, "ACCOUNT_NOT_FOUND", "Account is not available.")
    await db.execute(
        delete(AccountToken).where(
            AccountToken.user_id == user.id,
            (AccountToken.consumed_at.is_not(None)) | (AccountToken.expires_at <= now),
        )
    )
    await db.execute(
        update(AccountToken)
        .where(
            AccountToken.user_id == user.id,
            AccountToken.purpose == purpose,
            AccountToken.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )
    raw = token_urlsafe(32)
    db.add(
        AccountToken(
            user_id=user.id,
            purpose=purpose,
            token_hash=sha256(raw.encode()).hexdigest(),
            expires_at=now + timedelta(hours=24 if purpose == "verify_email" else 1),
        )
    )
    await db.commit()
    return raw


async def send_account_token(db, user: User, purpose: str, settings, delivery) -> None:
    raw = await issue_account_token(db, user, purpose)
    action = "verify-email" if purpose == "verify_email" else "reset-password"
    link = f"{settings.ACCOUNT_LINK_BASE_URL}/{action}?token={raw}"
    subject = (
        "Verify your EcoNav AI email"
        if purpose == "verify_email"
        else "Reset your EcoNav AI password"
    )
    await delivery.send_account_link(user.email, subject, link)


async def consume_email_verification(db: AsyncSession, raw: str) -> None:
    now = utcnow()
    token_hash = sha256(raw.encode()).hexdigest()
    user_id = await db.scalar(
        update(AccountToken)
        .where(
            AccountToken.token_hash == token_hash,
            AccountToken.purpose == "verify_email",
            AccountToken.consumed_at.is_(None),
            AccountToken.expires_at > now,
        )
        .values(consumed_at=now)
        .returning(AccountToken.user_id)
    )
    if user_id is None:
        raise AppError(400, "INVALID_ACCOUNT_TOKEN", "The token is invalid or expired.")
    await db.execute(update(User).where(User.id == user_id).values(email_verified=True))
    await db.execute(
        update(AccountToken)
        .where(
            AccountToken.user_id == user_id,
            AccountToken.purpose == "verify_email",
            AccountToken.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )
    await db.commit()


async def request_password_reset(db: AsyncSession, settings, delivery, email: str) -> None:
    user = await db.scalar(select(User).where(User.email == email, User.is_active.is_(True)))
    if user is not None:
        try:
            await send_account_token(db, user, "reset_password", settings, delivery)
        except AppError:
            # Keep response independent of account existence and mail delivery status.
            await db.rollback()


async def reset_password(
    db: AsyncSession, passwords: Passwords, raw: str, new_password: str
) -> None:
    password_hash = await passwords.hash(new_password)
    now = utcnow()
    user_id = await db.scalar(
        update(AccountToken)
        .where(
            AccountToken.token_hash == sha256(raw.encode()).hexdigest(),
            AccountToken.purpose == "reset_password",
            AccountToken.consumed_at.is_(None),
            AccountToken.expires_at > now,
        )
        .values(consumed_at=now)
        .returning(AccountToken.user_id)
    )
    if user_id is None:
        raise AppError(400, "INVALID_ACCOUNT_TOKEN", "The token is invalid or expired.")
    user = await lock_user(db, user_id)
    if user is None or not user.is_active:
        await db.rollback()
        raise AppError(400, "INVALID_ACCOUNT_TOKEN", "The token is invalid or expired.")
    user.password_hash = password_hash
    await revoke(db, user.id, "password_reset")
    await db.execute(
        update(AccountToken)
        .where(
            AccountToken.user_id == user.id,
            AccountToken.purpose == "reset_password",
            AccountToken.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )
    await db.commit()


async def login(db: AsyncSession, settings: Settings, passwords: Passwords, data: Login) -> Tokens:
    user = await db.scalar(select(User).where(User.email == data.email).with_for_update())
    clear = data.password.get_secret_value()
    if (
        not await passwords.verify(user.password_hash if user else None, clear)
        or not user.is_active
    ):
        raise unauthenticated()
    if hasher.check_needs_rehash(user.password_hash):
        user.password_hash = await passwords.hash(clear)
    pair = await open_session(db, settings, user, data.device_name)
    await db.commit()
    return pair


async def revoke(
    db: AsyncSession, user_id: UUID, reason: str, session_id: UUID | None = None
) -> None:
    now = utcnow()
    condition = [AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None)]
    if session_id is not None:
        condition.append(AuthSession.id == session_id)
    revoked = await db.scalars(
        update(AuthSession)
        .where(*condition)
        .values(revoked_at=now, revocation_reason=reason)
        .returning(AuthSession.id)
    )
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.session_id.in_(revoked.all()), RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


async def rotate(db: AsyncSession, settings: Settings, raw: str) -> Tokens:
    digest = refresh_digest(raw)
    owner = (
        await db.execute(
            select(AuthSession.user_id, AuthSession.id)
            .join(RefreshToken, RefreshToken.session_id == AuthSession.id)
            .where(RefreshToken.token_hash == digest)
        )
    ).one_or_none()
    if owner is None:
        raise unauthenticated()
    user = await lock_user(db, owner.user_id)
    if user is None or not user.is_active:
        raise unauthenticated()

    # Read both rows again after acquiring the same user lock used by revocation.
    session = await db.get(AuthSession, owner.id)
    token = await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == digest))
    now = utcnow()
    if not session_valid(session, now) or token is None or token.revoked_at is not None:
        raise unauthenticated()
    if token.consumed_at is not None:
        await revoke(db, user.id, "refresh_reuse", session.id)
        await db.commit()
        raise unauthenticated()
    if token.expires_at <= now or int(session.expires_at.timestamp()) <= int(now.timestamp()):
        raise unauthenticated()

    token.consumed_at = session.last_used_at = now
    await db.flush()
    pair = issue_pair(db, settings, user, session, now)
    await db.commit()
    return pair
