# Bug 002: Per-test timeouts were labelled as PR-induced regressions (status: FIXED by D-012, 2026-12-21)

**Found:** 2026-12-21, while measuring dev data for the baselines, before any
selector existed.

## Symptom
- The same tests were blamed on unrelated PRs. `test_issue_21034` was
  "induced" by 10 PRs touching `refine.py`, the LaTeX parser, `trigsimp.py`
  and `decorator.py`.
- `test_beam.py::test_point_cflexure` was "induced" by a PR that changed
  only `.mailmap`.

## Root cause (evidence)
1. **Our own timeout.** D-011 ran sympy with `--timeout 60` per test.
   - `test_point_cflexure` takes about 56 s when it passes (31 runs, 51–59 s).
   - It failed at exactly 60.0 s on 221 of 252 attempt-1 runs.
2. **The label needs only base passed + head failed twice.** A slow test
   that times out at random will sometimes pass at a base and time out
   twice at a head. The view then called that PR-induced.
3. **The logs say which failures were timeouts.** pytest's short summary
   prints `FAILED <nodeid> - Failed: Timeout (>60.0s) from pytest-timeout.`
   Across sympy that is 1,966 failures. Hypothesis also reports its own
   flakiness (`FlakyFailure`): 436 failures.
4. **Scope:** 13 of 21 dev failing commits had only timeout or Hypothesis
   cases (18 timeout cases and 1 Hypothesis case). No held-out label was
   affected (0 excluded).

## Found alongside
- **Double counting:** a commit in several PRs gave one label row per
  PR. sympy had 113 rows for 59 distinct (commit, test) cases.
- **17 sympy commits are in both a dev PR and a held-out PR.** None of
  them failed.
- **D-011's "As built" wrongly said** the `--timeout` value is in
  `meta.json`.

## Fix (D-012)
- Migration 007 adds `result_reasons` and `reason_scans`.
- The parser reads the summary lines, including a backfill for runs
  already loaded.
- `pr_induced_failure` ignores a failure with a reason in either attempt.
  `indeterminate_failure` lists what was dropped.
- The labeller counts each commit once, and a commit in any dev PR is dev.
- **Result:** sympy dev goes from 21 to **8** failing commits; held-out
  stays at **4**. rich is unchanged (7 dev, 4 held-out): it has no
  timeouts.

## Lesson
- A label built from "fails at head, passes at base" inherits every
  source of noise in the harness. Look at *why* a test failed, not just
  that it did, before counting it.
- And look at the labels one by one before building on them: 10
  unrelated PRs "breaking" the same test was visible in one query.
