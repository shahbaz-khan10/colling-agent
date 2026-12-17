"""FastAPI dependencies: who is asking, and may they?"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.auth.service import ForbiddenError, UnauthenticatedError, user_for
from app.database.session import get_db
from app.models import User, UserRole

Db = Annotated[Session, Depends(get_db)]


def bearer_token(authorization: Annotated[str | None, Header()] = None) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise UnauthenticatedError("Please sign in.")
    return token.strip()


Token = Annotated[str, Depends(bearer_token)]


def current_user(db: Db, token: Token) -> User:
    return user_for(db, token)


CurrentUser = Annotated[User, Depends(current_user)]


def current_admin(user: CurrentUser) -> User:
    if user.role not in (UserRole.OWNER, UserRole.ADMIN):
        raise ForbiddenError("Only an admin or owner can do this.")
    return user


Admin = Annotated[User, Depends(current_admin)]
