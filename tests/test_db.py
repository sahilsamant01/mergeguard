"""Tests for the research database (pilot step 1).

Each test states one property the schema must guarantee. The view tests
build a tiny world: one PR commit `head1` whose base is `base1`, and check
which tests the labelling views pick out.
"""

import sqlite3

import pytest

from mergeguard import db

EXPECTED_TABLES = {
    "schema_version",
    "repos",
    "pull_requests",
    "pr_commits",
    "changed_files",
    "test_runs",
    "test_results",
}
EXPECTED_VIEWS = {"pr_induced_failure", "flaky_observation"}


@pytest.fixture
def conn(tmp_path):
    c = db.init_db(tmp_path / "t.sqlite")
    yield c
    c.close()


def names(conn, kind):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,))
    return {r[0] for r in rows}


def seed_pr(conn):
    """One repo, one PR, one PR commit `head1` compared against `base1`."""
    conn.execute(
        "INSERT INTO repos (repo_id, full_name, default_branch) VALUES (1, 'o/r', 'main')"
    )
    conn.execute(
        "INSERT INTO pull_requests (repo_id, number, state, merged, created_at)"
        " VALUES (1, 7, 'closed', 1, '2026-12-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO pr_commits (repo_id, pr_number, sha, position, committed_at, base_sha)"
        " VALUES (1, 7, 'head1', 1, '2026-12-01T01:00:00Z', 'base1')"
    )


def add_run(conn, sha, attempt, results, status="ok"):
    """Insert one run and its per-test outcomes; returns the run_id."""
    scope = "full" if attempt == 1 else "rerun_failed"
    cur = conn.execute(
        "INSERT INTO test_runs (repo_id, sha, python, os, attempt, scope, status)"
        " VALUES (1, ?, '3.12', 'ubuntu-latest', ?, ?, ?)",
        (sha, attempt, scope, status),
    )
    run_id = cur.lastrowid
    conn.executemany(
        "INSERT INTO test_results (run_id, nodeid, outcome, duration_s) VALUES (?, ?, ?, 0.1)",
        [(run_id, nodeid, outcome) for nodeid, outcome in results.items()],
    )
    return run_id


def induced(conn):
    return {r[0] for r in conn.execute("SELECT nodeid FROM pr_induced_failure")}


# --- structure ---------------------------------------------------------------


def test_creates_all_tables_and_views(conn):
    assert EXPECTED_TABLES <= names(conn, "table")
    assert EXPECTED_VIEWS <= names(conn, "view")


def test_init_is_idempotent_and_records_version(tmp_path):
    path = tmp_path / "t.sqlite"
    db.init_db(path).close()
    conn = db.init_db(path)  # second call must not fail or duplicate rows
    assert conn.execute("SELECT version FROM schema_version").fetchall() == [
        (db.SCHEMA_VERSION,)
    ]
    conn.close()


def test_refuses_unknown_schema_version(tmp_path):
    path = tmp_path / "t.sqlite"
    conn = db.init_db(path)
    conn.execute("UPDATE schema_version SET version = 999")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="schema version"):
        db.init_db(path)


# --- integrity ---------------------------------------------------------------


def test_same_run_cannot_be_stored_twice(conn):
    seed_pr(conn)
    add_run(conn, "head1", 1, {})
    with pytest.raises(sqlite3.IntegrityError):
        add_run(conn, "head1", 1, {})


def test_result_must_belong_to_existing_run(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO test_results (run_id, nodeid, outcome, duration_s)"
            " VALUES (12345, 't::x', 'passed', 0.1)"
        )


def test_rejects_unknown_outcome(conn):
    seed_pr(conn)
    with pytest.raises(sqlite3.IntegrityError):
        add_run(conn, "head1", 1, {"t::x": "kinda-passed"})


def test_hostile_test_name_is_stored_verbatim(conn):
    seed_pr(conn)
    evil = "t.py::x'); DROP TABLE test_results; --"
    add_run(conn, "head1", 1, {evil: "passed"})
    stored = conn.execute("SELECT nodeid FROM test_results").fetchone()[0]
    assert stored == evil
    assert "test_results" in names(conn, "table")


# --- labelling views ---------------------------------------------------------


def test_consistent_failure_that_passed_at_base_is_induced(conn):
    seed_pr(conn)
    add_run(conn, "base1", 1, {"t::a": "passed"})
    add_run(conn, "head1", 1, {"t::a": "failed"})
    add_run(conn, "head1", 2, {"t::a": "failed"})
    assert induced(conn) == {"t::a"}


def test_error_counts_like_failure(conn):
    seed_pr(conn)
    add_run(conn, "base1", 1, {"t::a": "passed"})
    add_run(conn, "head1", 1, {"t::a": "error"})
    add_run(conn, "head1", 2, {"t::a": "failed"})
    assert induced(conn) == {"t::a"}


def test_new_failing_test_absent_at_base_is_induced(conn):
    seed_pr(conn)
    add_run(conn, "base1", 1, {"t::old": "passed"})
    add_run(conn, "head1", 1, {"t::old": "passed", "t::new": "failed"})
    add_run(conn, "head1", 2, {"t::new": "failed"})
    assert induced(conn) == {"t::new"}


def test_flaky_failure_is_not_induced_but_is_flagged(conn):
    seed_pr(conn)
    add_run(conn, "base1", 1, {"t::a": "passed"})
    add_run(conn, "head1", 1, {"t::a": "failed"})
    add_run(conn, "head1", 2, {"t::a": "passed"})
    assert induced(conn) == set()
    flaky = {r[0] for r in conn.execute("SELECT nodeid FROM flaky_observation")}
    assert flaky == {"t::a"}


def test_failure_already_present_at_base_is_not_induced(conn):
    seed_pr(conn)
    add_run(conn, "base1", 1, {"t::a": "failed"})
    add_run(conn, "head1", 1, {"t::a": "failed"})
    add_run(conn, "head1", 2, {"t::a": "failed"})
    assert induced(conn) == set()


def test_no_label_when_base_run_did_not_complete(conn):
    seed_pr(conn)
    add_run(conn, "base1", 1, {}, status="install_error")
    add_run(conn, "head1", 1, {"t::a": "failed"})
    add_run(conn, "head1", 2, {"t::a": "failed"})
    assert induced(conn) == set()


def test_no_label_without_a_rerun(conn):
    seed_pr(conn)
    add_run(conn, "base1", 1, {"t::a": "passed"})
    add_run(conn, "head1", 1, {"t::a": "failed"})
    assert induced(conn) == set()
