# Handover

## Last session: 2026-12-20
**Done:**
- Scaffolded the repo (commit f503483).
- Ran the week 1 data-feasibility probe. Results are in
  docs/features/01-data-feasibility.md, with decision D-001 (proposed) in
  DECISIONS.md.

**Key findings:**
- CI logs need a token, expire after 90 days and are censored by lint
  (0 of 16 failing runs failed at pytest).
- Re-execution at PR commits is the recommended data source.
- Biggest risk: too few real PR-induced test failures (about 300 needed
  for a defensible 99% recall bound).

**State:**
- No collection code exists.
- Probe responses are cached in data/raw/probe/ (gitignored).
- The unauthenticated API budget was nearly used up during the probe.

**Decided:**
- D-001 is accepted with option D: re-run tests on GitHub-hosted runners
  in the user's fork.
- Options A, B and C are logged in ALTERNATIVES.md.

**Pilot plan drafted:** docs/features/02-pilot-collector-plan.md covers
rich, about 50 PRs, 8 one-change steps, the security controls and the
draft schema.

**Setup done (verified 2026-12-20):**
- `gh` is logged in as sahilsamant01.
- The fork sahilsamant01/rich exists and is public.
- Actions is enabled on the fork.
- The default workflow token is read-only.
- The fork has 0 secrets and 0 environments.

**Pilot step 1 DONE (schema):**
- D-002 is accepted.
- docs/DATA.md documents schema v1.
- Code is in `mergeguard/schema.sql` (STRICT tables, two label views)
  and `mergeguard/db.py` (`init_db`, version check, CLI).
- 14 tests in `tests/test_db.py` pass. A mutation check confirmed that
  the view rule and the foreign-key test both catch deliberate bugs.
- `data/mergeguard.sqlite` is created and gitignored.
- The project runs with uv (`uv run pytest`), using Python 3.13.13 in
  .venv.
- Changes from the plan 02 draft:
  - dropped `role` from test_runs;
  - failing tests that are absent at base now count as PR-induced.

Step 1 was committed in e73e25d.

**Pilot step 2 DONE (cached GitHub client):**
- D-003 is accepted.
- Code is in `mergeguard/github_client.py`:
  - GET only, and only to api.github.com;
  - 200 and 404 responses cached atomically under
    `data/raw/github/<sha256>.json`;
  - token from `gh auth token`, memory only;
  - waits for rate-limit reset below 100 remaining, honours Retry-After,
    retries 5xx, refreshes the token once on 401;
  - follows redirects itself, and only within api.github.com.
- 18 tests in `tests/test_github_client.py`; 32 pass in total.
  A 4-mutation check confirmed the tests catch each deliberate bug.
- The live smoke test passed:
  - second call served from cache in 1 ms;
  - a real 301 (willmcgugan/rich) was not auto-followed by urllib;
  - the token is in no cache file.
- Facts learned: rich's default branch is `main`, and its repository ID
  is 220809393.

Step 2 was committed in cbe08a4.

**Pilot step 3 DONE (PR lister, 100 PRs approved):**
- D-004 is accepted.
- Code is in `mergeguard/pr_lister.py`:
  - PRs targeting `main` or `master`;
  - base = first commit's parent, moved by merge-from-main commits, then
    GitHub's `merge_base_commit`;
  - `committed_at` = committer date capped at the PR's `closed_at`;
  - PRs that hit API caps are skipped whole;
  - one transaction per PR.
- 13 tests; 45 pass in total. A 4-mutation check caught every bug. (The
  first try of mutation 3 was a bad mutation that tried to build a
  billion fake files; it was redone by editing the function source.)
- Real run on Textualize/rich:
  - 100 PRs seen, 98 kept (16 merged, 82 not), 2 skipped for having 300+
    files;
  - 228 PR commits (median 1 per PR, max 25), 802 changed-file rows;
  - **only 21 distinct base commits**;
  - 63 PRs touch tests/, 70 touch rich/;
  - commits run from 2026-02-08 to 2026-11-07;
  - 243 network calls; a second run made 0.

Step 3 was committed in 4cde8e7.

**Pilot step 4 DONE (replay workflow):**
- THREAT.md section 1 is written.
- D-005 is accepted: JSONL from our own plugin instead of JUnit XML.
- Files in `replay/`:
  - `mergeguard-replay.yml`;
  - `run_commit.sh` (installs with uv or Poetry depending on the commit's
    lockfile, then pytest with a rerun of failures);
  - `mergeguard_report.py`.
- Tests:
  - 4 plugin tests using pytester;
  - 7 script-validation tests, including injection attempts;
  - 56 passing in total;
  - both plugin mutations were caught.
- **Fork changes (made with gh, as the user approved):**
  - disabled rich's 5 active workflows in sahilsamant01/rich;
  - pushed fork commit 4df5b6d, which adds
    `.github/workflows/mergeguard-replay.yml` and `.mergeguard/`;
  - the push triggered 0 runs.
- **Trial:** run 50636469655 (2 commits), both successful in about 25
  seconds per job. Artifacts are in `data/raw/replay/trial-50636469655/`.
  - **Poetry-era commit** 1568912d (PR #3972): Poetry 2.5.3, pytest 7.4.4,
    939 passed and 25 skipped. The plugin's counts match pytest's summary
    exactly.
  - **uv-era commit** 364ce24a (PR #4253): uv 0.14.0, pytest 9.2.0,
    956 passed and 25 skipped. Exact match again.
  - Python 3.12.16 on ubuntu24. 955 tests are shared between the two
    commits.

**Findings to act on:**
- **rich's suite is very fast:** about 6–8 seconds of pytest time, about
  10 seconds wall time. That's fine for measuring failure rates and the
  pipeline, but "% of test time saved" on a 10-second suite won't
  impress. The headline result needs a slower suite (pydantic, then
  pandas-sized), which was already in the week 1 recommendation.
- **Node IDs are relative to `tests/`** (rich has `tests/pytest.ini`).
  Mapping them back to repo paths is needed before any "tests near
  changed files" selector. Plan it in step 7.

**Not verified live yet:**
- the rerun path (neither trial commit had failures);
- the `install_error` path;
- the fallback fetch through `refs/pull/N/head`.

The first step-5 batch should include known-failing or unmerged commits.

Step 4 was committed in 868c31e.

**Step 5 is split** (approved): 5a is schema v2 plus the migration
mechanism; 5b is the dispatcher.

**Corrected run count:** **194 unique commits**, not 249.
- 177 distinct head SHAs, because 30 commits appear in several PRs.
- 21 bases, 4 of which are also heads.
- 192 remain after the 2 trial commits.

**Pilot step 5a DONE:**
- D-006 is accepted.
- `db.py` now applies numbered migrations from `mergeguard/migrations/`:
  - it validates the files first (no gaps, no `BEGIN`/`COMMIT` inside);
  - it wraps each file with its version bump in one transaction;
  - it refuses a database newer than the code.
- `002_replay_dispatches.sql` adds the ledger. CHECK constraints cover:
  - the SHA format;
  - a run ID being present exactly when the state is `dispatched`;
  - one row per commit.
- A design change made while writing it: the runner bumps the version
  itself, so a migration file can't forget to.
- 18 new tests; 74 pass in total. A 4-mutation check caught every bug.
- **Real database migrated to v2.**
  - Backup: `data/raw/backup/mergeguard-v1-2026-12-20.sqlite`
    (integrity ok).
  - Row counts are identical before and after (98 PRs, 228 commits, 802
    files).
  - `integrity_check` ok, 0 foreign-key violations.

**Not committed yet:** 5a.

**Waiting on the user:**
1. Approve committing 5a.
2. Answer the open quizzes.
3. Write docs/LEARNING.md.

**Next step:** 5b, the dispatcher (plan already approved).
- Claim, then POST, then record the run ID.
- `pending` rows are never resent automatically.
- The POST may only reach the fork's dispatch endpoint.
- Record the 2 trial commits as dispatched in run 50636469655.
- The first batch is a hand-picked 10: unmerged heads, their bases, and
  an intermediate commit.
- Artifacts expire 7 days after each run, so harvest promptly (step 6).
