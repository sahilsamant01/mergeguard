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

## D-017 (ACCEPTED 2026-12-21; phases 1-2 and amendments A, B built; phases 3-5 wait on phase 0): More data: unblock, unlock existing heads, then a fresh test set
**Context (measured 2026-12-21):**
- **The aim:** a 99% recall claim needs about 300 test-set failing
  commits. We have 4 per repo, and that held-out set is spent (D-016).
- **The sympy replay stopped at 1,036 dispatched commits.**
  - 2026-12-21 00:15 UTC: GitHub blocked the fork ("repository
    invocation blocked"), and the last 4 runs were cancelled after
    6.5 h.
  - The fork's Actions setting now reads enabled. The cause is unknown:
    no message has been checked yet.
  - The ledger shows 256 `failed`; 3,067 commits are still needed under
    s1.
- **Heads are wasted without their base:**
  - 506 sympy heads have a full run, but only 82 are labelable.
  - **171 missing base commits would make 424 heads labelable** (312 in
    dev PRs, 112 in held-out PRs). One base alone unlocks 20 heads, and
    26 bases unlock at least 5 each.
  - The dispatcher orders by sha, so it never prioritised bases (bug,
    noted in HANDOVER).
  - `replay_waves.sh` also ignores a failed harvest and keeps
    dispatching (must-fix, HANDOVER).
- **Cost:**
  - the median sympy job is 17.9 min;
  - Actions minutes are free on public repos, so there's no money cost,
    but heavy use is what got the fork blocked;
  - 56 GB of disk is free (the database is 1.5 GB).
- **Yield:** 14.6% of labelable sympy commits have a PR-induced failure.
  - New sympy PRs: about 130 a month, with 3.5 heads each.
  - The PR list ends at 2026-10-31.
- **Exact 95% bound if every failure is caught:** n = 16 → 82.9%,
  60 → 95.1%, 120 → 97.5%, 300 → 99.0%.

**Decision (in order; each phase stops for the user before the next):**

0. **Unblock safely (user first).**
   - **The user:**
     - checks the GitHub notification and email for the fork-block
       message;
     - if none, asks GitHub Support whether replaying a project's own
       test suite in a public fork is acceptable and at what pace.
   - **No dispatch** until the reason is known. If GitHub says this use
     is not acceptable, the replay plan stops here, and Phase 3 (other
     runners) is the fallback.
1. **Fix the replay tools (code, tested; no dispatch):**
   - `needed_commits` orders **bases first**, ranked by how many
     already-run heads each one unlocks. Heads come after, grouped by
     PR, so a PR's heads and its base land together.
   - `--only-bases` sends unlocking bases only.
   - `replay_waves.sh` stops when the harvester or parser fails, never
     just the dispatcher. It also gets a **pace limit** (default: at
     most 2 runs of 256 commits a day, and the user can lower it). It
     checks first with a 1-commit smoke run after any block.
   - **Ledger:** the 256 `failed` from the block are re-sent only
     through the existing `--retry-failed` path.
2. **Freeze test set 2 before any new data arrives** (migration 011,
   `test_sets(name, repo_id, sha)`, insert-only):
   - `d016-scored`: the 139 sympy + 43 rich commits D-016 scored. They
     can never count again.
   - **`ts2`, defined by rule now and filled as labels appear:**
     - **(a)** heads of held-out PRs not in `d016-scored`;
     - **(b)** heads of PRs created after the current list's end
       (`2026-10-31T21:56:06Z`) up to a cut fixed at listing time.

     The "freshest" part (b) is listed only after this decision is
     accepted, and its PRs are frozen in `eval_split` as a new split,
     `fresh`, before any of them is replayed.
   - **S1 stays frozen.** ts2 is scored once, by the D-016 machinery
     extended to a named test set: one run per (repo, test set), same
     guards.
3. **Phase A, unlock existing sympy heads.**
   - Send the 171 bases, about 51 runner-hours, about 3 h at 20 jobs
     in parallel, as 1 run of 171 commits under the pace limit.
   - **Expected:** about 46 new dev failing commits and **about 16 in
     ts2(a)**.
   - Harvest, parse, relabel, then report counts only (no ts2
     identities).
4. **Phase B, a fresh sympy test set.**
   - List sympy PRs from 2026-11-01 to the cut. This is cached GitHub
     API use, within the rate limit.
   - Freeze them as `fresh`, then replay their heads and bases: about
     200 PRs, about 800 commits, about 240 runner-hours, at least 2
     paced days.
   - **Expected:** roughly 100 failing commits, though the yield may
     not hold.
   - **ts2 ≈ 120 → a bound near 97.5% if all are caught.** That's still
     short of 99%, and it's stated as such.
5. **Phase C (later, a separate decision): new repos as test sets.**
   - S1 has no repo-specific parameters, so a whole repo it has never
     seen is a valid test set.
   - Each new repo needs its own pilot (setup, lock files, timeouts) and
     must be chosen for a slow suite and high yield.
   - It's the realistic route past 300 alongside sympy.

**Not doing:**
- **The 3,067 remaining old sympy heads** (about 915 runner-hours).
  They add dev data, but nothing to the test set. They're deferred
  unless dev data is needed for a new selector.
- **More rich:** its 4 s suite makes savings meaningless.
- **Self-hosted or paid runners:** these cost money and need asking
  first (CONSTRAINTS). Mentioned only as the fallback if GitHub refuses.

**Why not:**
- **Resume the old wave script as is:** it dispatches in sha order
  (bases late), and it continued after a failed harvest.
- **Re-use D-016 held-out commits:** they're spent by design.
- **Mix the newly labelled held-out heads into a re-run of D-016:**
  `heldout_runs` refuses it, rightly. They go to ts2 instead, with the
  caveat that they share PRs with D-016's commits.
- **Pick ts2 after seeing the labels:** that would be selection on the
  outcome. The rule is fixed here first.

**Downloads in this plan (approval needed):**
- run logs and result artifacts for about 1,000 commits, about the same
  size per commit as the existing harvest;
- a fresh sympy PR listing.

**As built (2026-12-21), phases 1 and 2 only. Nothing was dispatched.**
1. **Dispatcher:**
   - `needed_commits` puts bases first, ranked by how many already-run
     heads (attempt 1, ok) each one unlocks.
   - Heads follow: first those whose base has run or is claimed, each
     group ordered by PR number, then sha.
   - `send --only-bases` added, and `status` prints "bases still
     needed".
   - sympy: 245 bases still needed out of 3,067 commits.
2. **`scripts/replay_waves.sh` rewritten:**
   - It stops on any failed step: listing runs, harvester, dispatcher,
     parser.
   - It starts with a 1-commit smoke run, which must conclude
     `success`.
   - The pace limit defaults to 2 runs a day, and the batch size is
     1–256.
   - `--only-bases` passes through.
   - It's tested with fake `gh`, `python` and `sleep`, so nothing is
     sent.
3. **Migration 011 `test_sets`:** insert-only. Backup:
   `data/raw/backup/mergeguard-v10-2026-12-21.sqlite`.
   - `mergeguard/testsets.py` freezes `d016-scored` only if the
     held-out commit count still equals what D-016 scored.
   - **Frozen:** sympy 139, rich 43.
   - The `ts2` rule is in code.
4. **Deviation:** new PRs for Phase B will be frozen into `eval_split`
   as `heldout` (rows can be added; they are newer than every listed PR)
   rather than as a new split `fresh`. That avoids rebuilding a frozen
   table. ts2 is defined by `d016-scored`, not by split name.
5. **Tests:** 417 pass. Mutation check: 16 of 17. The miss is
   equivalent: a failed smoke dispatch is still stopped by the next
   "not dispatched" check.

**Amendment A (APPROVED 2026-12-21, built): commits that were dispatched but
cancelled before running.**
- **The problem:**
  - GitHub's block cancelled 4 runs. 473 commits have ledger state
    `dispatched` but no result.
  - `needed_commits` skips `dispatched` forever, so they're never sent
    again. They include sympy's top base (it unlocks 20 heads).
- **Proposal:**
  - **A new ledger state, `cancelled`** (migration).
  - **A command `dispatcher reconcile`** sets
    `dispatched → cancelled` only when all of these hold:
    - GitHub reports the run's conclusion as `cancelled`;
    - the commit's job in that run did not conclude `success`;
    - there is no `test_runs` row for the commit.
  - `--retry-cancelled` re-sends those, like `--retry-failed`.
- **At-most-once still holds for results:** a commit with any result is
  never re-sent. A commit whose job finished but wasn't harvested is not
  touched.

**Amendment B (APPROVED 2026-12-21, built): what `d016-scored` excludes.**
- **The problem:** 112 of the 139 sympy commits D-016 scored had no base
  run, so D-016 could not label them. Their test time counted, but their
  recall was never judged. Rich: all 43 were labelable.
- **As frozen, ts2 excludes all 139,** so phase A would add **nothing**
  to ts2 rather than the planned ~16. The plan's ts2(a) estimate
  contradicted its own rule; I missed this when drafting.
- **Proposal:** freeze a second, narrower set, `d016-recall-scored`.
  - It holds the commits that were labelable when D-016 ran: 27 sympy,
    43 rich. The labelability rule is fixed in code before any base
    runs.
  - ts2 then excludes only those.
  - **Why it's sound:** S1 is frozen, and no one has seen a label for
    those 112 commits, since none could exist.
  - **The cost:** ts2 shares PRs with D-016, which is stated as a
    caveat.
- **The alternative:** keep the strict rule. Then ts2 comes from new PRs
  (Phase B) only, about 100 expected.

**Amendments A and B, as built (2026-12-21):**
1. **Migration 012:**
   - The ledger is rebuilt with the new state `cancelled`. A cancelled
     row drops its run id; the run is kept in the insert-only table
     `dispatch_cancellations`.
   - The new table `test_set_freezes` (insert-only) records each frozen
     set, so a set that froze empty still counts as frozen. It was
     backfilled for `d016-scored`.
   - Backup: `data/raw/backup/mergeguard-v11-2026-12-21.sqlite`.
2. **`dispatcher reconcile` (GET only, with run state never cached):**
   - sympy: 4 runs checked, **471 commits → `cancelled`**. This matches
     the 471 that HANDOVER recorded as never run.
   - 2 were left as dispatched: their jobs succeeded but harvest rejected
     them (no pytest config).
   - rich: nothing to do.
   - **Deviation from the amendment:** there is no `--retry-cancelled`
     flag. A cancelled commit counts as needed by default, because
     `reconcile` is already the explicit, evidence-checked step and a
     second flag would add nothing.
   - sympy now needs 3,538 commits, 283 of them bases. The top base
     (`1991693a`, unlocks 20 heads) is first.
3. **`d016-recall-scored`:** frozen from the commits that had an ok base
   run when D-016 ran.
   - The freeze refuses if anything was claimed for replay after D-016,
     and nothing was.
   - sympy: **27**; rich: 43.
   - ts2 now excludes only these. Today it holds the 112 sympy held-out
     heads that will become labelable once their bases run.
4. **Tests:** 424 pass. Mutation check: 13 of 13, after one added test
   (ts2 refused before the recall set is frozen).

## D-018 (ACCEPTED 2026-12-21; built and frozen, dev results below): Step 5 risk score: a fixed, points-based score from change features, written down before looking at dev, measured on dev only
**Context (measured 2026-12-21):**
- **Labelable dev commits** (head and base both have an ok attempt-1 run):
  - rich: 133 commits, **7 with a PR-induced failure**;
  - sympy: 55 commits, **8 with a PR-induced failure**.
  - So there are about 15 positives in all. The held-out set is spent
    (D-016), and new data is blocked (D-017 phase 0: GitHub disabled
    Actions on the sympy fork).
- **What the brief asks:** "RISK SCORE. From change features. An LLM may
  explain the score in plain words, but is not the core logic." Also:
  beat the simple baseline before adding a model.
- **Features available without running anything:**
  - `changed_files`: path, change type, additions and deletions per
    file;
  - the static import `Graph` at the base (D-014): how many test files
    import each changed module;
  - `pr_commits`: position in the PR;
  - `pull_requests`: `author_association`.
- **I have not looked at the features of the 15 failing commits.** Only
  the counts above were read.

**Decision:**
1. **No learned model in this step.** 15 positives can't train or
   validate one, so logistic regression is rejected for now (recorded in
   ALTERNATIVES). Reconsider once ts2 has labels.
2. **A transparent points score, with its weights fixed in this entry
   before any dev measurement,** so nothing is tuned to the 15
   positives. Per commit (head against its base), clamped to 0-100:

   | feature (non-test `.py` = source) | points |
   |---|---|
   | source lines changed (additions + deletions) | 5 x log2(1 + lines), max 40 |
   | source files changed | 5 each, max 20 |
   | test files changed (a new test can fail) | 5 each, max 15 |
   | a changed source file is imported by >= 15% of test files (the S1 hub rule) | 25 |
   | else, by >= 5% of test files | 10 |
   | `conftest.py`, `setup.py`, `setup.cfg`, `pyproject.toml`, `tox.ini`, `pytest.ini`, `requirements*`, or `.github/` changed | 20 |
   | a source file deleted or renamed | 10 |
   | a changed `.py` file the parser can't read | 10 |

   - Docs and other files add nothing.
   - **Bands:** low < 20, medium 20-49, high >= 50.
   - **Output:** the score, the band, and the list of reasons with their
     points. The reasons are what a later LLM step may put into words.
     No LLM is used in this step.
   - **Leakage:** only the diff and the base tree are used. No outcomes,
     durations or test history are used. A "past failure rate of this
     file" feature is rejected for now: it needs strict as-of-time
     handling and has too few events.
   - **PR risk** (for the GitHub App later) is the risk of the latest
     head.
3. **Baselines it must beat on dev:**
   - (a) source lines changed alone;
   - (b) files changed alone;
   - (c) random (exact expectation).
4. **What gets measured (dev only, per repo, commits counted once):**
   - **Ranking:** of the dev failing commits, how many fall in the top
     10%, 25% and 50% of commits by score, for the score and each
     baseline. Report counts, not percentages alone, with exact 95%
     bounds.
   - **Safety gate:** S1, with the full suite forced when the band is
     high. Report the curve of time saved against failures caught for
     gate thresholds 30, 50 and 70, next to S1 alone. 50 is the
     a-priori choice.
   - **Wording rule:** with about 15 positives, the report describes. It
     claims nothing. No "predicts" or "accurate" in the report or the
     README until ts2 scores it.
5. **Freeze before ts2:** after the dev report, `risk.py`'s SHA-256 is
   pinned in a test, the same as S1 (D-015). Any weight change after
   that needs a new DECISIONS entry, and ts2 then scores the frozen
   version once.
6. **If the score doesn't beat baseline (a) on dev:** report that
   plainly. Use the simpler baseline as the risk score, rather than the
   points score.

**Files:**
- `mergeguard/risk.py` (features, score, reasons; pure functions over
  `changed_files` rows and a `Graph`);
- `tests/test_risk.py`;
- a risk section in `evaluate.py`, producing
  `docs/reports/risk-dev-{sympy,rich}.md`;
- DATA.md, HANDOVER, ALTERNATIVES.
- No migration: features are computed on the fly.

**Assumptions:**
- Risk is scored per commit, matching the labels.
- "Test file" uses the same rule as the selectors.
- Config files are matched by name anywhere in the tree.

**Rejected (to ALTERNATIVES):**
- a logistic or tree model now (too few positives);
- an LLM as the scorer (the brief forbids it);
- history-based features now (leakage risk, too few events);
- tuning weights on dev (overfits 15 positives).

**As built (2026-12-21):**
- **Code:**
  - `mergeguard/risk.py`: `score(ctx) -> Risk(score, band, reasons)`,
    `band`, `is_config`, and `gated(threshold)`, which is S1 plus the
    full suite at or above a threshold. The weights are exactly as in
    the table above. Each feature's points are rounded to an integer.
  - **Frozen:** SHA-256 `a6c6746e6143a34015ecc6a56c1b75b0dfa0bbcebebeed56ed2cc05aa92646eb`,
    pinned in `tests/test_risk.py`.
  - `mergeguard/risk_report.py` (a deviation from "a section in
    evaluate.py"): a separate module, so the report can change without
    moving the frozen digest, and with no import cycle. Run it with
    `python -m mergeguard.risk_report --repo R`, which writes
    `docs/reports/risk-dev-{sympy,rich}.md`.
  - **`evaluate.Changed`** gained `additions` and `deletions` (default
    0), loaded from `changed_files`. The selectors ignore them. S1's
    frozen digest is unchanged, because `selector.py` was not touched.
- **Corrections to the plan:**
  - The fan-in uses the commit's own import graph (`Context.imports`,
    the same one S1 uses), not the base's. Both are known at push time.
  - A commit whose source was never scanned gets the reason "imports
    not scanned" with 0 points. S1 already runs the full suite for
    these.
  - No schema change, so DATA.md has no new version.
- **Tests:** 490 pass (66 new).
  - Mutation check: 22 of 23 killed. The one survivor is equivalent:
    counting tied values as "above the cut" gives the same expectation
    algebraically.
  - One test was added after the first pass: only direct importers
    count toward fan-in.

**Dev results (descriptive, not a claim):**

Failing commits among the top-scored labelable dev commits, with the
random expectation in brackets:

| repo (labelable, failing) | top 10% | top 25% | top 50% |
|---|---|---|---|
| sympy (55, 8): risk score | 1 (0.9) | 1 (2.0) | 5.3 (4.1) |
| sympy: (a) source lines | 0 | 1 | 4 |
| rich (133, 7): risk score | 0 (0.7) | 0.6 (1.8) | 2.5 (3.5) |
| rich: (a) source lines | 0 | 0 | 5.9 |

- **The score does not rank failing commits better than random on
  dev.** Neither does baseline (a). The failing commits all sit in the
  middle: 14 of 15 are medium (scores 24-43), and 1 is high (58).
  Rich's 7 failing commits come from only 2 PRs, so they are not 7
  independent cases.
- **The gate adds no recall on dev,** because S1 alone already catches
  8/8 and 7/7. It only costs time:

  | gate | sympy saved | rich saved |
  |---|---|---|
  | S1 alone | 72.3% | 41.5% |
  | gate at 50 | 60.1% | 40.4% |
  | gate at 30 | 26.4% | 32.7% |
  | gate at 70 | 70.3% | 41.5% |

- **Rule 6 applies only in part.** Baseline (a) doesn't beat the score
  consistently either: it is better on rich at 50%, and worse on sympy.
  So neither is a working risk ranker on this data.
- **The weights were not changed after seeing this.** Retuning them on
  15 dev commits is the overfitting D-018 rules out.
- **Decided by the user (2026-12-21): label only, gate off.**
  - The GitHub App (step 6) shows the score, band and reasons as an
    explained label, never as a prediction.
  - Test selection is S1 alone. The score never changes which tests
    run, so `gated()` stays in `risk.py` for the reports only.
  - `risk.py` is unchanged and its digest still holds.
  - The gate is reconsidered only if ts2 shows the score ranking
    failing commits above random, under a new decision entry.


## D-019 (ACCEPTED 2026-12-21; 6a-6e built and live-tested 2026-12-22): Step 6 GitHub App: webhook to check run, S1 selection with a risk label, a CI step that runs full on any doubt
**Context:**
- **What runs:**
  - the selector is S1 (frozen, D-015);
  - the risk score is a label only, with the gate off (D-018);
  - S1 needs, per PR head: the changed files, the test files present,
    and the static import graph.
- **The brief:** webhooks, a background job queue, a check run or PR
  comment. Python, FastAPI, SQLite, a simple job queue, free hosting.
  Target: webhook-to-result latency.
- **Hard rules:**
  - never execute PR code on the server;
  - never skip tests silently;
  - verify webhook signatures;
  - least-privilege permissions;
  - never commit the private key;
  - no paid service without asking.
- **What exists:**
  - `GitHubClient` (GET only, disk cache, token provider injectable);
  - `imports.parse_imports` and `reads_tree` (`ast` only, size-capped);
  - `Graph`, `evaluate.Context` and `classify`, `selector.s1`,
    `risk.score`.
  - The project has no runtime dependencies yet.

**Decision:**
1. **Output is a check run named "MergeGuard",** never a PR comment.
   - Conclusion: always `neutral`. It never blocks a merge.
   - Title, for example: "Run 3 of 40 test files · risk medium (34)",
     or "Run the full suite: hub module changed".
   - Summary: the S1 reason, plus the risk reasons in plain words. No
     LLM.
   - Text: a fenced JSON block for machines:
     `{"version":1,"head_sha":…,"mode":"select"|"full","files":[…],"reason":…,"risk":{…}}`.
2. **Permissions (the minimum):**
   - Pull requests: read. This is needed to receive `pull_request`
     events and list PR files.
   - Contents: read. This covers trees and blobs.
   - Checks: read and write.
   - Metadata: read (mandatory).
   - **Event:** `pull_request` (opened, synchronize, reopened). Nothing
     else.
3. **Webhook receiver** (FastAPI, one endpoint `POST /webhook`):
   - Verify `X-Hub-Signature-256`, HMAC-SHA256 over the raw body,
     compared in constant time, **before parsing JSON**. Reject with 401
     otherwise.
   - Cap the body at 1 MB.
   - Store `X-GitHub-Delivery` (insert-only). A repeat delivery is
     acknowledged and ignored, which stops replays.
   - Enqueue a job `(installation, repo, pr, head_sha, base_sha)` and
     return 202 well within GitHub's 10 s limit. No GitHub calls happen
     in the request.
4. **Job queue:** a SQLite table plus one worker thread in the same
   process, with no Redis or Celery.
   - Jobs go `queued → running → done | failed | superseded`.
   - A newer head for the same PR supersedes older queued jobs.
   - The App has its own database file, `data/app.sqlite`, with its own
     small migrations. It is kept separate from the 1.5 GB research
     database, which the App never reads.
5. **Analysis (the server reads, never runs):**
   - App JWT (RS256), then an installation token, held in memory only.
     The private key is read from a path in `.env`, kept outside the
     repo; `*.pem` is added to `.gitignore`.
   - **PR files** (paginated, never cached: they change per push): path,
     status, additions, deletions.
   - **Head tree** (recursive, one call). Test files are the tree paths
     where `classify` says test.
   - **`.py` blobs:** fetched only when their blob sha isn't cached. The
     cache keeps the **parsed imports and the tree-reader flag, keyed by
     blob sha, never the source**. Blobs are content-addressed, so they
     are never downloaded twice.
   - Then `Context`, `selector.s1()` and `risk.score()`, using the frozen
     code unchanged.
   - **Full suite, with the reason stated, on any doubt:**
     - the PR has 3,000 or more files (the API cap);
     - the tree is truncated;
     - more than 2,000 uncached `.py` blobs (rate budget);
     - any API error or timeout;
     - S1's own fallbacks.
     - A worker crash still posts a "full suite: MergeGuard error" check
       run when it can.
6. **CI step** (`ci/mergeguard_ci.py`, standard library only, copied
   into the user's workflow):
   - Waits up to 3 min for the MergeGuard check run on the head sha. It
     accepts it **only if its `app.id` equals the configured MergeGuard
     App id**, so another App can't spoof a tiny selection.
   - It runs pytest on the listed files only when **all** of these hold:
     - mode is `select`;
     - the JSON parses;
     - the `head_sha` matches;
     - every path exists in the checkout and ends in `.py`;
     - no path starts with `-`.
   - Otherwise it runs the full suite, printing why. Arguments are
     passed as a list, never through a shell.
   - It needs only `checks: read` on the workflow's `GITHUB_TOKEN`.
   - Running PR code here is normal CI. The rule is about the
     MergeGuard server.
7. **Latency:** every job records webhook received → check run posted,
   and the status page reports the median and p95.
8. **Hosting for step 6: local only.** Uvicorn runs on the laptop, and a
   free webhook relay forwards GitHub's deliveries. **The user picks the
   relay before 6e:**
   - smee.io: free, no account;
   - a Cloudflare quick tunnel: free, no account.

   Both are third parties that see the webhook payloads of the demo
   repo only. Signatures are still verified at our end, because the
   secret is never given to the relay. Public free hosting is a step-7
   question.
9. **New dependencies (all free, open source):** `fastapi`, `uvicorn`,
   `pyjwt[crypto]` (RS256 needs `cryptography`; the standard library
   can't sign RSA). Signatures use the standard library's `hmac`.
10. **Build in five one-change steps.** Each stops for review:
    - **6a:** receiver, signature check, delivery dedupe, job table, and
      THREAT.md section 2. Tests use signed fake payloads, with no
      network.
    - **6b:** App auth (JWT → installation token) and a check-run
      POST/PATCH, with a fake HTTP layer in tests.
    - **6c:** the analysis worker: PR files, tree and blobs, then a
      decision, with every fallback tested.
    - **6d:** the check-run publisher, `ci/mergeguard_ci.py` and an
      example workflow.
    - **6e:** a live smoke test on the user's own small demo repo. **The
      user does these steps:**
      - registers the App;
      - downloads the key to outside the repo;
      - creates `.env` (`GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_PATH`,
        `GITHUB_WEBHOOK_SECRET`);
      - creates the demo repo.

      I give the exact settings.

**Assumptions:**
- **Changed files are the PR's files** (the diff against the merge
  base), the same as the replay labels.
- **The demo repo is small** (well under 2,000 `.py` files).
- **One App installation, one repo** at first.

**Rejected (to ALTERNATIVES):**
- **A PR comment:** needs write access to issues or PRs, and is noisy.
- **A personal token instead of an App:** broader access, and the brief
  says App.
- **Polling instead of webhooks:** slower, and costs rate limit.
- **A Redis, Celery or RQ queue:** an extra service for one worker.
- **Downloading a tarball per push:** re-downloads everything, and
  extracting archives is a risk.
- **Storing source blobs:** keeping only the parsed imports holds less
  of other people's code.
- **Running anything on the server,** including collection: forbidden.
- **An LLM explanation now:** optional, later, off by default.

**As built, 6a (2026-12-21):**
- **Code:**
  - `mergeguard/app/webhook.py`: `verify_signature`, `parse_job`,
    `create_app(store_path, secret)` and the uvicorn factory
    `app_from_env`.
    - `app_from_env` reads `GITHUB_WEBHOOK_SECRET` and the optional
      `MERGEGUARD_APP_DB`, and refuses to start without a secret.
    - Endpoints: `POST /webhook` and `GET /healthz`. There are no docs
      or OpenAPI pages.
  - `mergeguard/app/store.py`: its own versioning with `PRAGMA
    user_version`, refusing a store newer than the code.
  - `app/migrations/001_webhook.sql`:
    - `deliveries`, insert-only;
    - `jobs`, with a states CHECK and validated shas.
- **Deviation:** `httpx` was added as a **dev-only** dependency,
  because FastAPI's test client needs it. Starlette prints a
  deprecation warning about it from inside the test client.
- **Other changes:**
  - `.gitignore` now lists `*.pem`;
  - THREAT.md section 2 is written: threats A1-A12, of which A1-A6 are
    built.
- **Tests:** 47 new. Mutation check: 21 of 21 killed, after 5 tests
  were added for gaps the first pass found:
  - a non-ASCII signature header (it would have been a 500, not a 401);
  - each body-size check on its own;
  - a repo name of `..`;
  - `create_app` with an empty secret.
- **Real server check:** uvicorn on localhost with a throwaway secret.
  - signed → 202 queued; the same delivery again → 200 duplicate;
    forged → 401;
  - one delivery and one job were stored.

**As built, 6b (2026-12-21):**
- **`mergeguard/app/github_app.py`:**
  - `app_jwt`: RS256, with iat at now - 60 and exp at now + 540.
  - `load_private_key`: refuses a key that resolves inside the project
    folder, symlinks included, and anything that isn't a PEM private
    key.
  - `credentials_from_env`: reads `GITHUB_APP_ID` and
    `GITHUB_APP_PRIVATE_KEY_PATH`.
  - `InstallationAuth`:
    - **the token is narrowed** to the one repo and to checks: write,
      contents: read and pull_requests: read;
    - it is kept in memory and renewed 5 minutes before it expires;
    - `repr` hides it.
  - `AppClient.create_check_run` / `update_check_run`:
    - only the conclusion `neutral` is allowed;
    - a conclusion is required exactly when the status is completed;
    - output fields are capped at 65,535 characters;
    - the repo must be the token's repo.
  - **The transport** talks only to https://api.github.com, with no
    redirects, no user info in the URL and no custom port.
  - **Retries:** a 401 refreshes the token once, and 5xx is retried
    twice with backoff. The error text never includes the token or the
    key.
- **New dependency:** `pyjwt[crypto]` (pulls in `cryptography`).
- **Tests:** 41 new, all against a fake HTTP layer, with no network and
  no real key; the test key is generated in memory. Mutation check: 26
  of 26 killed, after 3 tests were added:
  - a 401 that persists (otherwise an endless loop);
  - bad check-run ids;
  - output of exactly 65,535 characters.
- **Not yet done:** nothing has talked to the real GitHub. That happens
  in 6e, with the user's registered App.

**As built, 6c (2026-12-21):**
- **`mergeguard/app/analysis.py`:**
  `analyze(github, conn, repo, pr, head_sha) -> Decision(mode select | full | stale, files, reason, risk, test_files, blobs_fetched)`.
  - **Reads:**
    - the PR head, before and after listing its files; if it moved, the
      result is `stale`;
    - the PR files (paged by 100; 3,000 means GitHub's cap was hit, so
      the full suite runs);
    - the recursive head tree;
    - only the `.py` blobs not parsed before.
  - **Blobs are checked against their git sha** before parsing. A
    mismatch runs the full suite, and nothing is cached for it.
    - Symlinks, submodules and files over 1 MB are never downloaded.
      The `.py` ones count as unparseable.
  - **The decision:**
    - the frozen `s1()` picks the selection, and its fallbacks pass
      through with their own reasons;
    - the frozen `risk.score()` is attached as a label.
  - **The full suite runs, with a stated reason,** on:
    - a truncated tree;
    - more than 2,000 first-time blobs;
    - an unknown file status;
    - any GitHub error or malformed answer;
    - any error of our own ("MergeGuard error (Type)").
- **Store version 2 (`002_blob_parse.sql`):** `blob_parse(blob_sha,
  imports JSON or NULL, reads_tree, parsed_at)`. It is insert-only and
  holds **no source**.
- **`AppClient.get(path)`:** only `/repos/...` paths, and no `..`.
- **Not done in 6c:** taking jobs from the queue and publishing. That
  is 6d, so that analysing and posting are reviewed separately.
- **Tests:** 32 new, against a fake GitHub. Mutation check: 21 of 22
  killed, after 5 tests were added:
  - a page of exactly 99 files;
  - a submodule named `*.py`;
  - line counts reaching the risk score;
  - a non-base64 blob label;
  - `get` path guards.

  The one survivor is equivalent: test files must end in `.py`, so
  listing them from `.py` paths or from all blobs gives the same set.

**As built, 6d (2026-12-21):**
- **`mergeguard/app/publish.py`:** title, summary and text, plus one
  ```` ```mergeguard-json ```` block (`version`, `head_sha`, `mode`,
  `files`, `reason`, `risk`).
  - A **stale** head is published as `full` ("superseded by a newer
    push"), so the CI of an old head never waits or skips.
  - A selection too large for GitHub's 65,535 characters becomes
    `full`.
  - The title is capped at 255 characters, and reasons at 500.
  - A `full` result never lists files.
- **`mergeguard/app/worker.py`:**
  - `claim_next` takes the oldest queued job; `requeue_interrupted`
    re-queues only jobs left `running`.
  - `process`:
    1. logs in;
    2. posts an `in_progress` check run;
    3. analyses;
    4. completes the run as `neutral`, or creates a completed one if
       step 2 failed.
  - It records `job_results`, including latency from webhook received
    to result posted.
  - A failed login or a failed publish marks the job `failed`, and the
    CI step's timeout then runs the full suite.
  - `clients_from_env` keeps one client per (installation, repo).
    `Worker` is a thread with stop.
  - Wired into `webhook.create_app(worker=...)` through FastAPI's
    lifespan. `app_from_env` starts it.
- **Store version 3 (`003_job_results.sql`):** insert-only.
- **`ci/mergeguard_ci.py`** (standard library only, copied into the
  user's repo):
  - It waits up to `MERGEGUARD_WAIT` (default 180 s, at most 3,600),
    polling every 10 s.
  - It accepts only a **completed** run from the **configured App id**
    (the latest one).
  - **Runs the selected files only if all of these hold:**
    - version 1, and the head sha matches;
    - mode is `select`;
    - the list holds non-empty strings;
    - each path ends in `.py`, doesn't start with `-`, resolves inside
      the checkout (symlinks followed) and exists.
  - Otherwise it runs the full suite and prints why. Missing or bad
    settings and network errors also run the full suite.
  - The pytest command is a list, never a shell string, and the token
    goes only to https://api.github.com.
  - It returns pytest's exit code.
- **`ci/example-workflow.yml`:**
  - `pull_request`, with permissions `contents: read` and
    `checks: read`;
  - the pinned checkout and setup-python actions (the same pins as the
    replay workflow), with `persist-credentials: false`.
- **Tests:** 57 new, including an **end-to-end test**:
  - a signed webhook goes through the real receiver, queue, worker
    thread, analysis, check run and CI decision, with only GitHub faked;
  - result: "Run 1 of 8 test files", and CI runs `tests/test_core.py`.
- **Mutation check:** 38 of 38 killed, after 6 tests were added or
  tightened:
  - a full result listing files;
  - re-queuing only `running` jobs;
  - the fallback run carrying the output;
  - the exact wait cut-off;
  - the stated reason for each bad setting;
  - a whitespace-only token.
- **Not yet done (at 6d):** the real GitHub. 6e needs the user's
  registered App, key, `.env`, relay and demo repo.

**As built, 6e (live test, 2026-12-22):**
- **Setup:** the user registered App `mergeguard-dev-sahil` (id 6338483)
  with checks write, contents read, pull requests read and metadata read,
  and the `pull_request` event only, installable on this account only. It
  is installed on the public repo `sahilsamant01/mergeguard-demo` alone.
  - The key is at `~/.mergeguard/mergeguard.pem` (mode 600), outside the
    project; `.env` holds the secret, App id and key path.
  - The relay is smee.io via `npx smee-client`; the server is uvicorn on
    127.0.0.1:8000.
  - Steps are in `docs/SETUP_APP.md`. A check script (GET /app with the
    App JWT, printing no secret) confirmed the key, id and permissions
    before any PR.
- **Results, all on real GitHub:**

  | PR | change | check run | CI ran | decision |
  |---|---|---|---|---|
  | 1 | `calc/text.py` + its test | Run 1 of 8 test files · risk medium (28) | `tests/test_text.py`, 1 passed | 13 s |
  | 2 | `calc/__init__.py` | full suite: hub module changed · medium (35) | 9 passed | 6 s |
  | 3 | `pyproject.toml` | full suite: unmapped file (config) · medium (20) | 9 passed | 7 s |
  | 4 | `README.md` only | full suite: empty selection · low (0) | 9 passed | 7 s |
  | 5 | `calc/text.py`, server off | none | full suite after 184 s: "no MergeGuard result in time", 9 passed | n/a |

  Decision time is webhook received to result published, from
  `job_results.latency_s`.
- **Observed:**
  - every webhook passed the signature check; the 4 `check_suite
    requested` deliveries GitHub sends to any App with checks permission
    were recorded and ignored;
  - the CI reason text repeats itself ("running the full suite:
    MergeGuard chose the full suite: ..."): cosmetic, to tidy later;
  - smee does not retry: a webhook sent while the server is down is lost
    (GitHub shows it as failed and can redeliver it by hand). CI still
    runs the full suite, so this costs time, never safety.
- **Setup lesson:** the first `.env` kept the `<...>` placeholder as the
  secret; the shell refused to load it and the check script caught it
  before any webhook. A secret GitHub has saved cannot be read back, so
  the fix was a new secret in both places.


## D-020 (ACCEPTED 2026-12-22; 7a-7e built): Step 7 demo and README: tidy CI text, a stored-results curve, an honest README, screenshots, a history audit before going public
**Context:**
- The brief's step 7: "Install on my own test repo, record a demo,
  publish the replay results." The install is done (D-019, 6e).
- The targets ask for a curve of time saved against recall, the fallback
  rate and the latency. The README has the held-out table only.

**Decision, five parts, one change each:**
- **7a:** the CI step states MergeGuard's reason once. Today it prints
  "running the full suite: MergeGuard chose the full suite: hub module
  changed"; it becomes "running the full suite: hub module changed
  (MergeGuard's choice)". The suffix keeps MergeGuard's own reasons apart
  from the CI step's fallbacks ("no MergeGuard result in time").
- **7b:** a standard-library SVG curve of time saved against failing
  commits caught, from the stored dev and held-out results only (nothing
  re-scored; D-016 spent the held-out set). Dev and held-out are
  separate panels; S1's dev point is marked as tuned on dev; counts are
  labelled "4 of 4", not "100%".
- **7c:** README rewrite: the claim exactly as the data supports it
  (n = 4, recall shown above about 47%, not 99%), the curve, fallback
  rate, live latency, how it works, the safety design, limitations, how
  to run it.
- **7d:** screenshots of the public demo PRs in `docs/demo/`, plus a
  60-second script for an optional screen recording by the user.
- **7e:** audit the whole git history for tokens, keys, `.env`, `data/`,
  SQLite and large files; add a license; then the user decides on a
  public repo.

**Rejected:**
- **24/7 free hosting:** it puts the App key on a third-party host;
  Fly.io needs a card; Render's free tier sleeps, so the first webhook
  after a pause hits the 3-minute fallback anyway.
- **Groq explanations of the risk:** the risk score ranks at chance
  (D-018); fluent prose around it would make an uninformative signal look
  convincing.
- **matplotlib for the curve:** a new dependency for one figure; an SVG
  written by hand diffs cleanly and needs nothing.

**What could go wrong:** over-claiming with n = 4; a secret in an old
commit that the current tree does not show; a curve that mixes dev and
held-out points.

**As built, 7a:** the CI reason now reads "running the full suite: hub
module changed (MergeGuard's choice)"; 4 of 4 mutants killed; pushed to
the demo repo's `main` (f989d62 there).

**As built, 7b:** `mergeguard/curve.py` writes
`docs/reports/curve-{sympy,rich}.svg` from the stored `heldout_runs` rows
(opened read-only). Palette: the reference categorical slots 1-3 (S1
blue, imports orange, path aqua), validated all-pairs for scatter; the
random line and full suite in neutral grey. 26 tests; 20 of 20 mutants
killed after adding tick and prefix tests and removing a dedupe the data
can never trigger.
- **What the curve shows, for the README (7c):**
  - **sympy:** S1 (66.9% saved, 4 of 4) sits far above the random line;
    the path rule C saves more (70-79%) but catches 2 of 4.
  - **rich:** the path rule C at L1 catches 7 of 7 on dev and 4 of 4 on
    held-out while saving more than S1 (59.6% vs 41.5% dev, 32.0% vs
    24.4% held-out). S1 was chosen on sympy, where C misses; on rich, S1
    is not the best rule. The README must say so.

**As built, 7c:** README rewritten (147 lines): the held-out table with
the fallback rate and the 47% bound, the sympy curve, what the result
does and does not show, rich losing to the path rule, test time against
CI time (about 40% of a sympy job), the live demo table, how it works
(a mermaid diagram), the safety design, how it was measured, the
limitations and how to run it. Every number was re-read from the stored
results or the reports, and every claim about S1, the failure label and
the fallbacks was checked against the code; four wording errors were
fixed that way. Every local link resolves. Not yet seen rendered on
GitHub (mermaid and the SVG): that check comes with 7e.

**As built, 7d:** `docs/demo/README.md` with two screenshots taken in the
built-in browser, signed out (PR 1's check run selecting 1 of 8 files;
PR 2's check run choosing the full suite), the unedited CI log lines of
PRs 1-5 from `gh run view --log`, and a 60-second recording script. The
main README links the page and shows PR 1's check run.
- **Changed from the plan:** no CI-log screenshots, because GitHub shows
  workflow logs only to signed-in users; the log lines are kept as text
  instead, which is also what a visitor could not otherwise see.
- **Correction:** re-running PR 2's workflow did not pick up the 7a
  wording, because a re-run reuses the original merge commit. The demo
  page says PRs 2-4 predate 7a and shows the new wording.

**7e audit (2026-12-22), all 27 commits, before any push:**
- **No secret anywhere in the history:** no `.env`, key, `.pem`, SQLite or
  `data/` file was ever committed (only `data/.gitkeep`). No token or key
  pattern (GitHub `ghp_`/`github_pat_`/`ghs_`..., Groq `gsk_`, AWS, Slack,
  `sk-`, PEM private-key headers) in any blob of any commit; the scan was
  checked against a planted token. The only 64-hex strings are the two
  frozen-code digests (S1 and the risk score). No smee channel URL.
- **No local paths** with the username; the two `user@...` strings are test
  URLs for the userinfo checks.
- **Size:** the largest blob is `docs/DECISIONS.md` at 111 KB.
- **Personal data, for the user to decide:** every commit's author and
  committer email is the user's personal Gmail address, and the 7 commits on
  the already-public demo repo carry it too. Rewriting the main repo's
  history would change the commit hashes the held-out reports cite
  (`4aede45...`, `9635091...`) as provenance.
- **No LICENSE yet.**
- **User's decisions:** keep the history as it is (the email is already
  public on the demo repo; the held-out provenance hashes stay valid);
  new commits in this repo use the GitHub noreply address; MIT license;
  publish as the public repo `sahilsamant01/mergeguard`.

**After 7e (2026-12-23), an interview-readiness review:**
- **Verified:** the held-out split is by time (newest 30% of PRs by
  creation date; every held-out PR is newer than every dev PR); a
  selector sees only the commit's changed files, test files and import
  map, never outcomes, durations or other commits.
- **New finding, now in the README:** on held-out, S1 does no better than
  D1 alone (sympy 68.1% saved for D1 against 66.9% for S1, both 4 of 4);
  the tree readers and hub fallback cost 1.2 points and caught nothing
  extra there.
- **Added:** a held-out baseline table in the README; fork PRs (A19,
  designed for, not tested live) and a PR editing its own CI (A20, not
  preventable by MergeGuard) in THREAT.md and the README's limitations.

## D-021 (ACCEPTED 2026-12-26; built): Save each parsed file in its own short write

- **Problem:** the analysis held SQLite's write lock while it downloaded
  files, so a webhook arriving during a slow first scan got a 500 and was
  lost ([bug 003](bugs/003-webhook-lost-during-first-scan.md)). Safe, since
  CI falls back to the full suite, but wrong.
- **Decision:** no transaction around the scan; every cache row is written
  on its own. Rows are independent and keyed by content hash, so a partial
  scan is a valid cache.
- **Rejected:**
  - a longer busy timeout: it only hides the lock, and GitHub gives up
    after 10 s;
  - WAL mode: it still allows only one writer;
  - collecting rows and writing them at the end: a crash would lose the
    whole scan.
- **Unchanged:** the selector and every measured result.
- **Tests:** 2 new, 698 in all.
- **Also:** ARCHITECTURE, FLOW, FAILURE, ROLLBACK and TESTING are written;
  they had been empty since the scaffold, which the 7e audit missed.

## D-022 (ACCEPTED 2026-12-26; built): A public results site on GitHub Pages

- **Why:** a link anyone can open in seconds; the App itself needs an
  install and a running server.
- **What:** one static page (HTML, CSS and JavaScript, no framework) in
  `site/`: the headline with its limit, how it works, a PR explorer, the
  results including where S1 loses, how to use it on your own repo, and a
  download link. Hosting is free for a public repo.
- **Steps:** (1) data export, (2) the page, (3) the user reviews it
  locally, (4) publish after the user's OK. A page that analyses any PR
  link in the browser may come later, as its own decision.

**Step 1, the data export (`python -m mergeguard.site_export`):**
- Opens the research database read-only and writes JSON to `site/data/`.
- **Held-out appears as totals only,** copied from the stored D-016 run.
  That run kept no per-PR selections. Showing them would mean loading
  held-out again, which the code refuses, and that guard is kept.
- **The PR explorer therefore shows dev PRs,** labelled as the set S1 was
  tuned on. Dev may be recomputed freely; the export stops if its totals
  differ from the stored dev totals.
- **Exported per dev commit:** PR numbers, commit, changed files, what S1
  picked and why, test time, PR-caused failures and whether they were
  caught. No author names or emails, no source code, no logs.
- **Paths and test names come from PR code,** so they are untrusted text:
  the page must insert them as text, never as HTML.
- **Rejected:** publishing the 1.6 GB database (far more than the page
  needs); a server with an API (cost and upkeep).
- **As built, step 1 (2026-12-26):** `site/data/sympy.json` (173 KB, 367
  dev commits) and `rich.json` (46 KB, 133). Dev and held-out totals match
  the published reports. No emails in either file. 21 new tests, 719 in
  all; 16 mutants tried, all killed after 4 tests were added.
- **As built, step 2 (2026-12-26):** `site/index.html`, `style.css` and
  `app.js`: no framework, no outside requests, a strict content security
  policy, light and dark modes. Data reaches the page as text only. 8
  tests check that the page's numbers and claims match the data and that
  its links exist; 727 tests in all. Checked locally at desktop and phone
  sizes: every one of the 500 commits opens.
- **Published (2026-12-26, with the user's OK):**
  `.github/workflows/pages.yml` deploys `site/` from `main` only, with
  actions pinned to commit SHAs and no secrets.
- **Split into pages (2026-12-26, asked for by the user):** Home, How it
  works, Explore PRs, Results and Use it are now separate HTML files that
  share one stylesheet and script. The header is repeated in each file
  rather than built by a tool; a test checks that all five match. 737 tests.

## D-023 (ACCEPTED 2026-12-26; built): redesign the website

- **Why:** the site worked but looked basic. The user supplied the colours
  and the design brief, and approved an audit of the 10 biggest problems.
- **Kept:** plain HTML, CSS and JavaScript, no build step, no requests to
  other sites, and all the text except "blue", which became "teal".
- **Fonts and icons are stored in `site/`** (Inter, JetBrains Mono,
  Lucide; licences in `site/LICENSES.txt`). Rejected: Google Fonts, which
  would send each visitor's address to another company.
- **The home page example is a MergeGuard check, not a PR comment,**
  because a check is what the App posts. It is labelled "Example", was
  built from the replay of sympy #29323, and a test compares it with the
  stored record.
- **One chart** shows time saved against failures caught for each method,
  with the same scales for both projects. The tables hold every value.
- **Light only.** Dark mode was dropped because the approved palette is
  light.
- **Contrast:** a test checks WCAG AA (4.5) for the text colours. Amber and
  green text are not used on the soft teal: they reach only 4.46 and 4.45.
- **Checked locally:** Lighthouse 13.9.1 gave 100 for performance,
  accessibility, best practices and SEO on all five pages, phone and
  desktop. No sideways scrolling from 320 to 1920 px. All 500 commits open.
  744 tests in all.
