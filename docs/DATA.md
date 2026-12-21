# Dataset schema (v2)

File: `data/mergeguard.sqlite` (gitignored). Created by
`uv run python -m mergeguard.db init`.
Source of truth for the schema: `mergeguard/schema.sql` (v1 baseline) plus
`mergeguard/migrations/NNN_*.sql`. See also D-001 and
D-002 in DECISIONS.md.

All timestamps are ISO-8601 UTC text, for example `2026-12-20T11:46:29Z`.

## Rule: tables hold observations, views hold conclusions
Tables only store what we saw: which test, at which commit, on which
attempt, with what outcome. Labels like "PR-induced failure" are SQL views
computed from those rows. If we change a label rule, we edit a view, and
no raw data is touched.

## Tables

| Table | One row means | Key |
|---|---|---|
| `schema_version` | The schema version this file was created with | - |
| `repos` | A GitHub repository we study | `repo_id`, unique `full_name` |
| `pull_requests` | One PR | (`repo_id`, `number`) |
| `pr_commits` | One commit pushed to a PR, plus the base it is compared with | (`repo_id`, `pr_number`, `sha`) |
| `changed_files` | One file changed between `base_sha` and `sha` | (`repo_id`, `base_sha`, `sha`, `path`) |
| `test_runs` | One pytest invocation at one commit in one environment | `run_id`, unique (`repo_id`, `sha`, `python`, `os`, `attempt`) |
| `test_results` | One test's outcome within one run | (`run_id`, `nodeid`) |
| `replay_dispatches` (v2) | One commit claimed for, or sent to, the replay workflow | (`repo_id`, `sha`) |

### Field notes
- **`pr_commits.committed_at`:** the time used to order history.
  Selectors may only use data from commits *before* this time
  (leakage guard).
- **`pr_commits.position`:** 1 for the PR's first commit, and so on. It
  lets us distinguish intermediate pushes from the final head.
- **`pr_commits.base_sha`:** the merge-base of the commit with the default
  branch. This is what we compare against. It is *not* what CI tested
  (CI tested a merge commit). See plan 02.
- **`test_runs.scope`:**
  - `full` means the whole suite ran.
  - `rerun_failed` means only the tests that failed on attempt 1 ran
    again.
- **`test_runs.status`:** `ok`, `install_error`, `collect_error` or
  `timeout`. Runs that are not `ok` are kept, never dropped, so the build
  rate can be reported.
- **`test_results.nodeid`:** pytest's test ID, for example
  `tests/test_text.py::test_wrap[2]`. It's untrusted text written by PR
  code, so it's only ever inserted through parameterised queries.

## Views (the labels)

### `pr_induced_failure(repo_id, pr_number, sha, base_sha, nodeid)`
A test counts as a failure the PR caused when all of these hold:
1. It **failed or errored** at the PR commit on attempt 1 (`ok` run).
2. It **failed or errored again** on attempt 2 at the same commit and
   environment (not flaky).
3. At `base_sha` (`ok` run, same environment), it **passed**, or **did not
   exist**. A new test that fails is a real failure the full suite would
   catch.

These are excluded:
- Tests that also failed at base (pre-existing breakage).
- Tests that were skipped at base.

Both are reported separately later.

### `flaky_observation(repo_id, sha, nodeid)`
Failed or errored on attempt 1, passed on attempt 2, same commit and
environment.

## Changes from the draft in plan 02
- **`role` (head/base) was removed from `test_runs`.** A run at a commit
  is the same fact whether that commit is used as a head or as a base.
  Which commit is the base is already stored in `pr_commits.base_sha`.
  Keeping `role` would let the same fact be stored twice under different
  labels.
- **Tests that are absent at base are counted as PR-induced** when they
  fail at the head. The draft rule ("passed at base") would have ignored
  failing new tests.

## Replay artifacts (pilot step 4, decision D-005)
Each replay job uploads one artifact, `replay-<sha>`, containing:

| File | Contents |
|---|---|
| `meta.json` | `sha`, `pr_number` (0 for base commits), `fetch_ok`, `installer` (`uv`, `poetry` or `none`), `attempt1` and `attempt2` (`{status, exit_code, wall_seconds, scope}`, or null), `python`, `os`, `uv_version`, `poetry_version`, `gha_run_id` |
| `results-attempt1.jsonl` | One line per test: `{"nodeid", "outcome", "duration_s"}` |
| `results-attempt2.jsonl` | Same format, for the rerun of attempt-1 failures. Present only if there were any. |
| `failed-attempt1.txt` | The node IDs that were rerun |
| `install.log`, `pytest-attempt{1,2}.log` | Raw logs, for debugging only |

**All of it is written by untrusted PR code's environment.** Step 7 parses it
under THREAT.md T7: expected file names only, size caps, and strict schema
checks.

**Node IDs are relative to pytest's root directory, not the repo root.**
rich has `tests/pytest.ini`, so its IDs look like `test_align.py::test_x`,
not `tests/test_align.py::test_x`. That's consistent across commits, so the
head/base join is unaffected. A selector that compares tests with
`changed_files.path` must map IDs back to repo paths (to be planned in
step 7).

## Migrations (decision D-006)
- `schema.sql` creates v1. Each `migrations/NNN_name.sql` (002, 003, and
  so on, with no gaps) upgrades by one version.
- `init_db` validates every file first, then applies the missing ones. Each
  one runs in a single transaction with its `schema_version` bump.
- Migration files must not contain `BEGIN`, `COMMIT` or similar; such a
  file is rejected.
- **Before migrating a real database,** back it up:
  `sqlite3 data/mergeguard.sqlite ".backup data/raw/backup/<name>.sqlite"`.
  There are no down-migrations; roll back by restoring the backup.

| Version | Change | Applied to the real database |
|---|---|---|
| 1 | Baseline (pilot step 1) | 2026-12-20 |
| 2 | `replay_dispatches` ledger (pilot step 5a) | 2026-12-20. Backup at `data/raw/backup/mergeguard-v1-2026-12-20.sqlite` |

### `replay_dispatches` (v2)
- **States:**
  - `pending`: claimed before the POST to GitHub. Never resent
    automatically, because it may already be running.
  - `dispatched`: GitHub accepted it; `gha_run_id` is set.
  - `failed`: GitHub rejected it. Resent only on explicit request.
- **Enforced by the database itself:**
  - the SHA must be 40 lowercase hex digits;
  - `gha_run_id` is set exactly when the state is `dispatched`;
  - at most one row per (repo, sha).

### Schema v3 (decision D-007), applied to the real database 2026-12-20
- Backup: `data/raw/backup/mergeguard-v2-2026-12-20.sqlite`.
- **`replay_dispatches`:**
  - gains `setup` (`s1`, `s2`, …; see `dispatcher.SETUPS`);
  - the primary key is now (repo_id, sha, setup);
  - new state `setup_mismatch`: the run used the wrong fork commit, so its
    results must not be used.
  - A run ID is required exactly when the state is `dispatched` or
    `setup_mismatch`.

| Setup | Fork commit | Installer | Status |
|---|---|---|---|
| s1 | 4df5b6d | Poetry 2.5.3 | retired (bug 001) |
| s2 | 473e23c | Poetry 1.8.5 | retired (bug 001) |
| s3 | a9ff4ad | Poetry 1.3.1, as rich's CI pinned | **current** |

**Rule:** only the current setup's results go into `test_runs`. Artifacts
from older setups stay in `data/raw/replay/` as evidence.

### New `meta.json` fields (from s2 on)
- `lock_stale`: Poetry warned that poetry.lock doesn't match
  pyproject.toml.
- `setup_sha`: the fork commit whose scripts ran. The harvester must check
  it equals the current setup's commit.

## Harvested artifacts (pilot step 6, D-008)
`data/raw/artifacts/<run_id>/` is gitignored and write-once:
- `<sha>.zip`: the raw download, checked against GitHub's sha256 digest.
- `<sha>.json`: artifact id, run, sha, setup, size, sha256, storage host,
  fetched_at. It never holds the signed URL.
- `<sha>/`: the extracted files. Only these names are allowed:
  `meta.json`, `results-attempt{1,2}.jsonl`, `failed-attempt1.txt`,
  `install.log`, `pytest-attempt{1,2}.log`.
- `<sha>.rejected.txt`: the quarantine reason. That zip is never
  extracted.

**Only this tree is pilot data.** `data/raw/replay/` holds ad-hoc
`gh run download` copies kept as evidence only.

### Schema v4 (decision D-009), applied 2026-12-20
- Backup: `data/raw/backup/mergeguard-v3-2026-12-20.sqlite`.
- `test_runs` gains:
  - `setup` (sN);
  - `installer` (uv|poetry|none);
  - `lock_stale` (0|1);
  - `rootdir`.
- The test file of a result is `rootdir || '/' || substr(nodeid, 1, instr(nodeid, '::') - 1)`.
- For rich, `rootdir = 'tests'`, set only where `tests/pytest.ini` exists
  at the commit (checked for all 194).
- `python` is stored as major.minor (`3.12`). The full version stays in
  the raw `meta.json`.

**Loaded by `mergeguard.parser` (2026-12-20):**
- 194 commits; 205 `test_runs` rows (193 ok, 1 install_error, 11
  reruns).
- 188,071 `test_results` rows, equal to the raw JSONL line count: 183,192
  passed, 4,825 skipped, 54 failed, 0 error.

### Schema v5 (decision D-010), applied 2026-12-20
- Backup: `data/raw/backup/mergeguard-v4-2026-12-20.sqlite`.
- **`eval_split(repo_id, pr_number, split dev|heldout, frozen_at)`:**
  - one row per PR;
  - triggers make the database refuse UPDATE and DELETE.
- **rich:** frozen 2026-12-20T15:48:34Z, 68 dev and 30 held-out, newest
  30% by PR `created_at`.

### Schema v6 (decision D-011), applied 2026-12-20
- Backup: `data/raw/backup/mergeguard-v5-2026-12-20.sqlite`.
- `test_runs` rebuilt; the only change is `installer IN ('uv','poetry','pip','none')`.
  Rows and run_ids are identical (205 runs, 188,071 results, 27 labels).

### Repos and setups
| repo | fork | setup | fork commit | install | Python | pytest |
|---|---|---|---|---|---|---|
| Textualize/rich | sahilsamant01/rich | s3 (current) | a9ff4ad | uv.lock / Poetry 1.3.1 | 3.12 | `tests`, 600 s |
| sympy/sympy | sahilsamant01/sympy | s1 (current) | 2f49353 (tag mergeguard-s1; sympy's own workflows removed in that commit) | pip `-c replay/sympy/sympy-constraints.txt` | 3.14 | `-n auto --timeout 60`, 3600 s |

- sympy node IDs are relative to the repo root (`rootdir = '.'`), proven
  per commit by `[tool.pytest.ini_options]` in `pyproject.toml`.
- sympy PRs: closed, targeting `master`, created 2026-01-01 to
  2026-10-31. The split is frozen **before** any replay.

### Schema v7 (decision D-012), applied 2026-12-21
- Backup: `data/raw/backup/mergeguard-v6-2026-12-21.sqlite`.
- **`result_reasons(run_id, nodeid, kind, source_line)`:**
  - `kind` is `timeout` (pytest-timeout) or `hypothesis_flaky`;
  - read from pytest's `FAILED`/`ERROR` short-summary line;
  - one row per failure whose every summary line gives that reason;
  - foreign key to `test_results`; `source_line` is at most 500
    characters, untrusted.
- **`reason_scans(run_id, log_found, unmatched)`:** one row per `ok` run
  whose log was read. `unmatched` counts failures with no summary line;
  those keep no reason, so they count as real failures.
- **`pr_induced_failure`** now excludes a failure with a reason in either
  attempt. **`indeterminate_failure`** lists exactly what that removed, with
  the kind.
- **Backfill 2026-12-21:** 1,054 runs read, 0 logs missing, 0 unmatched.
  - sympy: 1,966 timeout and 436 Hypothesis-flaky reasons;
  - rich: none.
- **Counting (labeller, not schema):**
  - a case is (commit, test), and a commit is counted once;
  - a commit in any dev PR is dev, so held-out scores only commits that
    no dev PR contains.
- **Coverage gap:** only 56 of 366 sympy bases ran before the fork was
  blocked, because the dispatcher sends commits in sha order. So only 82
  of 506 replayed heads are labelable. The other heads still count for
  time measurements.

### Schema v8 (decision D-014), applied 2026-12-21
- Backup: `data/raw/backup/mergeguard-v7-2026-12-21.sqlite`.
- **`source_scans(repo_id, sha, status ok|missing, scanned_at)`:** which
  commits' trees were read.
- **`py_files(repo_id, sha, path, blob)`:** every `.py` file in each
  scanned tree.
- **`py_blobs(blob, parsed)`:** one parse per blob. `parsed = 0` means
  the file is over 1 MB or isn't valid Python.
- **`blob_imports(blob, seq, level, module, names)`:** the raw import
  statements. Resolution needs the file's path and tree, so it happens
  at load time (`mergeguard.imports.load_graph`).
- **Scanned 2026-12-21:** all dev heads, rich 133 and sympy 367; 4,654
  blobs, 2 unparseable.
- **Source:** bare clones in `data/raw/git/`, never checked out.

### Schema v9 (decision D-015), applied 2026-12-21
- Backup: `data/raw/backup/mergeguard-v8-2026-12-21.sqlite`.
- **`blob_reads_tree(blob, reads_tree 0|1)`:** whether a parsed file
  names a filesystem walk (`walk`, `listdir`, `scandir`, `glob`,
  `iglob`, `rglob`).
- Filled for every scanned blob, by the scanner for new blobs and by
  `backfill_reads_tree` for older ones.
- Tree-reading test files: 4 in sympy, 0 in rich.

### Schema v10 (decision D-016), applied 2026-12-21
- Backup: `data/raw/backup/mergeguard-v9-2026-12-21.sqlite`.
- **`heldout_runs(repo_id PK, git_head, selector_sha256, ran_at,
  results JSON)`:** the one-time held-out evaluation.
  - One row per repo. Triggers refuse UPDATE and DELETE.
  - The reports in `docs/reports/heldout-*.md` are rebuilt from this row
    (`--rewrite-report`), never re-scored.
- Held-out source scanned: rich 43, sympy 139 commits.

### Schema v11 (decision D-017), applied 2026-12-21
- Backup: `data/raw/backup/mergeguard-v10-2026-12-21.sqlite`.
- **`test_sets(name, repo_id, sha, added_at)`:** insert-only.
  - `d016-scored` is frozen: sympy 139, rich 43.
  - The ts2 rule is in `mergeguard/testsets.py`.

### Schema v12 (decision D-017, amendments A and B), applied 2026-12-21
- Backup: `data/raw/backup/mergeguard-v11-2026-12-21.sqlite`.
- **`replay_dispatches` rebuilt** with the state `cancelled`, set only by
  `dispatcher reconcile`. sympy has 471.
- **`dispatch_cancellations(repo_id, sha, setup, gha_run_id,
  job_conclusion, reconciled_at)`:** insert-only history of what was
  cancelled, and in which run.
- **`test_set_freezes(name, repo_id, size, frozen_at)`:** insert-only.
  - `d016-scored`: 139 / 43.
  - `d016-recall-scored`: 27 / 43.
