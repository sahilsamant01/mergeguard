-- Schema v8 (decision D-014): a static import scan of each replayed commit's source.
--
-- The source comes from a bare git clone and is read as bytes and parsed with
-- ast.parse only: never imported, never executed. Parses are per blob, because
-- most files do not change between commits.

-- Did we read this commit's tree? 'missing' = the clone could not provide it.
CREATE TABLE source_scans (
    repo_id    INTEGER NOT NULL REFERENCES repos (repo_id),
    sha        TEXT    NOT NULL,
    status     TEXT    NOT NULL CHECK (status IN ('ok', 'missing')),
    scanned_at TEXT    NOT NULL,
    PRIMARY KEY (repo_id, sha)
) STRICT;

-- Every .py file in the commit's tree.
CREATE TABLE py_files (
    repo_id INTEGER NOT NULL,
    sha     TEXT    NOT NULL,
    path    TEXT    NOT NULL,                     -- untrusted text from PR code
    blob    TEXT    NOT NULL CHECK (length(blob) = 40),
    PRIMARY KEY (repo_id, sha, path),
    FOREIGN KEY (repo_id, sha) REFERENCES source_scans (repo_id, sha)
) STRICT;

-- One row per parsed blob. parsed = 0: too large or not valid Python.
CREATE TABLE py_blobs (
    blob   TEXT    PRIMARY KEY CHECK (length(blob) = 40),
    parsed INTEGER NOT NULL CHECK (parsed IN (0, 1))
) STRICT;

-- The import statements of a parsed blob, unresolved (resolution needs the
-- file's path and the commit's tree). names is a JSON list; ["*"] = star import.
CREATE TABLE blob_imports (
    blob   TEXT    NOT NULL REFERENCES py_blobs (blob),
    seq    INTEGER NOT NULL CHECK (seq >= 0),
    level  INTEGER NOT NULL CHECK (level >= 0),
    module TEXT    NOT NULL,
    names  TEXT    NOT NULL,
    PRIMARY KEY (blob, seq)
) STRICT;
