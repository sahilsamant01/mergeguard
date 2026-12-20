"""Create and open the MergeGuard research database.

Usage:
    uv run python -m mergeguard.db init [--path data/mergeguard.sqlite]

The schema lives in schema.sql next to this file and is documented in
docs/DATA.md. This module only applies it once and checks the version on
every later open, so code never runs against a database shape it does not
expect.
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1
SCHEMA_FILE = Path(__file__).with_name("schema.sql")
DEFAULT_PATH = Path("data/mergeguard.sqlite")


def connect(path: str | Path) -> sqlite3.Connection:
    """Open a connection with foreign keys enforced.

    SQLite turns foreign-key checks OFF by default, per connection, so
    every connection must switch them on.
    """
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _current_version(conn: sqlite3.Connection) -> int | None:
    """Return the stored schema version, or None for a brand-new file."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
    ).fetchone()
    if not exists:
        return None
    row = conn.execute("SELECT version FROM schema_version").fetchone()
    return row[0] if row else None


def init_db(path: str | Path) -> sqlite3.Connection:
    """Create the schema if missing, verify its version, return a connection.

    Safe to call repeatedly: an existing database at the right version is
    left untouched.
    """
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    version = _current_version(conn)
    if version is None:
        try:
            conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
        except sqlite3.Error:
            # The script is one transaction; undo any half-applied schema.
            conn.rollback()
            conn.close()
            raise
    elif version != SCHEMA_VERSION:
        conn.close()
        raise RuntimeError(
            f"{path} has schema version {version}, this code expects "
            f"{SCHEMA_VERSION}. Migrate or rebuild the database."
        )
    return conn


def _main() -> None:
    parser = argparse.ArgumentParser(prog="python -m mergeguard.db")
    parser.add_argument("command", choices=["init"])
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args()

    conn = init_db(args.path)
    print(f"database:       {args.path}")
    print(f"sqlite version: {sqlite3.sqlite_version}")
    print(f"schema version: {_current_version(conn)}")
    for kind in ("table", "view"):
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = ? AND name NOT LIKE 'sqlite_%'"
            " ORDER BY name",
            (kind,),
        ).fetchall()
        print(f"{kind}s:".ljust(16), ", ".join(r[0] for r in rows))
    conn.close()


if __name__ == "__main__":
    _main()
