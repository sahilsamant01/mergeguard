"""The App's analysis of one pull request head (build step 6c, decision D-019).

    analyze(github, conn, repo, pr_number, head_sha) -> Decision

What it reads from GitHub, as the App installation, and nothing else:
    /pulls/{n}                 the PR's current head (before and after listing files)
    /pulls/{n}/files           changed files against the merge base, with line counts
    /git/trees/{head}          every path at the head, with blob shas and sizes
    /git/blobs/{sha}           only .py blobs not parsed before, each checked against its sha

Every .py file is parsed with ast only (imports.parse_imports / reads_tree): nothing from the pull
request is imported, installed or run. The cache keeps the parsed imports per blob sha, never the
source. Then the frozen S1 (D-015) picks test files, and the frozen risk score (D-018) is attached
as a label only: it never changes the selection.

Mode:
    select  run these test files
    full    run the full suite, with the reason (S1's own fallbacks, or any doubt below)
    stale   the PR has a newer head; a newer job will answer for it

Any doubt runs the full suite: 3,000 changed files (GitHub's listing cap), a truncated tree, more
first-time files than the rate budget allows, a file whose content does not match its sha, an
unknown file status, any GitHub error or malformed answer, and any error of our own.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from mergeguard.app.github_app import AppAPIError
from mergeguard.evaluate import Changed, Context, classify
from mergeguard.imports import Graph, parse_imports, reads_tree
from mergeguard.pr_lister import STATUS_MAP
from mergeguard.risk import Risk, score
from mergeguard.selector import s1

MAX_PR_FILES = 3000  # GitHub lists at most 3,000 files of a pull request
PAGE = 100
MAX_NEW_BLOBS = 2000  # rate budget for files never parsed before (5,000 requests an hour per installation)
MAX_BLOB_BYTES = 1_000_000  # the parser's own cap: larger files are unparseable without downloading them
SYMLINK = "120000"


class Reader(Protocol):
    def get(self, path: str) -> Any: ...


@dataclass(frozen=True)
class Decision:
    head_sha: str
    mode: str  # select | full | stale
    files: tuple[str, ...]
    reason: str
    risk: Risk | None = None
    test_files: int = 0
    blobs_fetched: int = 0


class _Full(Exception):
    """Stop and run the full suite, for this reason."""


class _Stale(Exception):
    pass


def git_blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _head(github: Reader, repo: str, pr: int) -> str:
    return github.get(f"/repos/{repo}/pulls/{pr}")["head"]["sha"]


def _changed(github: Reader, repo: str, pr: int) -> tuple[Changed, ...]:
    entries: list[dict] = []
    for page in range(1, MAX_PR_FILES // PAGE + 1):
        items = github.get(f"/repos/{repo}/pulls/{pr}/files?per_page={PAGE}&page={page}")
        entries += items
        if len(items) < PAGE:
            break
    if len(entries) >= MAX_PR_FILES:
        raise _Full("too many changed files to list")
    out = []
    for e in entries:
        status = e["status"]
        if status == "unchanged":
            continue
        if status not in STATUS_MAP:
            raise _Full("unknown file status from GitHub")
        out.append(Changed(str(e["filename"]), STATUS_MAP[status], int(e["additions"]), int(e["deletions"])))
    return tuple(sorted(out, key=lambda c: c.path))


def _cached(conn: sqlite3.Connection, shas: set[str]) -> dict[str, tuple[list | None, bool]]:
    out: dict[str, tuple[list | None, bool]] = {}
    for sha, imports, reads in conn.execute("SELECT blob_sha, imports, reads_tree FROM blob_parse"):
        if sha in shas:
            out[sha] = (None if imports is None else json.loads(imports), bool(reads))
    return out


def _fetch(github: Reader, conn: sqlite3.Connection, repo: str, sha: str, now: str) -> tuple[list | None, bool]:
    blob = github.get(f"/repos/{repo}/git/blobs/{sha}")
    if blob["encoding"] != "base64":
        raise ValueError("unexpected blob encoding")
    data = base64.b64decode(blob["content"])
    if git_blob_sha(data) != sha:
        raise _Full("GitHub returned a file that does not match its hash")
    statements = parse_imports(data)
    reads = reads_tree(data)
    stored = None if statements is None else json.dumps([[lvl, mod, list(names)] for lvl, mod, names in statements])
    conn.execute("INSERT OR IGNORE INTO blob_parse VALUES (?, ?, ?, ?)", (sha, stored, int(reads), now))
    return (None if stored is None else json.loads(stored), reads)


def _read(github: Reader, conn: sqlite3.Connection, repo: str, pr: int, head_sha: str, max_new_blobs: int,
          now: str) -> tuple[Context, int]:
    if _head(github, repo, pr) != head_sha:
        raise _Stale()
    changed = _changed(github, repo, pr)
    if _head(github, repo, pr) != head_sha:
        raise _Stale()
    tree = github.get(f"/repos/{repo}/git/trees/{head_sha}?recursive=1")
    if tree["truncated"]:
        raise _Full("file tree too large to list")
    blobs = [e for e in tree["tree"] if e["type"] == "blob"]
    py = {e["path"]: e for e in blobs if e["path"].endswith(".py")}
    wanted = {e["sha"] for e in py.values() if e["mode"] != SYMLINK and int(e["size"]) <= MAX_BLOB_BYTES}
    parsed = _cached(conn, wanted)
    missing = sorted(wanted - set(parsed))
    if len(missing) > max_new_blobs:
        raise _Full("too many files to scan for the first time")
    for sha in missing:
        parsed[sha] = _fetch(github, conn, repo, sha, now)
    files: dict[str, list | None] = {}
    readers = set()
    for path, e in py.items():
        imports, reads = parsed.get(e["sha"], (None, False))  # symlink or oversized: unparseable
        files[path] = None if imports is None else [(lvl, mod, tuple(names)) for lvl, mod, names in imports]
        if reads:
            readers.add(path)
    test_files = frozenset(p for p in (e["path"] for e in blobs) if classify(p) == "test")
    return Context(changed, test_files, Graph(files, frozenset(readers))), len(missing)


def analyze(github: Reader, conn: sqlite3.Connection, repo: str, pr_number: int, head_sha: str,
            max_new_blobs: int = MAX_NEW_BLOBS, now: str | None = None) -> Decision:
    now = now or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        # No transaction around this: `conn` is in autocommit mode, so each parsed file is saved by its own
        # short write. The store is never locked during a download (the webhook receiver writes to it too,
        # D-021), and what was parsed is kept even when the analysis stops early.
        ctx, fetched = _read(github, conn, repo, pr_number, head_sha, max_new_blobs, now)
    except _Stale:
        return Decision(head_sha, "stale", (), "the pull request has a newer head")
    except _Full as e:
        return Decision(head_sha, "full", (), str(e))
    except (AppAPIError, KeyError, TypeError, ValueError, binascii.Error):
        return Decision(head_sha, "full", (), "could not read the pull request from GitHub")
    except Exception as e:  # noqa: BLE001  never skip tests because of our own bug
        return Decision(head_sha, "full", (), f"MergeGuard error ({type(e).__name__})")
    try:
        selection = s1()(ctx)
        risk = score(ctx)
    except Exception as e:  # noqa: BLE001
        return Decision(head_sha, "full", (), f"MergeGuard error ({type(e).__name__})")
    common = dict(risk=risk, test_files=len(ctx.test_files), blobs_fetched=fetched)
    if selection.files is None:
        return Decision(head_sha, "full", (), selection.reason, **common)
    return Decision(head_sha, "select", tuple(sorted(selection.files)), selection.reason, **common)
