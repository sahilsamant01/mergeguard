"""Send commits to the replay workflow in the fork, at most once each (pilot step 5b).

Usage:
    uv run python -m mergeguard.dispatcher status
    uv run python -m mergeguard.dispatcher plan --smoke 10            # dry run, no POST
    uv run python -m mergeguard.dispatcher send --smoke 10
    uv run python -m mergeguard.dispatcher send --batch-size 50 --max-batches 1
    uv run python -m mergeguard.dispatcher record --run-id ID --commits-json FILE

Setups (D-007): a setup is the fork commit holding the replay workflow and
scripts. Each commit is dispatched at most once PER SETUP, only the newest
setup in SETUPS is ever dispatched, and every run is checked to have used
that commit; anything else is flagged `setup_mismatch` and sending stops.

How "never twice" works (D-006/D-007 ledger, `replay_dispatches`):
1. Claim: in one transaction, insert a `pending` row per commit. The
   primary key makes a second claim of the same commit fail, before
   anything is sent.
2. POST one workflow dispatch, asking GitHub for the run ID.
3. Look up the run and check it used the setup's fork commit.
4. Record the outcome:
   - accepted, right commit: `dispatched` plus the run ID;
   - accepted, wrong commit: `setup_mismatch` plus the run ID;
   - rejected: `failed` (resent only with --retry-failed).
5. Later, `reconcile` (D-017 amendment A) turns `dispatched` into `cancelled`
   when GitHub cancelled the run before the commit's job succeeded and no
   result exists. A `cancelled` commit is needed again; nothing with a
   result is ever re-sent.

If the outcome is unknown (network error, no run ID returned, run lookup
failed), the rows stay `pending`, and every later `send` refuses to run until a human
has checked. That is at-most-once delivery: a run may need finding by
hand, but nothing is ever run twice silently.

The GitHub client stays GET-only (D-003). The single POST here can only
reach one hard-coded URL.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

from mergeguard import db
from mergeguard.github_client import GitHubClient, NoRedirectHandler, gh_token
from mergeguard.repos import REPOS, RICH, WORKFLOW_FILE, WORKFLOW_PATH, Repo, Setup

# rich's values, kept under their old names; other repos: mergeguard.repos.
UPSTREAM_REPO = RICH.full_name
FORK = RICH.fork
DISPATCH_URL = RICH.dispatch_url
MAX_JOBS_PER_RUN = 256  # GitHub's matrix limit
_SHA = re.compile(r"^[0-9a-f]{40}$")

Entry = tuple[str, int]  # (sha, pr_number); pr_number 0 = default-branch base commit
Post = Callable[[str, dict], tuple[int, dict | None]]
RunHead = Callable[[int], str]  # run ID -> fork commit the run used

SETUPS = RICH.setups


def current_setup() -> Setup:
    return RICH.current_setup()


class DispatchError(RuntimeError):
    """Dispatching stopped in a state a human should look at."""


# --- choosing what to send ---------------------------------------------------


def needed_commits(
    conn: sqlite3.Connection, repo_id: int, setup: Setup, retry_failed: bool = False, only_bases: bool = False
) -> list[Entry]:
    """Commits that need a replay under `setup`: PR heads and bases, minus claimed or tested ones.

    A commit in several PRs appears once, with its smallest PR number. A
    commit that is both a head and a base keeps its PR number, because
    run_commit.sh can use it to fetch through refs/pull/N/head.

    Order (D-017): a head is labelable only once its base has run, so
      1. bases, most "unlocks" first: how many already-run heads wait for this base
      2. heads whose base has run or is claimed, then the rest; each group by PR, then sha
    `only_bases` keeps step 1 only.
    """
    rows = conn.execute(
        """
        WITH heads AS (
            SELECT sha, MIN(pr_number) AS pr FROM pr_commits WHERE repo_id = :r GROUP BY sha
        ),
        bases AS (
            SELECT DISTINCT base_sha AS sha, 0 AS pr FROM pr_commits
            WHERE repo_id = :r AND base_sha NOT IN (SELECT sha FROM heads)
        )
        SELECT sha, pr FROM (SELECT * FROM heads UNION ALL SELECT * FROM bases)
        WHERE sha NOT IN (SELECT sha FROM test_runs WHERE repo_id = :r)
          AND sha NOT IN (
              SELECT sha FROM replay_dispatches
              WHERE repo_id = :r AND setup = :setup
                AND (state != 'failed' OR NOT :retry)
                AND state != 'cancelled'
          )
        ORDER BY sha
        """,
        {"r": repo_id, "setup": setup.name, "retry": int(retry_failed)},
    ).fetchall()
    ran = {sha for (sha,) in conn.execute(
        "SELECT DISTINCT sha FROM test_runs WHERE repo_id = ? AND attempt = 1 AND status = 'ok'", (repo_id,))}
    claimed = {sha for (sha,) in conn.execute(
        "SELECT sha FROM replay_dispatches WHERE repo_id = ? AND state IN ('pending', 'dispatched')", (repo_id,))}
    unlocks: dict[str, int] = {}
    base_of: dict[str, str] = {}
    for sha, base in conn.execute("SELECT DISTINCT sha, base_sha FROM pr_commits WHERE repo_id = ?", (repo_id,)):
        unlocks.setdefault(base, 0)
        if sha in ran and base not in ran:
            unlocks[base] += 1
        base_of.setdefault(sha, base)
    bases = sorted(((sha, pr) for sha, pr in rows if sha in unlocks), key=lambda e: (-unlocks[e[0]], e[0]))
    if only_bases:
        return bases
    heads = sorted(((sha, pr) for sha, pr in rows if sha not in unlocks),
                   key=lambda e: (base_of.get(e[0]) not in ran | claimed, e[1], e[0]))
    return bases + heads


def smoke_batch(
    conn: sqlite3.Connection, repo_id: int, needed: list[Entry], size: int = 10, dev_only: bool = False
) -> list[Entry]:
    """A hand-picked first batch that exercises the paths a green trial can't.

    It takes:
    - the newest unmerged PR with several commits (up to 3 commits, so at
      least one is intermediate);
    - the newest unmerged single-commit PRs;
    - each of those commits' bases.

    Unmerged PRs are the likeliest to fail tests or to fail to install.
    With `dev_only`, PRs in the frozen held-out split are never picked (D-011).
    """
    pr_of = dict(needed)
    chosen: dict[str, int] = {}

    def add(sha: str) -> None:
        if sha in pr_of and sha not in chosen and len(chosen) < size:
            chosen[sha] = pr_of[sha]

    prs = conn.execute(
        """
        SELECT p.number, COUNT(c.sha) AS n FROM pull_requests p
        JOIN pr_commits c ON c.repo_id = p.repo_id AND c.pr_number = p.number
        WHERE p.repo_id = ? AND p.merged = 0
          AND (? = 0 OR p.number IN (SELECT pr_number FROM eval_split WHERE repo_id = p.repo_id AND split = 'dev'))
        GROUP BY p.number ORDER BY (COUNT(c.sha) > 1) DESC, p.number DESC
        """,
        (repo_id, int(dev_only)),
    ).fetchall()
    took_multi = False
    for number, n_commits in prs:
        if n_commits > 1:
            if took_multi:
                continue
            took_multi = True
        for sha, base in conn.execute(
            "SELECT sha, base_sha FROM pr_commits WHERE repo_id = ? AND pr_number = ?"
            " ORDER BY position LIMIT 3",
            (repo_id, number),
        ):
            add(sha)
            add(base)
        if len(chosen) >= size:
            break
    return list(chosen.items())


# --- the ledger ----------------------------------------------------------------


def validate_entries(entries: list[Entry]) -> list[Entry]:
    if not entries:
        raise ValueError("nothing to dispatch")
    if len(entries) > MAX_JOBS_PER_RUN:
        raise ValueError(f"at most {MAX_JOBS_PER_RUN} commits per run")
    for sha, pr in entries:
        if not isinstance(sha, str) or not _SHA.match(sha):
            raise ValueError(f"invalid sha: {sha!r}")
        if isinstance(pr, bool) or not isinstance(pr, int) or pr < 0:
            raise ValueError(f"invalid PR number: {pr!r}")
    return list(entries)


def _claim(conn, repo_id, setup, entries, batch_id, now) -> None:
    """Mark every entry `pending` under `setup` in one transaction, or none of them."""
    with conn:
        for sha, pr in entries:
            retried = conn.execute(
                "UPDATE replay_dispatches SET state = 'pending', batch_id = ?, pr_number = ?,"
                " claimed_at = ?, updated_at = ?"
                " WHERE repo_id = ? AND sha = ? AND setup = ? AND state IN ('failed', 'cancelled')",
                (batch_id, pr, now, now, repo_id, sha, setup.name),
            ).rowcount
            if not retried:
                conn.execute(
                    "INSERT INTO replay_dispatches"
                    " (repo_id, sha, setup, pr_number, batch_id, state, gha_run_id, claimed_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, 'pending', NULL, ?, ?)",
                    (repo_id, sha, setup.name, pr, batch_id, now, now),
                )


_JOB = re.compile(r"^replay ([0-9a-f]{40})$")


def reconcile(conn, repo_id: int, setup: Setup, client: GitHubClient, repo: Repo, now: str) -> dict[str, int]:
    """dispatched -> cancelled, for commits whose run GitHub cancelled before their job succeeded.

    Per commit, all must hold: the run concluded 'cancelled'; its job for the commit did not
    conclude 'success' (a successful job may simply not be harvested yet); and the commit has
    no test_runs row at all. Anything else is left exactly as it was.
    """
    counts = {"runs checked": 0, "cancelled": 0, "left: job succeeded": 0, "left: run not cancelled": 0}
    rows = conn.execute(
        "SELECT d.gha_run_id, d.sha FROM replay_dispatches d WHERE d.repo_id = ? AND d.setup = ?"
        " AND d.state = 'dispatched'"
        " AND NOT EXISTS (SELECT 1 FROM test_runs t WHERE t.repo_id = d.repo_id AND t.sha = d.sha)",
        (repo_id, setup.name),
    ).fetchall()
    by_run: dict[int, list[str]] = {}
    for run_id, sha in rows:
        by_run.setdefault(run_id, []).append(sha)
    for run_id, shas in sorted(by_run.items()):
        counts["runs checked"] += 1
        run = client.get(f"/repos/{repo.fork}/actions/runs/{run_id}", cache=False).body
        if run.get("status") != "completed" or run.get("conclusion") != "cancelled":
            counts["left: run not cancelled"] += len(shas)
            continue
        jobs: dict[str, str | None] = {}
        for job in client.get_all(f"/repos/{repo.fork}/actions/runs/{run_id}/jobs",
                                  params={"per_page": 100, "filter": "latest"}, items_key="jobs"):
            m = _JOB.match(job.get("name", ""))
            if m:
                jobs[m.group(1)] = job.get("conclusion")
        with conn:
            for sha in shas:
                if jobs.get(sha) == "success":
                    counts["left: job succeeded"] += 1
                    continue
                conn.execute("INSERT INTO dispatch_cancellations VALUES (?, ?, ?, ?, ?, ?)",
                             (repo_id, sha, setup.name, run_id, jobs.get(sha), now))
                changed = conn.execute(
                    "UPDATE replay_dispatches SET state = 'cancelled', gha_run_id = NULL, updated_at = ?"
                    " WHERE repo_id = ? AND sha = ? AND setup = ? AND state = 'dispatched' AND gha_run_id = ?",
                    (now, repo_id, sha, setup.name, run_id)).rowcount
                if changed != 1:
                    raise DispatchError(f"ledger row for {sha} changed during reconcile")
                counts["cancelled"] += 1
    return counts


def _mark(conn, repo_id, setup, batch_id, state, run_id, now) -> None:
    with conn:
        conn.execute(
            "UPDATE replay_dispatches SET state = ?, gha_run_id = ?, updated_at = ?"
            " WHERE repo_id = ? AND setup = ? AND batch_id = ? AND state = 'pending'",
            (state, run_id, now, repo_id, setup.name, batch_id),
        )


def require_clean_ledger(conn: sqlite3.Connection, repo_id: int) -> None:
    """Refuse to send while any row needs a human: `pending` or `setup_mismatch`."""
    rows = conn.execute(
        "SELECT state, COUNT(*), MIN(sha) FROM replay_dispatches"
        " WHERE repo_id = ? AND state IN ('pending', 'setup_mismatch') GROUP BY state",
        (repo_id,),
    ).fetchall()
    if rows:
        detail = "; ".join(f"{n} {state} (e.g. {sha})" for state, n, sha in rows)
        raise DispatchError(
            f"ledger needs a human first: {detail}. pending = outcome unknown, check the fork's "
            "Actions runs; setup_mismatch = a run used the wrong fork commit, see D-007."
        )


def build_payload(setup: Setup, entries: list[Entry]) -> dict:
    commits = json.dumps([{"sha": s, "pr": p} for s, p in entries], separators=(",", ":"))
    return {"ref": setup.ref, "inputs": {"commits": commits}, "return_run_details": True}


def send(
    conn, repo_id: int, setup: Setup, run_head: RunHead, entries: list[Entry], post: Post,
    batch_id: str, now: str, repo: Repo = RICH,
) -> int:
    """Claim, POST, check the run's fork commit, record. Returns the GitHub Actions run ID."""
    if setup.commit is None:
        raise DispatchError(f"setup {setup.name} has no fork commit yet; deploy it and fill in SETUPS")
    entries = validate_entries(entries)
    _claim(conn, repo_id, setup, entries, batch_id, now)  # IntegrityError here = already claimed
    status, body = post(repo.dispatch_url, build_payload(setup, entries))  # an exception leaves rows pending
    if not 200 <= status < 300:
        _mark(conn, repo_id, setup, batch_id, "failed", None, now)
        message = (body or {}).get("message", "") if isinstance(body, dict) else ""
        raise DispatchError(f"GitHub rejected the dispatch: HTTP {status} {message}".strip())
    run_id = (body or {}).get("workflow_run_id") if isinstance(body, dict) else None
    if not isinstance(run_id, int) or isinstance(run_id, bool):
        raise DispatchError(
            f"GitHub accepted the dispatch (HTTP {status}) but returned no run id; "
            f"batch {batch_id} is left pending: find its run in the fork and record it."
        )
    head = run_head(run_id)  # an exception leaves rows pending: fail closed
    if head != setup.commit:
        _mark(conn, repo_id, setup, batch_id, "setup_mismatch", run_id, now)
        raise DispatchError(
            f"run {run_id} used fork commit {head}, not setup {setup.name} ({setup.commit}); "
            "its rows are marked setup_mismatch and sending is blocked."
        )
    _mark(conn, repo_id, setup, batch_id, "dispatched", run_id, now)
    return run_id


def record_existing_run(conn, repo_id, setup, entries, run_id, client, batch_id, now, repo: Repo = RICH) -> None:
    """Record commits dispatched outside this tool (the step-4 trial), after checking.

    The run must belong to the replay workflow and have run on the setup's
    fork commit, and every SHA must appear in one of its job names.
    """
    entries = validate_entries(entries)
    run = client.get(f"/repos/{repo.fork}/actions/runs/{run_id}")
    if run.status != 200 or run.body.get("path") != WORKFLOW_PATH:
        raise DispatchError(f"run {run_id} is not a {WORKFLOW_FILE} run in {repo.fork}")
    if run.body.get("head_sha") != setup.commit:
        raise DispatchError(f"run {run_id} did not run on setup {setup.name} ({setup.commit})")
    jobs = client.get(f"/repos/{repo.fork}/actions/runs/{run_id}/jobs", params={"per_page": 100}).body
    job_names = {j["name"] for j in jobs["jobs"]}
    missing = [sha for sha, _ in entries if f"replay {sha}" not in job_names]
    if missing:
        raise DispatchError(f"run {run_id} has no job for {missing}")
    with conn:
        conn.executemany(
            "INSERT INTO replay_dispatches"
            " (repo_id, sha, setup, pr_number, batch_id, state, gha_run_id, claimed_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'dispatched', ?, ?, ?)",
            [(repo_id, sha, setup.name, pr, batch_id, run_id, now, now) for sha, pr in entries],
        )


# --- the one POST --------------------------------------------------------------


def post_dispatch(url: str, payload: dict, token_provider: Callable[[], str] = gh_token) -> tuple[int, dict | None]:
    """POST a workflow dispatch. Refuses every URL except a known repo's dispatch URL."""
    if url not in {r.dispatch_url for r in REPOS.values()}:
        raise ValueError(f"refusing to POST to {url!r}")
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token_provider()}",
            "Content-Type": "application/json",
            "User-Agent": "mergeguard-research",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    opener = urllib.request.build_opener(NoRedirectHandler)  # never carry the token elsewhere
    try:
        with opener.open(request, timeout=30) as resp:
            return resp.status, _json_or_none(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, _json_or_none(err.read())


def _json_or_none(raw: bytes) -> dict | None:
    try:
        return json.loads(raw) if raw else None
    except json.JSONDecodeError:
        return None


# --- command line ----------------------------------------------------------------


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _batch_id(label: str) -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + f"-{label}"


def _repo_id(conn, repo: Repo) -> int:
    row = conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (repo.full_name,)).fetchone()
    if not row:
        raise DispatchError(f"{repo.full_name} is not in the database; run the PR lister first")
    return row[0]


def require_frozen_split(conn, repo_id: int, repo: Repo) -> None:
    """D-011: for a repo listed after D-010, nothing is replayed before every PR is in the frozen split."""
    if not repo.split_before_replay:
        return
    missing = conn.execute(
        "SELECT COUNT(*) FROM pull_requests p WHERE p.repo_id = ? AND NOT EXISTS"
        " (SELECT 1 FROM eval_split s WHERE s.repo_id = p.repo_id AND s.pr_number = p.number)",
        (repo_id,),
    ).fetchone()[0]
    total = conn.execute("SELECT COUNT(*) FROM eval_split WHERE repo_id = ?", (repo_id,)).fetchone()[0]
    if total == 0 or missing:
        raise DispatchError(
            f"{repo.full_name}: the PR split is not frozen ({missing} PR(s) not in it, {total} in it); "
            "freeze it first: python -m mergeguard.labeller --repo " + repo.full_name + " --freeze-only"
        )


def _print_status(conn, repo_id, repo: Repo = RICH) -> None:
    setup = repo.current_setup()
    counts = conn.execute(
        "SELECT setup, state, COUNT(*) FROM replay_dispatches WHERE repo_id = ?"
        " GROUP BY setup, state ORDER BY setup, state",
        (repo_id,),
    ).fetchall()
    runs = conn.execute(
        "SELECT setup, gha_run_id, batch_id, state, COUNT(*) FROM replay_dispatches WHERE repo_id = ?"
        " AND gha_run_id IS NOT NULL GROUP BY setup, gha_run_id, batch_id, state ORDER BY MIN(claimed_at)",
        (repo_id,),
    ).fetchall()
    print(f"current setup: {setup.name} ({setup.commit or 'NOT DEPLOYED'}) {setup.note}")
    print("ledger:        " + (", ".join(f"{s}/{st}={n}" for s, st, n in counts) or "empty"))
    print(f"still needed under {setup.name}: {len(needed_commits(conn, repo_id, setup))}")
    print(f"bases still needed under {setup.name}: {len(needed_commits(conn, repo_id, setup, only_bases=True))}")
    for s, run_id, batch, state, n in runs:
        print(f"  {s} run {run_id}  batch {batch}  {state}  {n} commit(s)")


def _from_setup(conn, repo_id, old: str, setup: Setup, repo: Repo = RICH) -> list[Entry]:
    """Commits dispatched under an older setup and not yet claimed under `setup`."""
    if old == setup.name or old not in {s.name for s in repo.setups}:
        raise DispatchError(f"--from-setup must name an older setup, not {old!r}")
    return [(sha, pr) for sha, pr in conn.execute(
        "SELECT sha, pr_number FROM replay_dispatches WHERE repo_id = ? AND setup = ?"
        " AND sha NOT IN (SELECT sha FROM replay_dispatches WHERE repo_id = ? AND setup = ?)"
        " ORDER BY claimed_at, sha",
        (repo_id, old, repo_id, setup.name),
    )]


def _run_head(client: GitHubClient, repo: Repo = RICH) -> RunHead:
    def head(run_id: int) -> str:
        run = client.get(f"/repos/{repo.fork}/actions/runs/{run_id}", cache_missing=False).body
        if run.get("path") != WORKFLOW_PATH:
            raise DispatchError(f"run {run_id} is not a {WORKFLOW_FILE} run")
        return run["head_sha"]
    return head


def _main() -> None:
    parser = argparse.ArgumentParser(prog="python -m mergeguard.dispatcher")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("reconcile", help="mark commits of cancelled runs that never finished as needed again")
    for name in ("plan", "send"):
        p = sub.add_parser(name)
        group = p.add_mutually_exclusive_group(required=True)
        group.add_argument("--smoke", type=int, metavar="N", help="hand-picked first batch of N")
        group.add_argument("--batch-size", type=int, metavar="N")
        group.add_argument("--from-setup", metavar="sN", help="re-run what an older setup ran (D-007)")
        p.add_argument("--max-batches", type=int, default=1)
        p.add_argument("--retry-failed", action="store_true")
        p.add_argument("--only-bases", action="store_true", help="send only base commits, most unlocking first (D-017)")
    rec = sub.add_parser("record")
    rec.add_argument("--run-id", type=int, required=True)
    rec.add_argument("--commits-json", type=Path, required=True)
    parser.add_argument("--db", default=str(db.DEFAULT_PATH))
    parser.add_argument("--repo", default=RICH.full_name, choices=sorted(REPOS))
    args = parser.parse_args()

    repo = REPOS[args.repo]
    conn = db.init_db(args.db)
    repo_id = _repo_id(conn, repo)
    setup = repo.current_setup()

    if args.command == "status":
        _print_status(conn, repo_id, repo)
    elif args.command == "reconcile":
        for k, v in reconcile(conn, repo_id, setup, GitHubClient(), repo, _now()).items():
            print(f"{k}: {v}")
        _print_status(conn, repo_id, repo)
    elif args.command == "record":
        entries = [(c["sha"], c["pr"]) for c in json.loads(args.commits_json.read_text())]
        record_existing_run(conn, repo_id, setup, entries, args.run_id, GitHubClient(), "manual", _now(), repo)
        print(f"recorded {len(entries)} commit(s) as dispatched in run {args.run_id}")
        _print_status(conn, repo_id, repo)
    else:
        require_frozen_split(conn, repo_id, repo)
        require_clean_ledger(conn, repo_id)
        run_head = _run_head(GitHubClient(), repo)
        one_shot = bool(args.smoke or args.from_setup)
        for i in range(1 if one_shot else args.max_batches):
            needed = needed_commits(conn, repo_id, setup, retry_failed=args.retry_failed, only_bases=args.only_bases)
            if args.from_setup:
                entries = _from_setup(conn, repo_id, args.from_setup, setup, repo)
                label = f"redo-{args.from_setup}"
            elif args.smoke:
                entries = smoke_batch(conn, repo_id, needed, args.smoke, dev_only=repo.split_before_replay)
                label = "smoke"
            else:
                entries, label = needed[: args.batch_size], "batch"
            if not entries:
                print("nothing left to dispatch")
                break
            print(f"batch {i + 1} under {setup.name}: {len(entries)} commit(s)")
            for sha, pr in entries:
                print(f"  {sha}  {'base' if pr == 0 else f'PR #{pr}'}")
            if args.command == "plan":
                break
            batch_id = _batch_id(f"{setup.name}-{label}")
            run_id = send(conn, repo_id, setup, run_head, entries, post_dispatch, batch_id, _now(), repo)
            print(f"  -> dispatched as run {run_id}: https://github.com/{repo.fork}/actions/runs/{run_id}")
        _print_status(conn, repo_id, repo)
    conn.close()


if __name__ == "__main__":
    _main()
