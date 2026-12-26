# Failure modes

One rule covers all of them: **when something breaks, tests run that did not need to; none are skipped
silently.** The dangerous case is the one where nothing breaks and the selection is simply wrong, so it comes
first.

## A wrong selection

S1 can leave out a test that would have failed. Nothing at run time detects this.

- **How it happens:** the test depends on the change in a way imports do not show: a dynamic import, a plugin,
  a data file, or a chain of imports, since S1 follows direct imports only.
- **What limits it:** the tree-reader rule, the hub fallback, and the full suite for anything unmapped.
- **What is known:** none of the 8 held-out failing commits was missed. That shows recall above about 69%
  pooled, or 47% per repo, not 99%.
- **What to do about it:** also run the full suite on the main branch or nightly. The example workflow does not
  do this for you.

## When a part breaks

| what breaks | what the PR sees | tests run |
|---|---|---|
| server or relay down | no check run; CI waits 3 minutes | full suite |
| server restarts mid-job | the job is queued again at start | selected, or full if CI has stopped waiting |
| login to GitHub fails | no check run; the job is `failed` | full suite, after the wait |
| the result cannot be posted | the check run is missing or stays "in progress" | full suite, after the wait |
| GitHub API error during analysis | "could not read the pull request from GitHub" | full suite |
| a bug in MergeGuard | "MergeGuard error (…)" | full suite |
| a push lands mid-analysis | "superseded by a newer push"; the new push gets its own job | full suite for the old commit |
| huge PR or repo (3,000 files, a truncated tree, over 2,000 new Python files) | the reason, in the check run | full suite |
| first scan takes over 3 minutes | the result arrives after CI stopped waiting | full suite; later PRs use the cache |
| CI step misconfigured (a missing or bad setting) | the reason, in the job log | full suite, at once |

Server down is the one tested live, in demo PR #5. The others are covered by automated tests, except the slow
first scan, which follows from the 180 s limit.

Failed jobs are not retried. Push again, or close and reopen the PR, to get a new one.

## Known issues

- **Outages are quiet.** Tests keep passing while the savings disappear. The only sign is the line
  `no MergeGuard result in time` in the CI log. There is no alerting.
- **smee.io does not keep webhooks** sent while the relay client is off.

## What MergeGuard cannot prevent

A PR can edit its own workflow, or its copy of the CI step, to skip tests. Require review for `.github/` and
`ci/`. This and the other hostile cases are in [THREAT.md](THREAT.md) (A20). How to switch MergeGuard off is in
[ROLLBACK.md](ROLLBACK.md).

## Bugs found and fixed

- [Bug 001](bugs/001-stale-poetry-lock.md) (research): stale lock files made most of the first replays fail to
  install.
- [Bug 002](bugs/002-timeouts-labelled-as-regressions.md) (research): our own 60 s timeout was labelled as
  PR-caused failures, in 13 of 21 sympy dev commits. Fixed before any selector was judged.
- [Bug 003](bugs/003-webhook-lost-during-first-scan.md) (App): a webhook arriving during a slow first scan was
  lost.
