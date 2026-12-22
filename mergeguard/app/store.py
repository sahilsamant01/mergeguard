"""The App's own SQLite store, data/app.sqlite (decision D-019).

Separate from the research database. Versioned with PRAGMA user_version: each file in
migrations/NNN_name.sql is applied with its version bump in one transaction, in order, without
gaps. A store newer than this code is refused rather than guessed at.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).with_name("migrations")
DEFAULT_PATH = Path("data/app.sqlite")
_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


def migrations() -> list[tuple[int, Path]]:
    found = sorted((int(m.group(1)), p) for p in MIGRATIONS_DIR.glob("*.sql") if (m := _NAME.match(p.name)))
    for expected, (number, path) in enumerate(found, start=1):
        if number != expected:
            raise RuntimeError(f"missing app migration {expected} (next file is {path.name})")
    return found


def latest_version() -> int:
    found = migrations()
    return found[-1][0] if found else 0


def open_store(path: str | Path = DEFAULT_PATH) -> sqlite3.Connection:
    """Open (creating or upgrading) the store. Autocommit mode: callers open their own transactions."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current > latest_version():
        conn.close()
        raise RuntimeError(f"app store is version {current}, newer than this code ({latest_version()})")
    for number, file in migrations():
        if number <= current:
            continue
        try:
            conn.executescript(f"BEGIN;\n{file.read_text()}\n;\nPRAGMA user_version = {number};\nCOMMIT;")
        except sqlite3.Error:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            conn.close()
            raise
    return conn
