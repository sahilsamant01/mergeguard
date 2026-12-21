"""Tests for the labeller and pilot report (pilot step 8, decision D-010).

A small synthetic world, built so every rule has something to bite on:

    PR 1 (oldest, dev)   head h1a fails test_x (passed at base) and h1b fails it too;
                         test_x's file is in h1a's changed files
    PR 2 (dev)           head h2 fails test_new, which does not exist at base
    PR 3 (dev)           head h3 is clean except a flaky test; head h3b's base did not install
    PR 4 (newest)        head h4 fails test_y (passed at base), test file NOT changed
                         -> with a 25% held-out fraction, PR 4 is the held-out set
"""

import math

import pytest

from mergeguard import db, labeller

NOW = "2026-12-20T18:00:00Z"


def add_run(conn, sha, attempt, results, status="ok"):
    cur = conn.execute(
        "INSERT INTO test_runs (repo_id, sha, python, os, attempt, scope, status, wall_seconds, setup, rootdir)"
        " VALUES (1, ?, '3.12', 'ubuntu24', ?, ?, ?, 6.0, 's3', 'tests')",
        (sha, attempt, "full" if attempt == 1 else "rerun_failed", status),
    )
    conn.executemany(
        "INSERT INTO test_results (run_id, nodeid, outcome, duration_s) VALUES (?, ?, ?, 0.1)",
        [(cur.lastrowid, n, o) for n, o in results.items()],
    )


@pytest.fixture
def conn(tmp_path):
    c = db.init_db(tmp_path / "t.sqlite")
    c.execute("INSERT INTO repos (repo_id, full_name, default_branch) VALUES (1, 'o/r', 'main')")
    for n, day in ((1, "01"), (2, "02"), (3, "03"), (4, "04")):
        c.execute(
            "INSERT INTO pull_requests (repo_id, number, state, merged, created_at)"
            " VALUES (1, ?, 'closed', 0, ?)",
            (n, f"2026-03-{day}T00:00:00Z"),
        )
    commits = [(1, "h1a", 1, "b1"), (1, "h1b", 2, "b1"), (2, "h2", 1, "b1"), (3, "h3", 1, "b1"),
               (3, "h3b", 2, "bad"), (4, "h4", 1, "b1")]
    c.executemany(
        "INSERT INTO pr_commits (repo_id, pr_number, sha, position, committed_at, base_sha)"
        " VALUES (1, ?, ?, ?, '2026-03-01T00:00:00Z', ?)",
        commits,
    )
    c.execute("INSERT INTO changed_files VALUES (1, 'b1', 'h1a', 'tests/test_a.py', 'modified', 1, 1)")
    ok = {"test_a.py::test_x": "passed", "test_b.py::test_y": "passed", "test_c.py::test_flaky": "passed"}
    add_run(c, "b1", 1, ok)
    add_run(c, "bad", 1, {}, status="install_error")
    for sha in ("h1a", "h1b"):
        add_run(c, sha, 1, {**ok, "test_a.py::test_x": "failed"})
        add_run(c, sha, 2, {"test_a.py::test_x": "failed"})
    add_run(c, "h2", 1, {**ok, "test_n.py::test_new": "failed"})
    add_run(c, "h2", 2, {"test_n.py::test_new": "failed"})
    add_run(c, "h3", 1, {**ok, "test_c.py::test_flaky": "failed"})
    add_run(c, "h3", 2, {"test_c.py::test_flaky": "passed"})
    add_run(c, "h3b", 1, ok)
    add_run(c, "h4", 1, {**ok, "test_b.py::test_y": "error"})
    add_run(c, "h4", 2, {"test_b.py::test_y": "error"})
    c.commit()
    yield c
    c.close()


# --- the frozen split ------------------------------------------------------------------


def test_split_puts_the_newest_prs_in_heldout(conn):
    split = labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    assert split == {1: "dev", 2: "dev", 3: "dev", 4: "heldout"}


def test_split_is_frozen_once_made(conn):
    first = labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    conn.execute(
        "INSERT INTO pull_requests (repo_id, number, state, merged, created_at)"
        " VALUES (1, 5, 'closed', 0, '2026-03-05T00:00:00Z')"
    )
    again = labeller.freeze_split(conn, 1, "2027-01-01T00:00:00Z", heldout_fraction=0.9)
    assert again == first  # nothing moves, and the new PR is not slipped in
    assert conn.execute("SELECT DISTINCT frozen_at FROM eval_split").fetchall() == [(NOW,)]


def test_new_prs_after_freezing_are_reported_not_silently_assigned(conn):
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    conn.execute(
        "INSERT INTO pull_requests (repo_id, number, state, merged, created_at)"
        " VALUES (1, 5, 'closed', 0, '2026-03-05T00:00:00Z')"
    )
    with pytest.raises(labeller.SplitError, match="not in the frozen split"):
        labeller.compute(conn, 1)


def test_split_rounds_heldout_up_and_breaks_date_ties_by_pr_number(conn):
    conn.execute("UPDATE pull_requests SET created_at = '2026-03-01T00:00:00Z'")
    split = labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.3)  # 1.2 -> 2 PRs
    assert split == {1: "dev", 2: "dev", 3: "heldout", 4: "heldout"}


# --- labels in each unit --------------------------------------------------------------------


@pytest.fixture
def labels(conn):
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    return labeller.compute(conn, 1)


def test_coverage_counts_commits_whose_base_did_not_install(labels):
    assert labels.coverage == {"labelable": 5, "base install_error": 1}


def test_counts_in_every_unit_and_split(labels):
    assert labels.units("dev") == {"cases": 3, "commits": 3, "prs": 2}
    assert labels.units("heldout") == {"cases": 1, "commits": 1, "prs": 1}
    assert labels.units("all") == {"cases": 4, "commits": 4, "prs": 3}


def test_regressions_and_new_tests_are_told_apart(labels):
    kinds = {(c.sha, c.nodeid): c.kind for c in labels.cases}
    assert kinds[("h2", "test_n.py::test_new")] == "new test"
    assert kinds[("h1a", "test_a.py::test_x")] == kinds[("h4", "test_b.py::test_y")] == "regression"


def test_flaky_failures_are_not_labels(labels):
    assert labels.flaky == 1
    assert all(c.nodeid != "test_c.py::test_flaky" for c in labels.cases)


def test_changed_file_statistic_looks_at_dev_only(labels):
    # dev: h1a's failing test is in a changed file; h1b and h2 are not -> 1 of 3.
    # heldout h4 (not changed) must not appear in the numerator or denominator.
    assert labels.dev_cases_in_changed_files == (1, 3)


def test_labelable_denominators_per_split(labels):
    assert labels.labelable("dev") == {"commits": 4, "prs": 3}  # h3b is not labelable
    assert labels.labelable("heldout") == {"commits": 1, "prs": 1}


# --- statistics ----------------------------------------------------------------------------


@pytest.mark.parametrize("n, bound", [(0, None), (3, 0.0), (300, 0.99), (30, 0.9)])
def test_rule_of_three(n, bound):
    got = labeller.rule_of_three(n)
    assert got == bound if bound is None else math.isclose(got, bound)


def test_projection_to_target(labels):
    # 300 held-out failures with 25% held out = 1200 failures in total;
    # 4 failing in 5 labelable commits -> 1500 commits; 3 failing of 4 PRs -> 1600 PRs
    p = labeller.projection(labels, target=300, heldout_fraction=0.25)
    assert p["commits"] == 1500 and p["prs"] == 1600


# --- the report ----------------------------------------------------------------------------------


def test_report_states_numbers_and_never_claims_heldout_recall_without_failures(conn):
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    conn.execute("DELETE FROM test_results WHERE nodeid = 'test_b.py::test_y' AND outcome = 'error'")
    text = labeller.render(labeller.compute(conn, 1), "o/r", NOW, job_seconds=[60.0, 30.0])
    assert "| failing commits | 3 | 0 | 3 |" in text
    assert "held-out set has 0 failing" in text
    assert "held-out recall is undefined" in text
    assert "dev only" in text


def test_split_follows_creation_time_not_pr_number(conn):
    # PR 1 is the newest here, so it, not PR 4, is held out.
    conn.execute("UPDATE pull_requests SET created_at = '2026-03-09T00:00:00Z' WHERE number = 1")
    split = labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    assert split == {1: "heldout", 2: "dev", 3: "dev", 4: "dev"}


def test_a_commit_in_two_prs_counts_once(conn):
    # h1a also belongs to PR 2 (sympy has 261 such commits). D-012: one commit, one count;
    # the PR unit still lists both PRs. (D-010 counted it once per PR.)
    conn.execute(
        "INSERT INTO pr_commits (repo_id, pr_number, sha, position, committed_at, base_sha)"
        " VALUES (1, 2, 'h1a', 2, '2026-03-01T00:00:00Z', 'b1')"
    )
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    labels = labeller.compute(conn, 1)
    assert labels.units("dev") == {"cases": 3, "commits": 3, "prs": 2}
    h1a = next(c for c in labels.cases if c.sha == "h1a")
    assert h1a.prs == {1, 2}


def test_report_escapes_untrusted_node_ids_in_tables(conn):
    evil = "test_a.py::test_x[a|b`c]"
    conn.execute("UPDATE test_results SET nodeid = ? WHERE nodeid = 'test_a.py::test_x'", (evil,))
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    text = labeller.render(labeller.compute(conn, 1), "o/r", NOW, job_seconds=[60.0])
    row = next(line for line in text.splitlines() if "test_x" in line)
    assert row.count(" | ") == 3  # still exactly four cells
    assert "a\\|b'c" in row


def test_report_bounds_use_heldout_n_and_say_it_cannot_reach_99(labels):
    text = labeller.render(labels, "o/r", NOW, job_seconds=[60.0])
    assert "| failing commits (primary) | 1 | undefined (nothing to catch) |" not in text
    assert "| failing commits (primary) | 1 | 0.0% | 4 |" in text  # 1 - 3/1 floors at 0
    assert "cannot support a recall claim on its own" in text


def test_changed_file_match_works_when_rootdir_is_the_repo_root(conn):
    # sympy (D-011): node IDs are relative to the repo root, stored as rootdir '.'.
    conn.execute("UPDATE test_runs SET rootdir = '.'")
    conn.execute("UPDATE changed_files SET path = 'test_a.py' WHERE sha = 'h1a'")
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    assert labeller.compute(conn, 1).dev_cases_in_changed_files == (1, 3)


def test_freeze_only_does_not_need_any_test_runs(tmp_path):
    c = db.init_db(tmp_path / "f.sqlite")
    c.execute("INSERT INTO repos (repo_id, full_name, default_branch) VALUES (1, 'sympy/sympy', 'master')")
    c.execute("INSERT INTO pull_requests (repo_id, number, state, merged, created_at)"
              " VALUES (1, 5, 'closed', 1, '2026-03-01T00:00:00Z')")
    assert labeller.freeze_split(c, 1, NOW) == {5: "heldout"}  # ceil(1 x 0.3) = 1


# --- D-012: indeterminate failures and one count per commit ---------------------------------


def add_reason(conn, sha, attempt, nodeid, kind="timeout"):
    run_id = conn.execute("SELECT run_id FROM test_runs WHERE sha = ? AND attempt = ?", (sha, attempt)).fetchone()[0]
    conn.execute("INSERT INTO result_reasons VALUES (?, ?, ?, 'FAILED ...')", (run_id, nodeid, kind))


def test_timeout_at_head_is_indeterminate_not_a_label(conn):
    add_reason(conn, "h4", 1, "test_b.py::test_y")
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    labels = labeller.compute(conn, 1)
    assert labels.units("heldout") == {"cases": 0, "commits": 0, "prs": 0}
    assert labels.indeterminate == {("heldout", "timeout"): 1}
    assert labels.indeterminate_commits == {"heldout": 1}


def test_a_reason_on_the_rerun_alone_also_excludes(conn):
    add_reason(conn, "h2", 2, "test_n.py::test_new", "hypothesis_flaky")
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    labels = labeller.compute(conn, 1)
    assert labels.units("dev") == {"cases": 2, "commits": 2, "prs": 1}
    assert labels.indeterminate == {("dev", "hypothesis_flaky"): 1}


def test_a_failure_without_a_reason_stays_a_label_and_unread_runs_are_counted(labels):
    assert labels.units("all")["commits"] == 4
    assert labels.scans["runs not read"] == 12 and labels.scans["runs read"] == 0


def test_the_report_shows_what_was_excluded(conn):
    add_reason(conn, "h4", 1, "test_b.py::test_y")
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    text = labeller.render(labeller.compute(conn, 1), "o/r", NOW, job_seconds=[60.0])
    assert "| timeout | 0 | 1 |" in text
    assert "0 dev, 1 held-out" in text


def test_a_commit_shared_with_a_dev_pr_is_dev_never_heldout(conn):
    # h4 (held-out PR 4) also belongs to dev PR 1: scoring it in held-out would score what dev saw.
    conn.execute(
        "INSERT INTO pr_commits (repo_id, pr_number, sha, position, committed_at, base_sha)"
        " VALUES (1, 1, 'h4', 3, '2026-03-01T00:00:00Z', 'b1')"
    )
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    labels = labeller.compute(conn, 1)
    assert labels.units("heldout") == {"cases": 0, "commits": 0, "prs": 0}
    assert labels.units("dev") == {"cases": 4, "commits": 4, "prs": 2}
    assert labels.labelable("heldout") == {"commits": 0, "prs": 0}
    assert conn.execute("SELECT split FROM eval_split WHERE pr_number = 4").fetchone() == ("heldout",)


def test_two_failing_tests_in_one_commit_are_two_cases_one_commit(conn):
    run_id = conn.execute("SELECT run_id FROM test_runs WHERE sha = 'h2' AND attempt = 1").fetchone()[0]
    rerun = conn.execute("SELECT run_id FROM test_runs WHERE sha = 'h2' AND attempt = 2").fetchone()[0]
    conn.execute("INSERT INTO test_results VALUES (?, 'test_n.py::test_new2', 'failed', 0.1)", (run_id,))
    conn.execute("INSERT INTO test_results VALUES (?, 'test_n.py::test_new2', 'failed', 0.1)", (rerun,))
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    assert labeller.compute(conn, 1).units("dev") == {"cases": 4, "commits": 3, "prs": 2}


def test_a_commit_with_a_real_label_is_not_counted_as_only_excluded(conn):
    run_id = conn.execute("SELECT run_id FROM test_runs WHERE sha = 'h2' AND attempt = 1").fetchone()[0]
    rerun = conn.execute("SELECT run_id FROM test_runs WHERE sha = 'h2' AND attempt = 2").fetchone()[0]
    conn.execute("INSERT INTO test_results VALUES (?, 'test_n.py::test_slow', 'failed', 60.0)", (run_id,))
    conn.execute("INSERT INTO test_results VALUES (?, 'test_n.py::test_slow', 'failed', 60.0)", (rerun,))
    add_reason(conn, "h2", 1, "test_n.py::test_slow")
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    labels = labeller.compute(conn, 1)
    assert labels.indeterminate == {("dev", "timeout"): 1}
    assert labels.indeterminate_commits == {}  # h2 still has its real failure, test_new


def test_a_labelable_commit_also_in_an_unlabelable_dev_pr_is_dev(conn):
    # h4 is labelable in held-out PR 4; in dev PR 3 its base did not install. It is still dev.
    conn.execute(
        "INSERT INTO pr_commits (repo_id, pr_number, sha, position, committed_at, base_sha)"
        " VALUES (1, 3, 'h4', 3, '2026-03-01T00:00:00Z', 'bad')"
    )
    labeller.freeze_split(conn, 1, NOW, heldout_fraction=0.25)
    assert labeller.compute(conn, 1).labelable("heldout") == {"commits": 0, "prs": 0}


def test_recommendation_depends_on_the_measured_suite_time(labels):
    fast = labeller.render(labels, "o/r", NOW, job_seconds=[60.0])
    assert "almost nothing to save" in fast  # the fixture's suite takes 6 s
    labels.pytest_seconds = [600.0]
    slow = labeller.render(labels, "o/r", NOW, job_seconds=[60.0])
    assert "real time to save" in slow and "almost nothing to save" not in slow
