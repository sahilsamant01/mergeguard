-- Schema v3 (decision D-007): one dispatch per commit PER REPLAY SETUP.
--
-- A "setup" names the fork commit that holds the replay workflow and scripts
-- (dispatcher.SETUPS). Changing the setup (e.g. the Poetry version) allows
-- exactly one more run of each commit, and that is recorded here rather
-- than forced.
--
-- New state 'setup_mismatch': GitHub ran the dispatch on a fork commit other
-- than the setup's. The run exists but its results must not be used.
--
-- SQLite cannot change a primary key in place, so the table is rebuilt. The
-- migration runner wraps this file in one transaction with the version bump.

CREATE TABLE replay_dispatches_v3 (
    repo_id    INTEGER NOT NULL REFERENCES repos (repo_id),
    sha        TEXT    NOT NULL CHECK (length(sha) = 40 AND sha NOT GLOB '*[^0-9a-f]*'),
    setup      TEXT    NOT NULL CHECK (setup GLOB 's[0-9]*'),
    pr_number  INTEGER NOT NULL CHECK (pr_number >= 0),
    batch_id   TEXT    NOT NULL,
    state      TEXT    NOT NULL
               CHECK (state IN ('pending', 'dispatched', 'failed', 'setup_mismatch')),
    gha_run_id INTEGER,
    claimed_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL,
    CHECK ((state IN ('dispatched', 'setup_mismatch')) = (gha_run_id IS NOT NULL)),
    PRIMARY KEY (repo_id, sha, setup)
) STRICT;

-- Every row before v3 was dispatched under setup s1 (fork commit 4df5b6d, Poetry 2.5.3).
INSERT INTO replay_dispatches_v3
    (repo_id, sha, setup, pr_number, batch_id, state, gha_run_id, claimed_at, updated_at)
SELECT repo_id, sha, 's1', pr_number, batch_id, state, gha_run_id, claimed_at, updated_at
FROM replay_dispatches;

DROP TABLE replay_dispatches;
ALTER TABLE replay_dispatches_v3 RENAME TO replay_dispatches;
