from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import read_access, unauthenticated
from app.models.auth import AuthSession, User
from app.services.auth import lock_user, session_valid, utcnow

bearer = HTTPBearer(auto_error=False)
Database = Annotated[AsyncSession, Depends(get_db)]
Credentials = Annotated[HTTPAuthorizationCredentials | None, Security(bearer)]


@dataclass
class Principal:
    user: User
    session: AuthSession


async def authenticate(
    request: Request,
    db: AsyncSession,
    credentials: HTTPAuthorizationCredentials | None,
    *,
    lock: bool = False,
) -> Principal:
    if credentials is None:
        raise unauthenticated()
    user_id, session_id = read_access(request.app.state.settings, credentials.credentials)
    if lock:
        user = await lock_user(db, user_id)
    else:
        user = await db.get(User, user_id)
    session = await db.scalar(
        select(AuthSession).where(AuthSession.id == session_id, AuthSession.user_id == user_id)
    )
    if user is None or not user.is_active or not session_valid(session, utcnow()):
        raise unauthenticated()
    return Principal(user, session)


async def current_user(request: Request, db: Database, credentials: Credentials) -> Principal:
    return await authenticate(request, db, credentials)


async def current_writer(request: Request, db: Database, credentials: Credentials) -> Principal:
    return await authenticate(request, db, credentials, lock=True)


async def optional_user(
    request: Request, db: Database, credentials: Credentials
) -> Principal | None:
    if "authorization" not in request.headers:
        return None
    return await authenticate(request, db, credentials)


Current = Annotated[Principal, Depends(current_user)]
Writer = Annotated[Principal, Depends(current_writer)]
