"""Tests for the static import scan and baseline D (decision D-014).

A tiny package, committed to a real git repo in tmp_path and bare-cloned the
way data/raw/git is. Nothing in it is ever imported or run by the scanner.
"""

import dataclasses
import subprocess

import pytest

from mergeguard import db, evaluate, imports
from mergeguard.repos import RICH

FILES = {
    "pkg/__init__.py": "from .core import *\nfrom .util import helper\n",
    "pkg/core/__init__.py": "from .power import Pow\nfrom .base import *\n",
    "pkg/core/power.py": "from pkg.core.base import Base\nclass Pow: pass\n",
    "pkg/core/base.py": "class Base: pass\n",
    "pkg/util.py": "def helper():\n    from pkg.core import power\n",
    "pkg/printing/__init__.py": "",
    "pkg/printing/pycode.py": "from ..core.power import Pow\n",
    "pkg/printing/tests/test_pycode.py": "from pkg.printing.pycode import x\n",
    "pkg/core/tests/test_power.py": "from pkg.core import Pow\n",
    "pkg/tests/test_top.py": "from pkg import helper\n",
    "pkg/tests/test_star.py": "from pkg import Base\n",
    "pkg/broken.py": "def (\n",
    "pkg/tests/test_broken.py": "def (\n",
    "README.md": "not python\n",
}
TESTS = frozenset(p for p in FILES if "/tests/" in p)


@pytest.fixture
def graph():
    return imports.Graph({p: imports.parse_imports(t.encode()) for p, t in FILES.items() if p.endswith(".py")})


# --- parsing --------------------------------------------------------------------------------------


def test_parse_finds_every_import_including_inside_functions():
    assert imports.parse_imports(FILES["pkg/util.py"].encode()) == [(0, "pkg.core", ("power",))]
    assert imports.parse_imports(b"import a.b,\n") is None  # bad syntax
    assert imports.parse_imports(b"import a.b, c\nfrom . import d\nfrom ..x import *") == [
        (0, "a.b", ()), (0, "c", ()), (1, "", ("d",)), (2, "x", ("*",))]


def test_oversized_or_invalid_files_are_unparseable():
    assert imports.parse_imports(b"#" * (imports.MAX_BYTES + 1)) is None
    assert imports.parse_imports(b"\x00\x01") is None
    assert imports.parse_imports(b"(" * 100_000) is None  # deep nesting
    assert imports.parse_imports(b"-" * 200_000 + b"1") is None  # MemoryError inside the parser
    assert imports.parse_imports(b"a" + b".b" * 300_000) is None  # RecursionError


@pytest.mark.parametrize("path, name", [("a/b/c.py", "a.b.c"), ("a/b/__init__.py", "a.b"), ("x.py", "x"),
                                        ("a-b/c.py", None), ("a/b.txt", None)])
def test_module_names_come_from_paths(path, name):
    assert imports.module_name(path) == name


# --- resolution -----------------------------------------------------------------------------------


def test_from_package_import_name_follows_the_reexport_to_its_module(graph):
    # Pow comes from .power; core/__init__ also star-imports .base, which MAY provide Pow,
    # so base.py counts too (conservative: a missed edge could skip a failing test).
    assert graph.edges["pkg/core/tests/test_power.py"] == {
        "pkg/core/__init__.py", "pkg/__init__.py", "pkg/core/power.py", "pkg/core/base.py"}


def test_star_reexports_are_followed(graph):
    assert graph.edges["pkg/tests/test_star.py"] == {"pkg/__init__.py", "pkg/core/__init__.py", "pkg/core/base.py"}


def test_relative_imports_resolve_against_the_package(graph):
    assert graph.edges["pkg/printing/pycode.py"] == {"pkg/core/power.py", "pkg/core/__init__.py"}


def test_from_package_import_submodule_and_function_level_imports(graph):
    assert graph.edges["pkg/util.py"] == {"pkg/core/power.py", "pkg/core/__init__.py", "pkg/__init__.py"}


def test_unparseable_files_are_known(graph):
    assert graph.unparseable == {"pkg/broken.py", "pkg/tests/test_broken.py"}


def test_importers_within_depth(graph):
    power = {"pkg/core/power.py"}
    assert graph.importers_within(power, 1) & TESTS == {"pkg/core/tests/test_power.py"}
    assert graph.importers_within(power, 2) & TESTS == {
        "pkg/core/tests/test_power.py", "pkg/printing/tests/test_pycode.py", "pkg/tests/test_top.py",
        "pkg/tests/test_star.py"}
    assert graph.importers_within(power, 0) == set()


# --- baseline D -----------------------------------------------------------------------------------


def ctx(graph, *changed):
    return evaluate.Context(tuple(evaluate.Changed(p, t) for p, t in changed), TESTS, graph)


def test_depth_1_selects_direct_importers_and_unparseable_tests(graph):
    sel = evaluate.importing(1)(ctx(graph, ("pkg/core/power.py", "modified")))
    assert sel.files == {"pkg/core/tests/test_power.py", "pkg/tests/test_broken.py"}


def test_a_changed_file_that_does_not_parse_runs_everything(graph):
    sel = evaluate.importing(3)(ctx(graph, ("pkg/broken.py", "modified")))
    assert sel == evaluate.Selection(None, "changed file does not parse")


def test_no_scanned_source_runs_everything():
    sel = evaluate.importing(1)(evaluate.Context((evaluate.Changed("pkg/core/power.py", "modified"),), TESTS))
    assert sel == evaluate.Selection(None, "source not scanned")


def test_near_rule_fallbacks_still_apply(graph):
    assert evaluate.importing(1)(ctx(graph, ("setup.cfg", "modified"))).files is None
    assert evaluate.importing(1)(ctx(graph, ("pkg/core/power.py", "deleted"))).files is None
    assert evaluate.importing(1)(ctx(graph, ("README.md", "modified"))) == evaluate.Selection(None, "empty selection")


def test_changed_test_files_are_selected_without_sources(graph):
    sel = evaluate.importing(1)(ctx(graph, ("pkg/tests/test_top.py", "modified")))
    assert sel.files == {"pkg/tests/test_top.py"}  # no source changed: unparseable tests not added


def test_depth_1_plus_near_adds_the_nearest_tests_dir(graph):
    sel = evaluate.importing(1, with_near=True)(ctx(graph, ("pkg/core/base.py", "modified")))
    # direct importers of base.py, via star re-exports: test_star, test_top (and test_power);
    # near L2 adds pkg/core/tests/; the unparseable test always runs
    assert sel.files == {"pkg/core/tests/test_power.py", "pkg/tests/test_star.py", "pkg/tests/test_top.py",
                         "pkg/tests/test_broken.py"}
    alone = evaluate.importing(1)(ctx(graph, ("pkg/printing/__init__.py", "modified")))
    with_near = evaluate.importing(1, with_near=True)(ctx(graph, ("pkg/printing/__init__.py", "modified")))
    assert "pkg/printing/tests/test_pycode.py" in alone.files  # imports pkg.printing.pycode: parent runs
    assert with_near.files >= alone.files


# --- the scanner, on a real git repo --------------------------------------------------------------


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def clone(tmp_path):
    work = tmp_path / "work"
    for path, text in FILES.items():
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_text(text)
    git(tmp_path, "init", "-q", str(work))
    git(work, "add", "-A")
    git(work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "one")
    (work / "pkg/core/base.py").write_text("class Base: pass\nimport pkg.util\n")
    git(work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-am", "two")
    shas = subprocess.run(["git", "rev-list", "--reverse", "HEAD"], cwd=work, capture_output=True, text=True,
                          check=True).stdout.split()
    root = tmp_path / "git"
    repo = dataclasses.replace(RICH, full_name="o/r")
    git(tmp_path, "clone", "-q", "--bare", str(work), str(imports.git_dir(repo, root)))
    return root, repo, shas


@pytest.fixture
def conn(tmp_path):
    c = db.init_db(tmp_path / "i.sqlite")
    c.execute("INSERT INTO repos (repo_id, full_name, default_branch) VALUES (1, 'o/r', 'main')")
    c.commit()
    yield c
    c.close()


def test_scan_stores_trees_and_parses_each_blob_once(conn, clone, monkeypatch, graph):
    root, repo, shas = clone
    monkeypatch.setattr(imports, "fetch_missing", lambda gd, r, s: 0)  # no network in tests
    counts = imports.scan(conn, 1, repo, shas, root, now="2026-12-21T00:00:00Z")
    distinct = len({t for p, t in FILES.items() if p.endswith(".py")})  # identical files share a blob
    assert counts == {"scanned": 2, "missing": 0, "new blobs": distinct + 1, "fetch failures": 0}
    first = imports.load_graph(conn, 1, shas[0])
    assert first.edges == graph.edges and first.unparseable == graph.unparseable
    second = imports.load_graph(conn, 1, shas[1])
    assert second.edges["pkg/core/base.py"] == {"pkg/util.py", "pkg/__init__.py"}
    assert imports.scan(conn, 1, repo, shas, root)["scanned"] == 0  # idempotent


def test_a_commit_the_clone_lacks_is_recorded_missing(conn, clone, monkeypatch):
    root, repo, _ = clone
    monkeypatch.setattr(imports, "fetch_missing", lambda gd, r, s: len(s))
    counts = imports.scan(conn, 1, repo, ["f" * 40], root)
    assert counts["missing"] == 1 and imports.load_graph(conn, 1, "f" * 40) is None


def test_fetch_asks_the_public_upstream_by_sha_only(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(imports, "has_commit", lambda gd, s: False)
    monkeypatch.setattr(imports, "_git", lambda gd, *a, **k: calls.append(a))
    repo = dataclasses.replace(RICH, full_name="o/r")
    imports.fetch_missing(tmp_path, repo, ["a" * 40, "not-a-sha; rm -rf /"])
    assert calls == [("fetch", "--quiet", "--no-tags", "https://github.com/o/r.git", "a" * 40)]


def test_near_finding_nothing_does_not_force_the_full_suite(graph):
    # Only pkg/printing/tests/test_pycode.py exists: near L2 finds no tests dir for pkg/core/power.py,
    # but pycode imports power, so depth 2 reaches test_pycode. The union must not turn that into FULL.
    only = frozenset({"pkg/printing/tests/test_pycode.py"})
    c = evaluate.Context((evaluate.Changed("pkg/core/power.py", "modified"),), only, graph)
    assert evaluate.near(2)(c) == evaluate.Selection(None, "empty selection")
    assert evaluate.importing(2, with_near=True)(c).files == only


def test_symlinks_are_not_read_as_python(conn, clone, monkeypatch, tmp_path):
    root, repo, _ = clone
    work = tmp_path / "work"
    (work / "pkg/link.py").symlink_to("util.py")
    git(work, "add", "-A")
    git(work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "link")
    git(root / "o__r.git", "fetch", "-q", str(work), "+HEAD:refs/heads/link")
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True).stdout.strip()
    monkeypatch.setattr(imports, "fetch_missing", lambda gd, r, s: 0)
    imports.scan(conn, 1, repo, [sha], root)
    assert "pkg/link.py" not in imports.load_graph(conn, 1, sha).files


def test_near_adds_tests_the_import_graph_does_not_reach(graph):
    extra = "pkg/core/tests/test_unrelated.py"  # imports nothing of pkg.core.base
    c = evaluate.Context((evaluate.Changed("pkg/core/base.py", "modified"),), TESTS | {extra}, graph)
    assert extra not in evaluate.importing(1)(c).files
    assert extra in evaluate.importing(1, with_near=True)(c).files
