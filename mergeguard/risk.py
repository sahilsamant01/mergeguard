"""Risk score, build step 5 (decision D-018).

A points score, 0-100, from what is known when a commit is pushed: the changed files with their
line counts, and the commit's static import graph (D-014). No outcomes, durations or test history.
The weights were written in D-018 before any dev commit was scored, and are not tuned on dev.

    source lines changed           5 x log2(1 + additions + deletions of source files), max 40
    source files changed           5 each, max 20
    test files changed             5 each, max 15   (a new or edited test can fail)
    widely imported source changed 25 if a changed source file is directly imported by >= 15% of
                                   the test files (the S1 hub rule), else 10 at >= 5%
    config or CI changed           20 (conftest.py, setup.py, setup.cfg, pyproject.toml, tox.ini,
                                   pytest.ini, requirements*, .github/)
    source file deleted or renamed 10
    changed file does not parse    10

Bands: low < 20, medium 20-49, high >= 50. The reasons are what an LLM may later put into words;
they are not produced by one.

Frozen once the dev report is written: any weight change needs a new DECISIONS entry (D-018).
"""

from __future__ import annotations

import math
import posixpath
from dataclasses import dataclass

from mergeguard.evaluate import Context, Selection, Selector, classify
from mergeguard.selector import s1

MEDIUM = 20
HIGH = 50
GATE_THRESHOLD = HIGH  # a-priori choice in D-018; the dev report also shows 30 and 70
HUB = 0.15
WIDE = 0.05
CONFIG_NAMES = frozenset({"conftest.py", "setup.py", "setup.cfg", "pyproject.toml", "tox.ini", "pytest.ini"})


@dataclass(frozen=True)
class Risk:
    score: int
    band: str
    reasons: tuple[tuple[str, int], ...]  # (reason, points), largest first


def band(value: int) -> str:
    return "high" if value >= HIGH else "medium" if value >= MEDIUM else "low"


def is_config(path: str) -> bool:
    name = posixpath.basename(path)
    return name in CONFIG_NAMES or name.startswith("requirements") or path.startswith(".github/")


def score(ctx: Context) -> Risk:
    kinds = {c.path: classify(c.path) for c in ctx.changed}
    sources = [c for c in ctx.changed if kinds[c.path] == "source"]
    tests = [c for c in ctx.changed if kinds[c.path] == "test"]
    lines = sum(c.additions + c.deletions for c in sources)

    found: list[tuple[str, int]] = [
        ("source lines changed", min(40, round(5 * math.log2(1 + lines)))),
        ("source files changed", min(20, 5 * len(sources))),
        ("test files changed", min(15, 5 * len(tests))),
    ]
    graph = ctx.imports
    if graph is None:
        found.append(("imports not scanned", 0))
    else:
        fan_in = 0
        if ctx.test_files:
            for c in sources:
                importers = graph.importers_within({c.path}, 1) & ctx.test_files
                if len(importers) >= HUB * len(ctx.test_files):
                    fan_in = 25
                    break
                if len(importers) >= WIDE * len(ctx.test_files):
                    fan_in = 10
        found.append(("widely imported source changed", fan_in))
    found.append(("config or CI changed", 20 if any(is_config(c.path) for c in ctx.changed) else 0))
    found.append(("source file deleted or renamed",
                  10 if any(c.change_type in ("deleted", "renamed") for c in sources) else 0))
    if graph is not None:
        found.append(("changed file does not parse",
                      10 if any(c.path in graph.unparseable for c in ctx.changed) else 0))

    reasons = tuple(sorted(((r, p) for r, p in found if p or r == "imports not scanned"), key=lambda x: -x[1]))
    total = min(100, sum(p for _, p in reasons))
    return Risk(total, band(total), reasons)


def gated(threshold: int = GATE_THRESHOLD, base: Selector | None = None) -> Selector:
    """S1, except that a commit scoring at or above `threshold` runs the full suite."""
    inner = base or s1()

    def select(ctx: Context) -> Selection:
        if score(ctx).score >= threshold:
            return Selection(None, "high risk")
        return inner(ctx)

    return select
