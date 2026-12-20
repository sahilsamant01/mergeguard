-- Schema v4 (decision D-009): where each test run came from.
--
-- setup      replay setup that produced the run (dispatcher.SETUPS)
-- installer  how the commit was installed
-- lock_stale 1 if Poetry warned that poetry.lock did not match pyproject.toml
-- rootdir    directory pytest's node IDs are relative to (rich: 'tests');
--            the test file is rootdir || '/' || the node ID's file part
--
-- Nullable because ADD COLUMN cannot add NOT NULL without a default; the
-- parser always sets all four. test_runs was empty when this was applied.

ALTER TABLE test_runs ADD COLUMN setup TEXT CHECK (setup IS NULL OR setup GLOB 's[0-9]*');
ALTER TABLE test_runs ADD COLUMN installer TEXT
    CHECK (installer IS NULL OR installer IN ('uv', 'poetry', 'none'));
ALTER TABLE test_runs ADD COLUMN lock_stale INTEGER CHECK (lock_stale IS NULL OR lock_stale IN (0, 1));
ALTER TABLE test_runs ADD COLUMN rootdir TEXT
    CHECK (rootdir IS NULL OR (rootdir != '' AND rootdir NOT GLOB '/*' AND rootdir NOT GLOB '*..*'));
