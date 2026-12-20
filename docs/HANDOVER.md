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

**Not committed yet:** step 3.

**Waiting on the user:**
1. Approve committing step 3.
2. Answer the open quizzes.
3. Write docs/LEARNING.md.

**Next step:** pilot step 4, the `replay.yml` workflow for the fork.
That's where untrusted PR code runs, so the plan must cover THREAT.md
first. The run count to plan for is 228 head commits + 21 bases = 249
full runs, plus reruns of failures.
