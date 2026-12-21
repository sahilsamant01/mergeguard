"""Replay evaluator and baselines (build steps 2 and 3, decision D-013). Dev data only.

Usage:
    uv run python -m mergeguard.evaluate --repo sympy/sympy     # writes docs/reports/baselines-dev-<repo>.md

A selector sees what is known when a PR commit is pushed, and nothing else:
    Context.changed     the commit's changed files against its base (path, change type)
    Context.test_files  the test files present at the commit
    Context.imports     the commit's static import graph (D-014), or None if its source was not scanned
It never sees an outcome or a duration. It returns a set of test FILES, or
FULL with a reason. Files, not node IDs: listing node IDs means collecting,
and collecting runs PR code, which the MergeGuard server must never do.

Scoring per commit (attempt 1 of the replay):
    test time selected  summed durations of the tests in the selected files / the commit's total
    caught              at least one of the commit's PR-induced failing tests is in a selected file

Held-out is refused here. It is scored once, by `python -m mergeguard.heldout` (D-016).
"""

from __future__ import annotations

import argparse
import math
import posixpath
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

from mergeguard import db
from mergeguard.imports import Graph, load_graph
from mergeguard.labeller import REPORT_DIR, commit_split, rule_of_three
from mergeguard.repos import REPOS

RANDOM_FRACTIONS = (0.05, 0.10, 0.20, 0.30, 0.50, 0.70, 0.90, 1.0)
NEAR_LEVELS = (0, 1, 2, 3)
IMPORT_DEPTHS = (1, 2, 3)


class HeldOutRefused(RuntimeError):
    """Held-out data is scored once, at the end, under its own decision entry (D-013, D-016)."""


SPLITS = ("dev", "heldout")
# Passed only by mergeguard.heldout, after its guards. A guard against accidents, not against
# someone determined to read held-out: that is what the one-row-per-repo record is for.
_HELDOUT_KEY = object()


# --- what a selector may see -------------------------------------------------------------------


@dataclass(frozen=True)
class Changed:
    path: str
    change_type: str  # added | modified | deleted | renamed
    additions: int = 0  # line counts, for the risk score (D-018); the selectors ignore them
    deletions: int = 0


@dataclass(frozen=True)
class Context:
    changed: tuple[Changed, ...]
    test_files: frozenset[str]
    imports: Graph | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Selection:
    files: frozenset[str] | None  # None = run the full suite
    reason: str  # why FULL, or 'selected'


Selector = Callable[[Context], Selection]


# --- what the evaluator knows (never passed to a selector) -------------------------------------


@dataclass
class CommitData:
    sha: str
    prs: frozenset[int]  # the PRs of the commit's own split
    context: Context
    file_seconds: dict[str, float]  # test file -> summed attempt-1 duration
    failing: dict[str, str] = field(default_factory=dict)  # PR-induced failing nodeid -> its test file

    @property
    def total(self) -> float:
        return sum(self.file_seconds.values())

    @property
    def failing_files(self) -> frozenset[str]:
        return frozenset(self.failing.values())


def _prefix(rootdir: str) -> str:
    return "" if rootdir in (".", "") else rootdir.rstrip("/") + "/"


def dev_shas(conn, repo_id: int) -> list[str]:
    """The dev commits the baselines score (also what the import scan reads)."""
    return split_shas(conn, repo_id, "dev")


def split_shas(conn, repo_id: int, split: str) -> list[str]:
    """PR head commits of `split` with an ok attempt-1 run. Commit ids only: no labels, no outcomes."""
    if split not in SPLITS:
        raise ValueError(f"unknown split {split!r}")
    pr_split = dict(conn.execute("SELECT pr_number, split FROM eval_split WHERE repo_id = ?", (repo_id,)))
    member: dict[str, set[int]] = defaultdict(set)
    for pr, sha in conn.execute("SELECT pr_number, sha FROM pr_commits WHERE repo_id = ?", (repo_id,)):
        member[sha].add(pr)
    return [sha for (sha,) in conn.execute(
        "SELECT sha FROM test_runs WHERE repo_id = ? AND attempt = 1 AND status = 'ok' ORDER BY sha", (repo_id,)
    ) if sha in member and commit_split(member[sha], pr_split) == split]


def load_commits(conn, repo_id: int, split: str = "dev", *, _key: object = None) -> list[CommitData]:
    """Every PR head commit of `split` with an ok attempt-1 run, with its labels attached."""
    if split not in SPLITS:
        raise ValueError(f"unknown split {split!r}")
    if split != "dev" and _key is not _HELDOUT_KEY:
        raise HeldOutRefused("held-out is scored only by python -m mergeguard.heldout, once (D-016)")
    blob_cache: dict = {}
    # The label view is expensive: read it once per repo, not once per commit (D-015).
    labels: dict[str, set[str]] = defaultdict(set)
    for sha, nodeid in conn.execute("SELECT DISTINCT sha, nodeid FROM pr_induced_failure WHERE repo_id = ?", (repo_id,)):
        labels[sha].add(nodeid)
    pr_split = dict(conn.execute("SELECT pr_number, split FROM eval_split WHERE repo_id = ?", (repo_id,)))
    member: dict[str, set[int]] = defaultdict(set)
    bases: dict[tuple[str, int], str] = {}
    for pr, sha, base in conn.execute("SELECT pr_number, sha, base_sha FROM pr_commits WHERE repo_id = ?", (repo_id,)):
        member[sha].add(pr)
        bases[(sha, pr)] = base
    out = []
    for run_id, sha, rootdir in conn.execute(
        "SELECT run_id, sha, rootdir FROM test_runs WHERE repo_id = ? AND attempt = 1 AND status = 'ok'"
        " ORDER BY sha",
        (repo_id,),
    ).fetchall():
        if sha not in member or commit_split(member[sha], pr_split) != split:
            continue
        prs = frozenset(p for p in member[sha] if pr_split[p] == split)
        base = bases[(sha, min(prs))]  # a commit in several PRs: the lowest-numbered PR's base
        changed = tuple(Changed(p, t, a, d) for p, t, a, d in conn.execute(
            "SELECT path, change_type, additions, deletions FROM changed_files WHERE repo_id = ? AND sha = ? AND base_sha = ? ORDER BY path",
            (repo_id, sha, base),
        ))
        prefix = _prefix(rootdir)
        seconds: dict[str, float] = defaultdict(float)
        for nodeid, duration in conn.execute("SELECT nodeid, duration_s FROM test_results WHERE run_id = ?", (run_id,)):
            seconds[prefix + nodeid.split("::", 1)[0]] += duration
        failing = {n: prefix + n.split("::", 1)[0] for n in labels.get(sha, ())}
        graph = load_graph(conn, repo_id, sha, blob_cache)
        out.append(CommitData(sha, prs, Context(changed, frozenset(seconds), graph), dict(seconds), failing))
    return out


# --- baselines -----------------------------------------------------------------------------------


def full_suite(_: Context) -> Selection:
    return Selection(None, "always full")


INERT_NAMES = frozenset({".mailmap", "AUTHORS"})
INERT_PREFIXES = ("doc/", "docs/", ".github/")
INERT_SUFFIXES = (".md", ".rst")
CONFIG_NAMES = frozenset({"conftest.py", "setup.py", "pyproject.toml", "setup.cfg", "MANIFEST.in", "tox.ini",
                          "pytest.ini", ".coveragerc"})


def classify(path: str) -> str:
    """inert | config | test | source | other (generic Python conventions, decided before scoring)."""
    name = posixpath.basename(path)
    if (name in INERT_NAMES or name.startswith(("CONTRIBUTORS", "CHANGELOG"))
            or path.startswith(INERT_PREFIXES) or path.endswith(INERT_SUFFIXES)):
        return "inert"
    if name in CONFIG_NAMES or name.startswith("requirements") or name.endswith(".lock"):
        return "config"
    if path.endswith(".py"):
        if name.startswith("test_") or name.endswith("_test.py") or "/tests/" in "/" + path:
            return "test"
        return "source"
    return "other"


def _nearest_tests_dir(path: str, test_files: frozenset[str]) -> str | None:
    """The tests/ directory beside the file, or beside its nearest ancestor, that holds test files."""
    d = posixpath.dirname(path)
    while True:
        candidate = posixpath.join(d, "tests") + "/" if d else "tests/"
        if any(f.startswith(candidate) for f in test_files):
            return candidate
        if not d:
            return None
        d = posixpath.dirname(d)


def near(level: int) -> Selector:
    """Baseline C at breadth L0..L3 (D-013)."""

    def select(ctx: Context) -> Selection:
        chosen: set[str] = set()
        for c in ctx.changed:
            kind = classify(c.path)
            if kind == "inert":
                continue
            if kind in ("config", "other"):
                return Selection(None, f"unmapped file ({kind})")
            if kind == "test":
                chosen |= {c.path} & ctx.test_files
                continue
            if c.change_type in ("deleted", "renamed"):
                return Selection(None, "source file deleted or renamed")
            if level >= 1:
                want = "test_" + posixpath.basename(c.path)
                chosen |= {f for f in ctx.test_files if posixpath.basename(f) == want}
            if level >= 2:
                tests_dir = _nearest_tests_dir(c.path, ctx.test_files)
                if tests_dir is not None:
                    chosen |= {f for f in ctx.test_files if f.startswith(tests_dir)}
            if level >= 3:
                parts = c.path.split("/")
                if len(parts) >= 3:
                    top = "/".join(parts[:2]) + "/"
                    chosen |= {f for f in ctx.test_files if f.startswith(top)}
        if not chosen:
            return Selection(None, "empty selection")
        return Selection(frozenset(chosen), "selected")

    return select


def importing(depth: int, with_near: bool = False) -> Selector:
    """Baseline D (D-014): tests within `depth` import edges of a changed source file.

    Fallbacks are the near rule's, plus: no scanned source, or a changed source file
    that does not parse. A test file that does not parse is always selected.
    """
    near2 = near(2)

    def select(ctx: Context) -> Selection:
        if ctx.imports is None:
            return Selection(None, "source not scanned")
        graph = ctx.imports
        chosen: set[str] = set()
        sources: set[str] = set()
        for c in ctx.changed:
            kind = classify(c.path)
            if kind == "inert":
                continue
            if kind in ("config", "other"):
                return Selection(None, f"unmapped file ({kind})")
            if kind == "test":
                chosen |= {c.path} & ctx.test_files
                continue
            if c.change_type in ("deleted", "renamed"):
                return Selection(None, "source file deleted or renamed")
            if c.path in graph.unparseable:
                return Selection(None, "changed file does not parse")
            sources.add(c.path)
        if sources:
            chosen |= graph.importers_within(sources, depth) & ctx.test_files
            chosen |= graph.unparseable & ctx.test_files
        if with_near:
            extra = near2(ctx)  # its real fallbacks were already handled above; "empty" adds nothing
            if extra.files is not None:
                chosen |= extra.files
        if not chosen:
            return Selection(None, "empty selection")
        return Selection(frozenset(chosen), "selected")

    return select


# --- scoring -------------------------------------------------------------------------------------


@dataclass
class Score:
    name: str
    commits: int = 0
    fallbacks: int = 0
    fallback_reasons: dict[str, int] = field(default_factory=dict)
    selected_seconds: float = 0.0
    total_seconds: float = 0.0
    per_commit_saved: list[float] = field(default_factory=list)
    failing_commits: int = 0
    caught_commits: float = 0.0  # expected count for random
    failing_cases: int = 0
    caught_cases: float = 0.0
    failing_prs: int = 0
    caught_prs: float = 0.0
    docs_only_fallback_seconds: float = 0.0  # time a "docs-only runs nothing" policy would save (not adopted)

    @property
    def saved(self) -> float:
        return 0.0 if self.total_seconds == 0 else 1 - self.selected_seconds / self.total_seconds

    @property
    def recall(self) -> float | None:
        return None if self.failing_commits == 0 else self.caught_commits / self.failing_commits


def _pr_recall(score: Score, caught_by_commit: dict[str, float], commits: list[CommitData]) -> None:
    """A PR is caught only if every failing commit of it is caught (strict: nothing slipped through)."""
    by_pr: dict[int, list[float]] = defaultdict(list)
    for c in commits:
        if c.failing:
            for pr in c.prs:
                by_pr[pr].append(caught_by_commit[c.sha])
    score.failing_prs = len(by_pr)
    score.caught_prs = sum(math.prod(v) for v in by_pr.values())


def evaluate(name: str, selector: Selector, commits: list[CommitData]) -> Score:
    s = Score(name)
    caught_by_commit = {}
    for c in commits:
        sel = selector(c.context)  # the selector gets the Context only
        if sel.files is None:
            files = frozenset(c.file_seconds)
            s.fallbacks += 1
            s.fallback_reasons[sel.reason] = s.fallback_reasons.get(sel.reason, 0) + 1
            if sel.reason == "empty selection" and all(classify(x.path) == "inert" for x in c.context.changed):
                s.docs_only_fallback_seconds += c.total
        else:
            files = sel.files & frozenset(c.file_seconds)
        chosen = sum(c.file_seconds[f] for f in files)
        s.commits += 1
        s.selected_seconds += chosen
        s.total_seconds += c.total
        s.per_commit_saved.append(0.0 if c.total == 0 else 1 - chosen / c.total)
        if c.failing:
            s.failing_commits += 1
            hit = bool(c.failing_files & files)
            caught_by_commit[c.sha] = float(hit)
            s.caught_commits += hit
            s.failing_cases += len(c.failing)
            s.caught_cases += sum(f in files for f in c.failing.values())
    _pr_recall(s, caught_by_commit, commits)
    return s


def p_catch(n_files: int, k_failing: int, m_chosen: int) -> float:
    """P(a uniform random m of n files includes at least one of k failing files), exactly."""
    if k_failing == 0:
        return 0.0
    return 1 - math.comb(n_files - k_failing, m_chosen) / math.comb(n_files, m_chosen)


def evaluate_random(fraction: float, commits: list[CommitData]) -> Score:
    """Baseline B, scored by exact expectation: no seed, no sampling noise."""
    s = Score(f"random {fraction:.0%} of test files")
    caught_by_commit = {}
    for c in commits:
        n = len(c.file_seconds)
        m = min(n, math.ceil(fraction * n))
        share = 0.0 if n == 0 else m / n
        s.commits += 1
        s.selected_seconds += share * c.total
        s.total_seconds += c.total
        s.per_commit_saved.append(1 - share)
        if c.failing:
            s.failing_commits += 1
            p = p_catch(n, len(c.failing_files), m)
            caught_by_commit[c.sha] = p
            s.caught_commits += p
            s.failing_cases += len(c.failing)
            s.caught_cases += sum(p_catch(n, 1, m) for _ in c.failing)
    _pr_recall(s, caught_by_commit, commits)  # treats commits as independent: an approximation, stated
    return s


def run_all(commits: list[CommitData]) -> list[Score]:
    scores = [evaluate("A: full suite", full_suite, commits)]
    scores += [evaluate_random(p, commits) for p in RANDOM_FRACTIONS]
    scores += [evaluate(f"C: near L{lvl}", near(lvl), commits) for lvl in NEAR_LEVELS]
    if any(c.context.imports is not None for c in commits):
        scores += [evaluate(f"D: imports depth {d}", importing(d), commits) for d in IMPORT_DEPTHS]
        scores += [evaluate("D: imports depth 1 + near L2", importing(1, with_near=True), commits)]
        from mergeguard.selector import hub_curve, parts
        scores += [evaluate(name, sel, commits) for name, sel in parts() + hub_curve()]
    return scores


# --- report --------------------------------------------------------------------------------------


def _num(x: float) -> str:
    return f"{x:.0f}" if abs(x - round(x)) < 1e-9 else f"{x:.2f}"


def score_table(scores: list[Score]) -> list[str]:
    lines = [
        "| strategy | time saved | median saved per commit | fallback to full | commits caught | "
        "commit recall | cases caught | PRs fully caught |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in scores:
        rec = "n/a" if s.recall is None else f"{100 * s.recall:.1f}%"
        lines.append(
            f"| {s.name} | {100 * s.saved:.1f}% | {100 * statistics.median(s.per_commit_saved):.1f}% | "
            f"{s.fallbacks} of {s.commits} | {_num(s.caught_commits)} of {s.failing_commits} | {rec} | "
            f"{_num(s.caught_cases)} of {s.failing_cases} | {_num(s.caught_prs)} of {s.failing_prs} |"
        )
    return lines


def render(repo: str, now: str, commits: list[CommitData], scores: list[Score], wall: list[float],
           jobs: list[float]) -> str:
    failing = sum(1 for c in commits if c.failing)
    overhead = (statistics.median(jobs) - statistics.median(wall)) if jobs and wall else None
    lines = [
        f"# Baselines on dev data: {repo}",
        "",
        f"Generated {now} by `python -m mergeguard.evaluate` from `data/mergeguard.sqlite` (decision D-013). "
        "**Dev only.** Held-out is refused by the code, so nothing here is a claim.",
        "",
        "## Data",
        f"- {len(commits)} dev PR commits with a full attempt-1 run (the time set); {failing} of them have a "
        "PR-induced failure (the recall set, labels per D-012).",
        f"- Summed test time per commit: median {statistics.median([c.total for c in commits]):,.0f} s. "
        + (f"pytest wall time: median {statistics.median(wall):,.0f} s." if wall else ""),
        "- A selector picks test files from the changed files and the test files present; it never sees "
        "outcomes or durations.",
        "",
        "## Time saved against recall",
        "Time saved is pooled over commits: 1 - (selected test time / full test time). Recall counts a "
        "failing commit as caught when at least one of its failing tests is in a selected file. Random rows "
        "are exact expectations.",
        "",
        *score_table(scores),
    ]
    lines += [
        "",
        f"With {failing} failing commits, one commit moves recall by "
        + (f"{100 / failing:.0f} points" if failing else "an undefined amount")
        + ". Even 100% here bounds true recall only above "
        + (f"{100 * rule_of_three(failing):.0f}%" if failing and rule_of_three(failing) else "0%")
        + " (rule of three), and this is dev data the rules were designed next to.",
        "",
        "## Fallbacks of the path and import rules",
        *[f"- {s.name}: " + (", ".join(f"{k} {v}" for k, v in sorted(s.fallback_reasons.items())) or "none")
          + f". A \"docs-only runs nothing\" policy (not adopted) would save "
          f"{100 * s.docs_only_fallback_seconds / s.total_seconds:.1f}% more test time."
          for s in scores if s.name.startswith(("C:", "D:", "S1")) and s.total_seconds],
        "",
        "## Missed failing commits (dev)",
        "| strategy | commit | failing tests not selected |",
        "|---|---|---|",
    ]
    pairs = [(f"C: near L{lvl}", near(lvl)) for lvl in NEAR_LEVELS]
    if any(c.context.imports is not None for c in commits):
        pairs += [(f"D: imports depth {d}", importing(d)) for d in IMPORT_DEPTHS]
        from mergeguard.selector import parts
        pairs += parts()
    for s_name, selector in pairs:
        for c in commits:
            if not c.failing:
                continue
            sel = selector(c.context)
            files = frozenset(c.file_seconds) if sel.files is None else sel.files
            if not (c.failing_files & files):
                lines.append(f"| {s_name} | `{c.sha[:10]}` | {len(c.failing)} in "
                             f"{', '.join('`' + f.replace('|', '/') + '`' for f in sorted(c.failing_files))} |")
    lines += ["", "## End-to-end"]
    if overhead is not None:
        lines.append(
            f"Install, checkout and collection are not saved: the median replay job takes "
            f"{statistics.median(jobs):,.0f} s, of which pytest is {statistics.median(wall):,.0f} s. Saving a "
            "fraction f of test time saves about f x pytest time of the job, so the job-level saving is "
            f"about {100 * statistics.median(wall) / statistics.median(jobs):.0f}% of the test-time figure. "
            "(Test time is summed per test; under pytest-xdist the wall clock is shorter.)")
    else:
        lines.append("No job timings available.")
    lines.append("")
    return "\n".join(lines)


def _main() -> None:
    p = argparse.ArgumentParser(prog="python -m mergeguard.evaluate")
    p.add_argument("--db", default=str(db.DEFAULT_PATH))
    p.add_argument("--repo", required=True, choices=sorted(REPOS))
    args = p.parse_args()
    repo = REPOS[args.repo]
    conn = db.init_db(args.db)
    repo_id = conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (args.repo,)).fetchone()[0]
    commits = load_commits(conn, repo_id, "dev")
    scores = run_all(commits)
    wall = [w for (w,) in conn.execute(
        "SELECT wall_seconds FROM test_runs WHERE repo_id = ? AND attempt = 1 AND status = 'ok'"
        " AND wall_seconds IS NOT NULL", (repo_id,))]
    from mergeguard.labeller import _job_seconds
    jobs = _job_seconds(conn, repo_id, repo)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = Path(REPORT_DIR) / f"baselines-dev-{args.repo.split('/')[1]}.md"
    out.write_text(render(args.repo, now, commits, scores, wall, jobs), encoding="utf-8")
    for s in scores:
        rec = "n/a" if s.recall is None else f"{100 * s.recall:.1f}%"
        print(f"{s.name:28} saved {100 * s.saved:5.1f}%  fallback {s.fallbacks:3}/{s.commits}  "
              f"recall {rec} ({_num(s.caught_commits)}/{s.failing_commits})")
    print(f"report written to {out}")
    conn.close()


if __name__ == "__main__":
    _main()
