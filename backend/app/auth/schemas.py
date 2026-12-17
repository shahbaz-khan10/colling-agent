from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr

from app.auth.passwords import MIN_LENGTH
from app.models import UserRole

_EMAIL = re.compile(r"[^@\s,;<>\"()]+@[^@\s,;<>\"()]+\.[^@\s.,;<>\"()]{2,}")


def _email(value: str) -> str:
    value = value.strip().lower()
    if len(value) > 320 or not _EMAIL.fullmatch(value) or ".." in value:
        raise ValueError("is not a valid e-mail address")
    return value


def _not_blank(value: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise ValueError("must not be empty")
    return value


Email = Annotated[str, AfterValidator(_email)]
Name = Annotated[str, Field(max_length=200), AfterValidator(_not_blank)]
NewPassword = Annotated[SecretStr, Field(min_length=MIN_LENGTH, max_length=200)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(_Body):
    email: str = Field(max_length=320)
    password: SecretStr = Field(max_length=200)


class PasswordChange(_Body):
    current_password: SecretStr = Field(max_length=200)
    new_password: NewPassword


class UserCreate(_Body):
    email: Email
    full_name: Name
    role: UserRole = UserRole.MEMBER
    password: NewPassword


class UserUpdate(_Body):
    full_name: Name | None = None
    role: UserRole | None = None
    is_active: bool | None = None
    password: NewPassword | None = None


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    is_active: bool
    last_login_at: datetime | None


class UserRef(BaseModel):
    """What colleagues may see of each other."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    role: UserRole


class LoginResponse(BaseModel):
    token: str = Field(description="Send as `Authorization: Bearer <token>`.")
    expires_at: datetime
    user: UserRead
