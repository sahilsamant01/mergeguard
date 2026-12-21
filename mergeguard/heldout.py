"""The one-time held-out evaluation (decision D-016).

Usage:
    uv run python -m mergeguard.heldout --repo sympy/sympy         # scores held-out, ONCE per repo
    uv run python -m mergeguard.heldout --repo sympy/sympy --rewrite-report
                                                                   # rebuilds the report from the stored run

Before it scores anything it refuses unless:
    - the git working tree is clean (the result belongs to one commit)
    - mergeguard/selector.py matches the digest frozen in D-015
    - every held-out commit's source has been scanned (python -m mergeguard.imports --split heldout)
    - no held-out run exists for the repo (table heldout_runs: one row per repo, never updated)

There is no flag to override any of these. The report's wording is fixed here, before the run,
so the result cannot shape it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from mergeguard import db, evaluate, selector
from mergeguard.labeller import REPORT_DIR
from mergeguard.repos import REPOS

FROZEN_S1_SHA256 = "3dec4c5342c985f49279da1f524d5715c95cb1ac59e0c3ba06d6d805031b96da"  # D-015
HEADLINE = "S1: D1 + tree readers + hub 15%"
REPO_ROOT = Path(__file__).resolve().parent.parent

CAVEATS = {
    "Textualize/rich": "rich's held-out failures (PRs #4133, #4142, #4146) were seen in pilot steps 6-7, "
                       "before the split existed (D-010). No selector existed then, so nothing was tuned on "
                       "them, but they were not unseen.",
}
GENERAL_CAVEATS = [
    "The tree-reader part of S1 came from studying the dev misses (D-015). Its dev score is optimistic by "
    "construction; this held-out score is the honest one.",
    "Held-out has very few failing commits. Nothing here supports a recall claim near 99%: that needs about "
    "300 held-out failing commits.",
    "Held-out is now spent. Any later selector can be reported on it only as \"seen held-out\".",
]


class Refused(RuntimeError):
    """A guard of D-016 failed: nothing was scored."""


# --- statistics ----------------------------------------------------------------------------------


def exact_lower_bound(k: int, n: int, alpha: float = 0.05) -> float:
    """One-sided Clopper-Pearson lower bound on a proportion after k successes in n trials.

    The p at which P(X >= k | n, p) = alpha. For k = n this is alpha ** (1 / n).
    """
    if not 0 <= k <= n or n == 0:
        raise ValueError("need 0 <= k <= n and n > 0")
    if k == 0:
        return 0.0

    def tail(p: float) -> float:  # P(X >= k), increasing in p
        return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1))

    lo, hi = 0.0, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if tail(mid) < alpha:
            lo = mid
        else:
            hi = mid
    return lo


# --- guards --------------------------------------------------------------------------------------


def selector_digest() -> str:
    return hashlib.sha256(Path(selector.__file__).read_bytes()).hexdigest()


def _git(*args: str, root: Path) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def git_state(root: Path = REPO_ROOT) -> tuple[str, bool]:
    """(HEAD sha, working tree clean?)."""
    return _git("rev-parse", "HEAD", root=root).strip(), _git("status", "--porcelain", root=root) == ""


def check(conn, repo_id: int, head: str, clean: bool, digest: str) -> list[str]:
    """Every held-out sha, or Refused naming each guard that failed."""
    problems = []
    if not clean:
        problems.append("the git working tree is not clean: commit first, so the result belongs to one commit")
    if len(head) != 40:
        problems.append("no git HEAD")
    if digest != FROZEN_S1_SHA256:
        problems.append("mergeguard/selector.py does not match the digest frozen in D-015")
    if conn.execute("SELECT 1 FROM heldout_runs WHERE repo_id = ?", (repo_id,)).fetchone():
        problems.append("held-out has already been scored for this repo; it is scored once (D-016)")
    shas = evaluate.split_shas(conn, repo_id, "heldout")
    scanned = {s for (s,) in conn.execute(
        "SELECT sha FROM source_scans WHERE repo_id = ? AND status = 'ok'", (repo_id,))}
    unscanned = [s for s in shas if s not in scanned]
    if unscanned:
        problems.append(f"{len(unscanned)} held-out commits are not scanned: run "
                        "python -m mergeguard.imports --split heldout first")
    if not shas:
        problems.append("no held-out commits")
    if problems:
        raise Refused("; ".join(problems))
    return shas


# --- scoring -------------------------------------------------------------------------------------


def _summary(s: evaluate.Score) -> dict:
    return {"name": s.name, "commits": s.commits, "saved": s.saved, "fallbacks": s.fallbacks,
            "fallback_reasons": s.fallback_reasons, "failing_commits": s.failing_commits,
            "caught_commits": s.caught_commits, "failing_cases": s.failing_cases, "caught_cases": s.caught_cases,
            "failing_prs": s.failing_prs, "caught_prs": s.caught_prs,
            "median_saved": sorted(s.per_commit_saved)[len(s.per_commit_saved) // 2] if s.per_commit_saved else 0}


def misses(commits: list[evaluate.CommitData], sel: evaluate.Selector) -> list[dict]:
    """Every failing commit the selector did not catch, with what it saw and chose."""
    out = []
    for c in commits:
        if not c.failing:
            continue
        chosen = sel(c.context)
        files = frozenset(c.file_seconds) if chosen.files is None else chosen.files
        if c.failing_files & files:
            continue
        out.append({"sha": c.sha, "prs": sorted(c.prs), "failing_tests": sorted(c.failing),
                    "changed": [f"{x.change_type} {x.path}" for x in c.context.changed],
                    "reason": chosen.reason, "selected_files": len(files)})
    return out


def score(commits: list[evaluate.CommitData], dev: list[evaluate.CommitData]) -> dict:
    held = evaluate.run_all(commits)
    head = next(s for s in held if s.name == HEADLINE)
    return {
        "heldout": [_summary(s) for s in held],
        "dev": [_summary(s) for s in evaluate.run_all(dev)],
        "headline": {"caught": int(head.caught_commits), "n": head.failing_commits, "saved": head.saved,
                     "caught_prs": int(head.caught_prs), "n_prs": head.failing_prs},
        "misses": misses(commits, selector.s1()),
        "commits": len(commits),
    }


# --- report (wording fixed before the run, D-016 step 4) ---------------------------------------------


def headline_text(caught: int, n: int, saved: float) -> str:
    if n == 0:
        return "Held-out has no failing commits for this repo, so no recall can be stated."
    bound = 100 * exact_lower_bound(caught, n)
    if caught == n:
        return (f"S1 caught all {n} held-out failing commits while saving {100 * saved:.1f}% of test time. "
                f"With n = {n} this only shows recall above about {bound:.0f}% at 95% confidence.")
    return (f"**S1 missed {n - caught} of {n} held-out failing commits** (it saved {100 * saved:.1f}% of test "
            f"time). The exact 95% lower bound on its recall is {bound:.0f}%. The misses are listed first below. "
            "S1 is not changed to fit them: a fix is a new decision, measurable only on new data.")


def _row(s: dict) -> str:
    rec = "n/a" if not s["failing_commits"] else f"{100 * s['caught_commits'] / s['failing_commits']:.1f}%"
    return (f"| {s['name']} | {100 * s['saved']:.1f}% | {s['fallbacks']} of {s['commits']} | "
            f"{evaluate._num(s['caught_commits'])} of {s['failing_commits']} | {rec} | "
            f"{evaluate._num(s['caught_prs'])} of {s['failing_prs']} |")


def render(repo: str, ran_at: str, head: str, digest: str, r: dict) -> str:
    h = r["headline"]
    lines = [f"# Held-out result: {repo}", "",
             f"Scored once, {ran_at}, by `python -m mergeguard.heldout` (decision D-016) at commit `{head}`, "
             f"selector digest `{digest[:12]}`. This file is rebuilt from the stored run, never re-scored.", "",
             "## Headline", headline_text(h["caught"], h["n"], h["saved"]), "",
             f"- Held-out: {r['commits']} PR head commits with a full run; {h['n']} with a PR-induced failure, "
             f"in {h['n_prs']} PRs. S1 fully caught {h['caught_prs']} of those PRs.", ""]
    if r["misses"]:
        lines += ["## Missed failing commits (S1)", ""]
        for m in r["misses"]:
            lines += [f"- `{m['sha'][:10]}` (PR {', '.join(f'#{p}' for p in m['prs'])}): S1 returned "
                      f"\"{m['reason']}\" with {m['selected_files']} files.",
                      f"  - failing: {', '.join('`' + t + '`' for t in m['failing_tests'])}",
                      f"  - changed: {', '.join('`' + c + '`' for c in m['changed'][:15])}"
                      + (f" and {len(m['changed']) - 15} more" if len(m['changed']) > 15 else "")]
        lines.append("")
    lines += ["## Every strategy on held-out",
              "Random rows are exact expectations. Rows other than S1 are reported, not used to choose anything.", "",
              "| strategy | time saved | fallback to full | commits caught | commit recall | PRs fully caught |",
              "|---|---|---|---|---|---|", *[_row(s) for s in r["heldout"]], "",
              "## Dev beside held-out",
              "| strategy | dev saved | dev caught | held-out saved | held-out caught |", "|---|---|---|---|---|"]
    dev = {s["name"]: s for s in r["dev"]}
    for s in r["heldout"]:
        d = dev.get(s["name"])
        if d:
            lines.append(f"| {s['name']} | {100 * d['saved']:.1f}% | {evaluate._num(d['caught_commits'])} of "
                         f"{d['failing_commits']} | {100 * s['saved']:.1f}% | "
                         f"{evaluate._num(s['caught_commits'])} of {s['failing_commits']} |")
    lines += ["", "## Fallbacks of S1 on held-out"]
    s1 = next(s for s in r["heldout"] if s["name"] == HEADLINE)
    lines.append("- " + (", ".join(f"{k} {v}" for k, v in sorted(s1["fallback_reasons"].items())) or "none"))
    lines += ["", "## Caveats", *[f"- {c}" for c in ([CAVEATS[repo]] if repo in CAVEATS else []) + GENERAL_CAVEATS],
              ""]
    return "\n".join(lines)


def report_path(repo: str) -> Path:
    return Path(REPORT_DIR) / f"heldout-{repo.split('/')[1]}.md"


def run(conn, repo_id: int, repo: str, head: str, clean: bool, digest: str, now: str) -> dict:
    """Guards, score, record (permanently), return the stored row. The caller writes the report."""
    check(conn, repo_id, head, clean, digest)
    commits = evaluate.load_commits(conn, repo_id, "heldout", _key=evaluate._HELDOUT_KEY)
    results = score(commits, evaluate.load_commits(conn, repo_id, "dev"))
    with conn:
        conn.execute("INSERT INTO heldout_runs VALUES (?, ?, ?, ?, ?)",
                     (repo_id, head, digest, now, json.dumps(results, sort_keys=True)))
    return results


def stored(conn, repo_id: int) -> tuple[str, str, str, dict] | None:
    row = conn.execute("SELECT git_head, selector_sha256, ran_at, results FROM heldout_runs WHERE repo_id = ?",
                       (repo_id,)).fetchone()
    return None if row is None else (row[0], row[1], row[2], json.loads(row[3]))


def _main() -> None:
    p = argparse.ArgumentParser(prog="python -m mergeguard.heldout")
    p.add_argument("--db", default=str(db.DEFAULT_PATH))
    p.add_argument("--repo", required=True, choices=sorted(REPOS))
    p.add_argument("--rewrite-report", action="store_true", help="rebuild the report from the stored run")
    args = p.parse_args()
    conn = db.init_db(args.db)
    repo_id = conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (args.repo,)).fetchone()[0]
    if not args.rewrite_report:
        head, clean = git_state()
        try:
            run(conn, repo_id, args.repo, head, clean, selector_digest(),
                datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
        except Refused as e:
            raise SystemExit(f"refused, nothing scored: {e}")
    row = stored(conn, repo_id)
    if row is None:
        raise SystemExit("no stored held-out run for this repo")
    head, digest, ran_at, results = row
    out = report_path(args.repo)
    out.write_text(render(args.repo, ran_at, head, digest, results), encoding="utf-8")
    h = results["headline"]
    print(headline_text(h["caught"], h["n"], h["saved"]))
    print(f"report written to {out}")
    conn.close()


if __name__ == "__main__":
    _main()
