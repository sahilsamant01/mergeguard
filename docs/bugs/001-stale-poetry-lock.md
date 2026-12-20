# Bug 001: Poetry 2.x refuses rich's stale lock files (status: FIXED by setup s3, 2026-12-20)

**Found:** 2026-12-20, first smoke batch (fork run 50637664750).

## Symptom
- 9 of 10 commits ended with `install_error`, and no tests ran.
- The 10th commit uses uv and passed: 981 tests, 0 failed.
- All 9 install logs end with the same line:
  `pyproject.toml changed significantly since poetry.lock was last generated. Run poetry lock to fix the lock file.`

## Root cause (evidence)
1. **The same lock file serves different `pyproject.toml` files.** The
   working trial commit 1568912d and the failing base 9d8f9a37 share
   poetry.lock `content-hash 610597849eb5`. But 9d8f9a37's pyproject
   changed `python = ">=3.8.0"` to `">=3.9.0"` and was never re-locked
   upstream.
2. **Poetry 2.x treats a lock/pyproject hash mismatch as an error.** Our
   workflow pins Poetry 2.5.3. rich's own CI pins Poetry 1.3.1 (seen in
   `.github/workflows/pythonpackage.yml` at these commits). Poetry 1.x only
   warns, which is presumably why upstream never noticed.
3. **Scope:** a proxy test (same lock hash, different dependency sections
   than the first commit with that hash) flags **60 of 194 commits (31%)**.
   - 124 Poetry commits have a consistent lock; 10 use uv.
   - The proxy matched all 10 observed outcomes (9 stale ones failed, the
     consistent trial passed).
   - Script: one-off, uses only the API cache.

## Not the cause (checked)
- Fetching: all 10 checked out the right SHA.
- The uv path: 034dfa27 installed and ran 981 tests.

## Candidate fixes (awaiting approval, will become D-007)
- **A (recommended): install every Poetry commit with Poetry 1.8.5.**
  - This is the last 1.x release; 1.x is the behaviour rich's CI had.
  - It installs exactly the locked versions and warns about the stale hash.
  - Use 1.8.5 rather than CI's 1.3.1, which predates Python 3.12.
  - Must re-check the trial commit gives the same 939 passed / 25 skipped.
- **B: run `poetry lock` when the lock is stale.** Rejected: it resolves
  against today's PyPI, so we would test dependency versions the PR never
  saw (time leakage).
- **C: rewrite the lock's content-hash to match pyproject.** Same result
  as A, but it tampers with the checked-out input and needs Poetry's
  internal hash algorithm.
- **D: drop stale-lock commits.** Rejected: it loses 31% of commits, and
  the lost ones are all the newer PRs (from 2026-04 on), a biased sample.

## Knock-on effect for the ledger
The 9 commits are `dispatched`, so the "never twice" rule blocks
re-running them after the fix. Re-running after an infrastructure change
needs an explicit, recorded mechanism. For example, the ledger could key
on (sha, setup version) so a new setup allows exactly one more run. This
is part of the D-007 proposal.

## Fix 1 (D-007, setup s2 = Poetry 1.8.5): FAILED verification, 2026-12-20
- **Run 50640318007:**
  - the same 9 commits gave `install_error`;
  - Poetry 1.8.5 printed `pyproject.toml changed significantly since
    poetry.lock was last generated`.
- **The harness itself is confirmed deterministic:** the 3 commits that
  installed under both setups gave identical node IDs and outcomes.
  - 1568912d: 964 results;
  - 034dfa27 and 364ce24a: 981 results each.
- **My assumption was wrong.** I assumed every Poetry 1.x release only
  warns. Poetry's source (`src/poetry/installation/installer.py` at each
  tag) shows:
  - 1.3.1, 1.4.2, 1.5.1, 1.6.1 and 1.7.1 **warn**: "Warning: poetry.lock
    is not consistent with pyproject.toml";
  - **1.8.x errors.**
- **rich's CI really did run `poetry install` with Poetry 1.3.1 on these
  stale locks.** Its `if: steps.cached-poetry-dependencies...` names a step
  that does not exist, so the condition is always true. On Poetry 1.3.1 a
  stale lock is only a warning.
- **Side finding:** 3 commits from PR #4180 switch rich's CI to `uv pip
  install -e .` with pins. All other Poetry-lock commits (181) used Poetry
  1.3.1 in CI.

## Fix 2 (proposed): setup s3 = Poetry 1.3.1, exactly what rich's CI pinned
- Its lock-format support is 2.0; it will warn about the 2.1 lock, as
  1.8.5 did, which then read the lock fine.
- **Fallback:** Poetry 1.7.1, the newest version that still warns, if
  1.3.1 will not install under Python 3.12 via pipx.
- **Same verification as before:** the 12 commits; all 9 must install;
  the 3 known ones must give identical results.

## Fix 2 (setup s3 = Poetry 1.3.1, fork commit a9ff4ad): VERIFIED, 2026-12-20
- **Run 50641020344:**
  - all 12 commits installed and ran;
  - all 9 previous failures now install, and every one has
    `lock_stale: true`;
  - the 3 commits from the earlier runs have no stale flag.
- **Unchanged commits:** 1568912d, 034dfa27 and 364ce24a give identical
  node IDs and outcomes under s1, s2 and s3.
- **First real failure:** PR #4146 (unmerged) head 3bdbc59e has 8
  parametrised cases of `test_segment.py::test_split_cells_mixed`. They
  failed, failed again on the rerun, and passed at base 46cebbb0. That is
  a PR-induced failure, and it also exercises the rerun path live.

## Lessons
- I assumed "1.x warns" from memory and built and deployed on it. Reading
  `installer.py` at the release tags (5 API calls) would have settled it
  first.
- "Install the way the commit's CI did" has to mean the exact pinned tool
  version, not a version that seems compatible.
