-- Schema v7 (decision D-012): why a test failed, when pytest's own summary says
-- the failure says nothing about the code.
--
-- Raw rows stay raw (D-002): test_results keeps the outcome pytest reported.
-- result_reasons adds a reason for a failure, read from the
-- `FAILED <nodeid> - <message>` short-summary line of pytest-attempt<N>.log:
--   timeout           pytest-timeout stopped the test (runner load, not the PR)
--   hypothesis_flaky  Hypothesis saw the same input both pass and fail
-- reason_scans records which runs' logs were read, so "no reason" (still a
-- failure: unknown is treated as real) differs from "never looked".

CREATE TABLE result_reasons (
    run_id      INTEGER NOT NULL,
    nodeid      TEXT    NOT NULL,
    kind        TEXT    NOT NULL CHECK (kind IN ('timeout', 'hypothesis_flaky')),
    source_line TEXT    NOT NULL CHECK (length(source_line) <= 500),  -- untrusted text from PR code
    PRIMARY KEY (run_id, nodeid),
    FOREIGN KEY (run_id, nodeid) REFERENCES test_results (run_id, nodeid)
) STRICT;

CREATE TABLE reason_scans (
    run_id     INTEGER PRIMARY KEY REFERENCES test_runs (run_id),
    log_found  INTEGER NOT NULL CHECK (log_found IN (0, 1)),
    unmatched  INTEGER NOT NULL CHECK (unmatched >= 0)  -- failures with no summary line
) STRICT;

DROP VIEW pr_induced_failure;

-- As in v1, plus: neither the failure nor its rerun has a reason row.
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
WHERE (b.nodeid IS NULL OR b.outcome = 'passed')
  AND NOT EXISTS (SELECT 1 FROM result_reasons x WHERE x.run_id = rh1.run_id AND x.nodeid = h1.nodeid)
  AND NOT EXISTS (SELECT 1 FROM result_reasons x WHERE x.run_id = rh2.run_id AND x.nodeid = h2.nodeid);

-- What the reasons removed: would have been PR-induced, but a reason says the
-- failure is about the runner or randomness. Shown in the report, so a real
-- regression that hangs a test is visible rather than silently dropped.
CREATE VIEW indeterminate_failure AS
SELECT c.repo_id, c.pr_number, c.sha, c.base_sha, h1.nodeid,
       COALESCE(x1.kind, x2.kind) AS kind,
       x1.kind AS kind_attempt1, x2.kind AS kind_attempt2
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
LEFT JOIN result_reasons AS x1 ON x1.run_id = rh1.run_id AND x1.nodeid = h1.nodeid
LEFT JOIN result_reasons AS x2 ON x2.run_id = rh2.run_id AND x2.nodeid = h2.nodeid
WHERE (b.nodeid IS NULL OR b.outcome = 'passed')
  AND (x1.kind IS NOT NULL OR x2.kind IS NOT NULL);
