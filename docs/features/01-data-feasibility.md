# 01: Data feasibility (week 1)

Status: research done, collection method awaiting approval.
Date: 2026-12-20. No collection code written.

## Question
Can we reliably get, per PR (or per PR commit): changed files, tests run,
tests failed, and per-test durations, for public Python repos that use
pytest and GitHub Actions?

## How I checked
- Unauthenticated GitHub REST API (60 requests/hour). `gh` is not
  installed and I did not touch `.env`.
- Raw responses cached in `data/raw/probe/` (gitignored), so nothing is
  re-downloaded.
- Workflow files read from raw.githubusercontent.com to see how pytest is
  invoked.
- Web search for log retention rules and existing datasets.

## What I saw (real output, summarised)

Last 100 PR-triggered workflow runs per repo:

| Repo | PR runs in API | Sample span | Conclusions in sample |
|---|---|---|---|
| Textualize/rich | 201 | 2026-06-15 to 2026-12-13 | 67 success, 31 failure, 2 action_required |
| encode/httpx | 192 | 2026-12-05 to 2026-12-20 | 75 success, 23 failure, 2 action_required |
| pallets/flask | 245 | 2026-07-10 to 2026-10-30 | 58 success, 42 failure |
| pydantic/pydantic | 2500+ | 2026-12-16 to 2026-12-18 | 59 success, 6 failure, 27 skipped, 8 startup_failure |
| pandas-dev/pandas | 2500+ | 2026-12-19 to 2026-12-20 | 65 success, 5 failure, 18 skipped, other |
| home-assistant/core | 2500+ | one day | 86 success, 14 skipped |

Why the failing runs failed, from the failed step names in the jobs API:

| Repo | Failing runs inspected | Failed at the pytest step |
|---|---|---|
| Textualize/rich | 8 | **0** (4 cancelled/infra, 2 mypy, 1 black, 1 dependency install) |
| encode/httpx | 8 | **0** (8 "Run linting checks") |
| pallets/flask, pydantic | 1 each | 0 (flask's failing job not in the first 6 shown; pydantic failure elsewhere in a 64-job run) |

Other facts:
- Downloading job logs **without a token returns 403**. Logs and artifacts
  need authentication even for public repos.
- **Logs and artifacts for public repos are kept for at most 90 days.**
  Older PRs have no logs to mine.
- For PRs from forks, the run's `pull_requests` field is **empty** (all 8
  httpx failing runs came from forks). We would map `head_sha` to the PR
  number some other way.
- How pytest is invoked varies:
  - rich runs `pytest -v`, so the log lists every test with pass or fail,
    but gives no per-test time.
  - flask runs through `tox`.
  - httpx runs through `scripts/test`, and lint runs first.
  - None of the 4 workflows I read writes `--junitxml`.
  - pydantic uploads coverage data as artifacts, but no test results.
- Only job-level durations come for free (`started_at`/`completed_at`), and
  they include setup and lint time.

## The core problem this reveals
Mining CI history gives **censored** data. When lint fails first, pytest
never runs, so we can't know which tests would have failed. Also, **the
final commit of a merged PR is green by definition**. Real test failures
live in intermediate pushes and unmerged PRs. Those are the commits CI
most often stopped early on.

## Collection options

### A. Mine GitHub Actions logs (API + token)
- Pros: what CI really saw; no compute cost.
- Cons:
  - Hard 90-day window.
  - Failures are mostly lint, and test results are censored.
  - Log format differs per repo.
  - No per-test durations unless the repo prints them.
  - Fork PRs need extra mapping.
- Verdict: not enough on its own. Useful as a **fidelity check**: do our
  re-run results agree with what CI saw?

### B. Existing dataset: GHALogs (Zenodo, MSR 2025)
- What it is: 513k workflow runs across 25k projects, with logs.
- Pros: already collected, no rate limits.
- Cons:
  - Mixed languages.
  - Not pytest-structured.
  - Same lint-censoring problem.
  - Fixed snapshot.
  - Very large download.
  - **Not inspected yet.**
- Verdict: not the primary source. Worth checking later for extra failure
  examples.

### C. Re-run the test suite at historical PR commits, locally
For each PR commit we would:
1. Check out the base commit and the PR commit (PR refs stay fetchable
   forever through `refs/pull/N/head`).
2. Run the full suite with `--junitxml` to get every test's outcome and
   duration.
3. Optionally collect coverage contexts, which feed the "better selector"
   stage later.

- Pros:
  - Any history depth.
  - Clean ground truth: a "PR-induced failure" is a test that **fails at
    the PR commit, passes at base, and fails again on a rerun** (the rerun
    controls for flakiness).
  - No lint censoring.
- Cons:
  - **Runs untrusted code from strangers' PRs on your laptop.** That needs
    a container sandbox. Docker is not installed. Colima or Podman are free
    and open source; Docker Desktop is free for personal and education use.
  - Old commits suffer dependency rot.
  - Laptop compute time.
  - Our environment is not CI's environment.

### D. Re-run like C, but on GitHub-hosted runners in your own fork
- Pros:
  - Same data quality as C.
  - Untrusted PR code runs on throwaway GitHub VMs that hold no secrets,
    never on your machine.
  - Free for public repos.
  - Parallel matrix jobs.
- Cons:
  - You create forks under your account (an outward-facing step, so you do
    it).
  - Orchestration through workflow dispatch.
  - Queue and concurrency limits.
  - Must keep the fork's Actions free of secrets.

## Recommendation
**Re-execution (C/D) as the primary data source, with log mining (A) as a
fidelity check on the last 90 days.**

1. **Pilot first:**
   - Repo: one small, fast suite (rich or httpx).
   - Scope: about 50 PRs, *including every commit pushed to each PR*, not
     just the final head.
   - Report: how many commits build at all, how many PR-induced failures
     there are, and how flaky the suite is.
2. **Where to run the pilot:** D (your fork's Actions) is my
   recommendation. Untrusted code never touches your laptop, which is easy
   to defend at a whiteboard. If you'd rather iterate faster locally, use C
   inside Colima, with the network off during the test run.
3. **Then scale to 3 to 5 repos,** with one picked for a *longer* suite
   (pydantic, then something pandas-sized as a stretch). Saving 50% of a
   20-second suite is not an interesting claim.

## Biggest risk that could kill the project
**Too few genuine PR-induced test failures to support a 99% recall claim.**
- If we see N failures and catch all of them, the 95% lower bound on
  recall is about 1 - 3/N (the "rule of three"). Claiming at least 99% needs
  **about 300 independent failures**.
- My sample found **0 test-step failures in 16 failing runs**.
- Small repos may give us tens of failures, not hundreds.

Mitigations:
- Count every pushed commit, not just final heads.
- Add more repos and longer history (re-execution makes both possible).
- Report recall with a confidence interval, not a point estimate.
- If real failures stay scarce, add a *separate*, clearly labelled
  mutation-testing benchmark. We would never mix it into the
  "real historical PRs" claim.

## Data-leakage notes for later
- The selector may only use what existed **before the PR commit**: the
  base commit's import graph, and co-failure history from earlier PRs
  only.
- The held-out set should be a later time period, or entirely unseen repos.
- A test that also fails at base is not counted as caught or missed. It is
  pre-existing breakage, and we report it separately.

## Assumptions
- PR head commits stay fetchable through `refs/pull/N/head`. Commits that
  were force-pushed away are lost, and we accept that.
- I have not measured suite runtimes yet. "rich/httpx are fast" comes from
  job durations of about 20 to 40 seconds, which include setup.
- The sample is small (16 runs inspected in depth). The 0/16 finding is a
  warning sign, not a measured rate.
- GHALogs contents are taken from its abstract. I have not opened it.

## Unblocks needed from you
1. Pick C or D for the pilot.
2. For D: fork the pilot repo under your account.
3. For the fidelity check: install `gh` and run `gh auth login`, so tools
   can use the token without me ever reading `.env`.

## Sources
- GHALogs: https://zenodo.org/records/10154920
- Retention policy: https://docs.github.com/en/organizations/managing-organization-settings/configuring-the-retention-period-for-github-actions-artifacts-and-logs-in-your-organization
