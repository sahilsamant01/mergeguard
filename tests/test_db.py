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


# --- migrations (schema v2, decision D-006) ----------------------------------


def make_v1_database(path):
    """A database exactly as pilot step 1 created it, with one data row."""
    raw = sqlite3.connect(path)
    raw.executescript(db.SCHEMA_FILE.read_text(encoding="utf-8"))
    raw.execute("INSERT INTO repos (repo_id, full_name, default_branch) VALUES (1, 'o/r', 'main')")
    raw.commit()
    raw.close()


def version_of(path):
    raw = sqlite3.connect(path)
    v = raw.execute("SELECT version FROM schema_version").fetchone()[0]
    raw.close()
    return v


def write_migrations(directory, files):
    directory.mkdir()
    for name, sql in files.items():
        (directory / name).write_text(sql)
    return directory


def test_fresh_database_is_at_latest_version_with_ledger(conn):
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    assert db.SCHEMA_VERSION >= 2
    assert "replay_dispatches" in names(conn, "table")


def test_v1_database_upgrades_and_keeps_its_data(tmp_path):
    path = tmp_path / "old.sqlite"
    make_v1_database(path)
    assert version_of(path) == 1
    conn = db.init_db(path)
    assert conn.execute("SELECT full_name FROM repos").fetchall() == [("o/r",)]
    assert "replay_dispatches" in names(conn, "table")
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.close()


def test_failed_migration_leaves_database_untouched(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite"
    make_v1_database(path)
    bad = write_migrations(
        tmp_path / "migs",
        {"002_bad.sql": "CREATE TABLE half_done (x INTEGER);\nTHIS IS NOT SQL;\n"},
    )
    monkeypatch.setattr(db, "MIGRATIONS_DIR", bad)
    with pytest.raises(sqlite3.Error):
        db.init_db(path)
    assert version_of(path) == 1
    raw = sqlite3.connect(path)
    assert "half_done" not in names(raw, "table")  # the partial table was rolled back
    raw.close()


def test_runner_bumps_the_version_so_files_cannot_forget(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite"
    make_v1_database(path)
    migs = write_migrations(tmp_path / "migs", {"002_t.sql": "CREATE TABLE t (x INTEGER);\n"})
    monkeypatch.setattr(db, "MIGRATIONS_DIR", migs)
    db.init_db(path).close()
    assert version_of(path) == 2


@pytest.mark.parametrize("control", ["BEGIN;", "COMMIT;", "  rollback;", "END TRANSACTION;"])
def test_migration_with_its_own_transaction_control_is_rejected(tmp_path, monkeypatch, control):
    path = tmp_path / "old.sqlite"
    make_v1_database(path)
    migs = write_migrations(
        tmp_path / "migs", {"002_x.sql": f"CREATE TABLE t (x INTEGER);\n{control}\n"}
    )
    monkeypatch.setattr(db, "MIGRATIONS_DIR", migs)
    with pytest.raises(RuntimeError, match="transaction"):
        db.init_db(path)
    assert version_of(path) == 1  # rejected before anything ran


def test_gap_in_migration_numbers_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite"
    make_v1_database(path)
    migs = write_migrations(
        tmp_path / "migs",
        {"002_a.sql": "CREATE TABLE a (x INTEGER);\n", "004_c.sql": "CREATE TABLE c (x INTEGER);\n"},
    )
    monkeypatch.setattr(db, "MIGRATIONS_DIR", migs)
    with pytest.raises(RuntimeError, match="missing migration 3"):
        db.init_db(path)
    assert version_of(path) == 1  # checked before anything was applied


# --- dispatch ledger constraints ----------------------------------------------

SHA = "0123456789abcdef0123456789abcdef01234567"


def add_dispatch(conn, sha=SHA, state="pending", run_id=None, setup="s2"):
    conn.execute(
        "INSERT INTO replay_dispatches"
        " (repo_id, sha, setup, pr_number, batch_id, state, gha_run_id, claimed_at, updated_at)"
        " VALUES (1, ?, ?, 7, 'b1', ?, ?, '2026-12-20T00:00:00Z', '2026-12-20T00:00:00Z')",
        (sha, setup, state, run_id),
    )


def test_ledger_accepts_a_valid_claim_and_rejects_a_second(conn):
    seed_pr(conn)
    add_dispatch(conn)
    with pytest.raises(sqlite3.IntegrityError):
        add_dispatch(conn)  # same sha claimed twice under the same setup


def test_ledger_allows_one_more_claim_per_new_setup(conn):
    seed_pr(conn)
    add_dispatch(conn, setup="s1", state="dispatched", run_id=1)
    add_dispatch(conn, setup="s2")  # a new setup allows exactly one more run
    with pytest.raises(sqlite3.IntegrityError):
        add_dispatch(conn, setup="s2")


@pytest.mark.parametrize("bad_setup", ["", "main", "S2", "2"])
def test_ledger_rejects_malformed_setup_names(conn, bad_setup):
    seed_pr(conn)
    with pytest.raises(sqlite3.IntegrityError):
        add_dispatch(conn, setup=bad_setup)


@pytest.mark.parametrize("bad_sha", ["abc", SHA.upper(), SHA[:-1] + "g", SHA + "0"])
def test_ledger_rejects_malformed_shas(conn, bad_sha):
    seed_pr(conn)
    with pytest.raises(sqlite3.IntegrityError):
        add_dispatch(conn, sha=bad_sha)


@pytest.mark.parametrize(
    "state, run_id",
    [("dispatched", None), ("setup_mismatch", None), ("pending", 123), ("failed", 123), ("sent", None)],
)
def test_ledger_run_id_must_match_state(conn, state, run_id):
    seed_pr(conn)
    with pytest.raises(sqlite3.IntegrityError):
        add_dispatch(conn, state=state, run_id=run_id)


def test_v2_ledger_rows_become_setup_s1_on_upgrade(tmp_path, monkeypatch):
    path = tmp_path / "v2.sqlite"
    make_v1_database(path)
    only_002 = write_migrations(
        tmp_path / "migs", {"002_replay_dispatches.sql": (db.MIGRATIONS_DIR / "002_replay_dispatches.sql").read_text()}
    )
    monkeypatch.setattr(db, "MIGRATIONS_DIR", only_002)
    conn = db.init_db(path)
    conn.execute(
        "INSERT INTO replay_dispatches (repo_id, sha, pr_number, batch_id, state, gha_run_id, claimed_at, updated_at)"
        " VALUES (1, ?, 7, 'trial', 'dispatched', 99, 't0', 't1')",
        (SHA,),
    )
    conn.commit()
    conn.close()
    assert version_of(path) == 2
    monkeypatch.undo()
    conn = db.init_db(path)
    assert version_of(path) == db.SCHEMA_VERSION >= 3
    assert conn.execute("SELECT sha, setup, state, gha_run_id, batch_id, claimed_at FROM replay_dispatches").fetchall() == [
        (SHA, "s1", "dispatched", 99, "trial", "t0")
    ]
    conn.close()


# --- schema v4: provenance columns on test_runs (D-009) -----------------------------


def add_provenance_run(conn, **cols):
    base = {"sha": SHA, "setup": "s3", "installer": "poetry", "lock_stale": 0, "rootdir": "tests"}
    base.update(cols)
    conn.execute(
        "INSERT INTO test_runs (repo_id, sha, python, os, attempt, scope, status, setup, installer, lock_stale, rootdir)"
        " VALUES (1, :sha, '3.12', 'ubuntu24', 1, 'full', 'ok', :setup, :installer, :lock_stale, :rootdir)",
        base,
    )


def test_test_runs_accepts_provenance(conn):
    seed_pr(conn)
    add_provenance_run(conn)
    assert conn.execute("SELECT setup, installer, lock_stale, rootdir FROM test_runs").fetchall() == [("s3", "poetry", 0, "tests")]


@pytest.mark.parametrize(
    "col, bad",
    [("setup", "main"), ("installer", "conda"), ("lock_stale", 2), ("rootdir", "/abs"), ("rootdir", "a/../b"), ("rootdir", "")],
)
def test_test_runs_rejects_bad_provenance(conn, col, bad):
    seed_pr(conn)
    with pytest.raises(sqlite3.IntegrityError):
        add_provenance_run(conn, **{col: bad})


# --- schema v5: frozen evaluation split (D-010) -----------------------------------------


def test_eval_split_rows_can_be_added_but_never_changed_or_removed(conn):
    seed_pr(conn)
    conn.execute("INSERT INTO eval_split VALUES (1, 7, 'dev', '2026-12-20T00:00:00Z')")
    with pytest.raises(sqlite3.IntegrityError, match="frozen"):
        conn.execute("UPDATE eval_split SET split = 'heldout'")
    with pytest.raises(sqlite3.IntegrityError, match="frozen"):
        conn.execute("DELETE FROM eval_split")


@pytest.mark.parametrize("row", [(1, 7, 'test', 't'), (1, 99, 'dev', 't')], ids=["bad split", "unknown PR"])
def test_eval_split_rejects_bad_rows(conn, row):
    seed_pr(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO eval_split VALUES (?, ?, ?, ?)", row)


# --- table rebuilds (D-011, migration 006) ------------------------------------------------


def _v5_with_runs(tmp_path, monkeypatch):
    """A database at v5 holding two runs and their results; returns its path."""
    path = tmp_path / "v5.sqlite"
    upto5 = write_migrations(tmp_path / "migs5", {
        p.name: p.read_text() for _, p in db.migrations() if int(p.name[:3]) <= 5
    })
    monkeypatch.setattr(db, "MIGRATIONS_DIR", upto5)
    conn = db.init_db(path)
    seed_pr(conn)
    add_run(conn, "head1", 1, {"t.py::a": "failed", "t.py::b": "passed"})
    add_run(conn, "head1", 2, {"t.py::a": "failed"})
    add_run(conn, "base1", 1, {"t.py::a": "passed", "t.py::b": "passed"})
    conn.execute("UPDATE test_runs SET setup = 's1', installer = 'poetry', lock_stale = 0, rootdir = 'tests'")
    conn.commit()
    conn.close()
    monkeypatch.undo()
    return path


def test_v6_rebuild_keeps_every_run_result_and_label(tmp_path, monkeypatch):
    path = _v5_with_runs(tmp_path, monkeypatch)
    before = sqlite3.connect(path)
    runs = before.execute("SELECT * FROM test_runs ORDER BY run_id").fetchall()
    results = before.execute("SELECT * FROM test_results ORDER BY run_id, nodeid").fetchall()
    before.close()
    conn = db.init_db(path)
    assert version_of(path) == db.SCHEMA_VERSION >= 6
    assert conn.execute("SELECT * FROM test_runs ORDER BY run_id").fetchall() == runs
    assert conn.execute("SELECT * FROM test_results ORDER BY run_id, nodeid").fetchall() == results
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT * FROM pr_induced_failure").fetchall() == [(1, 7, "head1", "base1", "t.py::a")]
    assert conn.execute("PRAGMA foreign_keys").fetchone() == (1,)  # back on afterwards
    with pytest.raises(sqlite3.IntegrityError):  # references are still enforced
        conn.execute("INSERT INTO test_results VALUES (999, 'x', 'passed', 0.1)")


def test_v6_accepts_pip_and_still_rejects_unknown_installers(tmp_path, monkeypatch):
    conn = db.init_db(_v5_with_runs(tmp_path, monkeypatch))
    conn.execute("UPDATE test_runs SET installer = 'pip' WHERE sha = 'base1'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE test_runs SET installer = 'conda' WHERE sha = 'base1'")


def test_rebuild_migration_that_breaks_references_is_rolled_back(tmp_path, monkeypatch):
    path = _v5_with_runs(tmp_path, monkeypatch)
    migs = write_migrations(tmp_path / "bad", {
        **{p.name: p.read_text() for _, p in db.migrations() if int(p.name[:3]) <= 5},
        "006_bad.sql": "-- mergeguard: rebuild\nDELETE FROM test_runs WHERE sha = 'head1';\n",
    })
    monkeypatch.setattr(db, "MIGRATIONS_DIR", migs)
    with pytest.raises(sqlite3.IntegrityError, match="foreign key"):
        db.init_db(path)
    raw = sqlite3.connect(path)
    assert version_of(path) == 5
    assert raw.execute("SELECT COUNT(*) FROM test_runs").fetchone()[0] == 3
    raw.close()


# --- v7: failure reasons (D-012) ------------------------------------------------------


def _v7_conn(tmp_path):
    conn = db.init_db(tmp_path / "v7.sqlite")
    conn.execute("INSERT INTO repos (repo_id, full_name, default_branch) VALUES (1, 'o/r', 'main')")
    conn.execute("INSERT INTO test_runs (run_id, repo_id, sha, python, os, attempt, scope, status)"
                 " VALUES (1, 1, 'h', '3.12', 'ubuntu24', 1, 'full', 'ok')")
    conn.execute("INSERT INTO test_results VALUES (1, 'a.py::t', 'failed', 60.0)")
    return conn


def test_a_reason_needs_an_existing_result(tmp_path):
    conn = _v7_conn(tmp_path)
    conn.execute("INSERT INTO result_reasons VALUES (1, 'a.py::t', 'timeout', 'FAILED a.py::t - ...')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO result_reasons VALUES (1, 'a.py::other', 'timeout', 'x')")


@pytest.mark.parametrize("kind, line", [("slow", "x"), ("timeout", "x" * 501)])
def test_reason_kind_and_line_length_are_checked(tmp_path, kind, line):
    conn = _v7_conn(tmp_path)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO result_reasons VALUES (1, 'a.py::t', ?, ?)", (kind, line))
