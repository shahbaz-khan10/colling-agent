"""Create `.env` from `.env.example` with freshly generated secrets.

Usage:  python scripts/generate_env.py [--force]

Replaces SECRET_KEY and POSTGRES_PASSWORD with random values and rewrites
DATABASE_URL to match. Refuses to overwrite an existing `.env` unless
--force is given.
"""

from __future__ import annotations

import secrets
import string
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / ".env.example"
TARGET = ROOT / ".env"


def main() -> int:
    if TARGET.exists() and "--force" not in sys.argv:
        print(f"{TARGET} already exists. Re-run with --force to overwrite it.")
        return 1

    alphabet = string.ascii_letters + string.digits  # URL-safe without escaping
    password = "".join(secrets.choice(alphabet) for _ in range(32))
    secret_key = secrets.token_urlsafe(48)

    values: dict[str, str] = {}
    lines = EXAMPLE.read_text(encoding="utf-8").splitlines()
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value

    values["SECRET_KEY"] = secret_key
    values["POSTGRES_PASSWORD"] = password
    values["DATABASE_URL"] = (
        f"postgresql+psycopg://{values['POSTGRES_USER']}:{password}"
        f"@127.0.0.1:{values.get('POSTGRES_PORT', '5432')}/{values['POSTGRES_DB']}"
    )

    out = []
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key = line.partition("=")[0].strip()
            out.append(f"{key}={values[key]}")
        else:
            out.append(line)
    TARGET.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"Wrote {TARGET} with new SECRET_KEY and POSTGRES_PASSWORD.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
