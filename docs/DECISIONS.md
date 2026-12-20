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

## D-003: Read-only GitHub client with a write-once disk cache
Date: 2026-12-20. Status: ACCEPTED (pilot step 2 approved by the user).

**Context:** Collection makes thousands of GitHub API calls. The project
rules require "cache everything, never re-download" and respecting rate
limits. The token must never be stored or printed.

**Decision:** Use the standard library's `urllib`, with:
- GET only;
- requests only to `api.github.com`;
- every 200 and 404 response written atomically to
  `data/raw/github/<sha256 of canonical URL>.json`, and never fetched again;
- the token from `gh auth token`, held in memory only;
- waits before the rate limit runs out, and on Retry-After;
- one token refresh on a 401.

**Why not:**
- **PyGithub:** hides caching and rate limiting, which are exactly what we
  must control.
- **httpx/requests:** not needed for GET plus a few headers.
- **`gh api --cache`:** its cache expires on a timer and is hard to
  inspect.
- **Reading `.env`:** forbidden by the user.

**Consequences:**
- A cached list is a frozen snapshot, with `fetched_at` recorded. That's
  reproducible, but it won't see newer data unless the cache is
  deliberately cleared.
- Errors are never cached, so retries work.
