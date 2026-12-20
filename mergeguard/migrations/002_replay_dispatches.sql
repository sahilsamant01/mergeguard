-- Migration 2 (decision D-006): ledger of commits sent to the replay workflow.
-- Migration files hold only schema changes. db.init_db wraps each one in a
-- transaction together with the schema_version bump, so it applies fully
-- or not at all.

CREATE TABLE replay_dispatches (
    repo_id    INTEGER NOT NULL REFERENCES repos (repo_id),
    -- 40 lowercase hex digits, re-checked here even though the dispatcher
    -- and run_commit.sh check it too (defence in depth, THREAT.md T9)
    sha        TEXT    NOT NULL CHECK (length(sha) = 40 AND sha NOT GLOB '*[^0-9a-f]*'),
    pr_number  INTEGER NOT NULL CHECK (pr_number >= 0),   -- 0 = default-branch base commit
    batch_id   TEXT    NOT NULL,
    -- pending:    claimed, POST not yet confirmed (never auto-resent: it may be running)
    -- dispatched: GitHub accepted it; gha_run_id says where
    -- failed:     GitHub rejected the POST; resent only on explicit request
    state      TEXT    NOT NULL CHECK (state IN ('pending', 'dispatched', 'failed')),
    gha_run_id INTEGER,
    claimed_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL,
    -- a run id exists exactly when the commit was dispatched
    CHECK ((state = 'dispatched') = (gha_run_id IS NOT NULL)),
    PRIMARY KEY (repo_id, sha)   -- one claim per commit: "never dispatch twice"
) STRICT;
