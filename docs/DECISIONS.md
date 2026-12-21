# Decisions

## D-001: Primary data source is test re-execution, not CI log mining
Date: 2026-12-20. Status: ACCEPTED by the user on 2026-12-20, with option D
(re-run on GitHub-hosted runners in the user's own fork).

**Context:** MergeGuard's claim needs per-test outcomes and durations for
historical PR commits. A probe of 6 repos showed four problems with CI
logs:
- They need a token.
- They expire after 90 days.
- They rarely include per-test durations.
- They are censored: lint fails before pytest runs (0 of 16 inspected
  failing runs failed at the test step).

**Decision:** Generate the dataset by re-running each repo's full pytest
suite at the base commit and at every pushed PR commit, with
`--junitxml`, inside isolation. The pilot runs on GitHub-hosted runners in
the user's fork. Use log mining only to check fidelity on the last 90
days.

**Consequences:**
- History is not limited to 90 days.
- Ground truth is clean: a failure counts if it fails at the PR commit,
  passes at base, and fails again on a rerun.
- We pay in compute and in dependency rot on old commits.
- Running untrusted PR code requires a sandbox.

**Alternatives:** see docs/features/01-data-feasibility.md (options A to D).

## D-002: Research dataset lives in one SQLite file with raw rows and derived views
Date: 2026-12-20. Status: ACCEPTED (pilot step 1 approved by the user).

**Context:** The pilot will store hundreds of thousands of per-test outcomes
across commits and reruns. The PR-induced-failure label must be exact and
easy to change later.

**Decision:**
- Use SQLite through Python's standard library `sqlite3` module (no ORM).
- Store only observed facts in tables.
- Derive the labels `pr_induced_failure` and `flaky_observation` as SQL
  views.
- Enforce integrity in the database itself: foreign keys, CHECK
  constraints, and a UNIQUE key on each run.
- Keep a `schema_version` table.

**Why not:**
- **CSV or Parquet:** no constraints or joins, so silent duplicates.
- **Postgres:** needs a server we don't need yet.
- **An ORM:** an extra layer to learn and defend for about 7 tables.

**Consequences:**
- Changing the label rule means editing a view, and the raw data is
  untouched.
- A single writer at a time is fine for a research script.
- Migrations are manual and guarded by `schema_version`.

## D-003: Read-only GitHub client with a write-once disk cache
Date: 2026-12-20. Status: ACCEPTED (pilot step 2 approved by the user).

**Context:** Collection makes thousands of GitHub API calls. The project
rules require "cache everything, never re-download" and respecting rate
limits. The token must never be stored or printed.

**Decision:** Use the standard library's `urllib`, with:
- GET only;
- requests only to `api.github.com`;
- every 200 and 404 response written atomically to
  `data/raw/github/<sha256 of canonical URL>.json`, and never fetched again;
- the token from `gh auth token`, held in memory only;
- waits before the rate limit runs out, and on Retry-After;
- one token refresh on a 401.

**Why not:**
- **PyGithub:** hides caching and rate limiting, which are exactly what we
  must control.
- **httpx/requests:** not needed for GET plus a few headers.
- **`gh api --cache`:** its cache expires on a timer and is hard to
  inspect.
- **Reading `.env`:** forbidden by the user.

**Consequences:**
- A cached list is a frozen snapshot, with `fetched_at` recorded. That's
  reproducible, but it won't see newer data unless the cache is
  deliberately cleared.
- Errors are never cached, so retries work.

## D-004: PR lister rules for base, time and changed files
Date: 2026-12-20. Status: ACCEPTED (pilot step 3 approved by the user, 100 PRs).

**Context:** Each PR commit needs:
- a base to compare against;
- a timestamp for the leakage cutoff;
- the files it changed.

Probe facts about rich:
- 89 of 100 PRs target `master` (the default branch was renamed to `main`
  in 2026);
- 16 of 100 were merged;
- median 1 commit per PR;
- 22 deleted forks, whose commits are still readable upstream.

**Decision:**
- **Which PRs:** the newest 100 closed PRs that target `main` or `master`,
  fetched page by page and de-duplicated by number.
- **Base:**
  - Start from the parent of the PR's first commit.
  - A merge commit inside the branch moves the base to its second parent
    (the merged-in main commit).
  - Then ask the compare API for `{base}...{commit}` and store its
    `merge_base_commit`, which is GitHub's true merge-base.
  - Never use the current default branch: after a merge, the PR's commits
    are part of it.
- **`committed_at`:** the committer date, capped at the PR's `closed_at`.
  A commit always exists before it's pushed, so this cutoff can only use
  less history, never future data. The cap defends against fake future
  dates.
- **Files:** compare `files`, with this status mapping:
  - `removed` becomes `deleted`;
  - `changed` becomes `modified`;
  - `copied` becomes `added`;
  - `unchanged` is skipped.
- **Incomplete data skips the whole PR,** counted by reason, never
  truncated. This covers:
  - 250 or more commits, or 300 or more files (API caps);
  - compare returning 404;
  - a PR with no commits.
- **Each PR is written in one transaction,** after all its API data has
  been gathered.

**Known limitations:**
- Force-pushed commits are lost.
- A renamed file's old path is not stored (schema v1).
- A merge of a non-main branch into the PR would be read as a base move.

## D-005: Replay workflow design, with JSONL results from our own pytest plugin
Date: 2026-12-20. Status: ACCEPTED (pilot step 4 approved by the user; Claude
runs the `gh` commands).

**Context:**
- 226 of 228 PR commits sit on Poetry-era bases; only the newest use uv.
- Running a commit's install and tests executes untrusted PR code (see
  THREAT.md, section 1).

**Decision:**
- **Workflow:** a `workflow_dispatch` workflow on the fork's default
  branch, one job per commit:
  - `ubuntu-24.04` with Python 3.12;
  - `timeout-minutes: 20`, `max-parallel: 20`, `fail-fast: false`;
  - `permissions: contents: read`;
  - every action pinned to a full commit SHA:
    - checkout v7.0.1 at 3d3c42e5;
    - setup-python v7.1.0 at 6d4fd22b;
    - setup-uv v10.4.2 at 36300bab, with caching off;
    - upload-artifact v7.0.2 at cf430e03.
- **Installers,** detected per commit in the same way rich's own CI did it:
  - `uv.lock` means `uv sync --locked` (uv 0.14.0);
  - otherwise `poetry.lock` means `poetry install` (Poetry 2.5.3, pinned);
  - otherwise the run is recorded as `install_error`.
- **Tests:** `pytest tests` (no coverage), 600-second limit. Failures are
  rerun once, restricted to exactly those test IDs.
- **Results** are written as JSONL by `mergeguard_report.py`, our own
  pytest plugin: one `{nodeid, outcome, duration_s}` object per line, plus
  a `meta.json` file.

**Why JSONL instead of the planned JUnit XML:**
- JUnit stores class name plus test name, which can't be reliably mapped
  back to pytest node IDs. The labelling view joins head and base on exact
  node IDs.
- Parsing XML from untrusted code adds attacks such as entity expansion.

**Consequences:**
- About 30 lines of our own code run inside the PR's environment, using
  long-stable pytest hooks.
- `defusedxml` is no longer needed.
- We test one cell of rich's test matrix (Python × OS), not all of them.

## D-006: Numbered schema migrations; dispatch ledger as schema v2
Date: 2026-12-20. Status: ACCEPTED (pilot step 5a approved by the user).

**Context:**
- The dispatcher (5b) must never send the same commit twice and must
  survive crashes. That needs durable, transactional state.
- `db.py` refused any version other than 1, so the schema could not grow.

**Decision:**
- Keep `schema.sql` as the v1 baseline. Add numbered upgrade scripts in
  `mergeguard/migrations/` (`002_*.sql`, ...).
- `init_db` applies the missing ones in order. Each script, including its
  `schema_version` bump, runs in one transaction.
- A new database takes the same path: v1, then every migration. Only one
  code path creates the schema.
- A database newer than the code is refused.
- v2 adds `replay_dispatches`:
  - one row per (repo, sha);
  - state is `pending`, `dispatched` or `failed`;
  - a CHECK makes a run ID required exactly when the state is
    `dispatched`;
  - a CHECK requires the SHA to be 40 lowercase hex digits.

**Why not:**
- **A JSONL ledger file:** no transactions, so "claim before sending"
  can't be atomic, and no joins with `test_runs`.
- **A migration tool (Alembic and similar):** built around an ORM we don't
  use, and too heavy for a handful of SQL files.
- **Editing `schema.sql` in place:** existing databases would never
  receive the change.

**Consequences:**
- Back up the database before migrating it (done in 5a).
- Migrations only move forward; there are no down-migrations. Roll back by
  restoring the backup.

## D-007 (ACCEPTED 2026-12-20; installer pin superseded, see amendment): Poetry 1.8.5, and one run per commit per replay setup
**Context:**
- Bug 001: Poetry 2.5.3 refuses the stale lock files that rich's CI
  (Poetry 1.3.1, which only warns) installed without complaint. This
  affects about 60 of 194 commits.
- The ledger allows one run per commit, ever. So after any change to the
  replay setup, nothing can be re-run.

**Decision:**
1. **Installer.** The workflow pins `pipx install poetry==1.8.5`, the last
   1.x release (1.3.1 predates Python 3.12). Poetry 1.x installs exactly
   the locked versions and only warns about a stale hash.
   - `run_commit.sh` writes a new meta field, `lock_stale`, set when the
     install log contains Poetry's warning. Those commits can then be
     analysed separately.
   - uv commits are unchanged.
2. **Setup identity.** A *setup* is the fork commit that holds the
   workflow and scripts. `dispatcher.SETUPS` names each one; only the
   newest may be dispatched:
   - `s1` = `4df5b6d` (Poetry 2.5.3), now retired;
   - `s2` = the commit with this fix.
3. **Ledger v3** (migration 003, a table rebuild inside the runner's
   transaction):
   - `replay_dispatches` gets a `setup TEXT NOT NULL` column, and the
     primary key becomes (repo_id, sha, setup);
   - the existing 12 rows become `s1`;
   - "never twice" now means never twice under the same setup.
4. **Fail closed on the wrong setup.**
   - Dispatches go to a tag `mergeguard-s2` instead of the `main` branch.
   - After each dispatch, the dispatcher fetches the run (cacheable,
     because run IDs are unique) and compares its `head_sha` with the
     setup's commit.
   - On a mismatch the rows are marked `setup_mismatch` (a new state) and
     sending stops.
5. **The dataset uses one setup.** Every commit runs under `s2`, including
   the 3 that worked under `s1`.
   - `s1` artifacts stay in `data/raw/replay/` as evidence and never
     enter `test_runs`.
   - The step-6 harvester will reject runs from any setup other than the
     current one.

**Why not:**
- **Re-lock (`poetry lock`):** resolves against today's PyPI. That tests
  dependency versions the PR never saw, which is time leakage.
- **Rewrite the lock's content-hash:** tampers with the checked-out input
  and depends on Poetry's internal hash algorithm.
- **Drop stale-lock commits:** 31% of commits, all from April 2026 on,
  which biases a time-ordered held-out set.
- **Re-run only the 9 failures under s2:** the dataset would mix two
  installers with no gain; 3 extra jobs cost about 3 runner-minutes, free.
- **A `--force` flag to resend:** an unrecorded override, which defeats
  the point of the ledger.

**Verification before any further batch:**
- One `s2` batch of the 12 already-dispatched commits must show:
  - all 9 previous failures install;
  - 1568912d gives the same 939 passed / 25 skipped and the same node IDs
    as under `s1`;
  - 034dfa27 gives the same 981 results.
- If not, stop and reopen bug 001.

**Amendment (ACCEPTED and verified 2026-12-20, setup s3 = fork commit `a9ff4ad`, tag `mergeguard-s3`):**
- The s2 verification failed: Poetry 1.8.x also errors on stale locks
  (bug 001, fix 1).
- **Proposal:** setup s3 pins Poetry 1.3.1, the version rich's CI pinned.
  The fallback is 1.7.1, the last release that only warns.
- Everything else in D-007 stands:
  - one run per commit per setup;
  - dispatching to a tag;
  - checking which fork commit each run used.

## D-008 (ACCEPTED 2026-12-20, built in pilot step 6): Harvester downloads raw zips once, then extracts only expected files
**Context:**
- Artifacts are deleted 7 days after each run. Their contents come from
  jobs that ran PR code, so they are hostile input (THREAT T4, T7).
- Ad-hoc `gh run download` copies (`data/raw/replay/`) went through gh's
  extractor, not our controls. They stay as evidence only, and never
  become data.

**Decision:**
1. **Which artifacts.** For every ledger row in the current setup with
   state `dispatched`:
   - list the run's artifacts with `GitHubClient`
     (`/actions/runs/{id}/artifacts`; cacheable, since a finished run's
     list doesn't change);
   - only once the run is `completed`.
   - Expect exactly one artifact `replay-<sha>` per ledger SHA, and check
     its `workflow_run.head_sha` equals the setup's fork commit.
   - Anything extra is ignored and reported; anything missing or
     `expired` is reported.
2. **Download.**
   - Call `archive_download_url` with the token and **do not follow** the
     302.
   - Check the redirect `Location` is https on an allowlisted host
     (GitHub's artifact storage).
   - Fetch it **without** the Authorization header.
   - Stream to disk with a hard cap (10 MB per zip; the biggest seen so
     far is well under 1 MB).
   - Save write-once and atomically as
     `data/raw/artifacts/<run_id>/<sha>.zip` with a `.json` sidecar (URL,
     size, sha256, fetched_at). An existing zip is never fetched again.
3. **Extract (in Python's `zipfile`, never a shell `unzip`).** Into
   `data/raw/artifacts/<run_id>/<sha>/`:
   - only these names, at the top level: `meta.json`,
     `results-attempt1.jsonl`, `results-attempt2.jsonl`,
     `failed-attempt1.txt`, `install.log`, `pytest-attempt1.log`,
     `pytest-attempt2.log`;
   - reject the whole zip on any other name, a directory, a symlink (from
     the mode bits in `external_attr`), an absolute path, `..`, or a
     duplicate name;
   - cap each file at 20 MB uncompressed, 50 MB in total, and a
     compression ratio of 100;
   - count actual bytes while reading rather than trusting the header
     sizes.
   - A rejected zip is kept, but quarantined (reported, never extracted).
4. **Nothing is parsed or loaded into SQLite here.** Validating
   `meta.json` and the JSONL against a strict schema, checking
   `setup_sha`, and filling `test_runs`/`test_results` are step 7.
5. **CLI:** `python -m mergeguard.harvester [--run-id N]`. It prints, per
   run, how many artifacts it expected, downloaded, already had, found
   missing, expired or quarantined.

**Why not:**
- **`gh run download`:** its extraction rules aren't ours to test, and it
  puts the token in a subprocess.
- **Following the redirect with urllib:** it would forward the
  Authorization header to the storage host (the D-003 lesson).
- **Extracting everything and filtering afterwards:** the hostile files
  would already be on disk.
- **Loading into SQLite during harvest:** it mixes download failures with
  parse failures; step 7 owns parsing.

**As built (differences from the proposal):**
- **Storage allowlist:** pinned to `productionresultssa<N>.blob.core.windows.net`,
  the host observed on the first probe. The 194 downloads used sa6, sa8,
  sa9, sa15 and sa31.
- **Digest check:** every zip is checked against the artifact's `digest`
  (`sha256:…`), which the API returns.
- **Uncached reads:** `GitHubClient.get(cache=False)` neither reads nor
  writes the cache. It is used only for the run's status, which changes
  while a run is going.
- **Redirect body cap:** the API call's own 302 body is capped at 64 KB.
- **Mode rule:** a zip entry with no file-type bits is accepted. Python's
  own `writestr` stores none. Real GitHub zips carry `0o100644`, which is
  a regular file.
- **Byte counting:** this is a second layer that can't be reached.
  Python's `zipfile` stops at the declared size and fails the CRC, which
  we then reject (tested).

## D-009 (ACCEPTED 2026-12-20, built in pilot step 7): Parser validates each harvested commit strictly, then loads it in one transaction
**Context:**
- Step 6 left 194 extracted artifact folders. Their contents were written
  on runners that ran PR code, so a PR could fake or corrupt them (THREAT
  T4, T7).
- `test_runs` has no record of which setup, installer or stale lock
  produced a row.
- rich's node IDs are relative to `tests/` (`tests/pytest.ini`).
  Observed: 188,044 IDs, all `file.py::…` with no `/` in the file part.
  The longest is 1,321 characters, and all are printable ASCII.

**Decision:**
1. **Schema v4 (migration 004, `ALTER TABLE ADD COLUMN`; `test_runs` is
   still empty).** `test_runs` gains:
   - `setup` (sN);
   - `installer` (uv|poetry|none);
   - `lock_stale` (0|1);
   - `rootdir` (the directory pytest's IDs are relative to, here
     `tests`).

   The test file is then `rootdir || '/' || file part`; the IDs stay
   verbatim.
2. **Strict validation per commit (all checks must pass, otherwise the
   whole commit is rejected and reported).**
   - **`meta.json`:**
     - exactly the known keys, with exact types;
     - `sha` = folder name = a ledger row of the current setup for this
       run;
     - `pr_number` = the ledger's;
     - `gha_run_id` = the run folder;
     - **`setup_sha` = the current setup's commit**;
     - `python` matches `3.12.x`;
     - attempt statuses come from the known set, and the scope is
       `full`/`rerun_failed`.
   - **JSONL:**
     - each line is a JSON object with exactly `nodeid`, `outcome`,
       `duration_s`;
     - `nodeid` is 1–4096 printable characters containing `::`, with no
       NUL or newline;
     - `outcome` is in the schema's set;
     - `duration_s` is a finite number ≥ 0 and not a bool;
     - no duplicate IDs; at most 100k lines.
   - **Files present match statuses:**
     - `ok` must have its results file;
     - `install_error` must have none;
     - `results-attempt2.jsonl` exists if and only if
       `failed-attempt1.txt` is non-empty.
   - **Consistency (catches some tampering and plugin bugs):**
     - `failed-attempt1.txt` = attempt 1's failed/error IDs, exactly;
     - attempt 2's IDs ⊆ that set.
   - `fetch_ok: false` is a harness failure, not a fact about the commit,
     so it is reported and not loaded.
3. **Loading.**
   - Each commit is one transaction: the attempt-1 row, the attempt-2 row
     if present, and their `test_results`. All of it lands, or none.
   - Values are stored only through parameterised SQL.
   - `python` is stored as major.minor (`3.12`), so head and base runs
     join even if a runner image patch differs. The full version stays in
     the raw `meta.json`.
   - `os` = meta `os` (`ubuntu24`); `collected_at` = now.
4. **Idempotent and write-once.** A commit whose attempt-1 row already
   exists is skipped, and never updated.
5. **`rootdir`.** It is set to `tests` only after checking through the
   cached API that `tests/pytest.ini` exists at that commit. If it is
   missing, the commit is rejected rather than guessed.
6. **CLI:** `python -m mergeguard.parser`. It prints loaded, skipped and
   rejected counts (with reasons), then the row counts and the outcome
   totals.

**Why not:**
- **Rewriting IDs to repo paths at load time:** it loses what pytest
  actually reported. A stored `rootdir` keeps both.
- **Loading partially valid commits:** a half-trusted run would quietly
  bias the labels.
- **Pydantic or jsonschema:** a new dependency for about 15 fields;
  hand-written checks are short and fully tested.
- **The full Python version in `python`:** head/base joins would silently
  drop pairs after a runner image update.

**As built (additions to the proposal):**
- **Stricter JSON reading:**
  - duplicate JSON keys are rejected;
  - `NaN`/`Infinity` are refused by the JSON reader, and every number is
    also checked with `math.isfinite`. That makes the reader check
    equivalent in the mutation test.
- **Mode consistency:**
  - `collect_error`/`timeout` may not record a rerun;
  - attempt 2 can't be an `install_error`.
- **Write-once key:** a commit counts as loaded once any `test_runs` row
  exists for (repo, sha, setup).

## D-010 (ACCEPTED 2026-12-20, built in pilot step 8; see corrections below): Labels, counting units, a frozen held-out split, and the rich pilot report
**Context (measured 2026-12-20):**
- 227 of 228 PR-commit rows can be labelled (head ok and base ok); the
  one exception is the PR #4251 install error.
- The `pr_induced_failure` view finds 27 failing test cases: 25
  regressions that passed at base, plus 2 new tests absent at base. They
  fall in 11 head commits across 5 PRs, and 6 of those commits come from
  PR #4076 alone.
- All 5 failing PRs were created between 2026-02-18 and 2026-05-26. The
  98 PRs span 2026-02-08 to 2026-11-07.
- The suite takes 5–9 s per commit (mean 6.8 s).

**Decision:**
1. **Counting units.** The safety claim is about whether CI would have
   gone red, so:
   - **Primary unit: a failing commit,** a head commit with at least one
     PR-induced failure. A selector "catches" it if it selects at least
     one of that commit's failing tests.
   - **Also reported:** failing test cases (commit, node ID), and failing
     PRs.
   - Every count is reported in all three units, because the 99% target
     means very different things in each.
   - **Rule of three:** with n caught out of n, the 95% lower bound on
     recall is about 1 − 3/n. It is reported per unit.
2. **Intermediate commits count, but statistics cluster by PR.**
   - Each commit is a point where CI could run, so each one counts.
   - Commits of one PR are not independent (#4076 is 6 of 11), so the
     report always shows the PR-level count beside them.
   - Any split is by PR, never by commit. Commits of one PR on both sides
     would be leakage.
3. **Freeze the held-out split now, before any selector exists
   (migration 005, table `eval_split`):**
   - PRs ordered by `created_at`; the newest 30% are `heldout`, the rest
     `dev`;
   - `frozen_at` is recorded, and a split is never edited, only added for
     new repos;
   - for rich, the held-out set has **0 failing PRs**, so held-out recall
     is undefined. The report says this plainly instead of moving the
     line.
4. **Labeller (`mergeguard/labeller.py`).**
   - Builds on the existing views; computes coverage, the counts in each
     unit, regression vs new test, flaky observations, and the yield.
   - **Yield:** failing commits per 100 labelable commits, and failing
     PRs per 100 PRs.
   - **Projection:** how many commits and PRs of this kind would give
     about 300 failing units, with runner time at the measured speed.
   - Changed-files statistics (for example, is the failing test in a
     changed file?) are **computed on `dev` only**, so the held-out set
     stays unseen until the baselines are scored.
5. **Pilot report.**
   - Written by the labeller to `docs/reports/pilot-rich.md`, from the
     database only, with every number traceable to a query.
   - Ends with a recommendation on the next repo, with a slower suite and
     more failures.

**Why not:**
- **Test case as the primary unit:** PR #4146 alone gives 8 cases from
  one bug. Case-level recall rewards catching the same bug many times.
- **Head-of-PR only (dropping intermediate commits):** throws away 6 of
  11 failing commits, and CI does run on pushed intermediate states.
- **A random split:** leaks the future into the past. Time order is what
  deployment looks like.
- **A split chosen to put failures in held-out:** that's choosing the
  test set to fit the result.

**Corrections after building (2026-12-20):**
1. **The claim "for rich the held-out set has 0 failing PRs" was wrong.**
   - I inferred it from the failing PRs' creation dates without checking
     where the 30% cut-off falls.
   - The frozen split puts **4 failing commits in 3 PRs** in held-out, and
     7 commits in 2 PRs in dev.
   - The split itself was computed by the code and is unchanged.
2. **Held-out contamination (disclosed, not fixable after the fact).**
   - The held-out failures (PRs #4133, #4142, #4146, their commits and
     test names) were seen in steps 6–7, before the split existed. They
     are also named in HANDOVER and bug 001.
   - No selector existed then, so nothing was tuned on them.
   - **Rule from now on:** selector design decisions may use only `dev`,
     and the rich held-out result must carry this caveat.
   - For the next repo, freeze the split *before* looking at any failures.
3. **The projection now counts held-out failures:**
   total = target ÷ held-out fraction ÷ yield. The first draft forgot the
   ÷ 0.3, which understated the work about 3.3 times.
4. **Report:**
   - recall bounds are shown for the held-out n, not all data;
   - node IDs are escaped in Markdown tables.

**As built:**
- Migration 005 adds `eval_split`, with triggers that refuse UPDATE and
  DELETE.
- `freeze_split` never moves an existing assignment. A PR missing from
  the split makes `compute` stop.

## D-011 (ACCEPTED 2026-12-20; built, see "As built" below): sympy/sympy as the headline repo; generalise the pipeline; split frozen before replay; 12-commit smoke run first
**Context:**
- The rich pilot (D-010) can't support the claim: the suite takes about
  7 s, and the held-out set has 4 failing commits.
- An aggregate-only survey of 14 repos (2026-12-20; no test names, no
  failure details) ranks sympy first:
  - 999+ closed PRs in the last 180 days;
  - one CI run is 316 job-minutes across 37 jobs;
  - about 5 of 12 failed PR `test` runs failed in a real test job (the
    rest were the "Check Authors" metadata check);
  - its only runtime dependency is mpmath;
  - CI already uses `pytest -n auto`.
- pytest-dev/pytest is the backup.

**Things in the pipeline that assume rich (checked in code):**
- `run_commit.sh`:
  - upstream URL is rich's;
  - Python 3.12 is hard-coded;
  - only uv or Poetry installs are supported;
  - runs `pytest tests`.
- The workflow pins Poetry 1.3.1.
- `dispatcher.py`: `FORK` and `SETUPS` are rich's.
- `parser.py`: `REQUESTED_PYTHON = "3.12"`, `ROOTDIR = "tests"`.
- `labeller.py`: the changed-file path is built as `rootdir || '/' || file`,
  which breaks if rootdir is the repo root.
- `mergeguard_report.py` is **not xdist-safe**:
  - every xdist worker runs `pytest_configure` and registers a recorder;
  - each worker would then write `MERGEGUARD_REPORT` at session end,
    overwriting the others.

**Facts about sympy that matter:**
- The default branch is `master` (the lister already accepts it).
- Its tests sit throughout the package, so rootdir is the repo root and
  node IDs look like `sympy/core/tests/test_x.py::test_y`.
- `requirements-dev.txt` is **unpinned**, so installing it at a historical
  commit pulls today's pytest, hypothesis and so on.
- The main CI test job runs
  `pytest -n auto --timeout 10 --durations=50 --durations-min=5` on
  Python 3.14. Slow tests run in a separate `-m slow` job.
- The repo is about 200 MB.

**Decision:**
1. **One repo config replaces the rich constants.** A small per-repo
   record covers: upstream, fork, Python, install recipe, pytest
   arguments, rootdir, and setups. rich's values are kept exactly, and the
   rich tests must still pass unchanged.
2. **sympy install = one frozen environment for every commit (setup
   `y1`).**
   - Resolve `requirements-dev.txt` once, today, into a pinned constraints
     file committed to the fork. Every commit installs `pip install -c
     constraints.txt -r requirements-dev.txt` and then `pip install .`.
   - Base and head of a PR then always share identical tool versions, so
     a failure from tool drift shows at both and is not labelled PR-induced.
   - Python 3.14, as sympy's main CI test job uses today.
3. **Test command mirrors the CI's main job, minus the parts that make
   labels unreliable:**
   - `pytest -n auto -p mergeguard_report`, without slow tests (as CI);
   - **a per-test timeout of 60 s instead of CI's 10 s**, because a
     timeout depends on runner load, which is not what a PR changes;
   - the `--timeout` value is recorded in `meta.json`. (Corrected by
     D-012: it is not; it is only in the workflow file and the logs.)
4. **Make the report plugin xdist-safe:**
   - register the recorder only in the controller
     (`not hasattr(config, "workerinput")`);
   - the `MERGEGUARD_ONLY` filter runs wherever collection happens.
   - Tests cover both, with a real `-n 2` run.
5. **Freeze the split before any replay (leakage rule from D-010):**
   - List all closed PRs targeting `master` created 2026-01-01 to
     2026-10-31 (metadata, commits and changed files only, no CI
     results).
   - Then freeze `eval_split` (newest 30% held out).
   - Only after that, dispatch anything.
6. **Smoke run, then stop:**
   - 12 commits (6 PR heads plus their bases), from **dev PRs only**.
   - Measure:
     - install success;
     - suite wall time on one runner;
     - that the attempt 1 / rerun logic works under xdist;
     - the number of collected tests and the per-test duration spread.
   - Report the projected runner-hours for a full replay. **The full
     replay needs a separate approval** with that measured cost.
7. **Fork:** `sahilsamant01/sympy`.
   - The user creates the fork and accepts the Actions prompt, as for
     rich.
   - Only the replay workflow runs; sympy's own workflows are disabled.

**Why not:**
- **Install each commit with today's unpinned versions:** results would
  depend on the day each commit ran.
- **Pin per commit to versions as of that commit's date:** truer to
  history, but it needs a resolver run per commit and adds noise between
  base and head.
- **CI's 10 s timeout:** a shared runner under `-n auto` load would turn
  slow tests into "failures" that aren't PR-induced.
- **List and replay in one pass:** we would see failures before the split
  is fixed, which is the D-010 contamination again.
- **Skip the smoke run:** rich's first setup failed 9 of 10 installs (bug
  001); one cheap batch catches that before 1,000+ jobs.

**Open questions for the smoke run to answer:**
- How long does the suite take with `-n auto` on a 4-core runner?
- Do any sympy tests fail at *every* commit in the frozen environment?
  (They would be excluded from labels, since base fails too.)

**As built (2026-12-20):**
1. **Setup name is `s1`, not `y1`.** Setups are per repo (the ledger key
   includes `repo_id`), and the ledger and `test_runs` CHECK `s[0-9]*`.
2. **The xdist "bug" was overstated.**
   - The tests passed before the fix: workers did write the file, but
     the controller's write came last and replaced theirs.
   - So results were not lost in practice. It still relied on ordering
     luck, so it is fixed by construction: workers no longer record.
   - A new test checks the cause, not the outcome.
   - All plugin tests now also run as real `pytest -n 2` subprocesses.
3. **`mergeguard/repos.py`** holds a `Repo` per upstream.
   - rich's values are unchanged; a test pins them, including all three
     setup commits.
   - Dispatcher, harvester, parser and labeller take `--repo`.
   - The dispatch and artifact URLs are allowlisted for known repos only.
4. **The dispatcher refuses** `plan`/`send` for sympy until every listed
   PR is in `eval_split` (`require_frozen_split`). Smoke picks come from
   dev PRs only.
5. **Migration 006** rebuilds `test_runs` to allow installer `pip`.
   - The runner gained a **rebuild mode**, chosen by a
     `-- mergeguard: rebuild` first line, and runs it as SQLite's
     documented procedure: foreign keys off, rebuild,
     `foreign_key_check` must be empty, then commit.
   - A deferred-FK attempt failed first: SQLite counts the violations
     from dropping the table and doesn't un-count them after the rename.
   - The real database was copied and migrated first: 205 runs, 188,071
     results and 27 labels came out identical.
6. **`run_commit.sh`** reads validated per-repo settings, defaulting to
   rich's.
   - Its pytest command for rich is unchanged: `tests`, 600 s.
   - **sympy:** pip into a venv outside the checkout, `-c
     sympy-constraints.txt`, `-n auto --timeout 60`, a 3,600 s suite
     limit, and a 90-minute job.
7. **Constraints:** resolved once with `uv pip compile` for Python 3.14
   on manylinux, from sympy `requirements-dev.txt` at `cbe4241` plus
   `mpmath>=1.1.0,<1.5`; 25 pins. Not pinned: the build backend that
   `pip install .` fetches (setuptools), which builds the package but
   doesn't run tests.
8. **Lister:** `--created-from` / `--created-to` (inclusive, UTC days).
   It stops paging at the first older PR. Search counted 1,148 PRs in
   the window.
9. **Tests:** 264 in all. An 18-mutation check caught 18. The first
   pass missed 3, each a real gap, now covered: sympy dispatch posts to
   sympy's URL, the lister stops paging, and the artifact fork is
   allowlisted.

## D-012 (ACCEPTED 2026-12-21; built, see "As built" below): Relabel: timeouts and Hypothesis flakiness are not failures; count each commit once
**Context (measured 2026-12-21, sympy dev labels only; held-out counted, not inspected):**
1. **Timeouts made false regressions.**
   - The sympy replay ran `--timeout 60` (D-011). 12 slow tests cross it
     at random on a loaded runner: `test_beam.py::test_point_cflexure`
     takes about 56 s when it passes and timed out on 221 of 252 commits.
   - When a base got lucky and passed, while its head timed out twice,
     the view called it PR-induced. Example: a PR that only changed
     `.mailmap`.
   - Each pytest log has the reason in its short summary:
     `FAILED <nodeid> - Failed: Timeout (>60.0s) from pytest-timeout.`
2. **Hypothesis reports its own flakiness.** One dev case failed with
   `FlakyFailure`: Hypothesis saw the same input both pass and fail.
3. **What is left is real.** Classifying each of the 21 dev failing
   commits by the logged reason:
   - 13 have only timeout or Hypothesis-flaky cases;
   - 8 have assertion or exception failures that match their change
     (trigsimp, `power.py`, `Relational`, code-quality whitespace, the
     pycode printer).
4. **One commit can belong to several PRs.**
   - 261 sympy shas (30 rich) appear in more than one PR, for example
     when a PR is closed and reopened as a new one.
   - The view returns one row per PR, so commit 2f207365 gives 57 rows for
     19 failing cases. sympy has 113 rows but 59 distinct
     (commit, test) cases.
   - 17 sympy commits sit in both a dev PR and a held-out PR, though none
     of them has a failure.
5. **D-011's "As built" is wrong in one claim:** the `--timeout` value
   is *not* recorded in `meta.json`. It is only in the workflow file and
   the logs.

**Decision:**
1. **New table `result_reasons`, migration 007; raw rows stay raw (D-002).**
   - Columns: `run_id`, `nodeid`, `kind`, `source_line`.
   - `kind` is one of `timeout` or `hypothesis_flaky`.
   - The parser fills it from the `FAILED`/`ERROR` short-summary lines of
     `pytest-attempt*.log`, matched against node IDs it already knows.
   - A failure with no matching summary line gets no row, so it still
     counts as a failure: unknown stays the conservative choice. The
     report gives the count.
   - Existing commits are backfilled from the logs already on disk, with
     no new runs.
2. **Views.**
   - A head failure counts as PR-induced only if neither attempt has a
     `result_reasons` row for it.
   - A base result is already excluded unless it passed or is absent.
   - New view `indeterminate_failure` lists what was dropped, so a real
     regression that hangs a test is visible, not hidden.
3. **Count each commit once.**
   - The labeller and the coming evaluator key cases by
     (repo, sha, nodeid), not (PR, sha, nodeid).
   - PR-level counts still list every PR the commit belongs to.
4. **Leakage rule for shared commits.**
   - A commit in any dev PR is dev. Held-out evaluates only commits that
     appear in no dev PR.
   - The frozen `eval_split` table is unchanged; this is a rule applied
     at evaluation time.
5. **Correct D-011's meta.json claim. Write bug 002** with the timeline,
   the cause and the evidence queries.
6. **Regenerate** `docs/reports/pilot-rich.md`. Write
   `docs/reports/pilot-sympy.md` from the same code: counts only for
   held-out.

**Expected result (dev, from the measurement above):** sympy drops from
21 to 8 failing commits. Rich is unchanged at 7, since its tests run in
milliseconds and none hit a timeout. These numbers get re-checked after
building, not assumed.

**Why not:**
- **A duration cut-off (≥ 59.9 s = timeout):** it guesses. The logs say
  exactly which tests timed out, and a test can fail genuinely at 59.95 s.
- **Rebuild `test_results` with a new `timeout` outcome:** it means
  rewriting 7.4M rows and changes raw data. A side table keeps the raw
  result and the reason apart.
- **Re-run sympy with a larger timeout:** the fork is blocked, and the
  logs already hold the answer.
- **Drop the 12 slow tests from the suite:** that hides tests from the
  selector's time accounting, and a real regression in them would vanish.
- **Treat a failure with no summary line as a timeout:** that would skip
  a test silently, which the constraints forbid.

**Not in this step:** recording the failure reason in the replay plugin
for future runs, so it doesn't depend on log parsing. That waits until a
new replay is planned.

**As built (2026-12-21):**
1. **Migration 007:**
   - adds `result_reasons` and `reason_scans`;
   - recreates `pr_induced_failure` and adds `indeterminate_failure`;
   - is a plain migration, with no rebuild needed.
2. **Parser:**
   - `classify_reason` accepts only pytest-timeout's exact wording, or
     Hypothesis's `FlakyFailure`/`Flaky`.
   - `read_reasons` matches summary lines against node IDs already
     validated. Node IDs may contain ` - `.
   - A test gets a reason only when every summary line for it agrees.
   - `backfill_reasons` runs at the end of every parser run and is
     idempotent.
3. **Found while building:** rich's logs print node IDs from the repo
   root (`tests/test_x.py::...`), while results use rootdir `tests`. The
   first backfill reported 54 rich failures with no summary line;
   matching both forms fixed it (0 now).
4. **Labeller:**
   - `Case` is (sha, nodeid) with its PRs; `commit_split()` applies the
     shared-commit rule.
   - The report adds an "Excluded as indeterminate" section and
     log-reading coverage.
   - The suite-time recommendation was hard-coded for rich; it now
     depends on the measured time (60 s threshold).
5. **Real data, re-checked rather than assumed:**
   - sympy dev went from 21 to **8** failing commits, matching the
     plan; held-out stays at **4**, with 0 excluded.
   - rich is unchanged: 7 dev, 4 held-out.
   - Excluded in sympy dev: 18 timeout cases and 1 Hypothesis case, in
     13 commits.
6. **Coverage gap found:**
   - only 56 of 366 sympy bases ran, so only 82 of 506 heads are
     labelable;
   - cause: the dispatcher sends in sha order, not bases first;
   - must be fixed before any further replay. See HANDOVER.
7. **Tests:** 291 in all. A 16-mutation check caught 16. The first pass
   missed 3, each a real gap, now covered:
   - two failing tests in one commit;
   - a commit with both a label and an excluded case;
   - a labelable commit whose other PR is dev.

## D-013 (ACCEPTED 2026-12-21; built, see "As built" below): The replay evaluator and three baselines (full, random, near), dev only
**Context (measured 2026-12-21, dev only):**
| | rich | sympy |
|---|---|---|
| dev heads with a full attempt-1 run (time set) | 133 | 367 |
| dev failing commits (recall set, D-012) | 7 | 8 |
| summed test time per commit, median | 4 s | 2,033 s (xdist: 674 s wall) |
| changed files per commit, median / max | 2 / 13 | 2 / 69 |

- Kinds of change in sympy dev heads:
  - 129 change source and tests;
  - 68 change source only;
  - 33 change non-Python files only (`.mailmap`, `doc/`, `AUTHORS`,
    `.github/`);
  - 51 change non-Python files plus source;
  - a few touch `conftest.py`/`setup.py`, `pyproject.toml` or `.lark`
    grammar files.
- Build step 2 (the replay evaluator) was never built as its own piece:
  the labels exist, but nothing scores a selector yet.

**Decision:**
1. **Evaluator `mergeguard/evaluate.py` (build step 2).**
   - A selector is a function from a commit context to either a set of
     test files or FULL with a reason. It works at file level, because
     the GitHub App can pass test files to CI, but finding node IDs means
     collecting, which runs PR code. The server never does that.
   - **What a selector may see** (what is known when the PR is pushed):
     - the commit's changed files against its base (path and change
       type);
     - the head's test files, taken from the node IDs collected at head.
       That is a proxy for the repo tree, which the App would read from
       the API without running anything.
   - **What it may not see:** any outcome or duration at that commit or
     later. Baselines use no history at all.
   - **Scoring per commit:**
     - *test time selected* = summed attempt-1 durations of tests in the
       selected files ÷ the commit's total (FULL = 1);
     - *caught* = at least one of the commit's PR-induced failing tests
       is in a selected file.
   - **Reported:**
     - test time saved, pooled (1 − Σ selected ÷ Σ total) and as the
       median per commit;
     - recall in all three units, with rule-of-three bounds;
     - fallback rate (FULL);
     - per repo, never pooled across repos.
     - An end-to-end job estimate sits beside the pure test-time number:
       install and collection are not saved, so the job saves less.
   - **Held-out is refused in code:** `evaluate(split="heldout")` raises.
     Scoring held-out is a separate, later, one-time step with its own
     decision entry.
2. **Baseline A, full suite:** always FULL. 0% saved and 100% recall by
   definition. It checks the evaluator.
3. **Baseline B, random test files:**
   - a fraction p ∈ {5, 10, 20, 30, 50, 70, 90, 100}% of the head's test
     files;
   - scored **exactly**, not by sampling:
     - P(caught) = 1 − C(N−k, m) ÷ C(N, m), with N test files, k files
       holding failures, m = ⌈pN⌉;
     - expected time = m/N × total.
     - No seed and no noise. Recall is then an expected count.
4. **Baseline C, "near the changed files":** fixed path rules, the same
   for both repos, decided now from Python conventions, not from the dev
   failures. Each level adds to the one before:
   - **L0:** changed test files (a test file is `test_*.py` or
     `*_test.py`, or any `.py` file under a `tests/` directory).
   - **L1:** test files named `test_<stem>.py` for each changed source
     file `<stem>.py`, anywhere in the repo.
   - **L2:** every test file in the nearest `tests/` directory. That is
     the `tests/` beside the changed file or its nearest ancestor's;
     for rich, the top-level `tests/`.
   - **L3:** every test file under the changed file's top-level package
     directory (sympy: `sympy/<pkg>/**`; rich: `rich/` maps to `tests/`).
   - **Inert files** select nothing:
     - `doc/**`, `docs/**`, `*.md`, `*.rst`;
     - `.mailmap`, `AUTHORS`, `CONTRIBUTORS*`, `CHANGELOG*`;
     - `.github/**`.
   - **FULL (fallback)** for anything the rule can't map:
     - `conftest.py`, `setup.py`, `pyproject.toml`, `setup.cfg`,
       `requirements*`, `*.lock`, `MANIFEST.in`, `tox.ini`,
       `pytest.ini`, `.coveragerc`;
     - any other non-Python file;
     - a deleted or renamed source file;
     - **and an empty selection.** A docs-only commit runs everything:
       when unsure, run the full suite.
   - The report also says how much time a "docs-only runs nothing"
     policy would save, as a number. It is not adopted.
5. **Curve, not one number.** Random gives a curve. Near gives the
   points L0 to L3. All of them go on one table of time saved against
   commit recall, per repo, in `docs/reports/baselines-dev.md`, generated
   from the database like the pilot reports.
6. **Tests:**
   - a synthetic world with known answers for each level, the
     fallbacks, the exact random formula (checked against brute-force
     enumeration on a small case), the held-out refusal, and "a selector
     never receives outcomes";
   - then a mutation check.

**What to expect (stated before running):** with only 7 + 8 dev failing
commits, one commit moves recall by 12–14%. The near rule should miss
some failures by construction:
- the `test_code_quality.py` whitespace checks fail when *any* file is
  edited, which is 3 sympy dev commits;
- a `power.py` change broke tests in `codegen`, `integrals`, `physics`
  and `tensor`.

That is what baselines are for: they set the bar a better selector
(step 4) must beat. No claim follows from dev numbers.

**Why not:**
- **Selecting node IDs:** that needs collection on the server, which
  runs PR code.
- **Random by sampling with seeds:** adds noise to a 15-failure set, when
  the exact expectation is cheap.
- **Per-repo hand-written mappings for "near":** tuning to two repos,
  partly by looking at dev failures, would flatter the baseline that
  step 4 must beat.
- **"Importing changed files" (static import scan) in this step:** it
  needs a source checkout of every commit (a local clone, `ast.parse`
  only, never running anything). It is a step of its own, as **D-014**,
  and is also the first step-4 candidate (import graph). The brief lists
  it under baselines, so it is scheduled, not dropped.
- **Pooling rich and sympy:** their suites differ by 500 times in time.
  A pooled time saving would just be sympy's.

**As built (2026-12-21):**
1. **`mergeguard/evaluate.py`:**
   - `load_commits` raises `HeldOutRefused` for anything but dev.
   - A commit in several PRs takes the changed files of its
     lowest-numbered PR's base.
   - The `Context` handed to a selector has exactly two fields,
     `changed` and `test_files`, and a test checks that.
   - PR unit: a PR counts as caught only if **every** failing commit in
     it is caught. Random's PR figure multiplies per-commit
     probabilities, assuming commits are independent. That is an
     approximation, and it is stated.
   - L3 adds `<first two path parts>/**` for source paths at least three
     deep, so for rich it adds nothing beyond L2.
2. **Reports:** `docs/reports/baselines-dev-sympy.md` and
   `baselines-dev-rich.md`, generated from the database. Each has one
   table, a missed-commits list and an end-to-end note.
3. **Tests:** 338 in all, 47 for the evaluator, including `p_catch`
   checked against brute-force enumeration.
   - Mutation check: 18 of 20 caught. The first pass missed 5. Three
     were real gaps, now tested: the base chosen for a shared commit;
     other non-Python files falling back; selected files missing at
     head.
   - The other two are equivalent mutations, which no test can detect:
     - `len(parts) >= 2` for L3 builds `pkg/x.py/`, which matches no
       file;
     - the `reason == "empty selection"` guard on docs-only time is
       implied by "all changed files inert".
4. **Results on dev (first run; nothing was tuned):**

   | strategy | sympy saved | sympy recall | rich saved | rich recall |
   |---|---|---|---|---|
   | full | 0% | 8/8 | 0% | 7/7 |
   | random 20% | 80% | 3.2/8 (exp.) | 79% | 1.5/7 |
   | random 50% | 50% | 5.8/8 | 50% | 3.5/7 |
   | near L0 | 53% | 3/8 | 55% | 7/7 |
   | near L1 | 79% | 2/8 | 60% | 7/7 |
   | near L2 | 82% | 3/8 | 1.5% | 7/7 |
   | near L3 | 81% | 3/8 | 1.5% | 7/7 |

   - **sympy: "near" is no better than random at the same time saved.**
     L2 saves 82% with 3/8 caught; random 20% saves 80% with 3.2/8
     expected.
   - The misses are cross-package breakage: a `core/power.py` change
     broke 17 tests in `codegen`, `integrals`, `physics`, `solvers` and
     `tensor`, and `relational.py` broke `physics`, `simplify` and
     `solvers`.
   - The global `test_code_quality.py` fails on whitespace anywhere.
   - In rich, `tests/` is flat, so L2 is the whole suite. L0 and L1
     catch 7/7 at 55–60% saved, but the whole suite takes 4 s.
   - pytest is about 61% of a sympy replay job (median 657 s of
     1,076 s). Install and checkout are not saved, so a job saves about
     0.61 times the test-time figure.
   - **No baseline gets near 99% recall** at a useful saving. Step 4 has
     a clear bar. With 8 failing commits, each one is 12.5 points, so
     none of this is a claim.

## D-014 (ACCEPTED 2026-12-21; built, see "As built" below): Baseline D, "tests that import the changed module", from a static import scan
**Context (measured 2026-12-21 on sympy at the s1 fork snapshot, 626 test files):**
- **sympy tests import submodules directly.** 625 of 626 test files
  import `sympy.<sub>...` modules, and none import only top-level
  `sympy`. So "which tests import this module" has an answer.
- **Direct importers are few:**

  | changed module | tests that import it directly | that reach it transitively |
  |---|---|---|
  | `core/power` | 39 | 604 |
  | `core/relational` | 113 | 604 |
  | `simplify/trigsimp` | 18 | 604 |
  | `printing/pycode` | 3 | 604 |
  | `utilities/decorator` | 1 | 604 |
  | `physics/continuum_mechanics/beam` | 1 | 1 |

- **The transitive closure is about the whole suite (604 of 626),** even
  when the rule "importing `a.b.c` also runs `a/__init__` and
  `a/b/__init__`" is left out. Counting that rule gives 625 of 626.
  sympy's library modules import each other so densely that "everything
  reachable" means "everything". Only a depth limit can make transitive
  imports selective.
- **Getting the source:** this needs the source of every replayed
  commit. sympy is about 193 MB on GitHub and rich about 49 MB; there
  are 61 GB free.

**Decision:**
1. **Source: one full bare clone per repo,** `git clone --bare` from
   github.com into `data/raw/git/<owner>__<repo>.git`.
   - This is a **download that needs your approval**: about 200 MB for
     sympy and 50 MB for rich, public repos, no account or API quota
     (git protocol, not the REST API).
   - It's never checked out and never executed. Files are read with
     `git cat-file` as bytes.
   - It's gitignored like the rest of `data/`.
2. **Static import scan, `mergeguard/imports.py`:**
   - For each replayed dev commit: `git ls-tree` lists the `.py`
     files; each blob is parsed with `ast.parse` only and **never
     imported or run**.
   - Parses are cached per blob sha, since most files are unchanged
     between commits.
   - Untrusted input: files over 1 MB, or that fail to parse (syntax,
     recursion or memory errors), are marked unparseable.
   - **An unparseable test file is always selected; an unparseable
     changed source file means FULL.**
   - Imports anywhere in a file count, including inside functions,
     because lazy imports still run.
   - Module paths come from the tree, with a `__init__.py` meaning a
     package. Relative imports are resolved against the file's package.
   - `from pkg import name` resolves `name` as a submodule if one
     exists. Otherwise it follows `pkg/__init__.py`'s own from-imports
     (re-exports) for up to 5 hops. A star import depends on the whole
     module it names.
3. **Storage:** migration 008 adds `py_files(repo_id, sha, path, blob)`
   and `blob_imports(blob, module)`, so the graph for any commit can be
   rebuilt from the database.
4. **Selector context grows by one field:**
   - `Context.imports` maps each test file to the modules it imports,
     from the commit's own source. That source is known when the PR is
     pushed, and the App could read it from the API.
   - Still no outcomes, durations or history.
5. **Baseline D, as a curve:**
   - **D1:** changed test files, plus tests that import a changed
     module directly.
   - **D2 and D3:** modules reachable within 2 or 3 import edges.
     "Importing `a.b.c` runs `a/__init__`" counts as an edge only for
     the parent of the module actually imported, not up the whole
     chain.
   - **D1 ∪ near L2:** one point that combines both ideas.
   - The fallbacks are those of the near rule: inert files, config and
     other non-Python files, deleted or renamed source, an empty
     selection.
   - Same evaluator, same reports, dev only.
6. **Tests:**
   - a tiny synthetic git repo built in `tmp_path` with relative,
     absolute, `from pkg import submodule`, re-export, star and
     function-level imports, plus a syntax-error file and an oversized
     file;
   - selector tests against hand-computed answers;
   - a mutation check.

**What to expect, before running:** D1 should catch the commits where
a test imports the changed module directly. The misses that involve
other packages may still need D2 or D3, and at D3 the saving may fall
toward nothing. Whichever way it goes, the curve is the result.

**Why not:**
- **Running pytest's collection, or coverage, locally to get real
  dependencies:** that executes PR code on the laptop (THREAT T11). Per
  test coverage would need new replay runs with coverage switched on.
  That is a step-4 option once Actions works again, and is listed in
  ALTERNATIVES.
- **The GitHub contents API per file:** about 1,500 files × 367 commits
  is far beyond the rate limit, even with caching.
- **A blobless partial clone:** each missing blob is fetched in its own
  round trip, so it's slower overall for little saved space.
- **A full transitive closure:** measured at 604 of 626 test files,
  which is the full suite with extra steps.

**As built (2026-12-21):**
1. **Clones:** `data/raw/git/sympy__sympy.git` (228 MB) and
   `Textualize__rich.git` (51 MB), gitignored.
   - The default bare clone lacked 363 of 563 replayed sympy commits
     and 125 of 194 rich ones: unmerged PR commits.
   - `fetch_missing` fetched every dev commit by sha from the public
     repo. 0 failed.
2. **Migration 008:** `source_scans`, `py_files`, `py_blobs`,
   `blob_imports`. Backup:
   `data/raw/backup/mergeguard-v7-2026-12-21.sqlite`.
   - Scan: rich 133 commits in 9 s (381 blobs); sympy 367 commits in
     53 s (4,273 blobs).
   - The database is now 1.5 GB.
3. **Deviation from the plan:** `Context.imports` is the commit's whole
   import `Graph` (every `.py` file, plus the set of unparseable files),
   not only the test files' imports. D2 and D3 need the source files'
   edges too.
4. **Star re-exports are conservative:** `from .base import *` in a
   package `__init__` means any name *may* come from `base`, so it
   counts as an edge. A missed edge could skip a failing test; an extra
   one only costs time.
5. **Union with near:** near's "empty selection" adds nothing, rather than
   forcing FULL. Its real fallbacks are already applied by the import
   rule. This was found by the mutation check and is tested.
6. **Unparseable on real data:** 2 sympy blobs, both genuinely broken in
   their PR commits:
   - a committed merge-conflict marker in
     `assumptions/lra_satask.py`;
   - bad indentation in `parsing/autolev/_listener_autolev_antlr.py`.

   Both changes rightly fell back to FULL.
7. **Tests:** 363 in all, 25 for the scanner, including a real git repo
   built in `tmp_path`, hostile input (MemoryError, RecursionError,
   oversized files, null bytes), symlinks not read as Python, and
   fetching only validated shas. Mutation check: 21 of 21. The first
   pass missed 3, each a real gap, now covered:
   - parser recursion and memory errors;
   - symlinks;
   - near's contribution to the union.
8. **Runtime:** a full sympy evaluation takes about 10 minutes, mostly
   building 367 import graphs. Caching the reverse graph didn't change
   it. It runs offline, so this is accepted for now.
9. **Results on dev (first run; nothing tuned):**

   | strategy | sympy saved | sympy caught | rich saved | rich caught |
   |---|---|---|---|---|
   | random 20% / 50% | 80% / 50% | 3.2 / 5.8 of 8 | 79% / 50% | 1.5 / 3.5 of 7 |
   | near L2 | 82% | 3/8 | 1.5% | 7/7 |
   | **imports depth 1** | **74%** | **6/8** | 43% | 7/7 |
   | imports depth 2 | 36% | 6/8 | 15% | 7/7 |
   | imports depth 3 | 16% | 8/8 | 9% | 7/7 |
   | imports depth 1 + near L2 | 74% | 6/8 | 1.5% | 7/7 |

   - **On sympy, direct imports beat both random and near clearly:**
     74% saved with 6/8 caught. Random at the same saving catches about
     3.8/8 (3.2 at 80% saved, 4.2 at 70%).
   - D1's two misses are both `test_code_quality.py::test_files`, which
     **reads files from disk instead of importing them**. It fails on
     whitespace in any edited file, so no import rule can map it.
   - Depth 3 catches 8/8 but saves only 16%.
   - Rich's suite takes 4 s, so its numbers matter only as a check.
   - **Still dev, still 8 failures:** the rule-of-three bound for 8/8
     would be about 62%. Nothing here is a claim.

## D-015 (ACCEPTED 2026-12-21; built, see "As built" below): Step 4 selector "imports + tree readers + hub fallback", frozen before held-out
**Context (measured 2026-12-21, sympy dev only):**
- **The best baseline is D1, direct importers:** 74% of test time saved,
  6 of 8 failing commits caught. Both misses are
  `test_code_quality.py`, which reads source files from disk (`os.walk`,
  `glob`) instead of importing them.
- **Tests that read the tree:** 4 of 626 sympy test files call `walk`,
  `listdir`, `scandir`, `glob`, `iglob` or `rglob`:
  - `test_code_quality.py`;
  - `test_args.py`;
  - `test_traversal.py` (sympy's own `walk`, a false positive);
  - `test_autowrap.py`.

  Together they take about 1 s per commit.
- **D1 plus those 4 files catches 8 of 8** at 73.3% saved, measured with
  a scratch script.
  - **Caveat:** the rule was found *by looking at the dev misses*. The
    rule itself is generic ("a test that walks the filesystem may depend
    on any file"), but its dev score is optimistic by construction.
- **Hub changes:** the most direct test importers of any changed source
  file in a commit is 3 at the median and 58 at p90 (`core` modules
  reach hundreds). Falling back to FULL when a changed module has many
  direct test importers costs time and adds nothing on dev (already
  8/8):

  | hub threshold (direct test importers) | saved | fallbacks |
  |---|---|---|
  | none | 73.3% | 61 |
  | ≥ 200 | 72.9% | 73 |
  | ≥ 100 | 72.3% | 79 |
  | ≥ 50 | 66.8% | 111 |
  | ≥ 25 | 61.9% | 133 |

- **The evaluator is slow:** loading sympy takes 577 s, almost all of it
  querying the `pr_induced_failure` view once per commit. Graphs take
  0.13 s each, and scoring takes under a second.
- **Data limits:**
  - dev has 8 sympy and 7 rich failing commits; held-out has 4 + 4;
  - a learned model or co-failure history has almost nothing to learn
    from (the brief: a model only if it beats the best simple rule);
  - the held-out set can't support a 99% claim: 8 out of 8 would bound
    recall above about 62%.

**Decision:**
1. **Selector S1 (`mergeguard/selector.py`), on top of D1:**
   - **D1:** changed test files, plus tests that directly import a
     changed source file. Re-exports and stars are followed as in
     D-014.
   - **Tree readers always run** when any source file changes. They're
     detected statically per commit: a test file whose syntax tree
     names any of `walk`, `listdir`, `scandir`, `glob`, `iglob`,
     `rglob`. This needs one more parse output stored per blob
     (migration 009, `blob_reads_tree`). It's computed for every scanned
     blob, never from a hand-written list.
   - **Hub fallback:** FULL when a changed source file is directly
     imported by at least **15% of the commit's test files** (about 94
     of 626 in sympy; rich has no such module). This is a *safety prior*
     from the brief ("when confidence is low, run the full suite"), not
     tuned: dev shows it costs about 1 point and gains nothing measurable
     here. The report gives the whole threshold curve.
   - **All D-013 and D-014 fallbacks stay:** inert, config and other
     files, deleted or renamed source, unparseable changes, no scanned
     source, an empty selection.
2. **Each part is reported on its own** (D1, D1 + readers,
   D1 + readers + hub). That way, if any held-out gain exists, it's
   clear where it came from.
3. **Freeze S1.**
   - After this step its code and parameters get a sha recorded in
     DECISIONS, and nothing changes after held-out is looked at.
   - **Held-out scoring is a separate decision, D-016:**
     - it runs once, scores S1 and every baseline on held-out, and
       publishes whatever comes out, including misses;
     - it has to scan the held-out commits' source first;
     - the held-out caveat for rich (D-010) carries over.
4. **Make the evaluator fast:** read `pr_induced_failure` once per repo,
   not once per commit, and check the results are identical to the
   current ones.
5. **Tests and a mutation check** for the tree-reader detection, the hub
   rule (including exactly 15%), the per-part rows, and the faster
   loader matching the old one on the synthetic world.

**What this step does NOT do:**
- **It doesn't claim 99%.** With 4 + 4 held-out failing commits that's
  out of reach, whatever S1 scores.
- **The fix is more data.** Before that, the replay ordering must be
  fixed and the GitHub block understood. Running the ~310 missing sympy
  base commits (about 50 runner-hours) would make 424 already-replayed
  heads labelable, roughly 5 times the labels.

**Why not:**
- **Co-failure history** ("tests that failed together with these files
  before"): it needs many past failures, and we have 15 in dev. It can
  come back with more data.
- **A learned model (scikit-learn):** 15 positive examples. The brief
  says a model only if it beats the best simple rule, and nothing here
  could show that.
- **Depth 2 or 3:** dev shows no recall gain from depth 2 over D1 + readers,
  and depth 3 saves only 16%.
- **A hand-written always-run list** (for example, naming
  `test_code_quality.py`): that's pure tuning to dev. Static detection
  applies the same idea to any repo.
- **Choosing the hub threshold from the dev curve:** dev can't tell
  thresholds apart on recall (all 8/8), so any "best" pick would just be
  "the cheapest", which says nothing about safety.

**As built (2026-12-21):**
1. **Code:**
   - `mergeguard/selector.py` holds S1: `s1(readers, hub_fraction)`,
     `parts()` and `hub_curve()`.
   - `imports.reads_tree` detects tree readers from the syntax tree.
   - `Graph.tree_readers` holds them.
   - `backfill_reads_tree` covers blobs scanned before migration 009.
2. **Migration 009:** adds `blob_reads_tree`. Backup:
   `data/raw/backup/mergeguard-v8-2026-12-21.sqlite`. Flags were
   backfilled for 381 rich and 4,273 sympy blobs.
3. **Tree readers on real data:** sympy has exactly the 4 test files the
   plan predicted; rich has none.
4. **Faster evaluator:** labels are read once per repo. Loading sympy
   dropped from 577 s to about 26 s for the whole run, and every
   baseline row is unchanged.
5. **Frozen:** `tests/test_selector.py::test_selector_s1_is_frozen` pins
   the SHA-256 of `selector.py`
   (`3dec4c53…b96da`). Any edit fails the suite until a new DECISIONS
   entry updates the digest.
6. **Tests:** 382 in all (19 new). Mutation check: 12 of 12. The first
   pass missed 2 real gaps, now covered:
   - non-test files flagged as tree readers were being added;
   - the once-per-repo label lookup had no test against the view.
7. **Results on dev:**

   | selector | sympy saved | sympy fallbacks | sympy caught | rich saved | rich fallbacks | rich caught |
   |---|---|---|---|---|---|---|
   | D1 (baseline) | 73.7% | 61 | 6/8 | 43.0% | 48 | 7/7 |
   | D1 + tree readers | 73.3% | 61 | **8/8** | 43.0% | 48 | 7/7 |
   | **S1** (+ hub 15%) | **72.3%** | 79 | **8/8** | **41.5%** | 76 | 7/7 |
   | hub 5% / 10% / 25% / 40% | 62.9 / 69.5 / 72.8 / 72.9% | | 8/8 | 39.2 / 39.8 / 41.5 / 42.0% | | 7/7 |

   - **The plan was wrong about rich:** it said rich has no module above
     15%. In fact the hub rule sends 28 more rich commits to FULL
     (48 → 76). Rich's core modules (`console`, `text`, `segment`) are
     imported by many of its 50-odd test files. The cost is 1.5 points of
     a 4 s suite.
   - **The 8/8 on sympy is optimistic by construction.** The
     tree-reader rule was found by looking at the dev misses (see
     Context).
8. **Next: D-016** scores S1 once on held-out. It first needs the
   held-out commits' source scanned.

## D-016 (ACCEPTED 2026-12-21; built, run results below): Score the frozen S1 and every baseline on held-out, once
**Context:**
- **S1 is frozen** at `selector.py` SHA-256 `3dec4c53…b96da`, committed
  in `78f1ebc`.
- **Held-out has not been looked at by any selector:**
  - rich: 43 head commits with an ok run, 4 failing commits in 3 PRs.
    These failures were seen in pilot steps 6 and 7, before the split
    existed (the D-010 caveat).
  - sympy: 139 head commits, 4 failing commits in 3 PRs. Their
    identities have never been listed (`pilot-sympy.md` gives counts
    only).
- **Held-out source is not scanned yet:** the scan read dev commits only.
- **`load_commits` refuses held-out** (`HeldOutRefused`, D-013).
- **The confidence bound used so far is the rule of three**
  (1 − 3/n). That's a large-n approximation, and at n = 4 it is too
  pessimistic. The exact one-sided 95% bound when all n are caught is
  0.05^(1/n):

  | n | exact bound | rule of three |
  |---|---|---|
  | 4 | 47.3% | 25% |
  | 8 | 68.8% | 62.5% |
  | 30 | 90.5% | 90% |
  | 300 | 99.0% | 99% |

  So "about 300 failures for 99%" still holds.

**Decision:**
1. **Scan held-out source first.** Run `mergeguard.imports --split
   heldout`, which fetches the missing commits by sha from the public
   repos, as in D-014. The scan reads source only, never labels or
   outcomes.
2. **One guarded entry point, `python -m mergeguard.heldout --repo R`.**
   It refuses to run unless all of these hold:
   - the git working tree is clean, so the result belongs to one
     commit;
   - `selector.py` matches the frozen digest;
   - every held-out commit has `source_scans` status `ok`;
   - **no earlier held-out run exists for the repo.** A new table,
     `heldout_runs` (migration 010), records the repo, git HEAD,
     selector digest, time and the full results as JSON. A second run
     for the same repo is refused, and the code has no override flag.
   - `load_commits(split="heldout")` is allowed only through this
     entry point, which passes a private token. Every other caller
     still gets `HeldOutRefused`.
3. **Pre-registered output** (`docs/reports/heldout-<repo>.md`), written
   now so the result can't shape it:
   - **Headline:** S1's share of test time saved and failing commits
     caught (PR-level shown too), with the exact 95% lower bound
     (Clopper-Pearson, computed with `math.comb`, no new dependency).
   - **Every baseline row from the dev report:**
     - full suite;
     - random curve (exact expectation);
     - near L0 to L3;
     - imports depth 1 to 3, plus depth 1 + near;
     - S1 parts and the hub curve.

     They're reported, never used to pick anything.
   - **Every missed failing commit,** with its test and the reason S1
     didn't select it, and every fallback reason with counts.
   - **The dev result next to it,** for the dev-to-held-out gap.
   - **Fixed caveats:**
     - rich's held-out failures were seen before the split (D-010);
     - the tree-reader rule came from dev misses (D-015);
     - n = 4 per repo supports no claim near 99%.
4. **How each result will be worded** (fixed now; n is each repo's
   held-out failing commits):
   - **All n caught:** "S1 caught all n held-out failing commits while
     saving X% of test time. With n = 4 this only shows recall above
     about 47% at 95% confidence."
   - **Any miss:** the miss leads the report, with its cause. The S1
     design is not changed to fit it. A fix becomes a new decision and
     can only be measured on new data.
   - **Never:** "99%", "safe to deploy" or any pooled figure presented
     as one experiment. A pooled 8-commit figure may appear, labelled as
     pooled across two repos.
5. **Afterwards, held-out is spent.** Later selectors may be reported on
   it only as "seen held-out". A fresh test set has to come from PRs
   created after this data snapshot (2026-12), which needs the replay
   fixes and Actions working.
6. **Tests:**
   - each refusal (dirty tree, wrong digest, unscanned commits, a second
     run, a direct `load_commits` call);
   - the exact bound against known values;
   - the report on a synthetic world.

   Mutation check as usual. The real run happens once, after the code
   is committed.

**Order:**
1. build and test;
2. commit;
3. scan held-out;
4. run sympy, then rich;
5. commit the reports unedited;
6. write the README result section from them.

**Why not:**
- **Score held-out with the existing evaluator by lifting the
  refusal:** it's too easy to re-run after a tweak. The one-shot record
  is the point.
- **Rule of three in the report:** it's wrong at n = 4. The exact bound
  costs a few lines.
- **Pool both repos into one n = 8 headline:** they're different
  suites, one with a known contamination caveat. A pooled n hides that.
- **Tune S1 first using more dev analysis:** dev has 8 + 7 failures, so
  more tuning only fits noise.

**As built and run (2026-12-21):**
1. **Code** (`4aede45`):
   - `mergeguard/heldout.py`;
   - migration 010 `heldout_runs`, one row per repo, with update and
     delete triggers;
   - the held-out key on `load_commits`;
   - `split_shas`;
   - `imports --split`.

   Tests: 400. Mutation check: 15 of 15.
2. **Held-out scan:** rich 43 commits, sympy 139, none missing, 0 fetch
   failures. Backup: `data/raw/backup/mergeguard-v9-2026-12-21.sqlite`.
3. **The clean-tree guard worked as designed.** The sympy report left
   the tree dirty, so rich was refused before scoring. The sympy report
   was committed unedited (`9635091`), then rich ran (`8e6553f`). This
   is why each repo's run records a different git head (sympy
   `4aede45`, rich `9635091`). Both have the same selector digest.
4. **Results (pre-registered wording):**

   | repo | S1 saved | S1 caught | D1 alone | near L2 | random at a similar saving |
   |---|---|---|---|---|---|
   | sympy | 66.9% | 4/4 (3/3 PRs) | 68.1%, 4/4 | 78.7%, 2/4 | 70%: 1.2/4 |
   | rich | 24.4% | 4/4 (3/3 PRs) | 28.0%, 4/4 | 0.0%, 4/4 | — |

   - **Exact 95% lower bound on recall:** about 47% for each repo.
   - **The tree-reader part added nothing on held-out:** D1 alone also
     caught 4/4. Its dev gain (6/8 → 8/8) was the optimistic one D-015
     warned about.
   - **The hub fallback cost** 1.2 points on sympy and 3.6 on rich, and
     caught nothing extra. It stays as the safety prior, and no
     threshold is chosen from this.
   - **Held-out saved less than dev** on sympy (72.3% → 66.9%) and rich
     (41.5% → 24.4%).
5. **Held-out is spent.** Any later selector change is measured on new
   data only.
