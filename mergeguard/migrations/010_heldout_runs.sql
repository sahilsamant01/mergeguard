-- Schema v10 (decision D-016): the one-time held-out evaluation.
--
-- One row per repo, ever: the primary key refuses a second run, and the
-- triggers refuse edits and deletes. The row stores everything needed to
-- rebuild the report without scoring again.

CREATE TABLE heldout_runs (
    repo_id         INTEGER PRIMARY KEY REFERENCES repos (repo_id),
    git_head        TEXT    NOT NULL CHECK (length(git_head) = 40),
    selector_sha256 TEXT    NOT NULL CHECK (length(selector_sha256) = 64),
    ran_at          TEXT    NOT NULL,
    results         TEXT    NOT NULL CHECK (json_valid(results))
) STRICT;

CREATE TRIGGER heldout_runs_no_update BEFORE UPDATE ON heldout_runs BEGIN SELECT RAISE(ABORT, 'held-out runs are permanent (D-016)'); END;

CREATE TRIGGER heldout_runs_no_delete BEFORE DELETE ON heldout_runs BEGIN SELECT RAISE(ABORT, 'held-out runs are permanent (D-016)'); END;
