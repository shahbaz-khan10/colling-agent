"""Apply database migrations at container start (Phase 12): `python -m app.database.migrate`.

Migrations only add; nothing here deletes data. When the database is NEWER than this code
(after a rollback to an earlier image), `alembic upgrade head` would stop the container
with "Can't locate revision". Instead the migrations are skipped with a warning: the
earlier code runs on the newer, compatible schema. Every migration must therefore keep
the previous release working (add columns and tables; remove them one release later)."""

from __future__ import annotations

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, pool

from app.core.config import get_settings

_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def unknown_revisions(config: Config, url: str) -> set[str]:
    """Revisions recorded in the database that this code does not have."""
    known = {rev.revision for rev in ScriptDirectory.from_config(config).walk_revisions()}
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            current = set(MigrationContext.configure(conn).get_current_heads())
    finally:
        engine.dispose()
    return current - known


def main() -> int:
    config = Config(str(_INI))
    config.set_main_option("script_location", str(_INI.parent / "alembic"))
    url = get_settings().database_url.get_secret_value()
    newer = unknown_revisions(config, url)
    if newer:
        print(
            f"WARNING: the database has migration {', '.join(sorted(newer))}, which this version does not "
            "know (a rollback). Migrations skipped; the schema is left as it is.",
            flush=True,
        )
        return 0
    command.upgrade(config, "head")
    return 0


if __name__ == "__main__":
    sys.exit(main())
