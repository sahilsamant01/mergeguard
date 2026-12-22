"""Draw time saved against failing commits caught, from the stored dev and held-out results (D-020 7b).

Nothing is re-scored: the numbers come from the `heldout_runs` rows that `mergeguard.heldout` wrote once
(D-016), which hold both the dev and the held-out summaries. The database is opened read-only.

    python -m mergeguard.curve            # writes docs/reports/curve-<repo>.svg

One SVG per repo, two panels: dev (where S1 was tuned) and held-out (scored once). Each panel keeps its
own y scale, counts of failing commits caught, because "4 of 4" is honest where "100% recall" is not.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from mergeguard.heldout import HEADLINE, REPO_ROOT, exact_lower_bound

DEFAULT_DB = REPO_ROOT / "data" / "mergeguard.sqlite"
DEFAULT_OUT = REPO_ROOT / "docs" / "reports"

# Light-mode slots 1-3 of the reference categorical palette (validated all-pairs for scatter), in fixed order.
COLORS = {"s1": "#257de0", "imports": "#f47230", "path": "#00b894"}
NEUTRAL = "#8a8a8a"  # full suite and the random line: reference points, not contenders
INK, INK_2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
LEGEND = [("random", "random test files (no skill)"), ("path", "path rule (C)"), ("imports", "imports (D)"),
          ("s1", "S1 and its hub variants")]

W, H = 920, 420
PANEL_W, PANEL_H, TOP, LEFT, GAP = 340, 260, 70, 70, 110


def family(name: str) -> str | None:
    if name == "A: full suite":
        return "full"
    if name.startswith("random "):
        return "random"
    if name.startswith("C: "):
        return "path"
    if name.startswith("D: "):
        return "imports"
    if name.startswith("S1"):
        return "s1"
    return None


@dataclass(frozen=True)
class Point:
    name: str
    family: str
    saved: float
    caught: float
    n: int
    headline: bool


def points(rows: list[dict]) -> list[Point]:
    out = []
    for r in rows:
        fam = family(r["name"])
        if fam is None:
            raise ValueError(f"no family for strategy {r['name']!r}: add it to curve.family before drawing")
        if fam == "random":
            continue
        out.append(Point(r["name"], fam, r["saved"], r["caught_commits"], r["failing_commits"],
                         r["name"] == HEADLINE))
    return out


def random_line(rows: list[dict]) -> list[tuple[float, float]]:
    """The exact random expectations, as (saved, caught), from 0% saved upwards."""
    return sorted({(r["saved"], r["caught_commits"]) for r in rows if family(r["name"]) == "random"})


@dataclass(frozen=True)
class Panel:
    x0: float
    y0: float
    w: float
    h: float
    n: int

    def x(self, saved: float) -> float:
        return self.x0 + saved * self.w

    def y(self, caught: float) -> float:
        return self.y0 + self.h - (caught / self.n) * self.h if self.n else self.y0 + self.h


def _f(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def _text(x, y, s, size=12, fill=INK_2, anchor="start", weight="normal", halo=False) -> str:
    ring = f' stroke="{SURFACE}" stroke-width="4" paint-order="stroke"' if halo else ""
    return (f'<text x="{_f(x)}" y="{_f(y)}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}"{ring}>{escape(s)}</text>')


def _ticks(n: int) -> list[int]:
    step = 1 if n <= 8 else max(1, round(n / 6))
    ticks = list(range(0, n + 1, step))
    return ticks if ticks[-1] == n else ticks + [n]


def _panel(key: str, title: str, rows: list[dict], x0: float) -> str:
    pts = points(rows)
    n = pts[0].n if pts else 0
    p = Panel(x0, TOP, PANEL_W, PANEL_H, n)
    out = [f'<g class="panel" data-panel="{key}">', _text(x0, TOP - 22, title, 14, INK, weight="bold")]
    for t in _ticks(n):  # recessive grid and y labels
        y = p.y(t)
        out.append(f'<line x1="{_f(x0)}" y1="{_f(y)}" x2="{_f(x0 + PANEL_W)}" y2="{_f(y)}" stroke="{GRID}"/>')
        out.append(_text(x0 - 8, y + 4, str(t), 11, anchor="end"))
    for s in (0, 0.25, 0.5, 0.75, 1.0):
        out.append(_text(p.x(s), TOP + PANEL_H + 18, f"{round(s * 100)}%", 11, anchor="middle"))
    out.append(_text(x0 + PANEL_W / 2, TOP + PANEL_H + 38, "share of full-suite test time saved", 12,
                     anchor="middle"))
    out.append(f'<text transform="translate({_f(x0 - 40)},{_f(TOP + PANEL_H / 2)}) rotate(-90)" font-size="12" '
               f'fill="{INK_2}" text-anchor="middle">failing commits caught (of {n})</text>')
    line = random_line(rows)
    if line:
        d = " ".join(f"{_f(p.x(s))},{_f(p.y(c))}" for s, c in line)
        out.append(f'<polyline points="{d}" fill="none" stroke="{NEUTRAL}" stroke-width="2" '
                   f'stroke-dasharray="5 4"/>')
    for pt in sorted(pts, key=lambda q: (q.headline, q.family == "s1")):  # headline drawn last, on top
        color = COLORS.get(pt.family, NEUTRAL)
        r = 7 if pt.headline else 5
        tip = f"{pt.name}: {pt.saved * 100:.1f}% saved, {_f(pt.caught)} of {pt.n} caught"
        out.append(f'<circle class="pt {pt.family}" cx="{_f(p.x(pt.saved))}" cy="{_f(p.y(pt.caught))}" r="{r}" '
                   f'fill="{color}" stroke="{SURFACE}" stroke-width="2"><title>{escape(tip)}</title></circle>')
    head = next((q for q in pts if q.headline), None)
    if head:
        label = f"S1: {head.saved * 100:.1f}% saved, {_f(head.caught)} of {head.n} caught"
        below = head.caught >= head.n * 0.75  # near the top: put the label under the point, clear of the title
        out.append(_text(p.x(head.saved), p.y(head.caught) + (24 if below else -14), label, 12, INK,
                         anchor="middle", weight="bold", halo=True))
    out.append("</g>")
    return "\n".join(out)


def render(repo: str, results: dict) -> str:
    held_n = next((r["failing_commits"] for r in results["heldout"] if r["name"] == HEADLINE), 0)
    bound = exact_lower_bound(held_n, held_n) if held_n else 0.0
    left2 = LEFT + PANEL_W + GAP
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'font-family="-apple-system, Segoe UI, Helvetica, Arial, sans-serif" role="img" '
        f'aria-label="{escape(repo)}: test time saved against failing commits caught, dev and held-out">',
        f'<rect width="{W}" height="{H}" fill="{SURFACE}"/>',
        _text(LEFT - 40, 26, f"{repo}: test time saved vs failing commits caught", 16, INK, weight="bold"),
        _panel("dev", "Dev (S1 was tuned here)", results["dev"], LEFT),
        _panel("heldout", "Held-out (scored once, never tuned on)", results["heldout"], left2),
    ]
    lx, ly = LEFT - 40, H - 30
    for key, label in LEGEND:
        if key == "random":
            parts.append(f'<line x1="{lx}" y1="{ly - 4}" x2="{lx + 22}" y2="{ly - 4}" stroke="{NEUTRAL}" '
                         f'stroke-width="2" stroke-dasharray="5 4"/>')
        else:
            parts.append(f'<circle cx="{lx + 11}" cy="{ly - 4}" r="5" fill="{COLORS[key]}"/>')
        parts.append(_text(lx + 28, ly, label, 12))
        lx += 28 + 6.4 * len(label) + 28
    parts.append(_text(LEFT - 40, H - 10, f"Held-out has only {held_n} failing commits: recall is shown above "
                       f"about {round(bound * 100)}% (95% confidence), not the 99% target. Grey dot: full suite.",
                       11))
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def connect_ro(path: str | Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True)


def stored(path: str | Path) -> list[tuple[str, dict]]:
    conn = connect_ro(path)
    try:
        rows = conn.execute("SELECT r.full_name, h.results FROM heldout_runs h JOIN repos r USING (repo_id) "
                            "ORDER BY r.full_name").fetchall()
    finally:
        conn.close()
    return [(name, json.loads(res)) for name, res in rows]


def out_name(repo: str) -> str:
    return "curve-" + re.sub(r"[^a-z0-9-]", "-", repo.split("/")[-1].lower()) + ".svg"


def main(db: str | Path = DEFAULT_DB, out: str | Path = DEFAULT_OUT) -> list[Path]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for repo, res in stored(db):
        p = out / out_name(repo)
        p.write_text(render(repo, res))
        written.append(p)
    return written


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args()
    for p in main(a.db, a.out):
        print(p.relative_to(REPO_ROOT) if p.is_relative_to(REPO_ROOT) else p)
