"""Create the first user (there is no public sign-up):

    python -m app.auth.cli --email you@example.com --name "Your Name" --company "Your Company"

Asks for the password. Run it again for the same e-mail address to set a new password."""

from __future__ import annotations

import argparse
import getpass
import re
import sys

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import delete, select

from app.auth.passwords import MIN_LENGTH, hash_password
from app.auth.schemas import Email, Name
from app.database.session import get_sessionmaker
from app.models import Organization, User, UserRole, UserSession


def save_owner(email: str, name: str, company: str, password: str) -> str:
    email, name = TypeAdapter(Email).validate_python(email), TypeAdapter(Name).validate_python(name)
    if len(password) < MIN_LENGTH:
        raise ValueError(f"The password needs at least {MIN_LENGTH} characters.")
    with get_sessionmaker()() as db:
        user = db.scalars(select(User).where(User.email == email)).first()
        if user is not None:
            user.password_hash, user.is_active = hash_password(password), True
            db.execute(delete(UserSession).where(UserSession.user_id == user.id))
            db.commit()
            return "The password was changed."
        slug = re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-")[:100]
        if not slug:
            raise ValueError("The company name needs letters or digits.")
        organization = db.scalars(select(Organization).where(Organization.slug == slug)).first()
        if organization is None:
            organization = Organization(name=company.strip()[:200], slug=slug, is_active=True)
            db.add(organization)
            db.flush()
        db.add(User(
            organization_id=organization.id, email=email, full_name=name, role=UserRole.OWNER, is_active=True,
            password_hash=hash_password(password),
        ))
        db.commit()
        return f"Created the owner account of {organization.name}."


def main() -> int:
    parser = argparse.ArgumentParser(description="Create the first user, or set a new password.")
    for option in ("--email", "--name", "--company"):
        parser.add_argument(option, required=True)
    args = parser.parse_args()
    password = getpass.getpass(f"Password (at least {MIN_LENGTH} characters, not shown): ")
    if password != getpass.getpass("Repeat the password: "):
        print("The passwords are different.", file=sys.stderr)
        return 1
    try:
        print(save_owner(args.email, args.name, args.company, password))
    except (ValueError, ValidationError) as exc:
        print(exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
