-- App store version 3 (D-019, step 6d): what each job decided and posted, and how long it took.
-- latency_s is webhook received -> result posted (a brief target). Insert-only.
CREATE TABLE job_results (
    job_id       INTEGER NOT NULL PRIMARY KEY REFERENCES jobs (job_id),
    mode         TEXT    NOT NULL CHECK (mode IN ('select', 'full', 'stale')),
    reason       TEXT    NOT NULL,
    files        TEXT    NOT NULL,
    risk_score   INTEGER,
    risk_band    TEXT,
    check_run_id INTEGER,
    started_at   TEXT    NOT NULL,
    finished_at  TEXT    NOT NULL,
    latency_s    REAL    NOT NULL
) STRICT;
CREATE TRIGGER job_results_no_update BEFORE UPDATE ON job_results BEGIN SELECT RAISE(ABORT, 'job_results are insert-only'); END;
CREATE TRIGGER job_results_no_delete BEFORE DELETE ON job_results BEGIN SELECT RAISE(ABORT, 'job_results are insert-only'); END;
