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

**Not committed yet:** everything since commit f503483.

**Waiting on the user:**
1. Approve committing.
2. Answer the step 1 quiz and the 5 feasibility quiz questions.
3. Write docs/LEARNING.md.
4. Create .env (not needed for the pilot).

**Next step:** pilot step 2, the cached GitHub API client. The token
comes from `gh auth token`, and every response is saved under data/raw/
and never fetched twice. Explain it and get approval first.
