"""Sign-in and user management (Phase 9)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response

from app.auth import service
from app.auth.deps import Admin, CurrentUser, Db, Token
from app.auth.schemas import LoginRequest, LoginResponse, PasswordChange, UserCreate, UserRead, UserRef, UserUpdate
from app.core.config import get_settings

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse, summary="Sign in")
def login(body: LoginRequest, db: Db, response: Response) -> LoginResponse:
    token, session, user = service.login(
        db, body.email, body.password.get_secret_value(), hours=get_settings().auth_session_hours
    )
    response.headers["Cache-Control"] = "no-store"
    return LoginResponse(token=token, expires_at=session.expires_at, user=UserRead.model_validate(user))


@router.post("/logout", status_code=204, summary="Sign out")
def logout(db: Db, token: Token) -> Response:
    service.logout(db, token)
    return Response(status_code=204)


@router.get("/me", response_model=UserRead, summary="The signed-in user")
def me(user: CurrentUser) -> UserRead:
    return UserRead.model_validate(user)


@router.post("/password", status_code=204, summary="Change your own password; signs out your other sessions")
def change_password(body: PasswordChange, db: Db, user: CurrentUser, token: Token) -> Response:
    service.change_password(
        db, user, token, body.current_password.get_secret_value(), body.new_password.get_secret_value()
    )
    return Response(status_code=204)


@router.get("/colleagues", response_model=list[UserRef], summary="Active users that work can be assigned to")
def colleagues(db: Db, user: CurrentUser) -> list[UserRef]:
    return [UserRef.model_validate(u) for u in service.list_users(db, user) if u.is_active]


@router.get("/users", response_model=list[UserRead], summary="All users (admin)")
def list_users(db: Db, admin: Admin) -> list[UserRead]:
    return [UserRead.model_validate(u) for u in service.list_users(db, admin)]


@router.post("/users", response_model=UserRead, status_code=201, summary="Add a user (admin)")
def create_user(body: UserCreate, db: Db, admin: Admin) -> UserRead:
    return UserRead.model_validate(service.create_user(db, admin, body))


@router.patch("/users/{user_id}", response_model=UserRead, summary="Change or deactivate a user (admin)")
def update_user(user_id: uuid.UUID, body: UserUpdate, db: Db, admin: Admin) -> UserRead:
    return UserRead.model_validate(service.update_user(db, admin, user_id, body))
