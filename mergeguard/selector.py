"""Selector S1, build step 4 (decision D-015).

    D1           changed test files + tests that directly import a changed source file (D-014)
    tree readers + tests that walk or list the filesystem, whenever a source file changes:
                 they may read any file without importing it (detected statically per commit)
    hub fallback FULL when a changed source file is directly imported by >= 15% of the
                 commit's test files: a safety prior ("when confidence is low, run the full
                 suite"), not a value tuned on dev

All fallbacks of the baselines stay (inert / config / other files, deleted or renamed
source, unparseable changes, unscanned source, empty selection).

S1 is frozen once built: after held-out has been scored (D-016) nothing here changes.
"""

from __future__ import annotations

from mergeguard.evaluate import Context, Selection, Selector, classify, importing

HUB_FRACTION = 0.15


def s1(readers: bool = True, hub_fraction: float | None = HUB_FRACTION) -> Selector:
    base = importing(1)

    def select(ctx: Context) -> Selection:
        sel = base(ctx)
        if sel.files is None:
            return sel  # every baseline fallback, including "source not scanned"
        graph = ctx.imports
        sources = {c.path for c in ctx.changed if classify(c.path) == "source"}
        if hub_fraction is not None and ctx.test_files:
            for path in sorted(sources):
                importers = graph.importers_within({path}, 1) & ctx.test_files
                if len(importers) >= hub_fraction * len(ctx.test_files):
                    return Selection(None, "hub module changed")
        files = set(sel.files)
        if readers and sources:
            files |= graph.tree_readers & ctx.test_files
        return Selection(frozenset(files), "selected")

    return select


def parts() -> list[tuple[str, Selector]]:
    """S1 and its parts, reported side by side (D-015)."""
    return [
        ("S1 part: D1 + tree readers", s1(readers=True, hub_fraction=None)),
        ("S1: D1 + tree readers + hub 15%", s1()),
    ]


def hub_curve() -> list[tuple[str, Selector]]:
    return [(f"S1 with hub {round(100 * f)}%", s1(hub_fraction=f)) for f in (0.05, 0.10, 0.25, 0.40)]
