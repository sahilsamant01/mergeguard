-- Schema v5 (decision D-010): the held-out split, frozen before any selector exists.
--
-- One row per PR. Splits are by PR, never by commit: commits of one PR on
-- both sides would leak. Rows can be added (a new repo) but never changed
-- or removed; the triggers make the database itself refuse.

CREATE TABLE eval_split (
    repo_id   INTEGER NOT NULL,
    pr_number INTEGER NOT NULL,
    split     TEXT    NOT NULL CHECK (split IN ('dev', 'heldout')),
    frozen_at TEXT    NOT NULL,
    PRIMARY KEY (repo_id, pr_number),
    FOREIGN KEY (repo_id, pr_number) REFERENCES pull_requests (repo_id, number)
) STRICT;

CREATE TRIGGER eval_split_is_frozen_update BEFORE UPDATE ON eval_split BEGIN SELECT RAISE(ABORT, 'eval_split is frozen'); END;
CREATE TRIGGER eval_split_is_frozen_delete BEFORE DELETE ON eval_split BEGIN SELECT RAISE(ABORT, 'eval_split is frozen'); END;
