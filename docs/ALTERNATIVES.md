# Rejected alternatives

## Data source (D-001, 2026-12-20)
- **A. Mine GitHub Actions logs as the primary source.** Rejected because:
  - Logs expire after 90 days and need a token.
  - Results are censored, because lint fails before pytest runs (0 of 16
    inspected failing runs failed at the test step).
  - No per-test durations.

  Kept only as a fidelity check on the last 90 days.
- **B. GHALogs dataset as the primary source.** Rejected because:
  - Mixed languages and not pytest-structured.
  - Same censoring problem.
  - Fixed snapshot.

  Not inspected. May revisit as a source of extra failure examples.
- **C. Re-run tests on the laptop (in a Colima or Podman sandbox).**
  Rejected for the pilot because it runs untrusted PR code on the user's
  machine and Docker isn't installed. Option D gives the same data with
  stronger isolation. May revisit for quick local debugging of a single
  commit.

## Replay results format (D-005, 2026-12-20)
- **JUnit XML (`--junitxml`).** Rejected because:
  - It records class name plus test name, which can't be reliably mapped
    back to pytest node IDs.
  - Parsing XML from untrusted code adds entity-expansion attacks.

  Replaced by our own roughly 30-line plugin that writes JSONL.
- **pytest-reportlog / pytest-json-report plugins.** Rejected because they
  are extra third-party dependencies injected into each commit's
  environment, and they cover more than we need.

## Dispatch ledger as a JSONL file (rejected, D-006)
- No transactions, so "claim before sending" can't be atomic.
- No joins with `test_runs`.

## Fixes for stale Poetry locks (rejected, D-007 and bug 001)
- **Re-lock:** time leakage.
- **Rewrite the content-hash:** tampers with input.
- **Drop the commits:** 31% of commits, a biased sample.
- **Poetry 1.8.5 (tried as setup s2):** also refuses stale locks.

## Labelling timeouts (rejected, D-012)
- **A duration cut-off (≥ 59.9 s):** a guess. The logs say exactly which
  tests timed out.
- **A new `timeout` outcome in `test_results`:** rewrites 7.4M raw rows.
- **Re-running with a larger timeout:** the fork is blocked, and the logs
  already answer it.
- **Dropping the slow tests:** hides real failures in them.

## How the dependencies of a test are found (D-013, D-014)
- **Selecting node IDs:** needs pytest collection, which runs PR code on
  the server. Selectors pick test files.
- **Collection or coverage run locally:** executes PR code on the laptop
  (THREAT T11).
  - **Kept as a step-4 option:** per-test coverage recorded *inside*
    the replay runners, where PR code already runs. That needs new
    replay runs with coverage switched on, so it waits for Actions to
    work again.
- **The GitHub contents API per file:** about 550,000 file reads, far
  beyond the rate limit.
- **A blobless partial clone:** each missing blob is a round trip, so
  it's slower for little saved space.
- **A full transitive import closure:** measured at 604 of 626 sympy test
  files for almost any module. That's the full suite.

## How the risk score is built (rejected, D-018)
- **A learned model** (logistic regression or trees): there are 15
  failing dev commits, from about 12 PRs. That is too few to train and
  check a model honestly. Reconsider when ts2 has labels.
- **An LLM as the scorer:** the brief forbids it. An LLM may only
  explain the score's reasons.
- **History features** (for example, the past failure rate of a
  file): they need strict as-of-time joins to avoid leaking the future,
  and there are too few events.
- **Tuning the weights on dev:** it fits 15 commits by eye. The weights
  were fixed in D-018 before scoring, and were kept after the dev
  result came out at random level.

