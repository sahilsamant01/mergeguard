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

## Session 2026-12-20 (cont.): pilot step 5b
**Built (uncommitted):**
- `mergeguard/dispatcher.py`:
  - claims, then POSTs, then records;
  - `pending` blocks further sends;
  - the POST is locked to the one fork URL;
  - includes a smoke batch and a `record` command.
- `tests/test_dispatcher.py`: 16 tests (90 in total pass). A 5-mutation
  check caught every bug.
- `NoRedirectHandler` is now public in `github_client.py`.

**Live:**
- The trial is recorded in the ledger as run 50636469655, after checking
  GitHub.
- The smoke batch of 10 went out as run 50637664750, and GitHub returned
  the run ID directly.
- Artifacts are in `data/raw/replay/run-50637664750/` (they expire on
  GitHub on 2026-12-27).

**Result:** 1 commit ok (uv, 981 tests); **9 `install_error`**.
- See docs/bugs/001-stale-poetry-lock.md.
- Root cause: Poetry 2.5.3 refuses stale locks that rich's Poetry 1.3.1
  CI tolerated.
- This affects about 60 of 194 commits.

**DO NOT send more batches** until the D-007 fix (Poetry 1.8.5, plus a
re-run mechanism in the ledger) is approved and verified.

**Paths now verified live:** `install_error` and dispatch with a returned
run ID. **Still unverified:** the rerun of failed tests and the
PR-ref fetch fallback.

## Session 2026-12-20 (cont.): D-007 built, but its verification failed
**Built (uncommitted, 104 tests pass, a 6-mutation check caught every
bug):**
- Poetry 1.8.5, plus the `lock_stale` and `setup_sha` meta fields.
- Migration 003: the ledger is keyed (repo, sha, setup), with a
  `setup_mismatch` state.
- The dispatcher:
  - setups are listed in `SETUPS`;
  - batches go to the tag ref;
  - each run's fork commit is checked;
  - new options `--from-setup` and `require_clean_ledger`.
- `GitHubClient.get(cache_missing=False)`.

**Real database is at v3.** Backup:
`data/raw/backup/mergeguard-v2-2026-12-20.sqlite`.

**Fork:** setup s2 is commit `473e23c` with tag `mergeguard-s2`. The push
started no runs.

**Verification run 50640318007:**
- The setup check worked live.
- 3 known commits gave identical results.
- **The same 9 still failed:** Poetry 1.8.x errors too. Only versions up
  to 1.7.1 warn (checked in Poetry's source).

**Waiting on the user:** approve the D-007 amendment, which is setup s3
with Poetry 1.3.1 (fallback 1.7.1). **Send no other batches.**

## Session 2026-12-20 (end): bug 001 FIXED with setup s3
- **Setup s3:**
  - Poetry 1.3.1, fork commit `a9ff4ad`, tag `mergeguard-s3`;
  - this is in `dispatcher.SETUPS`; the D-007 amendment is accepted.
- **Verification run 50641020344:**
  - all 12 commits ran; all 9 earlier failures install (lock_stale=true);
  - the 3 known commits are identical across s1, s2 and s3.
- **First PR-induced failure:**
  - PR #4146 (unmerged): 8 cases of `test_split_cells_mixed` fail at the
    head and on the rerun, and pass at base 46cebbb0;
  - this verifies the rerun path live.
- **Ledger:** s1=12, s2=12, s3=12, all dispatched. 182 commits are still
  needed under s3.
- **Artifacts:** downloaded to `data/raw/replay/run-*`. GitHub deletes
  them 7 days after each run.

**Still unverified live:** the PR-ref fetch fallback.

**Open question for step 8 (labelling):** count failures per test node ID
or per test function? The 8 parametrised cases above come from one
function, which changes recall.

**Not committed:** 5b, D-007 and the docs.

**Next:**
1. Commit.
2. Send the remaining 182 commits under s3 in batches of 50.
   Needs the user's go-ahead.
3. Step 6: the harvester. It must check `setup_sha`, extract zips safely
   (T7) and run within 7 days.

## Session 2026-12-20 (cont.): pilot step 6 DONE (uncommitted)
**Batches:** the 182 remaining commits were sent under s3 as runs
50642404412, 50642407360, 50642410352 and 50642413550, each checked
against the setup. The ledger is s3/dispatched=194, with 0 still needed.

**Harvester (`mergeguard/harvester.py`, D-008 accepted):**
- 136 tests pass in total.
- A 13-mutation check caught 12. The 13th, byte counting, is equivalent:
  `zipfile` already stops at the header size.

**Live harvest of 5 runs:**
- 194 expected, 194 downloaded and extracted. 0 missing, expired,
  quarantined or unexpected. It took 5 minutes.
- A second run downloaded nothing.
- Every entry is a regular file. The largest zip is 17.7 KB.
- No sidecar holds a signed URL.

**First look at the results (not labelled yet, that's step 8):**
- 193 ok, 1 `install_error`.
  - The error is PR #4251, commit 2/5 (merged PR): it bumps the version to
    15.1.0 without updating `uv.lock`, so `uv sync --locked` refuses.
  - It's a genuinely broken intermediate commit. We keep it as
    `install_error`; no workaround.
- `lock_stale` = 60, exactly the earlier estimate.
- 11 commits in 5 PRs (#4001, #4076, #4133, #4142, #4146) have tests that
  failed and failed again on the rerun. No flaky failures were seen.
- **Whether these failures are PR-induced** (they pass at the base) is
  step 8's job.

**Next:** step 7, the parser. It validates `meta.json` and the JSONL
against a strict schema (`setup_sha` must be the current setup's), then
loads `test_runs` and `test_results`. Plan it and get approval first.

## Session 2026-12-20 (cont.): pilot step 7 DONE (uncommitted)
**Parser:**
- `mergeguard/parser.py` (D-009 accepted) and migration 004 (schema v4:
  provenance columns on `test_runs`).
- 200 tests pass. A 16-mutation check caught 15; the 16th (NaN in the
  JSON reader) is equivalent, because `math.isfinite` catches NaN too.

**Live:**
- Backup: `data/raw/backup/mergeguard-v3-2026-12-20.sqlite`.
- 194 commits loaded, with 0 rejected, 0 harness failures and 0 not
  harvested. A second run skipped all 194.
- 188,071 result rows, equal to the raw line count. Integrity ok, 0
  foreign-key violations.

**Preview of the existing `pr_induced_failure` view** (the real labelling
and report are step 8):
- 27 failing test cases across 11 head commits in 5 PRs.
- That is 16 distinct (PR, test) pairs: #4001 = 1, #4076 = 4, #4133 = 2,
  #4142 = 1, #4146 = 8.
- All 27 pass at their base. 0 flaky observations.
- PR #4076 was merged, but 6 of its intermediate commits fail.

**Reality check:** this is about 16–27 failures depending on the counting
unit. A defensible 99% recall claim needs about 300. rich alone can't
supply that, so the pilot report must say so.

**Next:** step 8, the labeller and pilot report.
- Decide the counting unit: test case, test function, or (PR, test).
- Decide how intermediate commits count.
- Plan it first.

## Session 2026-12-20 (cont.): pilot step 8 DONE (uncommitted)
**Built (D-010 accepted, with corrections):**
- `mergeguard/labeller.py` and migration 005 (`eval_split`, frozen by
  triggers).
- 223 tests pass in total.
- A 14-mutation check caught all 14. My first version of one mutation
  was rigged; it was replaced by an honest one and a new test.

**Report:** `docs/reports/pilot-rich.md`, generated from the database.

**Headline numbers:**
- 98 PRs split 68 dev / 30 held-out; 227 of 228 PR commits labelable.
- Failing commits: 7 dev / 4 held-out / 11 in all.
- Failing PRs: 2 dev / 3 held-out.
- Failing cases: 15 dev / 12 held-out.
- 25 regressions, 2 new tests, 0 flaky observations.
- Yield: 4.8% of commits, 5.1% of PRs.
- Best possible held-out lower bound on recall is 25% (commits). A 99%
  claim needs about 20,600 commits like rich's, about 212 runner-hours.
- Dev only: 14 of 15 failing cases are in a file the commit changed.
- rich's suite takes about 7 s per commit, so nothing to save on time.

**Corrections to the plan (in D-010):**
- The held-out set *does* contain failures; I had wrongly said 0.
- **Held-out contamination:** I saw those failures in steps 6–7 before
  freezing. From now on, selector design may use only dev data.
- The projection must divide by the held-out fraction.

**The pilot's conclusion:**
- The pipeline works end to end.
- rich can't support the claim, because it has too few failures and too
  fast a suite.

**Next (needs a decision):** pick the headline repo, which needs a slow
suite and a high failure rate per PR.
- Freeze its split before looking at any failure.
- Then build step 3 (baselines) on dev.
