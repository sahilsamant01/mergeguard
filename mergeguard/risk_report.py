"""Dev report for the risk score (decision D-018). Dev only: it describes, it claims nothing.

Usage:
    uv run python -m mergeguard.risk_report --repo sympy/sympy   # writes docs/reports/risk-dev-<repo>.md

Kept apart from mergeguard/risk.py so the frozen score's digest does not move when the report does.

Two views:
    ranking  over labelable dev commits (head and base both have a full run): how many failing
             commits land in the top 10 / 25 / 50% by score. Ties at the cut are shared out by exact
             expectation over a random tie-break, so no ordering accident helps or hurts a scorer.
    gate     over every dev commit (the same population as the baselines report): S1 alone, and
             S1 that runs the full suite at or above a score threshold.
"""

from __future__ import annotations

import argparse
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

from mergeguard import db, risk
from mergeguard.evaluate import CommitData, Context, classify, evaluate, load_commits, score_table
from mergeguard.heldout import exact_lower_bound
from mergeguard.labeller import REPORT_DIR
from mergeguard.repos import REPOS
from mergeguard.selector import s1
from mergeguard.testsets import labelable

FRACTIONS = (0.10, 0.25, 0.50)
GATE_THRESHOLDS = (30, 50, 70)


def source_lines(ctx: Context) -> float:
    """Baseline (a): source lines changed alone."""
    return float(sum(c.additions + c.deletions for c in ctx.changed if classify(c.path) == "source"))


def files_changed(ctx: Context) -> float:
    """Baseline (b): files changed alone."""
    return float(len(ctx.changed))


SCORERS: list[tuple[str, Callable[[Context], float]]] = [
    ("risk score (D-018)", lambda ctx: float(risk.score(ctx).score)),
    ("(a) source lines changed", source_lines),
    ("(b) files changed", files_changed),
]


def top_hits(values: list[float], positive: list[bool], fraction: float) -> float:
    """Expected failing commits among the top ceil(fraction x n) by value, ties broken at random."""
    n = len(values)
    k = math.ceil(fraction * n)
    if k == 0:
        return 0.0
    cut = sorted(values, reverse=True)[k - 1]
    above = [p for v, p in zip(values, positive) if v > cut]
    tied = [p for v, p in zip(values, positive) if v == cut]
    slots = k - len(above)
    return sum(above) + slots * sum(tied) / len(tied)


def _num(x: float) -> str:
    return f"{x:.0f}" if abs(x - round(x)) < 1e-9 else f"{x:.1f}"


def ranking_table(ranked: list[CommitData]) -> list[str]:
    pos = [bool(c.failing) for c in ranked]
    p = sum(pos)
    head = "| scorer | " + " | ".join(f"top {round(100 * f)}% ({math.ceil(f * len(ranked))} commits)"
                                     for f in FRACTIONS) + " |"
    lines = [head, "|---" * (len(FRACTIONS) + 1) + "|"]
    for name, fn in SCORERS:
        values = [fn(c.context) for c in ranked]
        lines.append(f"| {name} | " + " | ".join(f"{_num(top_hits(values, pos, f))} of {p}" for f in FRACTIONS)
                     + " |")
    lines.append("| (c) random (expectation) | " + " | ".join(
        f"{_num(p * math.ceil(f * len(ranked)) / len(ranked))} of {p}" for f in FRACTIONS) + " |")
    return lines


def render(repo: str, now: str, commits: list[CommitData], ranked: list[CommitData]) -> str:
    p = sum(1 for c in ranked if c.failing)
    risks = {c.sha: risk.score(c.context) for c in commits}
    bands = ("low", "medium", "high")
    lines = [
        f"# Risk score on dev data: {repo}",
        "",
        f"Generated {now} by `python -m mergeguard.risk_report` from `data/mergeguard.sqlite` (decision "
        "D-018). **Dev only, and it describes; it claims nothing.** The weights were written in D-018 "
        "before any dev commit was scored. With this few failing commits, one commit moves every figure "
        "a lot.",
        "",
        "## Data",
        f"- Ranking set: {len(ranked)} labelable dev commits (head and base both have a full run); "
        f"{p} of them have a PR-induced failure.",
        f"- Gate set: all {len(commits)} dev commits with a full run (the same set as the baselines report).",
        "",
        "## Ranking: failing commits among the highest-scored",
        "Ties at the cut are shared out by exact expectation over a random tie-break.",
        "",
        *ranking_table(ranked),
        "",
    ]
    if p:
        top = math.floor(top_hits([float(risks[c.sha].score) for c in ranked], [bool(c.failing) for c in ranked],
                                  0.25))
        lines += [f"Exact one-sided 95% lower bound for the share of failing commits the risk score puts in "
                  f"its top 25%, from {top} of {p} (rounded down): "
                  f"{100 * exact_lower_bound(top, p):.0f}%.", ""]
    lines += [
        "## Bands",
        "| band | commits (ranking set) | failing commits |",
        "|---|---|---|",
        *[f"| {b} | {sum(risks[c.sha].band == b for c in ranked)} | "
          f"{sum(risks[c.sha].band == b and bool(c.failing) for c in ranked)} |" for b in bands],
        "",
        "## Gate: S1, but the full suite at or above a threshold",
        f"{risk.GATE_THRESHOLD} is the a-priori threshold (D-018); 30 and 70 are shown beside it.",
        "",
        *score_table([evaluate("S1 alone", s1(), commits)]
                     + [evaluate(f"S1 + full at risk >= {t}", risk.gated(t), commits) for t in GATE_THRESHOLDS]),
        "",
        "## Failing commits and their scores",
        "| commit | score | band | reasons |",
        "|---|---|---|---|",
    ]
    for c in sorted((c for c in ranked if c.failing), key=lambda c: (-risks[c.sha].score, c.sha)):
        r = risks[c.sha]
        lines.append(f"| `{c.sha[:10]}` | {r.score} | {r.band} | "
                     + ", ".join(f"{name} {pts}" for name, pts in r.reasons) + " |")
    lines.append("")
    return "\n".join(lines)


def _main() -> None:
    ap = argparse.ArgumentParser(prog="python -m mergeguard.risk_report")
    ap.add_argument("--db", default=str(db.DEFAULT_PATH))
    ap.add_argument("--repo", required=True, choices=sorted(REPOS))
    args = ap.parse_args()
    conn = db.init_db(args.db)
    repo_id = conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (args.repo,)).fetchone()[0]
    commits = load_commits(conn, repo_id, "dev")
    ok = labelable(conn, repo_id, {c.sha for c in commits})
    ranked = [c for c in commits if c.sha in ok]
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = Path(REPORT_DIR) / f"risk-dev-{args.repo.split('/')[1]}.md"
    out.write_text(render(args.repo, now, commits, ranked), encoding="utf-8")
    print(f"report written to {out}")
    conn.close()


if __name__ == "__main__":
    _main()
