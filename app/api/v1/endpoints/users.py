from fastapi import APIRouter, Depends, Request, Response

from app.api.dependencies.auth import Current, Database, Writer
from app.core.exceptions import AppError, error_docs
from app.core.rate_limit import limit_auth
from app.core.security import unauthenticated
from app.models.auth import UserPreferences
from app.schemas.auth import (
    ConfirmPassword,
    PreferencesOut,
    PreferencesUpdate,
    ProfileUpdate,
    UserOut,
)

router = APIRouter(prefix="/users/me", tags=["users"])


@router.get("", responses=error_docs(401))
async def profile(principal: Current) -> UserOut:
    return UserOut.model_validate(principal.user)


@router.patch("", responses=error_docs(401, 422))
async def update_profile(db: Database, principal: Writer, data: ProfileUpdate) -> UserOut:
    principal.user.full_name = data.full_name
    await db.commit()
    return UserOut.model_validate(principal.user)


@router.delete(
    "",
    status_code=204,
    responses=error_docs(401, 422, 429),
    dependencies=[Depends(limit_auth("delete_account", 10))],
)
async def delete_account(
    request: Request, db: Database, principal: Writer, data: ConfirmPassword
) -> Response:
    if not await request.app.state.passwords.verify(
        principal.user.password_hash, data.current_password.get_secret_value()
    ):
        raise unauthenticated()
    await db.delete(principal.user)
    await db.commit()
    return Response(status_code=204)


@router.get("/preferences", responses=error_docs(401))
async def preferences(db: Database, principal: Current) -> PreferencesOut:
    row = await db.get(UserPreferences, principal.user.id)
    return PreferencesOut.model_validate(row)


@router.patch("/preferences", responses=error_docs(401, 422))
async def update_preferences(
    db: Database, principal: Writer, data: PreferencesUpdate
) -> PreferencesOut:
    row = await db.get(UserPreferences, principal.user.id)
    changes = data.model_dump(exclude_unset=True)
    merged = PreferencesOut.model_validate(row).model_dump() | changes
    if not any(
        merged[key]
        for key in ("heat_priority", "pollution_priority", "time_priority", "uncertainty_priority")
    ):
        raise AppError(
            422, "INVALID_PREFERENCES", "At least one priority must be greater than zero."
        )
    for field, value in changes.items():
        setattr(row, field, value)
    await db.commit()
    return PreferencesOut.model_validate(row)
