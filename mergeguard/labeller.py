"""Labels, a frozen held-out split, and the pilot report (pilot step 8, decision D-010).

Usage:
    uv run python -m mergeguard.labeller            # freeze the split if needed, write the report

A PR-induced failure (the `pr_induced_failure` view) is a test that failed
or errored at a PR commit, failed again on the rerun, and passed or did not
exist at the PR's base. Three counting units are reported side by side:
    case    (commit, test)   one failing test at one commit
    commit                   would CI have gone red?   <- primary unit
    PR                       one change, however many commits
A commit is counted once even when it belongs to several PRs (D-012). Its
split is dev if any dev PR contains it, so held-out only ever scores commits
no dev PR has: the frozen eval_split table itself is unchanged.

Failures that pytest's own summary calls a timeout or Hypothesis flakiness
are not labels (D-012, view `indeterminate_failure`); the report counts them.

The split is by PR, by creation time, frozen before any selector exists:
the database refuses to change it (migration 005). Anything that touches
changed files, which a selector would learn from, is computed on `dev`
only, so the held-out set stays unseen.
"""

from __future__ import annotations

import argparse
import math
import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from mergeguard import db
from mergeguard.repos import REPOS, RICH

REPOS_DEFAULT = RICH.full_name

HELDOUT_FRACTION = 0.3
SLOW_SUITE_S = 60  # below this, selection saves too little to be the headline
TARGET_FAILURES = 300  # about what a 95% lower bound of 99% recall needs (rule of three)
REPORT_DIR = Path("docs/reports")


class SplitError(RuntimeError):
    """The data and the frozen split disagree; a human decides, nothing is reassigned."""


# --- the frozen split ------------------------------------------------------------------------


def freeze_split(conn, repo_id: int, now: str, heldout_fraction: float = HELDOUT_FRACTION) -> dict[int, str]:
    """Assign every PR of the repo to dev or heldout, once. Later calls return the frozen split."""
    existing = dict(conn.execute(
        "SELECT pr_number, split FROM eval_split WHERE repo_id = ? ORDER BY pr_number", (repo_id,)
    ))
    if existing:
        return existing
    prs = [n for (n,) in conn.execute(
        "SELECT number FROM pull_requests WHERE repo_id = ? ORDER BY created_at, number", (repo_id,)
    )]
    n_heldout = math.ceil(len(prs) * heldout_fraction)
    split = {n: ("heldout" if i >= len(prs) - n_heldout else "dev") for i, n in enumerate(prs)}
    with conn:
        conn.executemany(
            "INSERT INTO eval_split (repo_id, pr_number, split, frozen_at) VALUES (?, ?, ?, ?)",
            [(repo_id, n, s, now) for n, s in split.items()],
        )
    return dict(sorted(split.items()))


# --- labels -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    sha: str
    nodeid: str
    kind: str  # 'regression' (passed at base in some PR) or 'new test' (absent at base)
    split: str  # the commit's split (commit_split)
    prs: frozenset[int]  # the PRs of this split the commit belongs to


def commit_split(prs: set[int] | frozenset[int], split: dict[int, str]) -> str:
    """dev if any dev PR contains the commit: held-out must never score what dev has seen."""
    return "dev" if any(split[p] == "dev" for p in prs) else "heldout"


@dataclass
class Labels:
    split: dict[int, str]
    coverage: dict[str, int]
    labelable_commits: dict[str, frozenset[int]]  # labelable sha -> every PR containing it
    cases: list[Case]
    flaky: int
    indeterminate: dict[tuple[str, str], int]  # (commit split, kind) -> distinct (commit, test) cases
    indeterminate_commits: dict[str, int]  # commit split -> commits whose only would-be labels were dropped
    scans: dict[str, int]  # runs read, logs missing, failures with no summary line, runs not read
    dev_cases_in_changed_files: tuple[int, int]  # (in a changed file, all dev cases)
    pytest_seconds: list[float]
    installers: dict[str, int]
    lock_stale: int

    def _prs_in(self, prs: frozenset[int], split: str) -> set[int]:
        """The PRs a commit counts for: those of the commit's own split."""
        own = commit_split(prs, self.split)
        return {p for p in prs if self.split[p] == own} if split in ("all", own) else set()

    def units(self, split: str) -> dict[str, int]:
        cases = [c for c in self.cases if split in ("all", c.split)]
        return {
            "cases": len({(c.sha, c.nodeid) for c in cases}),
            "commits": len({c.sha for c in cases}),
            "prs": len({p for c in cases for p in c.prs}),
        }

    def labelable(self, split: str) -> dict[str, int]:
        prs = {sha: self._prs_in(p, split) for sha, p in self.labelable_commits.items()}
        prs = {sha: p for sha, p in prs.items() if p}
        return {"commits": len(prs), "prs": len(set().union(*prs.values()))}


def compute(conn, repo_id: int) -> Labels:
    split = dict(conn.execute("SELECT pr_number, split FROM eval_split WHERE repo_id = ?", (repo_id,)))
    missing = [n for (n,) in conn.execute(
        "SELECT number FROM pull_requests WHERE repo_id = ? ORDER BY number", (repo_id,)
    ) if n not in split]
    if not split or missing:
        raise SplitError(f"PRs not in the frozen split: {missing[:10]}{' ...' if len(missing) > 10 else ''}")

    coverage: Counter[str] = Counter()
    labelable: dict[str, set[int]] = {}
    for pr, sha, head, base in conn.execute(
        """
        SELECT c.pr_number, c.sha,
               (SELECT status FROM test_runs WHERE repo_id = c.repo_id AND sha = c.sha AND attempt = 1),
               (SELECT status FROM test_runs WHERE repo_id = c.repo_id AND sha = c.base_sha AND attempt = 1)
        FROM pr_commits c WHERE c.repo_id = ?
        """,
        (repo_id,),
    ):
        if head == "ok" and base == "ok":
            coverage["labelable"] += 1
            labelable.setdefault(sha, set()).add(pr)
        elif head != "ok":
            coverage[f"head {head or 'not run'}"] += 1
        else:
            coverage[f"base {base or 'not run'}"] += 1

    # One case per (commit, test), whatever number of PRs the commit is in (D-012).
    by_case: dict[tuple[str, str], tuple[set[int], bool]] = {}
    for pr, sha, nodeid, at_base in conn.execute(
        """
        SELECT DISTINCT f.pr_number, f.sha, f.nodeid,
               (SELECT b.outcome FROM test_runs rb JOIN test_results b ON b.run_id = rb.run_id
                WHERE rb.repo_id = f.repo_id AND rb.sha = f.base_sha AND rb.attempt = 1
                  AND b.nodeid = f.nodeid)
        FROM pr_induced_failure f WHERE f.repo_id = ?
        """,
        (repo_id,),
    ):
        prs, regression = by_case.setdefault((sha, nodeid), (set(), False))
        prs.add(pr)
        by_case[(sha, nodeid)] = (prs, regression or at_base is not None)
    member: dict[str, set[int]] = {}
    for pr, sha in conn.execute("SELECT pr_number, sha FROM pr_commits WHERE repo_id = ?", (repo_id,)):
        member.setdefault(sha, set()).add(pr)
    cases = []
    for (sha, nodeid), (_, regression) in sorted(by_case.items()):
        own = commit_split(member[sha], split)
        cases.append(Case(sha, nodeid, "regression" if regression else "new test", own,
                          frozenset(p for p in member[sha] if split[p] == own)))

    # Dev only: is the failing test's file among the commit's changed files?
    in_changed = 0
    dev_cases = [c for c in cases if c.split == "dev"]
    for c in dev_cases:
        hit = conn.execute(
            """
            SELECT 1 FROM pr_commits pc
            JOIN test_runs r ON r.repo_id = pc.repo_id AND r.sha = pc.sha AND r.attempt = 1
            JOIN changed_files cf ON cf.repo_id = pc.repo_id AND cf.base_sha = pc.base_sha AND cf.sha = pc.sha
            WHERE pc.repo_id = ? AND pc.sha = ?
              AND cf.path = CASE r.rootdir WHEN '.' THEN '' ELSE r.rootdir || '/' END
                            || substr(?, 1, instr(?, '::') - 1)
            """,
            (repo_id, c.sha, c.nodeid, c.nodeid),
        ).fetchone()
        in_changed += hit is not None

    flaky = conn.execute(
        "SELECT COUNT(*) FROM (SELECT DISTINCT sha, nodeid FROM flaky_observation WHERE repo_id = ?)", (repo_id,)
    ).fetchone()[0]
    seconds = [s for (s,) in conn.execute(
        "SELECT wall_seconds FROM test_runs WHERE repo_id = ? AND attempt = 1 AND status = 'ok'"
        " AND wall_seconds IS NOT NULL",
        (repo_id,),
    )]
    installers = dict(conn.execute(
        "SELECT installer, COUNT(*) FROM test_runs WHERE repo_id = ? AND attempt = 1 GROUP BY 1", (repo_id,)
    ))
    stale = conn.execute(
        "SELECT COUNT(*) FROM test_runs WHERE repo_id = ? AND attempt = 1 AND lock_stale = 1", (repo_id,)
    ).fetchone()[0]
    labelled = {c.sha for c in cases}
    indeterminate: Counter[tuple[str, str]] = Counter()
    only_dropped: Counter[str] = Counter()
    seen_cases = set()
    for sha, nodeid, kind in conn.execute(
        "SELECT DISTINCT sha, nodeid, kind FROM indeterminate_failure WHERE repo_id = ?", (repo_id,)
    ):
        if (sha, nodeid) not in seen_cases:
            seen_cases.add((sha, nodeid))
            indeterminate[(commit_split(member[sha], split), kind)] += 1
    for (sha,) in conn.execute("SELECT DISTINCT sha FROM indeterminate_failure WHERE repo_id = ?", (repo_id,)):
        if sha not in labelled:
            only_dropped[commit_split(member[sha], split)] += 1
    scans = conn.execute(
        """
        SELECT COUNT(s.run_id), COALESCE(SUM(1 - s.log_found), 0), COALESCE(SUM(s.unmatched), 0),
               SUM(s.run_id IS NULL)
        FROM test_runs r LEFT JOIN reason_scans s ON s.run_id = r.run_id
        WHERE r.repo_id = ? AND r.status = 'ok'
        """,
        (repo_id,),
    ).fetchone()
    # A labelable commit's split depends on every PR it is in, not only those where it was labelable.
    return Labels(split, dict(coverage), {k: frozenset(member[k]) for k in labelable}, cases, flaky,
                  dict(indeterminate), dict(only_dropped),
                  dict(zip(("runs read", "logs missing", "failures without a summary line", "runs not read"),
                           (v or 0 for v in scans))),
                  (in_changed, len(dev_cases)), seconds, installers, stale)


# --- statistics ------------------------------------------------------------------------------------


def rule_of_three(n: int) -> float | None:
    """95% lower bound on recall after catching n out of n (None if there is nothing to catch)."""
    return None if n <= 0 else max(0.0, 1 - 3 / n)


def projection(
    labels: Labels, target: int = TARGET_FAILURES, heldout_fraction: float = HELDOUT_FRACTION
) -> dict[str, int | None]:
    """Total labelable commits / PRs needed for `target` failing ones IN THE HELD-OUT SET.

    Only `heldout_fraction` of the data is held out, so the total is target / fraction / yield.
    """
    out: dict[str, int | None] = {}
    for unit in ("commits", "prs"):
        failing, total = labels.units("all")[unit], labels.labelable("all")[unit]
        out[unit] = None if failing == 0 else math.ceil(target / heldout_fraction / (failing / total))
    return out


# --- the report ---------------------------------------------------------------------------------------


def _pct(a: int, b: int) -> str:
    return "n/a" if b == 0 else f"{100 * a / b:.1f}%"


def _cell(text: str) -> str:
    """Untrusted text (node IDs come from PR code) made safe for one Markdown table cell."""
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("`", "'")


def _bound(n: int) -> str:
    b = rule_of_three(n)
    return "undefined (nothing to catch)" if b is None else f"{100 * b:.1f}%"


def render(labels: Labels, repo: str, now: str, job_seconds: list[float]) -> str:
    dev, held, every = labels.units("dev"), labels.units("heldout"), labels.units("all")
    ldev, lheld, lall = labels.labelable("dev"), labels.labelable("heldout"), labels.labelable("all")
    kinds = Counter(c.kind for c in labels.cases)
    proj = projection(labels)
    jobs = sorted(job_seconds)
    n_split = Counter(labels.split.values())
    lines = [
        f"# Pilot report: {repo}",
        "",
        f"Generated {now} by `python -m mergeguard.labeller` from `data/mergeguard.sqlite`. "
        "Every number below is a database query (decision D-010); nothing is typed in by hand.",
        "",
        "## Data",
        f"- PRs: {len(labels.split)} ({n_split['dev']} dev, {n_split['heldout']} held-out; split by PR "
        "creation time, newest 30% held out, frozen before any selector exists).",
        "- PR commits by label coverage: "
        + ", ".join(f"{k} {v}" for k, v in sorted(labels.coverage.items(), key=lambda kv: -kv[1])) + ".",
        f"- Installers (attempt 1): " + ", ".join(f"{k} {v}" for k, v in sorted(labels.installers.items()))
        + f"; stale Poetry lock (warned, installed as locked): {labels.lock_stale}.",
        "",
        "## Time",
        f"- Test suite (pytest only, attempt 1): mean {statistics.mean(labels.pytest_seconds):.1f} s, "
        f"max {max(labels.pytest_seconds):.1f} s, over {len(labels.pytest_seconds)} commits."
        if labels.pytest_seconds else "- Test suite: no timings.",
        f"- Whole replay job (checkout, install, test, upload): median {statistics.median(jobs):.0f} s, "
        f"max {max(jobs):.0f} s, over {len(jobs)} jobs." if jobs else "- Replay jobs: no timings.",
        "",
        "## PR-induced failures",
        "Failed at the commit, failed again on the rerun, and passed or did not exist at the PR's base.",
        "",
        "| unit | dev | held-out | all |",
        "|---|---|---|---|",
        f"| failing test cases | {dev['cases']} | {held['cases']} | {every['cases']} |",
        f"| failing commits | {dev['commits']} | {held['commits']} | {every['commits']} |",
        f"| failing PRs | {dev['prs']} | {held['prs']} | {every['prs']} |",
        f"| labelable commits | {ldev['commits']} | {lheld['commits']} | {lall['commits']} |",
        f"| labelable PRs | {ldev['prs']} | {lheld['prs']} | {lall['prs']} |",
        "",
        f"- Yield: {_pct(every['commits'], lall['commits'])} of labelable commits fail; "
        f"{_pct(every['prs'], lall['prs'])} of PRs.",
        f"- Kinds: {kinds['regression']} regressions (passed at base), {kinds['new test']} new tests "
        "(absent at base).",
        f"- Flaky observations (failed, then passed on the rerun; not labels): {labels.flaky}.",
        "- Each commit is counted once, even when it belongs to several PRs. A commit in any dev PR "
        "is dev, so held-out only scores commits no dev PR contains (D-012).",
        "",
        "## Excluded as indeterminate (D-012)",
        "Would have been PR-induced, but pytest's own summary line says the failure was a pytest-timeout "
        "or a Hypothesis flakiness report: about the runner or randomness, not the change. A real "
        "regression that makes a test hang would also land here, so the counts are shown, not hidden.",
        "",
        "| reason | dev cases | held-out cases |",
        "|---|---|---|",
        *[f"| {k} | {labels.indeterminate.get(('dev', k), 0)} | {labels.indeterminate.get(('heldout', k), 0)} |"
          for k in ("timeout", "hypothesis_flaky")],
        "",
        f"- Commits whose only would-be labels were excluded: {labels.indeterminate_commits.get('dev', 0)} dev, "
        f"{labels.indeterminate_commits.get('heldout', 0)} held-out.",
        "- Log reading: " + ", ".join(f"{k} {v}" for k, v in labels.scans.items())
        + ". A failure without a summary line has no reason, so it still counts as a real failure.",
        "",
        "## Held-out",
    ]
    if held["commits"] == 0:
        lines += [
            f"**The held-out set has 0 failing commits**, so held-out recall is undefined for {repo}. "
            "The split is frozen and will not be moved to capture failures: that would be choosing the "
            "test set to fit the result. Any recall claim needs held-out failures from more data.",
        ]
    else:
        lines += [f"The held-out set has {held['commits']} failing commits in {held['prs']} PRs. "
                  "Their identities are not listed here; they stay unseen until the baselines are scored."]
    lines += [
        "",
        "## What a 99% recall claim would need",
        "If a selector caught all n failures, the 95% lower bound on its recall is about 1 - 3/n "
        "(rule of three). A claim is made on the held-out set, so that is the n that counts:",
        "",
        "| unit | held-out n | best possible lower bound | all-data n |",
        "|---|---|---|---|",
        *[f"| {u} | {held[k]} | {_bound(held[k])} | {every[k]} |"
          for u, k in (("failing commits (primary)", "commits"), ("failing PRs", "prs"),
                       ("failing test cases", "cases"))],
        "",
        f"Reaching 99% needs about {TARGET_FAILURES} held-out failures of the chosen unit.",
        "",
        f"At this yield, with {HELDOUT_FRACTION:.0%} held out, {TARGET_FAILURES} held-out failing commits "
        "would take about "
        + (f"{proj['commits']:,} labelable commits in total" if proj["commits"] else "an unknown number of commits")
        + (f", and {TARGET_FAILURES} held-out failing PRs about {proj['prs']:,} PRs" if proj["prs"] else "")
        + (f". At the median job time that is about {proj['commits'] * statistics.median(jobs) / 3600:,.0f} "
           "runner-hours" if proj["commits"] and jobs else "")
        + ". This assumes the yield measured here holds for more data, the largest uncertainty here.",
        "",
        "## Dev only: is the failing test in a changed file?",
        f"{labels.dev_cases_in_changed_files[0]} of {labels.dev_cases_in_changed_files[1]} dev failing test "
        "cases are in a file the commit changed (dev only; the held-out set is not looked at). This is a "
        "description of the data, not a selector result.",
        "",
        "## Dev failing cases",
        "| PRs | commit | test | kind |",
        "|---|---|---|---|",
        *[f"| {', '.join(f'#{p}' for p in sorted(c.prs))} | `{c.sha[:10]}` | `{_cell(c.nodeid)}` | {c.kind} |"
          for c in labels.cases if c.split == "dev"],
        "",
        "## Recommendation",
        ("- No timings to judge time savings." if not labels.pytest_seconds else
         f"- {repo}'s whole suite takes about {statistics.mean(labels.pytest_seconds):.0f} s, so test "
         "selection has almost nothing to save here; the headline time saving needs a repo with a slow suite."
         if statistics.mean(labels.pytest_seconds) < SLOW_SUITE_S else
         f"- {repo}'s whole suite takes about {statistics.mean(labels.pytest_seconds):.0f} s per commit, so "
         "test selection has real time to save here."),
        f"- With {every['commits']} failing commits ({every['prs']} PRs) and none held out, {repo} cannot "
        "support a recall claim on its own. The next repo should be chosen for a slow suite and a high "
        "failure rate per PR, measured with this same pipeline before anything is claimed."
        if held["commits"] == 0 else
        f"- {repo} gives only {held['commits']} held-out failing commits ({held['prs']} PRs): even a perfect "
        f"selector could claim at best {_bound(held['commits'])} recall at 95% confidence, far from 99%. "
        f"{repo} cannot support a recall claim on its own; the next repo should be chosen for a slow suite "
        "and a high failure rate per PR, measured with this same pipeline before anything is claimed.",
        "",
    ]
    return "\n".join(lines)


# --- command line -----------------------------------------------------------------------------------------


def _job_seconds(conn, repo_id: int, repo) -> list[float]:
    """Durations of the current setup's replay jobs (cached: finished runs do not change)."""
    from mergeguard.github_client import GitHubClient

    client, out = GitHubClient(), []
    runs = [r for (r,) in conn.execute(
        "SELECT DISTINCT gha_run_id FROM replay_dispatches WHERE repo_id = ? AND setup = ?"
        " AND state = 'dispatched'",
        (repo_id, repo.current_setup().name),
    )]
    for run_id in runs:
        for job in client.get_all(f"/repos/{repo.fork}/actions/runs/{run_id}/jobs", params={"per_page": 100},
                                  items_key="jobs"):
            if job.get("started_at") and job.get("completed_at"):
                start = datetime.fromisoformat(job["started_at"].replace("Z", "+00:00"))
                end = datetime.fromisoformat(job["completed_at"].replace("Z", "+00:00"))
                out.append((end - start).total_seconds())
    return out


def _main() -> None:
    p = argparse.ArgumentParser(prog="python -m mergeguard.labeller")
    p.add_argument("--db", default=str(db.DEFAULT_PATH))
    p.add_argument("--repo", default=REPOS_DEFAULT, choices=sorted(REPOS))
    p.add_argument("--freeze-only", action="store_true",
                   help="freeze the PR split and stop; nothing about test results is read (D-011)")
    args = p.parse_args()
    repo = REPOS[args.repo]
    conn = db.init_db(args.db)
    repo_id = conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (args.repo,)).fetchone()[0]
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    split = freeze_split(conn, repo_id, now)
    if args.freeze_only:
        c = Counter(split.values())
        frozen_at = conn.execute("SELECT MIN(frozen_at), MAX(frozen_at) FROM eval_split WHERE repo_id = ?",
                                 (repo_id,)).fetchone()
        print(f"{args.repo} split: {c['dev']} dev, {c['heldout']} held-out; frozen at {frozen_at[0]}"
              + ("" if frozen_at[0] == frozen_at[1] else f" .. {frozen_at[1]}"))
        conn.close()
        return
    labels = compute(conn, repo_id)
    text = render(labels, args.repo, now, _job_seconds(conn, repo_id, repo))
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / f"pilot-{args.repo.split('/')[1]}.md"
    out.write_text(text, encoding="utf-8")
    c = Counter(split.values())
    print(f"split: {c['dev']} dev, {c['heldout']} held-out (frozen)")
    print(f"failing commits dev/held-out/all: {labels.units('dev')['commits']}/"
          f"{labels.units('heldout')['commits']}/{labels.units('all')['commits']}")
    print(f"report written to {out}")
    conn.close()


if __name__ == "__main__":
    _main()
