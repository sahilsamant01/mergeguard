-- App store version 2 (D-019, step 6c): parsed imports per git blob, never the source.
-- A blob sha names its content exactly (checked on download), so a row never goes stale
-- and a file is never downloaded twice. imports is JSON [[level, module, [names]], ...],
-- or NULL when the file does not parse.
CREATE TABLE blob_parse (
    blob_sha   TEXT    NOT NULL PRIMARY KEY CHECK (length(blob_sha) = 40),
    imports    TEXT,
    reads_tree INTEGER NOT NULL CHECK (reads_tree IN (0, 1)),
    parsed_at  TEXT    NOT NULL
) STRICT;
CREATE TRIGGER blob_parse_no_update BEFORE UPDATE ON blob_parse BEGIN SELECT RAISE(ABORT, 'blob_parse is insert-only'); END;
CREATE TRIGGER blob_parse_no_delete BEFORE DELETE ON blob_parse BEGIN SELECT RAISE(ABORT, 'blob_parse is insert-only'); END;
