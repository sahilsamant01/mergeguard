"""Create and open the MergeGuard research database.

Usage:
    uv run python -m mergeguard.db init [--path data/mergeguard.sqlite]

The schema is documented in docs/DATA.md and decisions D-002 and D-006:
- schema.sql creates version 1 (the baseline);
- migrations/NNN_name.sql upgrade it one version at a time.

Every database, new or old, reaches the latest version along the same
path. Each migration is applied together with its version bump in one
transaction, so a database is never left half-upgraded. A database newer
than this code is refused rather than guessed at.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
from pathlib import Path

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
MIGRATIONS_DIR = Path(__file__).with_name("migrations")
DEFAULT_PATH = Path("data/mergeguard.sqlite")

_MIGRATION_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")
# Migration files must not manage transactions themselves: the runner does,
# so that the schema change and the version bump commit together.
_TRANSACTION_CONTROL = re.compile(
    r"^\s*(BEGIN|COMMIT|END|ROLLBACK|SAVEPOINT|RELEASE)\b", re.IGNORECASE | re.MULTILINE
)


def migrations(directory: Path | None = None) -> list[tuple[int, Path]]:
    """Return [(version, file)] in order, numbered 2, 3, 4, ... without gaps."""
    directory = MIGRATIONS_DIR if directory is None else directory
    found = sorted(
        (int(m.group(1)), p)
        for p in directory.glob("*.sql")
        if (m := _MIGRATION_NAME.match(p.name))
    )
    expected = 2
    for number, path in found:
        if number != expected:
            raise RuntimeError(f"missing migration {expected} (next file is {path.name})")
        expected += 1
    return found


def latest_version(directory: Path | None = None) -> int:
    found = migrations(directory)
    return found[-1][0] if found else 1


SCHEMA_VERSION = latest_version()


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


def _run_script(conn: sqlite3.Connection, script: str) -> None:
    """Run a script that is one transaction; undo it completely on any error."""
    try:
        conn.executescript(script)
    except sqlite3.Error:
        conn.rollback()
        conn.close()
        raise


# A migration that rebuilds a table other tables reference (SQLite cannot
# ALTER a CHECK) starts with this line. It then runs as SQLite's documented
# procedure: foreign keys OFF (only possible outside a transaction), the
# rebuild, PRAGMA foreign_key_check, and only then the version bump and COMMIT.
_REBUILD = re.compile(r"^-- mergeguard: rebuild$", re.MULTILINE)


def _run_rebuild(conn: sqlite3.Connection, number: int, body: str) -> None:
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.executescript(f"BEGIN;\n{body}\n;\n")
        broken = conn.execute("PRAGMA foreign_key_check").fetchall()
        if broken:
            raise sqlite3.IntegrityError(f"migration {number} breaks {len(broken)} foreign key reference(s)")
        conn.execute(f"UPDATE schema_version SET version = {number}")
        conn.execute("COMMIT")
    except sqlite3.Error:
        conn.rollback()
        conn.close()
        raise
    conn.execute("PRAGMA foreign_keys = ON")


def init_db(path: str | Path) -> sqlite3.Connection:
    """Create or upgrade the database to the latest version; return a connection.

    Safe to call repeatedly: a database already at the latest version is
    left untouched.
    """
    # Validate every migration file before touching the database.
    pending = migrations(MIGRATIONS_DIR)
    bodies = {}
    for number, file in pending:
        body = file.read_text(encoding="utf-8")
        if _TRANSACTION_CONTROL.search(body):
            raise RuntimeError(f"{file.name} must not contain transaction statements")
        bodies[number] = body
    latest = pending[-1][0] if pending else 1

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    version = _current_version(conn)
    if version is None:
        _run_script(conn, SCHEMA_FILE.read_text(encoding="utf-8"))  # creates version 1
        version = 1
    if version > latest:
        conn.close()
        raise RuntimeError(
            f"{path} has schema version {version}, this code only knows up to "
            f"{latest}. Update the code or restore an older backup."
        )
    for number in range(version + 1, latest + 1):
        if _REBUILD.search(bodies[number]):
            _run_rebuild(conn, number, bodies[number])
            continue
        _run_script(
            conn,
            f"BEGIN;\n{bodies[number]}\n;\n"
            f"UPDATE schema_version SET version = {number};\nCOMMIT;\n",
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
