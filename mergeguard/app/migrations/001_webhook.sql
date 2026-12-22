-- App store version 1 (D-019, step 6a): webhook deliveries and the job queue.
-- Kept in its own file, data/app.sqlite: the App never reads the research database.

-- Every signed delivery, once. Insert-only: a repeated X-GitHub-Delivery is a replay.
CREATE TABLE deliveries (
    delivery_id TEXT NOT NULL PRIMARY KEY,
    event       TEXT NOT NULL,
    action      TEXT,
    received_at TEXT NOT NULL,
    outcome     TEXT NOT NULL CHECK (outcome IN ('queued', 'ignored'))
) STRICT;
CREATE TRIGGER deliveries_no_update BEFORE UPDATE ON deliveries BEGIN SELECT RAISE(ABORT, 'deliveries are insert-only'); END;
CREATE TRIGGER deliveries_no_delete BEFORE DELETE ON deliveries BEGIN SELECT RAISE(ABORT, 'deliveries are insert-only'); END;

-- One job per queued delivery. base_sha is the base branch tip from the payload;
-- the worker (6c) works out the merge base itself.
CREATE TABLE jobs (
    job_id          INTEGER PRIMARY KEY,
    delivery_id     TEXT    NOT NULL UNIQUE REFERENCES deliveries (delivery_id),
    installation_id INTEGER NOT NULL CHECK (installation_id > 0),
    repo            TEXT    NOT NULL,
    pr_number       INTEGER NOT NULL CHECK (pr_number > 0),
    head_sha        TEXT    NOT NULL CHECK (length(head_sha) = 40),
    base_sha        TEXT    NOT NULL CHECK (length(base_sha) = 40),
    state           TEXT    NOT NULL CHECK (state IN ('queued', 'running', 'done', 'failed', 'superseded')),
    received_at     TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL
) STRICT;
CREATE INDEX jobs_by_pr ON jobs (repo, pr_number, state);
