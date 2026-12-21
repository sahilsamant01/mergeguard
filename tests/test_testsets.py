"""Tests for named test sets (decision D-017), on the synthetic world of test_evaluate."""

import sqlite3

import pytest

from mergeguard import evaluate, heldout, testsets
from test_evaluate import NOW, add_run, conn  # noqa: F401  (fixture)
from test_heldout import DIGEST, HEAD, scan_heldout


def scored(c):
    scan_heldout(c)
    heldout.run(c, 1, "o/r", HEAD, True, DIGEST, NOW)


def test_freeze_records_exactly_what_d016_scored_once(conn):  # noqa: F811
    with pytest.raises(testsets.FreezeRefused, match="no D-016 run"):
        testsets.freeze_d016(conn, 1, NOW)
    scored(conn)
    assert testsets.freeze_d016(conn, 1, NOW) == 1
    assert testsets.members(conn, 1, testsets.D016) == {"h4"}
    with pytest.raises(testsets.FreezeRefused, match="already frozen"):
        testsets.freeze_d016(conn, 1, NOW)
    with pytest.raises(sqlite3.IntegrityError, match="insert-only"):
        conn.execute("DELETE FROM test_sets")
    with pytest.raises(sqlite3.IntegrityError, match="insert-only"):
        conn.execute("UPDATE test_sets SET sha = ?", ("b" * 40,))


def new_heldout_head(c, sha="h5"):
    c.execute("INSERT INTO pull_requests (repo_id, number, state, merged, created_at)"
              " VALUES (1, 5, 'closed', 0, '2026-03-09T00:00:00Z')")
    c.execute("INSERT INTO eval_split VALUES (1, 5, 'heldout', ?)", (NOW,))
    c.execute("INSERT INTO pr_commits VALUES (1, 5, ?, 1, '2026-03-09T00:00:00Z', 'b')", (sha,))
    add_run(c, sha, 1)


def test_freeze_refuses_once_new_heldout_runs_arrived(conn):  # noqa: F811
    scored(conn)
    new_heldout_head(conn)
    with pytest.raises(testsets.FreezeRefused, match="D-016 scored 1"):
        testsets.freeze_d016(conn, 1, NOW)
    assert testsets.members(conn, 1, testsets.D016) == set()


def test_ts2_is_new_heldout_heads_minus_what_d016_could_judge(conn):  # noqa: F811
    scored(conn)
    with pytest.raises(testsets.FreezeRefused, match="before ts2"):
        testsets.ts2(conn, 1)
    testsets.freeze_d016(conn, 1, NOW)
    with pytest.raises(testsets.FreezeRefused, match="before ts2"):  # recall set not frozen yet
        testsets.ts2(conn, 1)
    assert testsets.freeze_d016_recall(conn, 1, NOW) == 1  # h4's base 'b' had a full run
    assert testsets.ts2(conn, 1) == []
    new_heldout_head(conn)
    assert testsets.ts2(conn, 1) == ["h5"]
    assert "h5" not in evaluate.split_shas(conn, 1, "dev")


def unlabelable_heldout_world(c):
    """h4's base never ran: D-016 scores h4's time but cannot judge its recall."""
    c.execute("UPDATE pr_commits SET base_sha = 'nb' WHERE sha = 'h4'")
    c.commit()


def test_recall_set_holds_only_what_had_a_base_run(conn):  # noqa: F811
    unlabelable_heldout_world(conn)
    scored(conn)
    testsets.freeze_d016(conn, 1, NOW)
    assert testsets.freeze_d016_recall(conn, 1, NOW) == 0
    assert testsets.ts2(conn, 1) == ["h4"]  # once 'nb' runs, h4 can be labelled and counts in ts2
    with pytest.raises(testsets.FreezeRefused, match="already frozen"):
        testsets.freeze_d016_recall(conn, 1, NOW)


def test_recall_freeze_needs_d016_scored_first(conn):  # noqa: F811
    scored(conn)
    with pytest.raises(testsets.FreezeRefused, match="freeze d016-scored first"):
        testsets.freeze_d016_recall(conn, 1, NOW)


def test_recall_freeze_refuses_after_new_dispatches(conn):  # noqa: F811
    unlabelable_heldout_world(conn)
    scored(conn)
    testsets.freeze_d016(conn, 1, NOW)
    conn.execute("INSERT INTO replay_dispatches (repo_id, sha, setup, pr_number, batch_id, state, gha_run_id,"
                 " claimed_at, updated_at) VALUES (1, ?, 's1', 0, 'b', 'pending', NULL, ?, ?)",
                 ("c" * 40, "2026-12-22T00:00:00Z", "2026-12-22T00:00:00Z"))
    with pytest.raises(testsets.FreezeRefused, match="claimed for replay after D-016"):
        testsets.freeze_d016_recall(conn, 1, NOW)


def test_labelable_needs_an_ok_base_run(conn):  # noqa: F811
    assert testsets.labelable(conn, 1, {"h1", "h4", "nope"}) == {"h1", "h4"}
    conn.execute("UPDATE test_runs SET status = 'collect_error' WHERE sha = 'b'")
    assert testsets.labelable(conn, 1, {"h1", "h4"}) == set()
