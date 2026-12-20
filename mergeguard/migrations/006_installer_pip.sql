-- mergeguard: rebuild
-- Schema v6 (decision D-011): allow installer 'pip' (sympy installs with pip
-- against one frozen constraints file).
--
-- SQLite cannot change a CHECK, so test_runs is rebuilt with identical columns,
-- rows and run_ids; only the installer CHECK differs. test_results points at
-- test_runs(run_id), so this runs in the runner's rebuild mode (db.py):
-- foreign keys off, then PRAGMA foreign_key_check must come back empty before
-- the commit. The two views read test_runs and are dropped and recreated
-- unchanged (copied from schema.sql).

DROP VIEW pr_induced_failure;
DROP VIEW flaky_observation;

CREATE TABLE test_runs_v6 (
    run_id       INTEGER PRIMARY KEY,
    repo_id      INTEGER NOT NULL REFERENCES repos (repo_id),
    sha          TEXT    NOT NULL,
    python       TEXT    NOT NULL,
    os           TEXT    NOT NULL,
    attempt      INTEGER NOT NULL CHECK (attempt >= 1),
    scope        TEXT    NOT NULL CHECK (scope IN ('full', 'rerun_failed')),
    status       TEXT    NOT NULL CHECK (status IN ('ok', 'install_error', 'collect_error', 'timeout')),
    wall_seconds REAL    CHECK (wall_seconds >= 0),
    gha_run_id   INTEGER,
    collected_at TEXT,
    setup        TEXT CHECK (setup IS NULL OR setup GLOB 's[0-9]*'),
    installer    TEXT CHECK (installer IS NULL OR installer IN ('uv', 'poetry', 'pip', 'none')),
    lock_stale   INTEGER CHECK (lock_stale IS NULL OR lock_stale IN (0, 1)),
    rootdir      TEXT CHECK (rootdir IS NULL OR (rootdir != '' AND rootdir NOT GLOB '/*' AND rootdir NOT GLOB '*..*')),
    UNIQUE (repo_id, sha, python, os, attempt)
) STRICT;

INSERT INTO test_runs_v6
    (run_id, repo_id, sha, python, os, attempt, scope, status, wall_seconds, gha_run_id, collected_at,
     setup, installer, lock_stale, rootdir)
SELECT run_id, repo_id, sha, python, os, attempt, scope, status, wall_seconds, gha_run_id, collected_at,
       setup, installer, lock_stale, rootdir
FROM test_runs;

DROP TABLE test_runs;
ALTER TABLE test_runs_v6 RENAME TO test_runs;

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
