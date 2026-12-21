-- Schema v9 (decision D-015): does a parsed file walk or list the filesystem?
--
-- A test that calls walk/listdir/scandir/glob/iglob/rglob may read any source
-- file without importing it (sympy's test_code_quality checks whitespace in
-- every file). The selector runs such tests whenever source changes. Detected
-- statically from the syntax tree, like blob_imports; never executed.

CREATE TABLE blob_reads_tree (
    blob       TEXT    PRIMARY KEY REFERENCES py_blobs (blob),
    reads_tree INTEGER NOT NULL CHECK (reads_tree IN (0, 1))
) STRICT;
