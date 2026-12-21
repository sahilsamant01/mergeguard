-- Schema v11 (decision D-017): named test sets, insert-only.
--
-- 'd016-scored' holds the commits the one-time D-016 evaluation scored: they
-- can never count in a later test set. Later sets (ts2) are defined by rule
-- in mergeguard/testsets.py, before the data that fills them exists.

CREATE TABLE test_sets (
    name     TEXT    NOT NULL,
    repo_id  INTEGER NOT NULL REFERENCES repos (repo_id),
    sha      TEXT    NOT NULL,
    added_at TEXT    NOT NULL,
    PRIMARY KEY (name, repo_id, sha)
) STRICT;

CREATE TRIGGER test_sets_no_update BEFORE UPDATE ON test_sets BEGIN SELECT RAISE(ABORT, 'test sets are insert-only (D-017)'); END;
CREATE TRIGGER test_sets_no_delete BEFORE DELETE ON test_sets BEGIN SELECT RAISE(ABORT, 'test sets are insert-only (D-017)'); END;
