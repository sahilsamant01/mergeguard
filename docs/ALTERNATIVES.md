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
