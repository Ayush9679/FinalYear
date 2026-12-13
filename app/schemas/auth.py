from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from email_validator import EmailNotValidError, validate_email
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Password = Annotated[SecretStr, Field(min_length=1, max_length=256)]
NewPassword = Annotated[SecretStr, Field(min_length=15, max_length=256)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Login(Input):
    email: Annotated[EmailStr, Field(max_length=254)]
    password: Password
    device_name: Name | None = None

    @field_validator("email")
    @classmethod
    def normalize(cls, value: str) -> str:
        try:
            address = validate_email(value, check_deliverability=False, allow_smtputf8=False)
        except EmailNotValidError:
            raise ValueError("Use an email address with an ASCII mailbox name.") from None
        return address.ascii_email.lower()


class Registration(Login):
    full_name: Name
    password: NewPassword


class AccountEmail(Input):
    email: Annotated[EmailStr, Field(max_length=254)]

    @field_validator("email")
    @classmethod
    def normalize(cls, value: str) -> str:
        try:
            address = validate_email(value, check_deliverability=False, allow_smtputf8=False)
        except EmailNotValidError:
            raise ValueError("Use an email address with an ASCII mailbox name.") from None
        return address.ascii_email.lower()


class AccountTokenInput(Input):
    token: Annotated[SecretStr, Field(min_length=32, max_length=128)]


class PasswordReset(AccountTokenInput):
    new_password: NewPassword


class Refresh(Input):
    refresh_token: Annotated[SecretStr, Field(min_length=43, max_length=43)]


class ConfirmPassword(Input):
    current_password: Password


class ChangePassword(ConfirmPassword):
    new_password: NewPassword


class ProfileUpdate(Input):
    full_name: Name


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str
    full_name: str
    email_verified: bool = False


class Tokens(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserOut


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    device_name: str | None
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    current: bool = False


Priority = Annotated[int, Field(ge=0, le=100, strict=True)]
Speed = Annotated[float, Field(ge=0.5, le=10, strict=True)]


class PreferencesOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    heat_priority: Priority
    pollution_priority: Priority
    time_priority: Priority
    uncertainty_priority: Priority
    walking_speed_kmh: Speed
    max_detour_percent: Priority
    prefer_shaded_paths: bool


class PreferencesUpdate(Input):
    # A missing field is unchanged. Explicit null is rejected by the field type.
    heat_priority: Priority = 50
    pollution_priority: Priority = 50
    time_priority: Priority = 50
    uncertainty_priority: Priority = 50
    walking_speed_kmh: Speed = 4.0
    max_detour_percent: Priority = 25
    prefer_shaded_paths: Annotated[bool, Field(strict=True)] = True
