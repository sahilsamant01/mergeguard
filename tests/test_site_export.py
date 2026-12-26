"""Tests for the results site's data export (decision D-022), on the synthetic world of test_evaluate."""

import json
import sqlite3

import pytest

from mergeguard import evaluate, heldout, site_export
from mergeguard.imports import Graph
from test_evaluate import FILES, NOW, conn  # noqa: F401  (fixture)

HEAD = "a" * 40
GRAPH = Graph({"pkg/a/mod.py": [], "pkg/b/sub/x.py": [],
               "pkg/a/tests/test_mod.py": [(0, "pkg.a.mod", ("f",))],
               "pkg/a/tests/test_other.py": [], "pkg/b/sub/tests/test_x.py": [(0, "pkg.b.sub.x", ("f",))],
               "pkg/b/tests/test_y.py": [], "tests/test_top.py": None},
              frozenset({"pkg/b/tests/test_y.py"}))


@pytest.fixture
def world(conn, monkeypatch):  # noqa: F811
    """The dev commits with an import graph, and a stored run whose dev totals are the real ones."""
    monkeypatch.setattr(evaluate, "load_graph", lambda *a: GRAPH)
    # five test files: one importer is already 20% of them, so lift the hub rule for this small world
    real = site_export.selector.s1
    monkeypatch.setattr(site_export.selector, "s1", lambda *a, **k: real(hub_fraction=0.5))
    monkeypatch.setattr(heldout.selector, "parts", lambda: [(heldout.HEADLINE, real(hub_fraction=0.5))])
    dev = [heldout._summary(s) for s in evaluate.run_all(evaluate.load_commits(conn, 1))]
    store(conn, dev)
    return conn


def store(c, dev, digest=None):
    held = [d | {"failing_commits": 4, "caught_commits": 4.0} for d in dev]
    c.execute("INSERT INTO heldout_runs VALUES (1, ?, ?, ?, ?)",
              (HEAD, digest or heldout.selector_digest(), NOW, json.dumps({"dev": dev, "heldout": held})))
    c.commit()


def by_sha(data):
    return {r["sha"]: r for r in data["commits"]}


def test_only_dev_commits_are_exported(world):
    data = site_export.build(world, 1, "o/r")
    assert set(by_sha(data)) == {"h1", "h2", "h3", "h3b"} and data["explorer_split"] == "dev"
    assert "h4" not in json.dumps(data["commits"])


def test_heldout_commits_are_never_asked_for(world, monkeypatch):
    asked = []
    real = evaluate.load_commits
    monkeypatch.setattr(evaluate, "load_commits", lambda c, r, split="dev", **k: asked.append(split) or real(c, r, split, **k))
    site_export.build(world, 1, "o/r")
    assert asked == ["dev"]


def test_each_pick_says_which_rule_made_it(world):
    data = site_export.build(world, 1, "o/r")
    named = {why: [data["test_paths"][i] for i in ids] for why, ids in by_sha(data)["h3"]["picked"].items()}
    assert named == {"changed": ["pkg/b/sub/tests/test_x.py"], "unparseable": ["tests/test_top.py"],
                     "reads files": ["pkg/b/tests/test_y.py"]}
    named = {why: [data["test_paths"][i] for i in ids] for why, ids in by_sha(data)["h1"]["picked"].items()}
    assert named["imports"] == ["pkg/a/tests/test_mod.py"]


def test_failures_say_who_caught_them(world):
    r = by_sha(site_export.build(world, 1, "o/r"))
    # h1 breaks a test nothing links to the change; h3 breaks a tree reader, which D1 alone misses
    assert r["h1"]["caught"] == {"s1": False, "d1": False, "path2": True}
    assert r["h3"]["caught"] == {"s1": True, "d1": False, "path2": False}
    assert r["h3"]["failing"] == ["pkg/b/tests/test_y.py::t"] and r["h3"]["n_failing"] == 1
    assert "failing" not in r["h2"] and "caught" not in r["h2"]


def test_a_full_suite_answer_has_a_reason_and_no_picks(world):
    r = by_sha(site_export.build(world, 1, "o/r"))["h3b"]
    assert (r["mode"], r["reason"], r["picked"]) == ("full", "unmapped file (config)", {})
    assert r["seconds_run"] == r["seconds"] == 200.0


def test_times_are_the_selected_files_only(world):
    r = by_sha(site_export.build(world, 1, "o/r"))["h3"]
    assert (r["seconds"], r["seconds_run"]) == (200.0, 30.0 + 40.0 + 100.0)


def test_long_lists_are_cut_but_counted(world):
    world.executemany("INSERT INTO changed_files VALUES (1, 'b', 'h2', ?, 'modified', 1, 1)",
                      [(f"doc/{i}.rst",) for i in range(60)])
    r = by_sha(site_export.build(world, 1, "o/r"))["h2"]
    assert len(r["changed"]) == site_export.MAX_CHANGED and r["n_changed"] == 61


def test_heldout_totals_come_from_the_stored_run(world):
    res = site_export.build(world, 1, "o/r")["results"]
    assert res["heldout"]["s1"]["caught"] == 4 and res["heldout"]["s1"]["failing"] == 4
    assert res["heldout_recall_lower_bound"] == pytest.approx(0.05 ** 0.25, abs=1e-4)
    assert set(res["dev"]) == set(site_export.ROWS.values())


@pytest.mark.parametrize("field, value", [("saved", 0.9), ("fallbacks", 0), ("caught_commits", 2.0), ("commits", 5),
                                          ("failing_commits", 1)])
def test_records_that_disagree_with_the_stored_run_are_refused(world, field, value):
    row = json.loads(world.execute("SELECT results FROM heldout_runs").fetchone()[0])
    stored = next(d for d in row["dev"] if d["name"] == heldout.HEADLINE) | {field: value}
    commits = evaluate.load_commits(world, 1)
    with pytest.raises(site_export.ExportError, match=field):
        site_export._check([site_export.commit_record(c, {}) for c in commits], commits, stored)


def test_a_changed_selector_is_refused(conn, monkeypatch):  # noqa: F811
    store(conn, [], digest="b" * 64)
    with pytest.raises(site_export.ExportError, match="not the version"):
        site_export.build(conn, 1, "o/r")


def test_no_stored_run_is_refused(conn):  # noqa: F811
    with pytest.raises(site_export.ExportError, match="no stored"):
        site_export.build(conn, 1, "o/r")


def test_the_file_is_the_same_every_time_and_has_no_people_in_it(world, tmp_path):
    world.execute("UPDATE pull_requests SET author_association = 'SECRET_ROLE'")
    a = site_export.write(site_export.build(world, 1, "o/r"), tmp_path / "a").read_bytes()
    b = site_export.write(site_export.build(world, 1, "o/r"), tmp_path / "b").read_bytes()
    assert a == b and b"SECRET_ROLE" not in a and json.loads(a)["format"] == 1


def test_the_command_opens_the_database_read_only(world, tmp_path, monkeypatch):
    opened = []
    real = sqlite3.connect
    monkeypatch.setattr(site_export.sqlite3, "connect", lambda s, **k: opened.append((s, k)) or real(":memory:"))
    monkeypatch.setattr("sys.argv", ["x", "--repo", "sympy/sympy", "--db", "some.sqlite", "--out", str(tmp_path)])
    with pytest.raises(sqlite3.OperationalError):  # the empty stand-in has no tables
        site_export._main()
    assert opened == [("file:some.sqlite?mode=ro", {"uri": True})]


def failing_commit(*changed, breaks):
    ctx = evaluate.Context(tuple(evaluate.Changed(p, "modified") for p in changed), frozenset(FILES), GRAPH)
    return evaluate.CommitData("x", frozenset({9}), ctx, dict(FILES), {f"{breaks}::t": breaks})


def test_the_full_suite_catches_every_failure():
    r = site_export.commit_record(failing_commit("setup.cfg", breaks="tests/test_top.py"), {})
    assert r["mode"] == "full" and r["caught"] == {"s1": True, "d1": True, "path2": True}


def test_path2_is_the_nearest_tests_folder_rule():
    c = failing_commit("pkg/a/mod.py", "pkg/b/sub/tests/test_x.py", breaks="pkg/a/tests/test_other.py")
    assert site_export.commit_record(c, {})["caught"]["path2"] is True


def test_a_stored_run_without_a_needed_strategy_is_refused():
    with pytest.raises(site_export.ExportError, match="lacks"):
        site_export._totals([])


def test_build_refuses_to_export_records_that_do_not_add_up(world, monkeypatch):
    row = heldout.stored(world, 1)
    for d in row[3]["dev"]:
        d["fallbacks"] += 1
    monkeypatch.setattr(heldout, "stored", lambda *a: row)
    with pytest.raises(site_export.ExportError, match="fallbacks"):
        site_export.build(world, 1, "o/r")
