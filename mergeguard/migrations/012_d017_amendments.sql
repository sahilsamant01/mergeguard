-- Schema v12 (decision D-017, amendments A and B).
--
-- A: commits whose run GitHub cancelled before their job finished.
--
-- New ledger state 'cancelled': set only by `dispatcher reconcile`, and only when
-- the run concluded 'cancelled', the commit's job did not conclude 'success', and
-- the commit has no result in test_runs. A cancelled commit counts as needed
-- again. The run it was cancelled in is kept in dispatch_cancellations
-- (insert-only), because the ledger row drops its run id.
--
-- SQLite cannot change a CHECK in place, so the ledger is rebuilt (as in v3).

CREATE TABLE replay_dispatches_v12 (
    repo_id    INTEGER NOT NULL REFERENCES repos (repo_id),
    sha        TEXT    NOT NULL CHECK (length(sha) = 40 AND sha NOT GLOB '*[^0-9a-f]*'),
    setup      TEXT    NOT NULL CHECK (setup GLOB 's[0-9]*'),
    pr_number  INTEGER NOT NULL CHECK (pr_number >= 0),
    batch_id   TEXT    NOT NULL,
    state      TEXT    NOT NULL
               CHECK (state IN ('pending', 'dispatched', 'failed', 'setup_mismatch', 'cancelled')),
    gha_run_id INTEGER,
    claimed_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL,
    CHECK ((state IN ('dispatched', 'setup_mismatch')) = (gha_run_id IS NOT NULL)),
    PRIMARY KEY (repo_id, sha, setup)
) STRICT;

INSERT INTO replay_dispatches_v12 SELECT * FROM replay_dispatches;
DROP TABLE replay_dispatches;
ALTER TABLE replay_dispatches_v12 RENAME TO replay_dispatches;

CREATE TABLE dispatch_cancellations (
    repo_id       INTEGER NOT NULL REFERENCES repos (repo_id),
    sha           TEXT    NOT NULL,
    setup         TEXT    NOT NULL,
    gha_run_id    INTEGER NOT NULL,
    job_conclusion TEXT,               -- NULL: GitHub listed no job for the commit
    reconciled_at TEXT    NOT NULL,
    PRIMARY KEY (repo_id, sha, setup, gha_run_id)
) STRICT;

CREATE TRIGGER dispatch_cancellations_no_update BEFORE UPDATE ON dispatch_cancellations BEGIN SELECT RAISE(ABORT, 'cancellations are insert-only (D-017)'); END;
CREATE TRIGGER dispatch_cancellations_no_delete BEFORE DELETE ON dispatch_cancellations BEGIN SELECT RAISE(ABORT, 'cancellations are insert-only (D-017)'); END;

-- B: one row per frozen test set, so a set that froze empty is still frozen.
CREATE TABLE test_set_freezes (
    name      TEXT    NOT NULL,
    repo_id   INTEGER NOT NULL REFERENCES repos (repo_id),
    size      INTEGER NOT NULL CHECK (size >= 0),
    frozen_at TEXT    NOT NULL,
    PRIMARY KEY (name, repo_id)
) STRICT;

-- d016-scored was frozen under v11, before this table existed.
INSERT INTO test_set_freezes
SELECT name, repo_id, COUNT(*), MIN(added_at) FROM test_sets GROUP BY name, repo_id;

CREATE TRIGGER test_set_freezes_no_update BEFORE UPDATE ON test_set_freezes BEGIN SELECT RAISE(ABORT, 'test sets are insert-only (D-017)'); END;
CREATE TRIGGER test_set_freezes_no_delete BEFORE DELETE ON test_set_freezes BEGIN SELECT RAISE(ABORT, 'test sets are insert-only (D-017)'); END;
