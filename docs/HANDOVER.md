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

## Session 2026-12-20 (cont.): D-011 built and committed; sympy listing in progress
**Commit status:** every step above is committed, even where an entry
says "uncommitted": 5a `19bc790`, 5b + D-007 `0b19fee`, step 6
`5bcab7b`, step 7 `d168a32`, step 8 `b120834`, D-011 `3eead21`.

**Built in D-011 (commit 3eead21; details in DECISIONS.md "As built"):**
- `mergeguard/repos.py`: one `Repo` per upstream (fork, Python, rootdir,
  rootdir marker, setups, `split_before_replay`).
  - rich's values are unchanged, and a test pins them, including all
    three setup commits.
  - Dispatcher, harvester, parser and labeller take `--repo`.
  - Dispatch and artifact URLs are allowlisted for known forks only.
- **The report plugin is xdist-safe:** only the controller records.
  - The "bug" was overstated: tests passed before the fix, because the
    controller's write came last.
  - The fix works by construction. A new test checks the cause, and
    every plugin test also runs as a real `pytest -n 2`.
- **Dispatcher:** `require_frozen_split` refuses `plan`/`send` for sympy
  until every listed PR is in `eval_split`. Smoke picks come from dev PRs
  only.
- **Migration 006 (schema v6):** rebuilds `test_runs` to allow installer
  `pip`.
  - The runner gained a rebuild mode: foreign keys off, then
    `foreign_key_check` must be empty before the commit.
  - A deferred-FK attempt failed first.
  - Backup: `data/raw/backup/mergeguard-v5-2026-12-20.sqlite`.
  - A copy of the real database was migrated first. 205 runs, 188,071
    results and 27 labels came out identical.
- **`run_commit.sh`** reads validated per-repo settings. rich's defaults
  are unchanged.
- **sympy workflow and constraints:** `replay/sympy/` (25 pins, Python
  3.14, `-n auto --timeout 60`, 3,600 s suite limit, 90-minute job).
- **PR lister:** a `--created-from/--created-to` window, which stops
  paging at the first older PR.
- **Labeller:** `--freeze-only`, and changed-file matching when the
  rootdir is the repo root.
- **Tests:** 264 pass. An 18-mutation check caught 18. The first pass
  missed 3, each a real gap, now covered.
- **Fork:** sympy setup s1 is deployed to `sahilsamant01/sympy` at
  `2f49353` (tag `mergeguard-s1`). sympy's own workflows were removed in
  that commit.

**sympy status (checked read-only in the database, 2026-12-20T17:02Z):**

| Step | Status |
|---|---|
| Fork and setup s1 deployed | Done (`2f49353`) |
| PR listing, closed PRs targeting `master`, created 2026-01-01 to 2026-10-31 | **IN PROGRESS** (see below) |
| Frozen split (`--freeze-only`) | Not done: 0 sympy rows in `eval_split` |
| 12-commit smoke run | Not done: 0 sympy dispatches |
| Full replay | Not done; needs a separate approval with the smoke run's measured cost |

**About the listing:**
- It is running as
  `uv run python -m mergeguard.pr_lister --repo sympy/sympy --created-from 2026-01-01 --created-to 2026-10-31`.
  It was started from another session at about 16:11Z, and its log goes
  to that session's scratchpad.
- So far it has stored 915 PRs, 3,426 PR-commit rows (3,200 distinct
  commits, 293 distinct bases) and 15,563 changed-file rows.
- It pages newest first and has reached PRs created on 2026-02-25. Search
  counted 1,148 PRs in the window, so it isn't finished.
- **Don't freeze the split until the listing has finished.**
  `freeze_split` assigns every PR in the database once. PRs listed later
  would be missing from the split, and `compute` and
  `require_frozen_split` would refuse them.
- Results of a sympy test run haven't been looked at, because none
  exist, so the D-010 contamination rule still holds for sympy.

**Docs:**
- `docs/EXPLAINER.md` (not committed yet) teaches the whole project for
  interviews.
- Its section 10 lists 13 places where the docs are unclear or
  inconsistent. Examples: THREAT.md is still marked DRAFT, DATA.md's
  title says v2, D-001/D-005 have no forward pointers, and the
  slow-tests filter for sympy isn't recorded.

**Waiting on the user:**
1. Let the sympy listing finish, and check its summary output (PRs seen,
   kept, skipped by reason, network calls).
2. Write docs/LEARNING.md, which is still empty.

**Next:**
1. When the listing has finished, run
   `python -m mergeguard.labeller --repo sympy/sympy --freeze-only` and
   record the dev and held-out counts and `frozen_at` here.
2. Run `dispatcher plan --repo sympy/sympy --smoke 12`, then `send` after
   approval.
3. Harvest, parse and measure install success, suite time, the xdist
   rerun path and duration spread. Report the projected runner-hours.

## Session 2026-12-20 (cont.): D-011 built; sympy listed, split frozen, smoke run done (uncommitted after 3eead21)
**Listing (window 2026-01-01 to 2026-10-31):**
- 1,151 PRs kept (468 merged), 4,385 PR commits, 366 distinct bases.
- Skipped: 465 after the window, 5 too many files, 1 other target branch.
- 5,253 API calls.

**Split:**
- Frozen 2026-12-20T17:15:26Z, **before any sympy replay**.
- 805 dev PRs (to 2026-08-09) and 346 held-out (from 2026-08-09).
- Distinct commits: 2,948 dev, 1,105 held-out.

**Smoke run 50655431433 (setup s1, fork commit 2f49353):** 12 commits from
7 unmerged dev PRs, plus bases.
- All 12 jobs succeeded and were harvested; the parser loaded 12, rejected 0.
- **Install:** pip into the frozen constraints worked on all 12, with
  0 errors or warnings in install.log; Python 3.14.
- **Suite:** about 14,090 tests per commit; 1,053 skipped (slow tests
  excluded, as sympy's CI does).
  - Pytest wall time: 436–795 s, median about 560 s.
  - Whole job: 461–829 s, mean about 609 s.
- **xdist reruns work:**
  - 1 commit had a failure, and the rerun under `-n auto` reran exactly
    that test (144 s, mostly collection).
  - 0 flaky observations.
- **Labels:** 1 PR-induced failure, a regression in PR #30200 (dev). One
  failing commit in 8 PR commits is far too small a sample to estimate the
  yield.

**Full-replay cost if approved:**
- 4,347 commits still needed, at about 609 s each, comes to **about 735
  runner-hours**.
- About 37 hours of wall time at GitHub's 20 concurrent jobs.
- Standard runners are free for public repos.

**Honest outlook for the 99% claim:**
- Held-out has 1,105 commits. At rich's yield (4.8%) that's about 53 failing
  held-out commits, a best-possible bound of about 94%.
- 300 would need a yield of 27% or more.
- So sympy will likely support a strong *time-saved* result, with an honest
  recall bound below 99%, not the 99% claim itself.

**Next:** your decision on the full replay, and HANDOVER/LEARNING/quizzes
still open.

## Session 2026-12-21: sympy replay blocked by GitHub; D-012 relabel built (uncommitted)

### What happened
- **The full replay was cut short by GitHub.**
  - Wave 1 (4 runs of 256) ran from 17:41 to 00:15 UTC. Then GitHub
    cancelled all 4 runs with "repository invocation blocked".
  - Wave 2's dispatch got HTTP 422 "Actions has been disabled for this
    repository". The script stopped, and the ledger marked that batch
    `failed`.
  - The fork's Actions setting still reads enabled, so the block is on
    GitHub's side. The cause is unconfirmed, likely automated usage or
    abuse detection.
  - **The user should check email or notifications for a GitHub message
    before anything is sent to that fork again.**
  - The Mac did not cause it: its power log shows it awake at the time.
- **Harvested what finished:**
  - 565 sympy commits (552 from wave 1 plus 12 smoke);
  - 551 loaded and 2 rejected, both old commits without
    `[tool.pytest.ini_options]`, one of them the 18 s job;
  - 471 dispatched commits never ran.
- **Bug in `scripts/replay_waves.sh`:** a harvest failure (HTTP 502)
  didn't stop the next dispatch. It must check the harvester's exit
  status before it is reused.
- **Bug 002 / D-012:**
  - 13 of 21 sympy dev labels were our own 60 s per-test timeouts (plus
    1 Hypothesis flaky case), not regressions;
  - also fixed: double counting of commits that belong to several PRs,
    and the shared dev/held-out commits;
  - built, tested (291 tests, 16/16 mutations) and applied to the real
    database (now v7, backup `mergeguard-v6-2026-12-21.sqlite`).

### Where the labels stand (from the regenerated reports)
| repo | dev failing commits | held-out failing commits | labelable commits |
|---|---|---|---|
| rich | 7 | 4 | (unchanged) |
| sympy | 8 | 4 | 82 (55 dev, 27 held-out) |

- Held-out failures were counted, not inspected.
- The best possible held-out claim is about 25% (rule of three, n = 4).
  **No recall claim is possible** from this data.

### Coverage gap to fix before any more replay
- Only 56 of 366 sympy bases ran, so 424 of 506 replayed heads can't be
  labelled.
- Cause: `dispatcher` batches are in sha order, not bases first.
- Fix (plan it first):
  - order each batch so a head's base is dispatched before or with it;
  - or run all bases first. The remaining ~310 sympy bases are about
    50 runner-hours and would unlock 424 labelable heads.

### Next
1. User: check for a GitHub message about sahilsamant01/sympy.
2. Baselines (build step 3) on dev data only: full suite, random,
   "tests near changed files".
   - Time saved can use all 506 replayed sympy heads; recall uses the
     labelled ones.
   - Plan as D-013 before code.
3. Fix the dispatcher ordering and `replay_waves.sh` before any new
   replay.

## Session 2026-12-21 (cont.): D-013 built: replay evaluator and baselines (uncommitted)
- `mergeguard/evaluate.py` scores any selector on dev commits only;
  held-out raises.
- The baselines are full suite, random test files (scored exactly) and
  "near changed files" L0–L3.
- Reports: `docs/reports/baselines-dev-sympy.md` and
  `baselines-dev-rich.md`.
- **Headline:**
  - On sympy dev, near L2 saves 82% of test time but catches 3/8
    failing commits. That is no better than random at the same saving
    (3.2/8 expected).
  - The misses are cross-package: changes in `core` break `physics`,
    `integrals` and `tensor`; `test_code_quality` fails on any edit.
- **Next:**
  1. Plan D-014, "tests that import the changed module" (static import
     scan of each commit's source, `ast` only, no execution), as the
     brief's last baseline and the first step-4 candidate.
  2. Think about a safety fallback for "hub" modules such as
     `sympy/core`.
  3. Any rule gets designed on dev only.
- Tests: 338 pass.

## Session 2026-12-21 (cont.): D-014 built: import-based baseline (uncommitted)
- **Clones:** bare clones of sympy and rich in `data/raw/git/` (user
  approved the download).
- **Scanner:** `mergeguard/imports.py` reads each dev commit's `.py`
  files with `ast.parse` only and stores the imports (migration 008).
  The evaluator adds baseline D, import depths 1 to 3, plus depth 1
  combined with near L2.
- **Headline (sympy dev):**
  - Direct imports save 74% of test time and catch 6 of 8 failing
    commits. Random at that saving catches about 3.8, and near catches
    3.
  - Both misses are `test_code_quality.py`, which reads every file
    instead of importing it.
  - Depth 3 catches 8/8 but saves only 16%.
- **Ideas for step 4 (design on dev only):**
  - "always run" tests that read the whole source tree, such as the
    code-quality check;
  - co-failure history from earlier commits;
  - per-test coverage collected inside replay runners, once Actions
    works.
- **Still open:**
  - the user checks for a GitHub message about the sympy fork;
  - the dispatcher ordering and `replay_waves.sh` fixes;
  - the user's quiz answers and `docs/LEARNING.md`.
- Tests: 363 pass.

## Session 2026-12-21 (cont.): D-015 built: selector S1 (uncommitted)
- **S1** = direct importers + tests that walk the filesystem + FULL when a
  changed module is imported by ≥ 15% of test files. It lives in
  `mergeguard/selector.py` and is **frozen**: a test pins its digest.
- **Dev results:**
  - sympy: 72.3% saved, 8/8 caught. Optimistic, because the
    tree-reader idea came from the dev misses.
  - rich: 41.5% saved, 7/7 caught.
- **The evaluator is fast now:** about 26 s for sympy instead of 10
  minutes.
- **Next, D-016:** scan the held-out commits' source, then score S1 and
  all baselines on held-out exactly once, and publish whatever comes
  out. That's 4 + 4 failing commits, so no 99% claim.
- **More data** (missing sympy bases) needs the replay fixes and the
  GitHub block resolved first.
- Tests: 382 pass.

## Session 2026-12-21 (cont.): D-016: held-out scored once
- **Results:**
  - **sympy:** S1 saved 66.9% of test time and caught 4/4 held-out
    failing commits.
  - **rich:** 24.4% saved, 4/4 caught.
  - An exact 95% lower bound of about 47% each. **No 99% claim.**
  - The README now has the result section.
- **Held-out is spent.** `heldout_runs` refuses a second run, so new
  claims need new data.
- **Next options:**
  1. **More data:** fix the dispatcher (bases first) and
     `replay_waves.sh`, resolve the sympy fork block, then replay
     missing bases and newer PRs as a fresh test set. Roughly 300
     failing held-out commits are needed for 99%.
  2. **Build step 5 (risk score) and step 6 (GitHub App)** on the
     frozen S1, with "run the full suite" as the default whenever S1
     falls back.
- **User to-dos:**
  - the GitHub message about the fork;
  - quiz answers;
  - `docs/LEARNING.md`;
  - `.env`.
- Tests: 400 pass.

## Session 2026-12-21 (cont.): D-017 phases 1-2 and amendments A, B built (uncommitted); nothing dispatched
- **Built:**
  - the dispatcher sends bases first, with `--only-bases`;
  - `reconcile`;
  - `replay_waves.sh` stops on any failure, runs a smoke commit first
    and has a pace limit;
  - the `test_sets` and `test_set_freezes` tables;
  - database v12.
- **The real data now:**
  - 471 sympy commits whose runs GitHub cancelled are needed again;
  - 283 sympy bases still needed, starting with the top base, which
    unlocks 20 heads;
  - `d016-recall-scored` holds 27 sympy and 43 rich commits;
  - ts2 holds the 112 sympy held-out heads waiting for their bases.
- **Phase 0 is still the user's:** find out why GitHub blocked the sympy
  fork. Nothing is sent before that.
- **After phase 0, Phase A would be:**
  `bash scripts/replay_waves.sh sympy/sympy 1 171 --only-bases` (one run
  a day, bases only). It starts with a 1-commit smoke run.
- Tests: 424 pass.

## Session 2026-12-21 (cont.): fork disabled by GitHub; D-018 risk score built and frozen (uncommitted)
- **Sympy fork:**
  - Billing shows $50.90 gross and $50.90 included discount, so
    **$0 is billed**. Public repos on standard runners are free.
  - A 1-commit smoke dispatch was refused with HTTP 422 "Actions has
    been disabled for this repository". No run started.
  - That commit (`1991693a`) is now `failed` in the ledger; send it
    again with `--retry-failed`.
  - **The user is to contact GitHub Support.** Nothing is sent to the
    sympy fork until they reply.
- **D-018 built:**
  - `risk.py` (frozen, digest pinned), `risk_report.py`, and the
    reports `risk-dev-{sympy,rich}.md`.
  - **Result:** on dev, the score ranks failing commits at about random
    level, and the gate adds no recall over S1 while costing time.
    Nothing was retuned.
- **Next:**
  - **decided:** the risk score is a label only and the gate is off;
    selection is S1 alone;
  - then step 6, the GitHub App.
- **Uncommitted:** D-017 phases 1-2 with amendments A and B, plus D-018.
- Tests: 490 pass.

## Session 2026-12-21 (cont.): D-019 accepted; step 6a built (uncommitted)
- **The App's webhook receiver** is in `mergeguard/app/`, with its own
  `data/app.sqlite`:
  - signature, size, header and payload checks;
  - delivery dedupe;
  - a job queue with supersede.
- **New runtime dependencies:** fastapi and uvicorn. **New dev
  dependency:** httpx.
- **6b built too:** `mergeguard/app/github_app.py` (App JWT, a narrowed
  installation token, check-run create/update). New dependency:
  `pyjwt[crypto]`. Tests: 578 pass.
- **6c built too:** `mergeguard/app/analysis.py` (PR head, files,
  tree and blobs, then the S1 decision with the risk label) and store
  version 2, `blob_parse`, which holds parsed imports only. Tests: 614
  pass.
- **6d built too:**
  - the worker thread (claim, then `in_progress`, analysis, `neutral`
    result, `job_results`);
  - the publisher;
  - `ci/mergeguard_ci.py` and `ci/example-workflow.yml`;
  - an end-to-end test with only GitHub faked.

  Tests: 670 pass.
- **Next: 6e, the live test.** The user registers the App, keeps the
  key outside the repo, writes `.env`, picks a relay and creates a
  small demo repo. Then we start uvicorn and open a PR.
- **The user still has to do these before 6e:**
  - register the App;
  - keep the key outside the repo;
  - create `.env` with `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_PATH`
    and `GITHUB_WEBHOOK_SECRET`;
  - pick a relay (smee.io or a Cloudflare quick tunnel).
- **The sympy fork** is still waiting on GitHub Support.

## Session 2026-12-22: step 6e done: MergeGuard works on real GitHub
- **Live setup (user's actions):** App `mergeguard-dev-sahil` (id
  6338483), minimal permissions, `pull_request` only, installed on the
  public repo `sahilsamant01/mergeguard-demo` alone. The key is at
  `~/.mergeguard/mergeguard.pem`; `.env` has the secret, App id and key
  path; the relay is smee.io. Steps: `docs/SETUP_APP.md`.
- **Live results (demo PRs 1-5):** one module changed ran 1 of 8 test
  files; a hub module, a config file and README-only each ran the full
  suite with the reason shown; with the server off, CI waited 184 s and
  ran the full suite. Decisions took 6-13 s. Details: D-019, "As built,
  6e".
- **To run it again:** Terminal 1 `npx smee-client --url <smee URL>
  --target http://127.0.0.1:8000/webhook`; Terminal 2 `set -a; source
  .env; set +a; uv run uvicorn --factory
  mergeguard.app.webhook:app_from_env --host 127.0.0.1 --port 8000`.
  Stop each with Control + C.
- **Small follow-ups:** the CI reason text says "full suite" twice; smee
  drops webhooks sent while the server is down (safe, CI falls back).
- **The demo repo's local clone** was made from `demo/mergeguard-demo/`
  in the scratchpad; the copy in this repo is the source of truth.
- **Next:** step 7 (demo and README), with the held-out numbers from
  D-016 as the headline. The sympy fork is still waiting on GitHub
  Support.


## Session 2026-12-22 (cont.): step 7 done; MergeGuard is public
- **Public repo:** https://github.com/sahilsamant01/mergeguard (MIT),
  pushed from `main` after a full-history audit (D-020, "7e audit"): no
  secret in any of the 27 commits. The user chose to keep the Gmail
  author address on the history; new commits here use the GitHub noreply
  address (local git config).
- **Step 7 (D-020):** 7a CI wording, 7b the curves
  (`python -m mergeguard.curve`), 7c the README, 7d `docs/demo/` with
  screenshots and the CI logs, 7e audit, license and publish.
- **Seen on GitHub:** the README, tables, curve, screenshot and license
  render. The mermaid diagram renders but is wide and small (left to
  right); a top-down layout would read better.
- **Findings to remember for interviews:** on rich the path rule C beats
  S1; test time saved is not CI time saved (about 40% of a sympy job);
  recall is shown above about 47%, not 99%.
- **Still the user's:** `docs/LEARNING.md`, the quiz answers, an optional
  60-second recording (script in `docs/demo/README.md`).
- **Open:** the sympy fork still waits on GitHub Support; more held-out
  failures are the only way to get near the 99% bar (D-017 phases 3-5).
