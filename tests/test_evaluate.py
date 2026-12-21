"""Tests for the replay evaluator and the baselines (build steps 2-3, decision D-013).

A synthetic repo (rootdir '.') with five test files, one test each:
    pkg/a/tests/test_mod.py      10 s
    pkg/a/tests/test_other.py    20 s
    pkg/b/sub/tests/test_x.py    30 s
    pkg/b/tests/test_y.py        40 s
    tests/test_top.py           100 s      (200 s in all)

    PR 1 dev   h1   changes pkg/a/mod.py;            breaks pkg/a/tests/test_other.py
    PR 2 dev   h2   changes doc/x.rst only
    PR 3 dev   h3   changes pkg/b/sub/x.py and its test; breaks pkg/b/tests/test_y.py
               h3b  changes setup.cfg
    PR 4 held  h4   (newest PR: held out, must never be scored)
"""

import itertools
import math

import pytest

from mergeguard import db, evaluate, labeller

NOW = "2026-12-21T12:00:00Z"
FILES = {"pkg/a/tests/test_mod.py": 10.0, "pkg/a/tests/test_other.py": 20.0, "pkg/b/sub/tests/test_x.py": 30.0,
         "pkg/b/tests/test_y.py": 40.0, "tests/test_top.py": 100.0}


def add_run(conn, sha, attempt, failing=(), rootdir="."):
    cur = conn.execute(
        "INSERT INTO test_runs (repo_id, sha, python, os, attempt, scope, status, wall_seconds, setup, rootdir)"
        " VALUES (1, ?, '3.14', 'ubuntu24', ?, ?, 'ok', 70.0, 's1', ?)",
        (sha, attempt, "full" if attempt == 1 else "rerun_failed", rootdir),
    )
    if attempt == 1:
        rows = [(f"{f}::t", "failed" if f in failing else "passed", d) for f, d in FILES.items()]
    else:
        rows = [(f"{f}::t", "failed", 1.0) for f in failing]
    conn.executemany("INSERT INTO test_results VALUES (?, ?, ?, ?)", [(cur.lastrowid, *r) for r in rows])


@pytest.fixture
def conn(tmp_path):
    c = db.init_db(tmp_path / "e.sqlite")
    c.execute("INSERT INTO repos (repo_id, full_name, default_branch) VALUES (1, 'o/r', 'main')")
    for n in (1, 2, 3, 4):
        c.execute("INSERT INTO pull_requests (repo_id, number, state, merged, created_at)"
                  " VALUES (1, ?, 'closed', 0, ?)", (n, f"2026-03-0{n}T00:00:00Z"))
    for pr, sha, pos in ((1, "h1", 1), (2, "h2", 1), (3, "h3", 1), (3, "h3b", 2), (4, "h4", 1)):
        c.execute("INSERT INTO pr_commits VALUES (1, ?, ?, ?, '2026-03-01T00:00:00Z', 'b')", (pr, sha, pos))
    changes = [("h1", "pkg/a/mod.py", "modified"), ("h2", "doc/x.rst", "modified"),
               ("h3", "pkg/b/sub/x.py", "modified"), ("h3", "pkg/b/sub/tests/test_x.py", "modified"),
               ("h3b", "setup.cfg", "modified"), ("h4", "pkg/a/mod.py", "modified")]
    c.executemany("INSERT INTO changed_files VALUES (1, 'b', ?, ?, ?, 1, 1)", changes)
    add_run(c, "b", 1)
    for sha, failing in (("h1", ["pkg/a/tests/test_other.py"]), ("h3", ["pkg/b/tests/test_y.py"]),
                         ("h4", ["tests/test_top.py"])):
        add_run(c, sha, 1, failing)
        add_run(c, sha, 2, failing)
    add_run(c, "h2", 1)
    add_run(c, "h3b", 1)
    labeller.freeze_split(c, 1, NOW, heldout_fraction=0.25)
    c.commit()
    yield c
    c.close()


@pytest.fixture
def commits(conn):
    return evaluate.load_commits(conn, 1)


def score(commits, name):
    return next(s for s in evaluate.run_all(commits) if s.name == name)


# --- the data the evaluator sees --------------------------------------------------------------


def test_heldout_is_refused(conn):
    with pytest.raises(evaluate.HeldOutRefused):
        evaluate.load_commits(conn, 1, "heldout")


def test_only_dev_commits_are_loaded_with_their_labels(commits):
    assert [c.sha for c in commits] == ["h1", "h2", "h3", "h3b"]
    by = {c.sha: c for c in commits}
    assert by["h1"].failing == {"pkg/a/tests/test_other.py::t": "pkg/a/tests/test_other.py"}
    assert by["h2"].failing == {} and by["h1"].total == 200.0


def test_a_heldout_commit_also_in_a_dev_pr_is_scored_as_dev(conn):
    conn.execute("INSERT INTO pr_commits VALUES (1, 1, 'h4', 2, '2026-03-01T00:00:00Z', 'b')")
    assert "h4" in [c.sha for c in evaluate.load_commits(conn, 1)]


def test_a_selector_sees_changed_files_test_files_and_imports_only(commits):
    seen = []
    evaluate.evaluate("spy", lambda ctx: seen.append(ctx) or evaluate.Selection(None, "x"), commits)
    assert all(type(ctx) is evaluate.Context for ctx in seen)
    # D-014 added the static import graph of the commit's own source; still no outcomes or durations
    assert set(evaluate.Context.__dataclass_fields__) == {"changed", "test_files", "imports"}
    assert all(ctx.imports is None for ctx in seen)  # this fixture's source was never scanned
    assert seen[0].test_files == frozenset(FILES)


def test_test_file_paths_carry_the_rootdir(conn):
    conn.execute("UPDATE test_runs SET rootdir = 'tests' WHERE sha = 'h2'")
    h2 = next(c for c in evaluate.load_commits(conn, 1) if c.sha == "h2")
    assert "tests/tests/test_top.py" in h2.file_seconds


# --- baselines ----------------------------------------------------------------------------------


def test_full_suite_saves_nothing_and_catches_everything(commits):
    s = score(commits, "A: full suite")
    assert (s.saved, s.caught_commits, s.failing_commits, s.caught_prs, s.failing_prs) == (0.0, 2, 2, 2, 2)


@pytest.mark.parametrize("level, selected, caught", [
    (0, 200 + 200 + 30 + 200, 1),  # h1 maps to nothing at L0, so FULL catches it; h3's own test misses
    (1, 10 + 200 + 30 + 200, 0),   # test_mod.py only; h3 still only test_x.py
    (2, 30 + 200 + 30 + 200, 1),   # pkg/a/tests/ catches h1; pkg/b/sub/tests/ misses h3
    (3, 30 + 200 + 70 + 200, 2),   # pkg/b/ catches h3
])
def test_near_levels(commits, level, selected, caught):
    s = score(commits, f"C: near L{level}")
    assert s.selected_seconds == selected and s.total_seconds == 800
    assert s.caught_commits == caught and s.failing_commits == 2 and s.caught_prs == caught
    assert s.caught_cases == caught and s.failing_cases == 2


def test_near_fallbacks_and_docs_only_time(commits):
    s = score(commits, "C: near L1")
    assert s.fallback_reasons == {"empty selection": 1, "unmapped file (config)": 1}
    assert s.docs_only_fallback_seconds == 200.0


@pytest.mark.parametrize("change_type", ["deleted", "renamed"])
def test_a_deleted_or_renamed_source_file_runs_everything(change_type):
    ctx = evaluate.Context((evaluate.Changed("pkg/a/mod.py", change_type),), frozenset(FILES))
    assert evaluate.near(3)(ctx) == evaluate.Selection(None, "source file deleted or renamed")


def test_a_deleted_test_file_selects_nothing_from_it():
    ctx = evaluate.Context((evaluate.Changed("pkg/a/tests/test_gone.py", "deleted"),
                            evaluate.Changed("pkg/a/tests/test_mod.py", "modified")), frozenset(FILES))
    assert evaluate.near(0)(ctx).files == {"pkg/a/tests/test_mod.py"}


@pytest.mark.parametrize("path, kind", [
    ("doc/src/x.rst", "inert"), ("docs/a.md", "inert"), ("README.md", "inert"), (".mailmap", "inert"),
    ("AUTHORS", "inert"), ("CONTRIBUTORS.md", "inert"), ("CHANGELOG.md", "inert"), (".github/workflows/x.yml", "inert"),
    ("conftest.py", "config"), ("pkg/conftest.py", "config"), ("setup.py", "config"), ("pyproject.toml", "config"),
    ("requirements-dev.txt", "config"), ("uv.lock", "config"), ("MANIFEST.in", "config"), (".coveragerc", "config"),
    ("pkg/a/tests/test_mod.py", "test"), ("pkg/a/mod_test.py", "test"), ("tests/helpers.py", "test"),
    ("pkg/a/mod.py", "source"), ("pkg/grammar.lark", "other"), ("bin/script", "other"),
])
def test_classify(path, kind):
    assert evaluate.classify(path) == kind


def test_nearest_tests_dir_walks_up_to_the_repo_root():
    assert evaluate._nearest_tests_dir("pkg/b/sub/x.py", frozenset(FILES)) == "pkg/b/sub/tests/"
    assert evaluate._nearest_tests_dir("pkg/c/deep/x.py", frozenset(FILES)) == "tests/"
    assert evaluate._nearest_tests_dir("pkg/c/x.py", frozenset({"pkg/a/tests/test_mod.py"})) is None


# --- random, scored exactly ------------------------------------------------------------------------


@pytest.mark.parametrize("n, k", [(6, 1), (6, 2), (5, 5), (7, 3)])
def test_p_catch_matches_brute_force_enumeration(n, k):
    for m in range(n + 1):
        draws = list(itertools.combinations(range(n), m))
        brute = sum(any(i < k for i in d) for d in draws) / len(draws)
        assert math.isclose(evaluate.p_catch(n, k, m), brute)


def test_random_is_an_exact_expectation(commits):
    half = evaluate.evaluate_random(0.5, commits)  # 5 files: m = 3, share 0.6
    assert math.isclose(half.saved, 0.4)
    assert math.isclose(half.caught_commits, 2 * 0.6)  # one failing file each: P = 3/5
    assert math.isclose(half.caught_prs, 2 * 0.6)
    every = evaluate.evaluate_random(1.0, commits)
    assert (every.saved, every.caught_commits) == (0.0, 2.0)


def test_a_pr_counts_as_caught_only_if_every_failing_commit_is(conn):
    add_run(conn, "h3c", 1, ["pkg/a/tests/test_mod.py"])
    add_run(conn, "h3c", 2, ["pkg/a/tests/test_mod.py"])
    conn.execute("INSERT INTO pr_commits VALUES (1, 3, 'h3c', 3, '2026-03-01T00:00:00Z', 'b')")
    conn.execute("INSERT INTO changed_files VALUES (1, 'b', 'h3c', 'pkg/a/mod.py', 'modified', 1, 1)")
    s = score(evaluate.load_commits(conn, 1), "C: near L1")  # catches h3c, misses h3
    assert (s.caught_commits, s.failing_commits, s.caught_prs, s.failing_prs) == (1, 3, 0, 2)


# --- report ----------------------------------------------------------------------------------------


def test_report_lists_every_strategy_and_the_misses(commits):
    text = evaluate.render("o/r", NOW, commits, evaluate.run_all(commits), wall=[70.0], jobs=[100.0])
    assert text.count("| random ") == len(evaluate.RANDOM_FRACTIONS)
    assert "| C: near L1 | 45.0% |" in text
    assert "| C: near L2 | `h3` | 1 in `pkg/b/tests/test_y.py` |" in text
    assert "h4" not in text


def test_a_commit_in_two_prs_uses_the_lowest_numbered_prs_base(conn):
    conn.execute("INSERT INTO pr_commits VALUES (1, 2, 'h1', 2, '2026-03-01T00:00:00Z', 'b2')")
    conn.execute("INSERT INTO changed_files VALUES (1, 'b2', 'h1', 'pkg/b/sub/x.py', 'modified', 1, 1)")
    h1 = next(c for c in evaluate.load_commits(conn, 1) if c.sha == "h1")
    assert [x.path for x in h1.context.changed] == ["pkg/a/mod.py"] and h1.prs == {1, 2}


def test_any_other_non_python_file_runs_everything():
    ctx = evaluate.Context((evaluate.Changed("pkg/grammar.lark", "modified"),
                            evaluate.Changed("pkg/a/mod.py", "modified")), frozenset(FILES))
    assert evaluate.near(3)(ctx) == evaluate.Selection(None, "unmapped file (other)")


def test_selected_files_absent_at_the_commit_cost_nothing(commits):
    pick = evaluate.Selection(frozenset({"pkg/a/tests/test_mod.py", "pkg/gone/test_gone.py"}), "selected")
    s = evaluate.evaluate("fixed", lambda ctx: pick, commits)
    assert s.selected_seconds == 4 * 10.0


def test_labels_read_once_per_repo_match_the_view_per_commit(conn):
    long_sha = "c" * 40
    conn.execute("INSERT INTO pr_commits VALUES (1, 2, ?, 2, '2026-03-01T00:00:00Z', 'b')", (long_sha,))
    conn.execute("INSERT INTO changed_files VALUES (1, 'b', ?, 'pkg/a/mod.py', 'modified', 1, 1)", (long_sha,))
    add_run(conn, long_sha, 1, ["pkg/a/tests/test_mod.py"])
    add_run(conn, long_sha, 2, ["pkg/a/tests/test_mod.py"])
    for c in evaluate.load_commits(conn, 1):
        view = {n for (n,) in conn.execute(
            "SELECT DISTINCT nodeid FROM pr_induced_failure WHERE repo_id = 1 AND sha = ?", (c.sha,))}
        assert set(c.failing) == view
    assert any(c.sha == long_sha and c.failing for c in evaluate.load_commits(conn, 1))
