"""Write the results site's data files, from stored results and dev replays (decision D-022).

    python -m mergeguard.site_export --repo sympy/sympy     # writes site/data/<repo>.json

The database is opened read-only. Two kinds of data go out, and they are kept apart:
    results   dev and held-out TOTALS, copied from the stored one-time run (D-016), never re-scored
    commits   one record per DEV commit for the PR explorer: what changed, what S1 picked and why,
              what failed. Held-out commits are never loaded; evaluate.load_commits refuses them.

The per-commit records must add up to the stored dev totals, or nothing is written.
Paths and test names come from pull requests: untrusted text, to be shown as text and never as HTML.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from mergeguard import db, evaluate, heldout, selector
from mergeguard.repos import REPOS

OUT_DIR = Path("site/data")
FORMAT = 1
MAX_CHANGED = 40  # longer lists are cut, with the real count kept
MAX_FAILING = 40
ROWS = {  # stored strategy name -> key used by the site
    "A: full suite": "full",
    "random 30% of test files": "random30",
    "random 70% of test files": "random70",
    "C: near L1": "path1",
    "C: near L2": "path2",
    "D: imports depth 1": "d1",
    heldout.HEADLINE: "s1",
}


class ExportError(RuntimeError):
    """The data does not add up: nothing was written."""


def _why(path: str, ctx: evaluate.Context, changed: set[str], sources: set[str], importers: frozenset[str]) -> str:
    """The first rule that picked this test file, in the order S1 states them."""
    if path in changed:
        return "changed"
    if path in importers:
        return "imports"
    if sources and path in ctx.imports.unparseable:
        return "unparseable"
    if sources and path in ctx.imports.tree_readers:
        return "reads files"
    raise ExportError(f"no rule explains why {path} was selected")


def _caught(c: evaluate.CommitData, sel: evaluate.Selection) -> bool:
    return sel.files is None or bool(c.failing_files & sel.files)


def commit_record(c: evaluate.CommitData, index: dict[str, int]) -> dict:
    """One dev commit. `index` numbers each test file path once per repo; it grows as paths appear."""
    ctx = c.context
    sel = selector.s1()(ctx)
    ran = frozenset(c.file_seconds) if sel.files is None else sel.files & frozenset(c.file_seconds)
    picked: dict[str, list[int]] = {}
    if sel.files is not None:
        changed = {x.path for x in ctx.changed}
        sources = {x.path for x in ctx.changed if evaluate.classify(x.path) == "source"}
        importers = frozenset(ctx.imports.importers_within(sources, 1)) if sources else frozenset()
        for f in sorted(ran):
            picked.setdefault(_why(f, ctx, changed, sources, importers), []).append(index.setdefault(f, len(index)))
    rec = {
        "sha": c.sha,
        "prs": sorted(c.prs),
        "changed": [[x.change_type, x.path] for x in ctx.changed[:MAX_CHANGED]],
        "n_changed": len(ctx.changed),
        "test_files": len(ctx.test_files),
        "mode": "full" if sel.files is None else "select",
        "reason": sel.reason,
        "picked": picked,
        "seconds": round(c.total, 2),
        "seconds_run": round(sum(c.file_seconds[f] for f in ran), 2),
    }
    if c.failing:
        rec["failing"] = sorted(c.failing)[:MAX_FAILING]
        rec["n_failing"] = len(c.failing)
        rec["caught"] = {"s1": _caught(c, sel), "d1": _caught(c, evaluate.importing(1)(ctx)),
                         "path2": _caught(c, evaluate.near(2)(ctx))}
    return rec


def _totals(rows: list[dict]) -> dict[str, dict]:
    out = {ROWS[r["name"]]: {"saved": round(r["saved"], 4), "commits": r["commits"], "fallbacks": r["fallbacks"],
                             "failing": r["failing_commits"], "caught": round(r["caught_commits"], 2)}
           for r in rows if r["name"] in ROWS}
    if set(out) != set(ROWS.values()):
        raise ExportError(f"the stored run lacks {sorted(set(ROWS.values()) - set(out))}")
    return out


def _check(records: list[dict], commits: list[evaluate.CommitData], stored: dict) -> None:
    """The explorer's records must give the stored dev totals of S1, or the site would contradict the reports."""
    s = evaluate.evaluate("S1", selector.s1(), commits)
    got = {"commits": len(records), "fallbacks": sum(r["mode"] == "full" for r in records),
           "failing_commits": sum("failing" in r for r in records),
           "caught_commits": sum(r.get("caught", {}).get("s1", False) for r in records)}
    wrong = {k: (v, stored[k]) for k, v in got.items() if v != stored[k]}
    if abs(s.saved - stored["saved"]) > 1e-9:
        wrong["saved"] = (s.saved, stored["saved"])
    shown = 1 - sum(r["seconds_run"] for r in records) / sum(r["seconds"] for r in records)
    if abs(shown - stored["saved"]) > 1e-3:
        wrong["saved, from the records"] = (shown, stored["saved"])
    if wrong:
        raise ExportError(f"dev records do not match the stored run (got, stored): {wrong}")


def build(conn: sqlite3.Connection, repo_id: int, repo: str) -> dict:
    row = heldout.stored(conn, repo_id)
    if row is None:
        raise ExportError("no stored held-out run for this repo")
    head, digest, ran_at, results = row
    if heldout.selector_digest() != digest:
        raise ExportError("selector.py is not the version the stored run scored")
    commits = evaluate.load_commits(conn, repo_id, "dev")
    index: dict[str, int] = {}
    records = [commit_record(c, index) for c in commits]
    _check(records, commits, next(r for r in results["dev"] if r["name"] == heldout.HEADLINE))
    records.sort(key=lambda r: (-r["prs"][-1], r["sha"]))
    held = _totals(results["heldout"])
    n = held["s1"]["failing"]
    return {
        "format": FORMAT,
        "repo": repo,
        "scored_at": ran_at,
        "scored_commit": head,
        "results": {
            "dev": _totals(results["dev"]),
            "heldout": held,
            "heldout_recall_lower_bound": round(heldout.exact_lower_bound(int(held["s1"]["caught"]), n), 4),
        },
        "caveat": heldout.CAVEATS.get(repo),
        "explorer_split": "dev",
        "test_paths": list(index),
        "commits": records,
    }


def write(data: dict, out_dir: Path) -> Path:
    out = out_dir / f"{data['repo'].split('/')[1]}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8")
    return out


def _main() -> None:
    p = argparse.ArgumentParser(prog="python -m mergeguard.site_export")
    p.add_argument("--db", default=str(db.DEFAULT_PATH))
    p.add_argument("--repo", required=True, choices=sorted(REPOS))
    p.add_argument("--out", type=Path, default=OUT_DIR)
    args = p.parse_args()
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    try:
        repo_id = conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (args.repo,)).fetchone()[0]
        out = write(build(conn, repo_id, args.repo), args.out)
    finally:
        conn.close()
    print(f"{out}: {out.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    _main()
