# Decisions

## D-001: Primary data source is test re-execution, not CI log mining
Date: 2026-12-20. Status: ACCEPTED by the user on 2026-12-20, with option D
(re-run on GitHub-hosted runners in the user's own fork).

**Context:** MergeGuard's claim needs per-test outcomes and durations for
historical PR commits. A probe of 6 repos showed four problems with CI
logs:
- They need a token.
- They expire after 90 days.
- They rarely include per-test durations.
- They are censored: lint fails before pytest runs (0 of 16 inspected
  failing runs failed at the test step).

**Decision:** Generate the dataset by re-running each repo's full pytest
suite at the base commit and at every pushed PR commit, with
`--junitxml`, inside isolation. The pilot runs on GitHub-hosted runners in
the user's fork. Use log mining only to check fidelity on the last 90
days.

**Consequences:**
- History is not limited to 90 days.
- Ground truth is clean: a failure counts if it fails at the PR commit,
  passes at base, and fails again on a rerun.
- We pay in compute and in dependency rot on old commits.
- Running untrusted PR code requires a sandbox.

**Alternatives:** see docs/features/01-data-feasibility.md (options A to D).

## D-002: Research dataset lives in one SQLite file with raw rows and derived views
Date: 2026-12-20. Status: ACCEPTED (pilot step 1 approved by the user).

**Context:** The pilot will store hundreds of thousands of per-test outcomes
across commits and reruns. The PR-induced-failure label must be exact and
easy to change later.

**Decision:**
- Use SQLite through Python's standard library `sqlite3` module (no ORM).
- Store only observed facts in tables.
- Derive the labels `pr_induced_failure` and `flaky_observation` as SQL
  views.
- Enforce integrity in the database itself: foreign keys, CHECK
  constraints, and a UNIQUE key on each run.
- Keep a `schema_version` table.

**Why not:**
- **CSV or Parquet:** no constraints or joins, so silent duplicates.
- **Postgres:** needs a server we don't need yet.
- **An ORM:** an extra layer to learn and defend for about 7 tables.

**Consequences:**
- Changing the label rule means editing a view, and the raw data is
  untouched.
- A single writer at a time is fine for a research script.
- Migrations are manual and guarded by `schema_version`.
