"""The time-saved vs failures-caught curve (D-020 7b): drawn from stored results only."""
import json
import sqlite3
import xml.etree.ElementTree as ET

import pytest

from mergeguard import curve

SVG = "{http://www.w3.org/2000/svg}"


def summary(name, saved, caught, n=4, fallbacks=0):
    return {"name": name, "saved": saved, "caught_commits": caught, "failing_commits": n, "fallbacks": fallbacks}


def results(dev_n=8, held_n=4):
    def panel(n, s1_saved, s1_caught):
        return [
            summary("A: full suite", 0.0, n, n, fallbacks=100),
            summary("random 10% of test files", 0.9, 0.1 * n, n),
            summary("random 50% of test files", 0.5, 0.5 * n, n),
            summary("random 100% of test files", 0.0, n, n),
            summary("C: near L2", 0.787, n / 2, n),
            summary("D: imports depth 1", 0.681, n, n),
            summary("D: imports depth 2", 0.212, n, n),
            summary("S1 part: D1 + tree readers", 0.68, n, n),
            summary("S1: D1 + tree readers + hub 15%", s1_saved, s1_caught, n),
            summary("S1 with hub 5%", 0.571, n, n),
        ]
    return {"dev": panel(dev_n, 0.723, dev_n), "heldout": panel(held_n, 0.669, held_n)}


# --- families ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name, family", [
    ("A: full suite", "full"),
    ("random 30% of test files", "random"),
    ("C: near L0", "path"),
    ("D: imports depth 3", "imports"),
    ("D: imports depth 1 + near L2", "imports"),
    ("S1 part: D1 + tree readers", "s1"),
    ("S1: D1 + tree readers + hub 15%", "s1"),
    ("S1 with hub 40%", "s1"),
    ("something new", None),
    ("Speculative rule", None),
])
def test_each_strategy_belongs_to_one_family(name, family):
    assert curve.family(name) == family


def test_points_keep_counts_and_mark_the_headline():
    pts = curve.points(results()["heldout"])
    names = [p.name for p in pts]
    assert "random 10% of test files" not in names  # random is drawn as a line, not points
    head = [p for p in pts if p.headline]
    assert len(head) == 1 and head[0].name == curve.HEADLINE
    assert (head[0].saved, head[0].caught, head[0].n) == (0.669, 4, 4)


def test_unknown_strategies_are_refused_not_dropped():
    with pytest.raises(ValueError, match="something new"):
        curve.points([summary("something new", 0.5, 1)])


def test_the_random_line_runs_through_the_exact_expectations_in_order():
    line = curve.random_line(results()["heldout"])
    assert line == [(0.0, 4), (0.5, 2.0), (0.9, 0.4)]


# --- geometry ------------------------------------------------------------------------------------------


def test_scales_put_zero_and_full_at_the_plot_edges():
    p = curve.Panel(x0=100, y0=50, w=300, h=200, n=4)
    assert p.x(0.0) == 100 and p.x(1.0) == 400
    assert p.y(0) == 250 and p.y(4) == 50
    assert p.y(2) == 150


def test_small_panels_tick_every_commit_and_big_ones_always_show_the_total():
    assert curve._ticks(8) == list(range(9))
    assert curve._ticks(4) == [0, 1, 2, 3, 4]
    big = curve._ticks(13)
    assert big[0] == 0 and big[-1] == 13 and len(big) < 14


# --- the drawing ---------------------------------------------------------------------------------------


def parse(svg):
    return ET.fromstring(svg)


def texts(root):
    return ["".join(t.itertext()) for t in root.iter(f"{SVG}text")]


def test_the_svg_is_valid_and_has_two_separate_panels():
    root = parse(curve.render("sympy/sympy", results()))
    panels = [g for g in root.iter(f"{SVG}g") if g.get("class") == "panel"]
    assert [g.get("data-panel") for g in panels] == ["dev", "heldout"]
    t = texts(root)
    assert any("Dev" in x and "tuned" in x for x in t)
    assert any("Held-out" in x and "scored once" in x for x in t)


def test_the_headline_is_labelled_with_counts_not_a_percent_recall():
    t = texts(parse(curve.render("sympy/sympy", results())))
    assert "S1: 66.9% saved, 4 of 4 caught" in t
    assert "S1: 72.3% saved, 8 of 8 caught" in t
    assert not any("100%" in x and "recall" in x.lower() for x in t)


def test_the_small_sample_caveat_is_in_the_figure():
    t = " ".join(texts(parse(curve.render("sympy/sympy", results()))))
    assert "4 failing commits" in t and "47%" in t


def test_each_panel_has_its_own_y_scale():
    root = parse(curve.render("sympy/sympy", results(dev_n=8, held_n=4)))
    by_panel = {g.get("data-panel"): texts(g) for g in root.iter(f"{SVG}g") if g.get("class") == "panel"}
    assert "8" in by_panel["dev"] and "8" not in by_panel["heldout"]
    assert "4" in by_panel["heldout"]


def test_every_point_has_a_tooltip_title_and_a_family_class():
    root = parse(curve.render("sympy/sympy", results()))
    dots = [c for c in root.iter(f"{SVG}circle") if c.get("class", "").startswith("pt ")]
    assert len(dots) == 2 * 7
    for c in dots:
        assert c.find(f"{SVG}title") is not None
        assert c.get("class").split()[1] in {"full", "path", "imports", "s1"}


def test_the_legend_names_every_family_drawn():
    t = texts(parse(curve.render("sympy/sympy", results())))
    for label in ("random test files (no skill)", "path rule (C)", "imports (D)", "S1 and its hub variants"):
        assert label in t


def test_names_are_escaped():
    r = results()
    r["heldout"][4]["name"] = "C: near <L2> & co"
    root = parse(curve.render("a/b", r))  # would not parse if unescaped
    assert any("<L2> & co" in (c.findtext(f"{SVG}title") or "") for c in root.iter(f"{SVG}circle"))


def test_rendering_is_deterministic():
    assert curve.render("sympy/sympy", results()) == curve.render("sympy/sympy", results())


# --- reading the stored run ----------------------------------------------------------------------------


def make_db(tmp_path, rows):
    path = tmp_path / "m.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE repos (repo_id INTEGER PRIMARY KEY, full_name TEXT, default_branch TEXT)")
    conn.execute("CREATE TABLE heldout_runs (repo_id INTEGER, git_head TEXT, selector_sha256 TEXT, ran_at TEXT,"
                 " results TEXT)")
    for i, (name, res) in enumerate(rows, 1):
        conn.execute("INSERT INTO repos VALUES (?, ?, 'main')", (i, name))
        conn.execute("INSERT INTO heldout_runs VALUES (?, 'h', 's', 't', ?)", (i, json.dumps(res)))
    conn.commit()
    conn.close()
    return path


def test_stored_reads_every_repo_with_a_held_out_run(tmp_path):
    path = make_db(tmp_path, [("Textualize/rich", results()), ("sympy/sympy", results())])
    got = curve.stored(path)
    assert [name for name, _ in got] == ["Textualize/rich", "sympy/sympy"]


def test_stored_opens_the_database_read_only(tmp_path):
    path = make_db(tmp_path, [("sympy/sympy", results())])
    before = path.read_bytes()
    curve.stored(path)
    assert path.read_bytes() == before
    with pytest.raises(sqlite3.OperationalError):
        curve.connect_ro(path).execute("CREATE TABLE x (a)")


def test_main_writes_one_svg_per_repo(tmp_path):
    path = make_db(tmp_path, [("Textualize/rich", results()), ("sympy/sympy", results())])
    out = tmp_path / "out"
    written = curve.main(path, out)
    assert sorted(p.name for p in written) == ["curve-rich.svg", "curve-sympy.svg"]
    for p in written:
        parse(p.read_text())
