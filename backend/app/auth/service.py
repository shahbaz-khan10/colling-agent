"""Users and their sessions."""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
import uuid
from collections import OrderedDict
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth.passwords import hash_password, verify_password
from app.auth.schemas import UserCreate, UserUpdate
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.models import Organization, User, UserRole, UserSession

logger = get_logger("app.auth")


class UnauthenticatedError(AppError):
    status_code = 401
    code = "not_signed_in"


class ForbiddenError(AppError):
    status_code = 403
    code = "forbidden"


class TooManyAttemptsError(AppError):
    status_code = 429
    code = "too_many_attempts"


class LoginThrottle:
    """Slows down password guessing, per account. In memory: it starts again with the process."""

    def __init__(self, limit: int = 8, window_s: float = 900, max_keys: int = 10_000) -> None:
        self.limit, self.window_s, self.max_keys = limit, window_s, max_keys
        self._failures: OrderedDict[str, list[float]] = OrderedDict()
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        with self._lock:
            recent = [t for t in self._failures.get(key, []) if t > time.monotonic() - self.window_s]
            if len(recent) >= self.limit:
                raise TooManyAttemptsError("Too many failed sign-ins. Please try again in 15 minutes.")

    def failed(self, key: str) -> None:
        with self._lock:
            cutoff = time.monotonic() - self.window_s
            self._failures[key] = [t for t in self._failures.pop(key, []) if t > cutoff] + [time.monotonic()]
            while len(self._failures) > self.max_keys:
                self._failures.popitem(last=False)

    def succeeded(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


throttle = LoginThrottle()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def login(db: Session, email: str, password: str, *, hours: float) -> tuple[str, UserSession, User]:
    email = email.strip().lower()
    throttle.check(email)
    user = db.scalars(select(User).where(User.email == email)).first()
    usable = user is not None and user.is_active and user.organization.is_active
    correct = verify_password(password, user.password_hash if user is not None and usable else None)
    if user is None or not correct:
        throttle.failed(email)
        logger.warning("Sign-in failed", extra={"user_id": str(user.id) if user else None})
        raise UnauthenticatedError("The e-mail address or the password is wrong.")
    throttle.succeeded(email)
    now = datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    db.execute(delete(UserSession).where(UserSession.expires_at <= now))
    row = UserSession(user_id=user.id, token_hash=_hash(token), expires_at=now + timedelta(hours=hours))
    db.add(row)
    user.last_login_at = now
    db.commit()
    logger.info("Signed in", extra={"user_id": str(user.id)})
    return token, row, user


def user_for(db: Session, token: str) -> User:
    user = db.scalars(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .join(Organization, Organization.id == User.organization_id)
        .where(
            UserSession.token_hash == _hash(token), UserSession.expires_at > datetime.now(UTC),
            User.is_active.is_(True), Organization.is_active.is_(True),
        )
    ).first()
    if user is None:
        raise UnauthenticatedError("Please sign in.")
    return user


def logout(db: Session, token: str) -> None:
    db.execute(delete(UserSession).where(UserSession.token_hash == _hash(token)))
    db.commit()


def change_password(db: Session, user: User, token: str, current: str, new: str) -> None:
    throttle.check(user.email)
    if not verify_password(current, user.password_hash):
        throttle.failed(user.email)
        raise ForbiddenError("The current password is wrong.")
    user.password_hash = hash_password(new)
    db.execute(delete(UserSession).where(UserSession.user_id == user.id, UserSession.token_hash != _hash(token)))
    db.commit()


# --- managing users ------------------------------------------------------------------------


def _may_manage(actor: User, *roles: UserRole) -> None:
    """Admins manage sales representatives; only an owner manages admins and owners."""
    if actor.role is not UserRole.OWNER and any(r is not UserRole.MEMBER for r in roles):
        raise ForbiddenError("Only an owner can manage admins and owners.")


def create_user(db: Session, actor: User, body: UserCreate) -> User:
    _may_manage(actor, body.role)
    if db.scalar(select(User.id).where(User.email == body.email)):
        raise ConflictError("This e-mail address is already used.")
    user = User(
        organization_id=actor.organization_id, email=body.email, full_name=body.full_name, role=body.role,
        is_active=True, password_hash=hash_password(body.password.get_secret_value()),
    )
    db.add(user)
    db.commit()
    return user


def update_user(db: Session, actor: User, user_id: uuid.UUID, body: UserUpdate) -> User:
    # Lock all owners, so that two requests cannot remove the last two at once.
    owners = db.scalars(
        select(User)
        .where(User.organization_id == actor.organization_id, User.role == UserRole.OWNER, User.is_active.is_(True))
        .with_for_update()
    ).all()
    user = db.scalars(select(User).where(User.id == user_id, User.organization_id == actor.organization_id)).first()
    if user is None:
        raise NotFoundError("This user was not found.")
    _may_manage(actor, user.role, body.role or user.role)
    stays_owner = (body.role or user.role) is UserRole.OWNER and body.is_active is not False
    if user in owners and len(owners) == 1 and not stays_owner:
        raise ConflictError("The last owner cannot be removed.")
    if body.full_name is not None:
        user.full_name = body.full_name
    if body.role is not None:
        user.role = body.role
    if body.is_active is not None:
        user.is_active = body.is_active
    if body.password is not None:
        user.password_hash = hash_password(body.password.get_secret_value())
    if body.is_active is False or body.password is not None:
        db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    db.commit()
    return user


def list_users(db: Session, actor: User) -> list[User]:
    stmt = select(User).where(User.organization_id == actor.organization_id).order_by(func.lower(User.full_name))
    return list(db.scalars(stmt).all())
