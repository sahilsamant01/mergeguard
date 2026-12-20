# Dataset schema (v1)

File: `data/mergeguard.sqlite` (gitignored). Created by
`uv run python -m mergeguard.db init`.
Source of truth for the schema: `mergeguard/schema.sql`. See also D-001 and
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
