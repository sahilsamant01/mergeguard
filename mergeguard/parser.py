"""Validate harvested replay results strictly, then load them into SQLite (pilot step 7, D-009).

Usage:
    uv run python -m mergeguard.parser

Input: data/raw/artifacts/<run_id>/<sha>/ as extracted by the harvester.
These files were written on a runner that ran PR code (THREAT T4, T7), so:
- every field of meta.json and every results line is checked for exact
  keys, types and ranges, and must agree with the dispatch ledger
  (sha, PR, run, setup commit);
- the files present must agree with the statuses, and the rerun list must
  equal attempt 1's failures exactly;
- any problem rejects the WHOLE commit: nothing partial is loaded;
- each commit loads in one transaction, through parameterised SQL only,
  and an already-loaded commit is skipped, never updated.

Failure reasons (D-012): pytest's short summary (`FAILED <nodeid> - <message>`)
in pytest-attempt<N>.log says when a failure was a pytest-timeout or a
Hypothesis flakiness report. Those go to `result_reasons`; a failure with no
matching summary line gets no reason, so it still counts as a real failure.
The log is untrusted text too: it only ever REMOVES a label, it is matched
against node IDs already validated, and at most 500 characters are kept.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from mergeguard import db
from mergeguard.repos import REPOS, RICH, Repo, Setup
from mergeguard.github_client import GitHubClient
from mergeguard.harvester import DEFAULT_ROOT, EXPECTED_FILES

REQUESTED_PYTHON = RICH.python  # rich's; per repo: Repo.python (stored as major.minor)
ROOTDIR = RICH.rootdir  # rich's; per repo: Repo.rootdir
INSTALLERS = frozenset({"uv", "poetry", "pip", "none"})  # pip: sympy (D-011)
MAX_LINES = 100_000
MAX_NODEID = 4096
OUTCOMES = frozenset({"passed", "failed", "error", "skipped"})
STATUSES = frozenset({"ok", "install_error", "collect_error", "timeout"})
META_KEYS = frozenset({
    "sha", "pr_number", "fetch_ok", "installer", "lock_stale", "setup_sha", "attempt1", "attempt2",
    "python", "os", "uv_version", "poetry_version", "gha_run_id",
})
ATTEMPT_KEYS = frozenset({"status", "exit_code", "wall_seconds", "scope"})
LINE_KEYS = frozenset({"nodeid", "outcome", "duration_s"})
_SHA = re.compile(r"^[0-9a-f]{40}$")
_OS = re.compile(r"^[a-z0-9]{1,20}$")

HasIni = Callable[[str], bool]  # sha -> does tests/pytest.ini exist at that commit?


class Rejected(ValueError):
    """The commit's files break a rule; nothing of it is loaded."""


@dataclass
class Attempt:
    number: int
    status: str
    scope: str
    wall_seconds: float | None
    results: list[tuple[str, str, float]]  # (nodeid, outcome, duration_s)
    reasons: dict[str, tuple[str, str]] = field(default_factory=dict)  # nodeid -> (kind, summary line)
    log_found: bool = False
    unmatched: int = 0  # failures with no summary line in the log


@dataclass
class Commit:
    sha: str
    installer: str
    lock_stale: bool
    fetch_ok: bool
    python: str  # major.minor
    os: str
    attempts: list[Attempt]


# --- strict JSON ------------------------------------------------------------------------


def _no_constants(name: str) -> Any:
    raise Rejected(f"non-finite number {name} in JSON")


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict:
    out = {}
    for key, value in pairs:
        if key in out:
            raise Rejected(f"duplicate JSON key {key!r}")
        out[key] = value
    return out


def _loads(text: str) -> Any:
    try:
        return json.loads(text, parse_constant=_no_constants, object_pairs_hook=_no_duplicate_keys)
    except json.JSONDecodeError as err:
        raise Rejected(f"invalid JSON: {err.msg}") from err


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_finite_nonneg(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _short_text(v: Any) -> bool:
    return v is None or (isinstance(v, str) and len(v) <= 200 and v.isprintable())


# --- meta.json ----------------------------------------------------------------------------


def _attempt_meta(value: Any, scope: str, label: str) -> dict:
    if not isinstance(value, dict) or set(value) != ATTEMPT_KEYS:
        raise Rejected(f"{label} must have exactly {sorted(ATTEMPT_KEYS)}")
    if value["status"] not in STATUSES:
        raise Rejected(f"{label} has unknown status {value['status']!r}")
    if value["scope"] != scope:
        raise Rejected(f"{label} scope must be {scope!r}")
    if value["exit_code"] is not None and not _is_int(value["exit_code"]):
        raise Rejected(f"{label} exit_code is not an integer")
    if value["wall_seconds"] is not None and not _is_finite_nonneg(value["wall_seconds"]):
        raise Rejected(f"{label} wall_seconds is not a finite number >= 0")
    return value


def _python_re(repo: Repo) -> re.Pattern:
    return re.compile(rf"^{re.escape(repo.python)}\.[0-9]{{1,3}}$")


def read_meta(folder: Path, run_id: int, ledger_pr: int, setup: Setup, repo: Repo = RICH) -> dict:
    m = _loads((folder / "meta.json").read_text(encoding="utf-8"))
    if not isinstance(m, dict) or set(m) != META_KEYS:
        raise Rejected("meta.json keys differ from the expected set")
    if m["sha"] != folder.name:
        raise Rejected("meta sha does not match its folder")
    if not _is_int(m["pr_number"]) or m["pr_number"] != ledger_pr:
        raise Rejected("meta pr_number does not match the ledger")
    if not _is_int(m["gha_run_id"]) or m["gha_run_id"] != run_id:
        raise Rejected("meta gha_run_id does not match the run")
    if m["setup_sha"] != setup.commit:
        raise Rejected(f"produced by fork commit {m['setup_sha']!r}, not setup {setup.name}")
    if not isinstance(m["fetch_ok"], bool) or not isinstance(m["lock_stale"], bool):
        raise Rejected("fetch_ok and lock_stale must be booleans")
    if m["installer"] not in INSTALLERS:
        raise Rejected(f"unknown installer {m['installer']!r}")
    if not isinstance(m["os"], str) or not _OS.match(m["os"]):
        raise Rejected("os is not a plain identifier")
    if not (_short_text(m["uv_version"]) and _short_text(m["poetry_version"])):
        raise Rejected("tool versions must be short printable text")
    a1 = _attempt_meta(m["attempt1"], "full", "attempt1")
    if m["attempt2"] is not None:
        a2 = _attempt_meta(m["attempt2"], "rerun_failed", "attempt2")
        if a2["status"] == "install_error":
            raise Rejected("attempt2 cannot be an install error")
    if m["python"] is None:
        if a1["status"] != "install_error":
            raise Rejected("python missing although the install succeeded")
    elif not isinstance(m["python"], str) or not _python_re(repo).match(m["python"]):
        raise Rejected(f"python {m['python']!r} is not {repo.python}.x")
    return m


# --- results lines --------------------------------------------------------------------------


def _check_nodeid(nodeid: Any) -> str:
    if not isinstance(nodeid, str) or not 1 <= len(nodeid) <= MAX_NODEID or not nodeid.isprintable():
        raise Rejected("nodeid must be 1-4096 printable characters")
    if "::" not in nodeid:
        raise Rejected("nodeid has no '::'")
    file_part = nodeid.split("::", 1)[0]
    if file_part.startswith("/") or "\\" in file_part or ".." in file_part.split("/"):
        raise Rejected("nodeid file part is not a plain relative path")
    return nodeid


def read_results(path: Path) -> list[tuple[str, str, float]]:
    text = path.read_text(encoding="utf-8")
    if text and not text.endswith("\n"):
        raise Rejected(f"{path.name} does not end with a newline")
    lines = text.split("\n")[:-1] if text else []
    if len(lines) > MAX_LINES:
        raise Rejected(f"{path.name} has more than {MAX_LINES} lines")
    results, seen = [], set()
    for number, raw in enumerate(lines, 1):
        row = _loads(raw) if raw else None
        if not isinstance(row, dict) or set(row) != LINE_KEYS:
            raise Rejected(f"{path.name} line {number} must be an object with exactly {sorted(LINE_KEYS)}")
        nodeid = _check_nodeid(row["nodeid"])
        if row["outcome"] not in OUTCOMES:
            raise Rejected(f"{path.name} line {number} has unknown outcome")
        if not _is_finite_nonneg(row["duration_s"]):
            raise Rejected(f"{path.name} line {number} duration is not a finite number >= 0")
        if nodeid in seen:
            raise Rejected(f"{path.name} has a duplicate nodeid")
        seen.add(nodeid)
        results.append((nodeid, row["outcome"], float(row["duration_s"])))
    return results


# --- failure reasons (D-012) ------------------------------------------------------------------

_TIMEOUT = re.compile(r"^Failed: Timeout \(>[0-9]+(\.[0-9]+)?s\) from pytest-timeout\.?$")
MAX_REASON_LINE = 500


def classify_reason(message: str) -> str | None:
    """'timeout' or 'hypothesis_flaky' when pytest's message says so; otherwise None (a real failure)."""
    if _TIMEOUT.match(message):
        return "timeout"
    if "FlakyFailure" in message or message.startswith(("Flaky:", "hypothesis.errors.Flaky")):
        return "hypothesis_flaky"
    return None


def _summary_nodeid(rest: str, failed: set[str]) -> tuple[str | None, str]:
    """Split `<nodeid> - <message>` where nodeid is one we know failed (node IDs may contain ' - ')."""
    if rest in failed:
        return rest, ""
    best = None
    for nodeid in failed:
        if rest.startswith(nodeid + " - ") and (best is None or len(nodeid) > len(best)):
            best = nodeid
    return (best, rest[len(best) + 3:]) if best else (None, "")


def read_reasons(log_text: str, failed: set[str], rootdir: str = ".") -> tuple[dict[str, tuple[str, str]], int]:
    """Reasons for failures, from the short summary; and how many failures had no summary line.

    The summary prints node IDs from where pytest was started, so with a rootdir
    other than "." (rich: tests) they carry a "<rootdir>/" prefix; both forms match.
    A test gets a reason only if every summary line naming it gives the same reason
    (a teardown ERROR line beside a timeout FAILED line keeps it a real failure).
    """
    printed = {n: n for n in failed}
    if rootdir != ".":
        printed.update({f"{rootdir}/{n}": n for n in failed})
    kinds: dict[str, list[str | None]] = {}
    lines: dict[str, str] = {}
    for line in log_text.splitlines():
        for prefix in ("FAILED ", "ERROR "):
            if line.startswith(prefix):
                shown, message = _summary_nodeid(line[len(prefix):], set(printed))
                nodeid = printed.get(shown) if shown is not None else None
                if nodeid is not None:
                    kinds.setdefault(nodeid, []).append(classify_reason(message))
                    lines.setdefault(nodeid, line)
                break
    reasons = {}
    for nodeid, found in kinds.items():
        if found[0] is not None and all(k == found[0] for k in found):
            text = "".join(ch if ch.isprintable() else "?" for ch in lines[nodeid])
            reasons[nodeid] = (found[0], text[:MAX_REASON_LINE])
    return reasons, len(failed - kinds.keys())


def _attach_reasons(folder: Path, attempt: Attempt, rootdir: str) -> None:
    log = folder / f"pytest-attempt{attempt.number}.log"
    failed = {n for n, outcome, _ in attempt.results if outcome in ("failed", "error")}
    attempt.log_found = log.is_file()
    if attempt.log_found:
        attempt.reasons, attempt.unmatched = read_reasons(
            log.read_text(encoding="utf-8", errors="replace"), failed, rootdir)
    else:
        attempt.reasons, attempt.unmatched = {}, len(failed)


def _insert_reasons(conn: sqlite3.Connection, run_id: int, attempt: Attempt) -> None:
    conn.executemany(
        "INSERT INTO result_reasons (run_id, nodeid, kind, source_line) VALUES (?, ?, ?, ?)",
        [(run_id, n, kind, line) for n, (kind, line) in sorted(attempt.reasons.items())],
    )
    conn.execute("INSERT INTO reason_scans (run_id, log_found, unmatched) VALUES (?, ?, ?)",
                 (run_id, int(attempt.log_found), attempt.unmatched))


# --- one commit -------------------------------------------------------------------------------


def read_commit(folder: Path, run_id: int, ledger_pr: int, setup: Setup, repo: Repo = RICH) -> Commit:
    present = {p.name for p in folder.iterdir()}
    if not present <= EXPECTED_FILES or "meta.json" not in present:
        raise Rejected(f"unexpected or missing files: {sorted(present ^ (present & EXPECTED_FILES)) or 'meta.json'}")
    m = read_meta(folder, run_id, ledger_pr, setup, repo)
    a1, a2 = m["attempt1"], m["attempt2"]

    def results_if(name: str) -> list | None:
        return read_results(folder / name) if name in present else None

    r1 = results_if("results-attempt1.jsonl")
    r2 = results_if("results-attempt2.jsonl")
    if a1["status"] == "install_error":
        if present & {"results-attempt1.jsonl", "results-attempt2.jsonl", "failed-attempt1.txt"} or a2:
            raise Rejected("install_error but test results are present")
    elif a1["status"] == "ok":
        if r1 is None:
            raise Rejected("attempt1 ok but results-attempt1.jsonl is missing")
        if "failed-attempt1.txt" not in present:
            raise Rejected("attempt1 ok but failed-attempt1.txt is missing")
        listed = (folder / "failed-attempt1.txt").read_text(encoding="utf-8").splitlines()
        failed = {n for n, outcome, _ in r1 if outcome in ("failed", "error")}
        if len(listed) != len(set(listed)) or set(listed) != failed:
            raise Rejected("failed-attempt1.txt is not exactly attempt 1's failures")
        if bool(failed) != (a2 is not None):
            raise Rejected("a rerun must happen exactly when attempt 1 had failures")
        if r2 is not None and not {n for n, _, _ in r2} <= failed:
            raise Rejected("attempt 2 ran tests that did not fail in attempt 1")
    else:  # collect_error or timeout: nothing was rerun
        if a2 is not None or "failed-attempt1.txt" in present:
            raise Rejected(f"attempt1 {a1['status']} but a rerun is recorded")
    if a2 is not None and a2["status"] == "ok" and r2 is None:
        raise Rejected("attempt2 ok but results-attempt2.jsonl is missing")
    if a2 is None and r2 is not None:
        raise Rejected("results-attempt2.jsonl present without attempt2")

    attempts = [Attempt(1, a1["status"], "full", a1["wall_seconds"], r1 or [])]
    if a2 is not None:
        attempts.append(Attempt(2, a2["status"], "rerun_failed", a2["wall_seconds"], r2 or []))
    for a in attempts:
        if a.status == "ok":
            _attach_reasons(folder, a, repo.rootdir)
    python = repo.python if m["python"] is None else m["python"].rsplit(".", 1)[0]
    return Commit(folder.name, m["installer"], m["lock_stale"], m["fetch_ok"], python, m["os"], attempts)


def _insert_results(conn: sqlite3.Connection, run_id: int, results: list[tuple[str, str, float]]) -> None:
    conn.executemany(
        "INSERT INTO test_results (run_id, nodeid, outcome, duration_s) VALUES (?, ?, ?, ?)",
        [(run_id, n, o, d) for n, o, d in results],
    )


def load_commit(conn, repo_id: int, setup: Setup, commit: Commit, gha_run_id: int, now: str, repo: Repo = RICH) -> None:
    """All attempts of one commit and their results, in one transaction."""
    with conn:
        for a in commit.attempts:
            cur = conn.execute(
                "INSERT INTO test_runs (repo_id, sha, python, os, attempt, scope, status, wall_seconds,"
                " gha_run_id, collected_at, setup, installer, lock_stale, rootdir)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (repo_id, commit.sha, commit.python, commit.os, a.number, a.scope, a.status, a.wall_seconds,
                 gha_run_id, now, setup.name, commit.installer, int(commit.lock_stale), repo.rootdir),
            )
            _insert_results(conn, cur.lastrowid, a.results)
            if a.status == "ok":
                _insert_reasons(conn, cur.lastrowid, a)


# --- all commits ------------------------------------------------------------------------------


@dataclass
class Summary:
    loaded: int = 0
    skipped: int = 0
    rejected: dict[str, str] = field(default_factory=dict)
    harness_failures: list[str] = field(default_factory=list)
    not_harvested: list[str] = field(default_factory=list)


def parse_all(conn, repo_id: int, setup: Setup, root: Path, has_ini: HasIni, now: str, repo: Repo = RICH) -> Summary:
    ledger = conn.execute(
        "SELECT sha, gha_run_id, pr_number FROM replay_dispatches"
        " WHERE repo_id = ? AND setup = ? AND state = 'dispatched' ORDER BY gha_run_id, sha",
        (repo_id, setup.name),
    ).fetchall()
    summary = Summary()
    known = {(run_id, sha) for sha, run_id, _ in ledger}
    for run_id in sorted({r for _, r, _ in ledger}):
        run_dir = root / str(run_id)
        if run_dir.is_dir():
            for d in sorted(run_dir.iterdir()):
                if d.is_dir() and not d.name.startswith(".") and (run_id, d.name) not in known:
                    summary.rejected[d.name] = f"folder in run {run_id} is not in the ledger"

    for sha, run_id, pr in ledger:
        folder = root / str(run_id) / sha
        if not _SHA.match(sha) or not folder.is_dir():
            summary.not_harvested.append(sha)
            continue
        if conn.execute(
            "SELECT 1 FROM test_runs WHERE repo_id = ? AND sha = ? AND setup = ?", (repo_id, sha, setup.name)
        ).fetchone():
            summary.skipped += 1
            continue
        try:
            commit = read_commit(folder, run_id, pr, setup, repo)
            if not commit.fetch_ok:
                summary.harness_failures.append(sha)
                continue
            if not has_ini(sha):
                raise Rejected(f"{repo.rootdir_marker[0]} does not set the pytest rootdir at this commit,"
                               " so the node ID root is unknown")
        except (Rejected, UnicodeDecodeError, OSError) as err:
            summary.rejected[sha] = f"{type(err).__name__}: {err}"
            continue
        load_commit(conn, repo_id, setup, commit, run_id, now, repo)
        summary.loaded += 1
    summary.not_harvested.sort()
    return summary


@dataclass
class BackfillSummary:
    runs: int = 0
    logs_missing: int = 0
    reasons: Counter = field(default_factory=Counter)
    unmatched: int = 0


def backfill_reasons(conn, repo_id: int, root: Path) -> BackfillSummary:
    """Read failure reasons for runs loaded before D-012 (no reason_scans row yet). Idempotent."""
    out = BackfillSummary()
    runs = conn.execute(
        "SELECT r.run_id, r.sha, r.gha_run_id, r.attempt, r.rootdir FROM test_runs r"
        " WHERE r.repo_id = ? AND r.status = 'ok'"
        " AND NOT EXISTS (SELECT 1 FROM reason_scans s WHERE s.run_id = r.run_id) ORDER BY r.run_id",
        (repo_id,),
    ).fetchall()
    for run_id, sha, gha_run_id, number, rootdir in runs:
        results = conn.execute(
            "SELECT nodeid, outcome, duration_s FROM test_results WHERE run_id = ?", (run_id,)
        ).fetchall()
        attempt = Attempt(number, "ok", "", None, results)
        folder = root / str(gha_run_id) / sha
        if not _SHA.match(sha) or gha_run_id is None:
            folder = root / "missing"
        _attach_reasons(folder, attempt, rootdir or ".")
        with conn:
            _insert_reasons(conn, run_id, attempt)
        out.runs += 1
        out.logs_missing += not attempt.log_found
        out.unmatched += attempt.unmatched
        out.reasons.update(kind for kind, _ in attempt.reasons.values())
    return out


def github_has_ini(client: GitHubClient, repo: Repo = RICH) -> HasIni:
    """Does the commit have the file (and text) that makes `repo.rootdir` pytest's rootdir?"""
    path, needle = repo.rootdir_marker

    def has(sha: str) -> bool:
        resp = client.get(f"/repos/{repo.full_name}/contents/{path}", params={"ref": sha})
        if resp.status != 200:
            return False
        if needle is None:
            return True
        body = resp.body if isinstance(resp.body, dict) else {}
        if body.get("encoding") != "base64" or not isinstance(body.get("content"), str):
            return False
        return needle in base64.b64decode(body["content"]).decode("utf-8", "replace")

    return has


# --- command line -------------------------------------------------------------------------------


def _main() -> None:
    p = argparse.ArgumentParser(prog="python -m mergeguard.parser")
    p.add_argument("--db", default=str(db.DEFAULT_PATH))
    p.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    p.add_argument("--repo", default=RICH.full_name, choices=sorted(REPOS))
    args = p.parse_args()
    repo = REPOS[args.repo]
    conn = db.init_db(args.db)
    setup = repo.current_setup()
    repo_id = conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (repo.full_name,)).fetchone()[0]
    s = parse_all(conn, repo_id, setup, args.root, github_has_ini(GitHubClient(), repo),
                  datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), repo)
    print(f"setup {setup.name}: loaded {s.loaded}, skipped {s.skipped}, rejected {len(s.rejected)}, "
          f"harness failures {len(s.harness_failures)}, not harvested {len(s.not_harvested)}")
    for sha, reason in s.rejected.items():
        print(f"  rejected {sha}: {reason}")
    for sha in s.harness_failures:
        print(f"  harness failure (fetch) {sha}")
    b = backfill_reasons(conn, repo_id, args.root)
    print(f"failure reasons for earlier runs (D-012): {b.runs} runs read, {b.logs_missing} without a log, "
          f"reasons {dict(b.reasons) or 'none'}, failures with no summary line {b.unmatched}")
    for label, q in (
        ("test_runs by attempt/status", "SELECT attempt, status, COUNT(*) FROM test_runs GROUP BY 1, 2"),
        ("test_results by outcome", "SELECT outcome, COUNT(*) FROM test_results GROUP BY 1"),
    ):
        print(f"{label}: " + ", ".join("/".join(map(str, r)) for r in conn.execute(q)))
    conn.close()


if __name__ == "__main__":
    _main()
