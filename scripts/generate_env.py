"""Create `.env` with freshly generated secrets.

Usage:  python scripts/generate_env.py [--production] [--output PATH] [--force]

Development (default): copies `.env.example`, replaces SECRET_KEY and POSTGRES_PASSWORD
and rewrites DATABASE_URL to match.

--production (Phase 12): copies `.env.production.example` and also generates
TELEPHONY_API_KEY and ASTERISK_ARI_PASSWORD. Fill in the values marked REQUIRED afterwards.

Refuses to overwrite an existing file unless --force is given.
"""

from __future__ import annotations

import os
import secrets
import string
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _password(length: int = 32) -> str:
    alphabet = string.ascii_letters + string.digits  # URL-safe without escaping
    return "".join(secrets.choice(alphabet) for _ in range(length))


def main(argv: list[str]) -> int:
    production = "--production" in argv
    target = ROOT / ".env"
    if "--output" in argv:
        target = Path(argv[argv.index("--output") + 1]).resolve()
    example = ROOT / (".env.production.example" if production else ".env.example")
    if target.exists() and "--force" not in argv:
        print(f"{target} already exists. Re-run with --force to overwrite it.")
        return 1

    lines = example.read_text(encoding="utf-8").splitlines()
    values: dict[str, str] = {}
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value

    password = _password()
    values["SECRET_KEY"] = secrets.token_urlsafe(48)
    values["POSTGRES_PASSWORD"] = password
    generated = ["SECRET_KEY", "POSTGRES_PASSWORD"]
    if production:
        values["TELEPHONY_API_KEY"] = secrets.token_urlsafe(32)
        values["ASTERISK_ARI_PASSWORD"] = _password()
        generated += ["TELEPHONY_API_KEY", "ASTERISK_ARI_PASSWORD"]
    else:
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
    target.write_text("\n".join(out) + "\n", encoding="utf-8")
    if os.name == "posix":
        target.chmod(0o600)  # only the owner may read the secrets
    print(f"Wrote {target} with new {', '.join(generated)}.")
    if production:
        print("Now fill in DOMAIN, LETSENCRYPT_EMAIL, IMAGE_REGISTRY and the other REQUIRED values.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
