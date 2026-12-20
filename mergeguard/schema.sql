-- MergeGuard research dataset, schema version 1. Documented in docs/DATA.md.
-- Tables hold observations; views hold conclusions (labels).
-- STRICT tables make SQLite reject values of the wrong type instead of
-- silently storing them (plain SQLite would accept 'abc' in an INTEGER column).
-- The whole script runs as one transaction: either every object exists or none.

BEGIN;

CREATE TABLE schema_version (
    id      INTEGER PRIMARY KEY CHECK (id = 1),  -- at most one row
    version INTEGER NOT NULL
) STRICT;

CREATE TABLE repos (
    repo_id        INTEGER PRIMARY KEY,
    full_name      TEXT NOT NULL UNIQUE,          -- e.g. 'Textualize/rich'
    default_branch TEXT NOT NULL
) STRICT;

CREATE TABLE pull_requests (
    repo_id            INTEGER NOT NULL REFERENCES repos (repo_id),
    number             INTEGER NOT NULL,
    state              TEXT    NOT NULL CHECK (state IN ('open', 'closed')),
    merged             INTEGER NOT NULL CHECK (merged IN (0, 1)),
    created_at         TEXT    NOT NULL,
    closed_at          TEXT,
    author_association TEXT,
    PRIMARY KEY (repo_id, number)
) STRICT;

CREATE TABLE pr_commits (
    repo_id      INTEGER NOT NULL,
    pr_number    INTEGER NOT NULL,
    sha          TEXT    NOT NULL,
    position     INTEGER NOT NULL CHECK (position >= 1),  -- 1 = first commit in the PR
    committed_at TEXT    NOT NULL,                        -- leakage guard: order of history
    base_sha     TEXT    NOT NULL,                        -- merge-base with the default branch
    PRIMARY KEY (repo_id, pr_number, sha),
    FOREIGN KEY (repo_id, pr_number) REFERENCES pull_requests (repo_id, number)
) STRICT;

CREATE TABLE changed_files (
    repo_id     INTEGER NOT NULL REFERENCES repos (repo_id),
    base_sha    TEXT    NOT NULL,
    sha         TEXT    NOT NULL,
    path        TEXT    NOT NULL,
    change_type TEXT    NOT NULL CHECK (change_type IN ('added', 'modified', 'deleted', 'renamed')),
    additions   INTEGER NOT NULL CHECK (additions >= 0),
    deletions   INTEGER NOT NULL CHECK (deletions >= 0),
    PRIMARY KEY (repo_id, base_sha, sha, path)
) STRICT;

CREATE TABLE test_runs (
    run_id       INTEGER PRIMARY KEY,
    repo_id      INTEGER NOT NULL REFERENCES repos (repo_id),
    sha          TEXT    NOT NULL,
    python       TEXT    NOT NULL,                  -- e.g. '3.12'
    os           TEXT    NOT NULL,                  -- e.g. 'ubuntu-latest'
    attempt      INTEGER NOT NULL CHECK (attempt >= 1),
    scope        TEXT    NOT NULL CHECK (scope IN ('full', 'rerun_failed')),
    status       TEXT    NOT NULL CHECK (status IN ('ok', 'install_error', 'collect_error', 'timeout')),
    wall_seconds REAL    CHECK (wall_seconds >= 0),
    gha_run_id   INTEGER,                           -- where the evidence came from
    collected_at TEXT,
    -- The same fact can never be stored twice. The index behind this
    -- constraint also serves lookups by (repo_id, sha).
    UNIQUE (repo_id, sha, python, os, attempt)
) STRICT;

CREATE TABLE test_results (
    run_id     INTEGER NOT NULL REFERENCES test_runs (run_id),
    nodeid     TEXT    NOT NULL,                    -- untrusted text from PR code
    outcome    TEXT    NOT NULL CHECK (outcome IN ('passed', 'failed', 'error', 'skipped')),
    duration_s REAL    NOT NULL CHECK (duration_s >= 0),
    PRIMARY KEY (run_id, nodeid)
) STRICT;

-- A failure the PR caused (see docs/DATA.md for the full rule):
-- failed/errored on attempt 1 AND on the rerun at the PR commit, and at the
-- base (completed run, same environment) it passed or did not exist yet.
CREATE VIEW pr_induced_failure AS
SELECT c.repo_id, c.pr_number, c.sha, c.base_sha, h1.nodeid
FROM pr_commits AS c
JOIN test_runs AS rh1
  ON rh1.repo_id = c.repo_id AND rh1.sha = c.sha
 AND rh1.attempt = 1 AND rh1.status = 'ok'
JOIN test_results AS h1
  ON h1.run_id = rh1.run_id AND h1.outcome IN ('failed', 'error')
JOIN test_runs AS rh2
  ON rh2.repo_id = c.repo_id AND rh2.sha = c.sha
 AND rh2.python = rh1.python AND rh2.os = rh1.os
 AND rh2.attempt = 2 AND rh2.status = 'ok'
JOIN test_results AS h2
  ON h2.run_id = rh2.run_id AND h2.nodeid = h1.nodeid
 AND h2.outcome IN ('failed', 'error')
JOIN test_runs AS rb
  ON rb.repo_id = c.repo_id AND rb.sha = c.base_sha
 AND rb.python = rh1.python AND rb.os = rh1.os
 AND rb.attempt = 1 AND rb.status = 'ok'
LEFT JOIN test_results AS b
  ON b.run_id = rb.run_id AND b.nodeid = h1.nodeid
WHERE b.nodeid IS NULL OR b.outcome = 'passed';

-- Failed on attempt 1, passed on the rerun: same commit, same environment.
CREATE VIEW flaky_observation AS
SELECT r1.repo_id, r1.sha, t1.nodeid
FROM test_runs AS r1
JOIN test_results AS t1
  ON t1.run_id = r1.run_id AND t1.outcome IN ('failed', 'error')
JOIN test_runs AS r2
  ON r2.repo_id = r1.repo_id AND r2.sha = r1.sha
 AND r2.python = r1.python AND r2.os = r1.os AND r2.attempt = 2
JOIN test_results AS t2
  ON t2.run_id = r2.run_id AND t2.nodeid = t1.nodeid AND t2.outcome = 'passed'
WHERE r1.attempt = 1;

INSERT INTO schema_version (id, version) VALUES (1, 1);

COMMIT;
