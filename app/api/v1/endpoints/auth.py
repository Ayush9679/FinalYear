from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select

from app.api.dependencies.auth import Current, Database, Writer
from app.core.exceptions import AppError, error_docs
from app.core.rate_limit import limit_auth
from app.core.security import unauthenticated
from app.models.auth import AuthSession
from app.schemas.auth import (
    AccountEmail,
    AccountTokenInput,
    ChangePassword,
    Login,
    PasswordReset,
    Refresh,
    Registration,
    SessionOut,
    Tokens,
)
from app.services import auth

router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post(
    "/register",
    status_code=201,
    responses=error_docs(409, 422, 429),
    dependencies=[Depends(limit_auth("register", 10))],
)
async def register(request: Request, db: Database, data: Registration) -> Tokens:
    pair = await auth.register(db, request.app.state.settings, request.app.state.passwords, data)
    user = await db.get(auth.User, pair.user.id)
    await auth.send_account_token(
        db, user, "verify_email", request.app.state.settings, request.app.state.email_delivery
    )
    return pair


@router.post(
    "/verify-email",
    status_code=204,
    responses=error_docs(400, 422, 429),
    dependencies=[Depends(limit_auth("verify_email", 10))],
)
async def verify_email(db: Database, data: AccountTokenInput) -> Response:
    await auth.consume_email_verification(db, data.token.get_secret_value())
    return Response(status_code=204)


@router.post(
    "/resend-verification",
    status_code=202,
    dependencies=[Depends(limit_auth("resend_verification", 5))],
)
async def resend_verification(request: Request, db: Database, principal: Current) -> Response:
    if not principal.user.email_verified:
        await auth.send_account_token(
            db,
            principal.user,
            "verify_email",
            request.app.state.settings,
            request.app.state.email_delivery,
        )
    return Response(status_code=202)


@router.post(
    "/forgot-password", status_code=202, dependencies=[Depends(limit_auth("forgot_password", 5))]
)
async def forgot_password(request: Request, db: Database, data: AccountEmail) -> Response:
    await auth.request_password_reset(
        db, request.app.state.settings, request.app.state.email_delivery, data.email
    )
    return Response(status_code=202)


@router.post(
    "/reset-password",
    status_code=204,
    responses=error_docs(400, 422, 429),
    dependencies=[Depends(limit_auth("reset_password", 5))],
)
async def reset_password(request: Request, db: Database, data: PasswordReset) -> Response:
    await auth.reset_password(
        db,
        request.app.state.passwords,
        data.token.get_secret_value(),
        data.new_password.get_secret_value(),
    )
    return Response(status_code=204)


@router.post(
    "/login", responses=error_docs(401, 422, 429), dependencies=[Depends(limit_auth("login", 15))]
)
async def login(request: Request, db: Database, data: Login) -> Tokens:
    return await auth.login(db, request.app.state.settings, request.app.state.passwords, data)


@router.post(
    "/refresh",
    responses=error_docs(401, 422, 429),
    dependencies=[Depends(limit_auth("refresh", 30))],
)
async def refresh(request: Request, db: Database, data: Refresh) -> Tokens:
    return await auth.rotate(db, request.app.state.settings, data.refresh_token.get_secret_value())


@router.post("/logout", status_code=204, responses=error_docs(401))
async def logout(db: Database, principal: Writer) -> Response:
    await auth.revoke(db, principal.user.id, "logout", principal.session.id)
    await db.commit()
    return Response(status_code=204)


@router.post("/logout-all", status_code=204, responses=error_docs(401))
async def logout_all(db: Database, principal: Writer) -> Response:
    await auth.revoke(db, principal.user.id, "logout_all")
    await db.commit()
    return Response(status_code=204)


@router.post(
    "/change-password",
    status_code=204,
    responses=error_docs(401, 422, 429),
    dependencies=[Depends(limit_auth("password", 10))],
)
async def change_password(
    request: Request, db: Database, principal: Writer, data: ChangePassword
) -> Response:
    passwords = request.app.state.passwords
    if not await passwords.verify(
        principal.user.password_hash, data.current_password.get_secret_value()
    ):
        raise unauthenticated()
    principal.user.password_hash = await passwords.hash(data.new_password.get_secret_value())
    await auth.revoke(db, principal.user.id, "password_change")
    await db.commit()
    return Response(status_code=204)


@router.get("/sessions", responses=error_docs(401))
async def sessions(db: Database, principal: Current) -> list[SessionOut]:
    rows = await db.scalars(
        select(AuthSession)
        .where(
            AuthSession.user_id == principal.user.id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > auth.utcnow(),
        )
        .order_by(AuthSession.created_at.desc())
    )
    return [
        SessionOut.model_validate(row).model_copy(
            update={"current": row.id == principal.session.id}
        )
        for row in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204, responses=error_docs(401, 404, 422))
async def revoke_session(db: Database, principal: Writer, session_id: UUID) -> Response:
    owned = await db.scalar(
        select(AuthSession.id).where(
            AuthSession.id == session_id, AuthSession.user_id == principal.user.id
        )
    )
    if owned is None:
        raise AppError(404, "SESSION_NOT_FOUND", "Session not found.")
    await auth.revoke(db, principal.user.id, "device_revoked", session_id)
    await db.commit()
    return Response(status_code=204)
