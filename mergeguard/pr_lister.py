"""List recent closed PRs, their commits and changed files into SQLite (D-004).

Usage:
    uv run python -m mergeguard.pr_lister --repo Textualize/rich --limit 100

Reads GitHub only through the cached GitHubClient, so a second run makes
no network calls. Runs no code from any PR.

For every kept PR, all API data is gathered first and then written in a
single transaction, so a PR is stored completely or not at all. PRs whose
data would be incomplete (API caps, missing compare) are skipped and
counted by reason, never truncated.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mergeguard import db
from mergeguard.github_client import GitHubClient, urllib_fetch

# rich renamed its default branch from master to main in 2026; PRs from
# before the rename target `master`.
TARGET_BRANCHES = frozenset({"main", "master"})
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_PR_COMMITS = 250  # GitHub's cap on /pulls/{n}/commits
MAX_COMPARE_FILES = 300  # GitHub's cap on files in /compare
STATUS_MAP = {
    "added": "added",
    "modified": "modified",
    "changed": "modified",  # e.g. file mode change
    "removed": "deleted",
    "renamed": "renamed",
    "copied": "added",
    # "unchanged" is deliberately absent: such entries are skipped
}


class SkipPR(Exception):
    """This PR's data would be incomplete; the reason becomes a counter key."""


@dataclass
class Summary:
    prs_seen: int = 0
    prs_kept: int = 0
    commits: int = 0
    merged: int = 0
    skipped: Counter = field(default_factory=Counter)
    commits_per_pr: list[int] = field(default_factory=list)
    files_per_commit: list[int] = field(default_factory=list)
    bases: set[str] = field(default_factory=set)


# --- pure rules (no I/O) -----------------------------------------------------


def bases_for_commits(commits: list[dict]) -> list[tuple[dict, str]]:
    """Pair each PR commit with the default-branch commit it builds on.

    The base starts as the parent of the PR's first commit. When the author
    merges the default branch into the PR, that merge commit's second parent
    is newer default-branch code, so the base moves there for that commit
    and every later one.
    """
    base = commits[0]["parents"][0]["sha"]
    paired = []
    for c in commits:
        if len(c["parents"]) > 1:
            base = c["parents"][1]["sha"]
        paired.append((c, base))
    return paired


def capped_commit_time(commit: dict, pr_closed_at: str | None) -> str:
    """Committer date, never later than the PR's close time (leakage guard).

    Commit dates come from the author's machine and can be wrong or faked;
    a date after the PR closed cannot be when the commit was pushed.
    """
    committed = _parse(commit["commit"]["committer"]["date"])
    if pr_closed_at:
        committed = min(committed, _parse(pr_closed_at))
    return committed.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


# --- gathering (reads GitHub through the cached client) ----------------------


def iter_target_prs(client, repo: str, summary: Summary, page_size: int = 100, window=None):
    """Yield closed PRs newest-first, de-duplicated, that target a default branch.

    With window = (first_day, last_day) as YYYY-MM-DD, only PRs created on
    those days (UTC) are yielded; listing stops at the first older PR, since
    the list is sorted by creation time, newest first.
    """
    seen: set[int] = set()
    page = 1
    while True:
        params: dict[str, Any] = {
            "state": "closed",
            "sort": "created",
            "direction": "desc",
            "per_page": page_size,
        }
        if page > 1:  # page 1 without the param keeps the existing cache entry
            params["page"] = page
        batch = client.get(f"/repos/{repo}/pulls", params=params).body
        for p in batch:
            if p["number"] in seen:  # lists can shift between page fetches
                continue
            seen.add(p["number"])
            summary.prs_seen += 1
            if window is not None:
                day = p["created_at"][:10]
                if day > window[1]:
                    summary.skipped["after_window"] += 1
                    continue
                if day < window[0]:
                    return
            if p["base"]["ref"] not in TARGET_BRANCHES:
                summary.skipped["other_target_branch"] += 1
                continue
            yield p
        if len(batch) < page_size:
            return
        page += 1


def gather_pr(client, repo: str, pr: dict) -> list[dict]:
    """Return one row-dict per PR commit (with its files), or raise SkipPR."""
    commits = client.get_all(f"/repos/{repo}/pulls/{pr['number']}/commits", params={"per_page": 100})
    if not commits:
        raise SkipPR("no_commits")
    if len(commits) >= MAX_PR_COMMITS:
        raise SkipPR("too_many_commits")

    rows = []
    for position, (c, base_guess) in enumerate(bases_for_commits(commits), start=1):
        resp = client.get(f"/repos/{repo}/compare/{base_guess}...{c['sha']}")
        if resp.status == 404:
            raise SkipPR("compare_not_found")
        file_list = resp.body["files"]
        if len(file_list) >= MAX_COMPARE_FILES:
            raise SkipPR("too_many_files")
        rows.append(
            {
                "sha": c["sha"],
                "position": position,
                "committed_at": capped_commit_time(c, pr["closed_at"]),
                # GitHub's own merge-base for the three-dot compare
                "base_sha": resp.body["merge_base_commit"]["sha"],
                "files": [
                    (f["filename"], STATUS_MAP[f["status"]], f.get("additions", 0), f.get("deletions", 0))
                    for f in file_list
                    if f["status"] in STATUS_MAP
                ],
            }
        )
    return rows


# --- writing -----------------------------------------------------------------


def ensure_repo(conn: sqlite3.Connection, full_name: str, default_branch: str) -> int:
    with conn:
        conn.execute(
            "INSERT INTO repos (full_name, default_branch) VALUES (?, ?)"
            " ON CONFLICT (full_name) DO NOTHING",
            (full_name, default_branch),
        )
    return conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (full_name,)).fetchone()[0]


def write_pr(conn: sqlite3.Connection, repo_id: int, pr: dict, rows: list[dict]) -> None:
    """Store one PR and all its commits/files in a single transaction."""
    with conn:  # commits on success, rolls back on any exception
        conn.execute(
            "INSERT INTO pull_requests"
            " (repo_id, number, state, merged, created_at, closed_at, author_association)"
            " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (
                repo_id,
                pr["number"],
                pr["state"],
                int(pr["merged_at"] is not None),
                pr["created_at"],
                pr["closed_at"],
                pr.get("author_association"),
            ),
        )
        for r in rows:
            conn.execute(
                "INSERT INTO pr_commits"
                " (repo_id, pr_number, sha, position, committed_at, base_sha)"
                " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (repo_id, pr["number"], r["sha"], r["position"], r["committed_at"], r["base_sha"]),
            )
            conn.executemany(
                "INSERT INTO changed_files"
                " (repo_id, base_sha, sha, path, change_type, additions, deletions)"
                " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                [(repo_id, r["base_sha"], r["sha"], *f) for f in r["files"]],
            )


# --- orchestration -----------------------------------------------------------


def _window(created_from: str | None, created_to: str | None) -> tuple[str, str] | None:
    if created_from is None and created_to is None:
        return None
    if not (created_from and created_to and _DAY.match(created_from) and _DAY.match(created_to)):
        raise ValueError("a window needs both created_from and created_to as YYYY-MM-DD")
    return created_from, created_to


def collect(
    client, conn: sqlite3.Connection, repo: str, limit: int | None, page_size: int = 100,
    created_from: str | None = None, created_to: str | None = None,
) -> Summary:
    window = _window(created_from, created_to)
    summary = Summary()
    default_branch = client.get(f"/repos/{repo}").body["default_branch"]
    repo_id = ensure_repo(conn, repo, default_branch)
    for pr in iter_target_prs(client, repo, summary, page_size=page_size, window=window):
        try:
            rows = gather_pr(client, repo, pr)
        except SkipPR as skip:
            summary.skipped[str(skip)] += 1
        else:
            write_pr(conn, repo_id, pr, rows)
            summary.prs_kept += 1
            summary.commits += len(rows)
            summary.merged += pr["merged_at"] is not None
            summary.commits_per_pr.append(len(rows))
            summary.files_per_commit += [len(r["files"]) for r in rows]
            summary.bases.update(r["base_sha"] for r in rows)
        uncounted = ("other_target_branch", "after_window")
        if limit is not None and summary.prs_kept + sum(
            v for k, v in summary.skipped.items() if k not in uncounted
        ) >= limit:
            break
    return summary


def _main() -> None:
    parser = argparse.ArgumentParser(prog="python -m mergeguard.pr_lister")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--limit", type=int, default=None, help="at most N PRs targeting the default branch")
    parser.add_argument("--created-from", metavar="YYYY-MM-DD", help="window start (with --created-to)")
    parser.add_argument("--created-to", metavar="YYYY-MM-DD", help="window end, inclusive")
    parser.add_argument("--db", default=str(db.DEFAULT_PATH))
    args = parser.parse_args()

    network_calls = 0

    def counting_fetch(url, headers):
        nonlocal network_calls
        network_calls += 1
        return urllib_fetch(url, headers)

    conn = db.init_db(args.db)
    if args.limit is None and args.created_from is None:
        parser.error("give --limit, or a --created-from/--created-to window")
    s = collect(GitHubClient(fetch=counting_fetch), conn, args.repo, args.limit,
                created_from=args.created_from, created_to=args.created_to)
    print(f"repo:               {args.repo}")
    print(f"PRs seen:           {s.prs_seen}")
    print(f"PRs kept:           {s.prs_kept}  (merged {s.merged}, not merged {s.prs_kept - s.merged})")
    print(f"PRs skipped:        {dict(s.skipped) or 'none'}")
    if s.prs_kept:
        print(
            f"PR commits:         {s.commits}  (per PR: median {statistics.median(s.commits_per_pr)},"
            f" max {max(s.commits_per_pr)})"
        )
        print(
            f"files per commit:   median {statistics.median(s.files_per_commit)},"
            f" max {max(s.files_per_commit)}"
        )
        print(f"distinct bases:     {len(s.bases)}  (each needs its own base test run)")
    print(f"network calls made: {network_calls}  (everything else came from the cache)")
    conn.close()


if __name__ == "__main__":
    _main()
