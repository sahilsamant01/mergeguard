# Pilot report: Textualize/rich

Generated 2026-12-21T06:09:38Z by `python -m mergeguard.labeller` from `data/mergeguard.sqlite`. Every number below is a database query (decision D-010); nothing is typed in by hand.

## Data
- PRs: 98 (68 dev, 30 held-out; split by PR creation time, newest 30% held out, frozen before any selector exists).
- PR commits by label coverage: labelable 227, head install_error 1.
- Installers (attempt 1): poetry 184, uv 10; stale Poetry lock (warned, installed as locked): 60.

## Time
- Test suite (pytest only, attempt 1): mean 6.8 s, max 9.0 s, over 193 commits.
- Whole replay job (checkout, install, test, upload): median 37 s, max 46 s, over 194 jobs.

## PR-induced failures
Failed at the commit, failed again on the rerun, and passed or did not exist at the PR's base.

| unit | dev | held-out | all |
|---|---|---|---|
| failing test cases | 15 | 12 | 27 |
| failing commits | 7 | 4 | 11 |
| failing PRs | 2 | 3 | 5 |
| labelable commits | 133 | 43 | 176 |
| labelable PRs | 68 | 30 | 98 |

- Yield: 6.2% of labelable commits fail; 5.1% of PRs.
- Kinds: 25 regressions (passed at base), 2 new tests (absent at base).
- Flaky observations (failed, then passed on the rerun; not labels): 0.
- Each commit is counted once, even when it belongs to several PRs. A commit in any dev PR is dev, so held-out only scores commits no dev PR contains (D-012).

## Excluded as indeterminate (D-012)
Would have been PR-induced, but pytest's own summary line says the failure was a pytest-timeout or a Hypothesis flakiness report: about the runner or randomness, not the change. A real regression that makes a test hang would also land here, so the counts are shown, not hidden.

| reason | dev cases | held-out cases |
|---|---|---|
| timeout | 0 | 0 |
| hypothesis_flaky | 0 | 0 |

- Commits whose only would-be labels were excluded: 0 dev, 0 held-out.
- Log reading: runs read 204, logs missing 0, failures without a summary line 0, runs not read 0. A failure without a summary line has no reason, so it still counts as a real failure.

## Held-out
The held-out set has 4 failing commits in 3 PRs. Their identities are not listed here; they stay unseen until the baselines are scored.

## What a 99% recall claim would need
If a selector caught all n failures, the 95% lower bound on its recall is about 1 - 3/n (rule of three). A claim is made on the held-out set, so that is the n that counts:

| unit | held-out n | best possible lower bound | all-data n |
|---|---|---|---|
| failing commits (primary) | 4 | 25.0% | 11 |
| failing PRs | 3 | 0.0% | 5 |
| failing test cases | 12 | 75.0% | 27 |

Reaching 99% needs about 300 held-out failures of the chosen unit.

At this yield, with 30% held out, 300 held-out failing commits would take about 16,000 labelable commits in total, and 300 held-out failing PRs about 19,600 PRs. At the median job time that is about 164 runner-hours. This assumes the yield measured here holds for more data, the largest uncertainty here.

## Dev only: is the failing test in a changed file?
14 of 15 dev failing test cases are in a file the commit changed (dev only; the held-out set is not looked at). This is a description of the data, not a selector result.

## Dev failing cases
| PRs | commit | test | kind |
|---|---|---|---|
| #4076 | `1ee3fb6561` | `test_ansi.py::test_decode` | regression |
| #4076 | `1ee3fb6561` | `test_ansi.py::test_decode_example` | regression |
| #4076 | `1ee3fb6561` | `test_ansi.py::test_decode_issue_2688[\\x1b[31mFound 4 errors in 2 files (checked 18 source files)\\x1b(B\\x1b[m\\n-Found 4 errors in 2 files (checked 18 source files)]` | regression |
| #4076 | `33d56f1afa` | `test_ansi.py::test_decode_newlines` | new test |
| #4076 | `69cee6e1be` | `test_ansi.py::test_decode` | regression |
| #4076 | `69cee6e1be` | `test_ansi.py::test_decode_example` | regression |
| #4076 | `69cee6e1be` | `test_ansi.py::test_decode_issue_2688[\\x1b[31mFound 4 errors in 2 files (checked 18 source files)\\x1b(B\\x1b[m\\n-Found 4 errors in 2 files (checked 18 source files)]` | regression |
| #4076 | `9d0417b6d9` | `test_ansi.py::test_decode` | regression |
| #4076 | `9d0417b6d9` | `test_ansi.py::test_decode_example` | regression |
| #4076 | `9d0417b6d9` | `test_ansi.py::test_decode_issue_2688[\\x1b[31mFound 4 errors in 2 files (checked 18 source files)\\x1b(B\\x1b[m\\n-Found 4 errors in 2 files (checked 18 source files)]` | regression |
| #4076 | `b4a85f5a1b` | `test_ansi.py::test_decode` | regression |
| #4076 | `b4a85f5a1b` | `test_ansi.py::test_decode_example` | regression |
| #4076 | `b4a85f5a1b` | `test_ansi.py::test_decode_issue_2688[\\x1b[31mFound 4 errors in 2 files (checked 18 source files)\\x1b(B\\x1b[m\\n-Found 4 errors in 2 files (checked 18 source files)]` | regression |
| #4001 | `c3ba027c6a` | `test_console.py::test_unicode_error` | regression |
| #4076 | `f261bfa863` | `test_ansi.py::test_decode_newlines` | new test |

## Recommendation
- Textualize/rich's whole suite takes about 7 s, so test selection has almost nothing to save here; the headline time saving needs a repo with a slow suite.
- Textualize/rich gives only 4 held-out failing commits (3 PRs): even a perfect selector could claim at best 25.0% recall at 95% confidence, far from 99%. Textualize/rich cannot support a recall claim on its own; the next repo should be chosen for a slow suite and a high failure rate per PR, measured with this same pipeline before anything is claimed.
