"""Tests for selector S1 (build step 4, decision D-015), on the synthetic package of test_imports."""

import pytest

from mergeguard import evaluate, imports, selector
from test_imports import FILES, TESTS, clone, conn, git  # noqa: F401  (fixtures)


@pytest.fixture
def graph():
    parsed = {p: imports.parse_imports(t.encode()) for p, t in FILES.items() if p.endswith(".py")}
    return imports.Graph(parsed, frozenset({"pkg/tests/test_top.py"}))


def ctx(graph, *changed, tests=TESTS):
    return evaluate.Context(tuple(evaluate.Changed(p, t) for p, t in changed), tests, graph)


# --- detection -------------------------------------------------------------------------------------


@pytest.mark.parametrize("src, expected", [
    ("import os\nfor d in os.walk('.'): pass", True),
    ("import glob\nglob.glob('*.py')", True),
    ("from pathlib import Path\nPath('.').rglob('*.py')", True),
    ("from os import listdir\nlistdir('.')", True),
    ("def f():\n    import os\n    return os.scandir('.')", True),
    ("walker = 1\nos.path.join('a')", False),
    ("def (", False),
])
def test_tree_readers_are_detected_from_the_syntax_tree(src, expected):
    assert imports.reads_tree(src.encode()) is expected


# --- the selector ------------------------------------------------------------------------------------

NO_HUB = dict(hub_fraction=None)


def test_tree_readers_run_whenever_source_changes(graph):
    sel = selector.s1(**NO_HUB)(ctx(graph, ("pkg/core/power.py", "modified")))
    assert sel.files == {"pkg/core/tests/test_power.py", "pkg/tests/test_broken.py", "pkg/tests/test_top.py"}
    off = selector.s1(readers=False, **NO_HUB)(ctx(graph, ("pkg/core/power.py", "modified")))
    assert "pkg/tests/test_top.py" not in off.files


def test_tree_readers_are_not_added_when_only_tests_change(graph):
    sel = selector.s1(**NO_HUB)(ctx(graph, ("pkg/tests/test_star.py", "modified")))
    assert sel.files == {"pkg/tests/test_star.py"}


@pytest.mark.parametrize("fraction, full", [(0.2, True), (0.15, True), (0.25, False), (None, False)])
def test_hub_fallback_at_and_around_the_threshold(graph, fraction, full):
    # power.py has 1 direct test importer out of 5 test files: 20%
    sel = selector.s1(hub_fraction=fraction)(ctx(graph, ("pkg/core/power.py", "modified")))
    assert (sel == evaluate.Selection(None, "hub module changed")) is full


def test_baseline_fallbacks_come_first(graph):
    assert selector.s1()(evaluate.Context((evaluate.Changed("pkg/core/power.py", "modified"),), TESTS)) == \
        evaluate.Selection(None, "source not scanned")
    assert selector.s1()(ctx(graph, ("pkg/broken.py", "modified"))).reason == "changed file does not parse"


def test_the_default_is_the_frozen_d015_rule():
    assert selector.HUB_FRACTION == 0.15
    assert [n for n, _ in selector.parts()] == ["S1 part: D1 + tree readers", "S1: D1 + tree readers + hub 15%"]


# --- storage ---------------------------------------------------------------------------------------


def test_scan_stores_tree_reader_flags_and_backfills_them(conn, clone, monkeypatch, tmp_path):  # noqa: F811
    root, repo, shas = clone
    work = tmp_path / "work"
    (work / "pkg/tests/test_walk.py").write_text("import os\nos.walk('.')\n")
    git(work, "add", "-A")
    git(work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "walk")
    git(root / "o__r.git", "fetch", "-q", str(work), "+HEAD:refs/heads/walk")
    import subprocess
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True).stdout.strip()
    monkeypatch.setattr(imports, "fetch_missing", lambda gd, r, s: 0)
    imports.scan(conn, 1, repo, [sha], root)
    assert imports.load_graph(conn, 1, sha).tree_readers == {"pkg/tests/test_walk.py"}
    conn.execute("DELETE FROM blob_reads_tree")
    assert imports.load_graph(conn, 1, sha).tree_readers == frozenset()
    assert imports.backfill_reads_tree(conn, 1, repo, root) > 0
    assert imports.load_graph(conn, 1, sha).tree_readers == {"pkg/tests/test_walk.py"}
    assert imports.backfill_reads_tree(conn, 1, repo, root) == 0


def test_only_test_files_are_added_as_tree_readers():
    parsed = {p: imports.parse_imports(t.encode()) for p, t in FILES.items() if p.endswith(".py")}
    g = imports.Graph(parsed, frozenset({"pkg/util.py", "pkg/tests/test_top.py"}))  # util.py also walks
    sel = selector.s1(hub_fraction=None)(ctx(g, ("pkg/core/power.py", "modified")))
    assert "pkg/util.py" not in sel.files and "pkg/tests/test_top.py" in sel.files


# S1 is frozen (D-015): held-out is scored once, in D-016, against exactly this code.
# Changing selector.py must fail here until a new DECISIONS entry says why and updates this digest.
FROZEN_S1_SHA256 = "3dec4c5342c985f49279da1f524d5715c95cb1ac59e0c3ba06d6d805031b96da"


def test_selector_s1_is_frozen():
    import hashlib
    from pathlib import Path
    digest = hashlib.sha256(Path(selector.__file__).read_bytes()).hexdigest()
    assert digest == FROZEN_S1_SHA256, "selector.py changed after D-015 froze S1: write a DECISIONS entry first"
