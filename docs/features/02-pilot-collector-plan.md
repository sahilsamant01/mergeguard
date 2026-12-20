# 02: Pilot collector plan (option D)

Status: PLAN, awaiting approval. No code written.
Pilot repo: **Textualize/rich**. It installs with uv, commits a
`uv.lock`, runs a plain `pytest tests` suite, and has about 200 PR runs.

## Goal
For about 50 recent closed rich PRs (merged and unmerged), and **every
commit pushed to each PR**, record:
- per-test outcome and duration at that commit;
- the same at its base;
- the changed files between base and commit.

Then answer three questions with numbers:
1. How many commits build?
2. How many PR-induced failures do we get?
3. How flaky is the suite?

## Shape: two halves that never share trust

```
 LAPTOP (trusted, never runs PR code)         YOUR FORK'S ACTIONS (untrusted code runs here)
 ┌─────────────────────────────────┐          ┌─────────────────────────────────────┐
 │ 1. list PRs + PR commits (API)  │          │ replay.yml (workflow_dispatch)      │
 │ 2. plan jobs: (sha, base_sha)   │─dispatch▶│  matrix over sha list               │
 │ 5. download JUnit artifacts     │◀artifact─│  fetch sha from upstream PR ref     │
 │ 6. parse XML -> SQLite          │          │  uv sync --locked                   │
 │ 7. label PR-induced failures    │          │  pytest --junitxml  (+1 rerun of    │
 └─────────────────────────────────┘          │  failed node ids to detect flakes)  │
                                              │  upload junit.xml + meta.json       │
                                              └─────────────────────────────────────┘
```

The laptop only ever *parses XML* produced by PR code. It never imports or
runs that code.

## Steps (one change each; I'll explain each one before writing it)
1. **Schema:** write the dataset schema into DATA.md (draft below) and
   create an empty SQLite DB from it.
2. **API client:** a cached GitHub client. Every response goes to
   `data/raw/`, and a URL already on disk is never fetched again. The token
   comes from `gh auth token`, never from `.env` read by me.
3. **PR lister:** list about 50 recent closed PRs and their commits into
   SQLite.
4. **Replay workflow:** `replay.yml` for your fork. You commit it to a
   branch in your fork; I give you the file.
5. **Dispatcher:** sends batches of SHAs to the workflow and records the
   run IDs.
6. **Harvester:** downloads each finished run's artifacts once and stores
   them under `data/raw/artifacts/`.
7. **Parser:** turns JUnit XML into `test_results` rows, with tests for the
   parser (pytest results XML is untrusted input).
8. **Labeller:** derives PR-induced failures and flaky tests, then prints
   the pilot report.

## Security controls on the runner (THREAT.md gets the full version)
- `permissions: contents: read` and no repository secrets in the fork.
- `actions/checkout` with `persist-credentials: false`, so PR code can't
  find a token in `.git/config`. We never pass `GITHUB_TOKEN` into the
  test step.
- `timeout-minutes` on each job, so a PR that hangs or mines crypto costs
  one capped job.
- Outputs are only XML plus a small JSON file. The laptop parses the XML
  with `defusedxml` and enforces a size cap, because PR code can write
  anything into that file.
- What's left exposed: PR code has outbound network access on a throwaway
  VM with nothing worth stealing. Accepted, and written down.

## Dataset schema (draft, goes to DATA.md in step 1)
```
repos(repo_id, full_name, default_branch)
pull_requests(repo_id, number, state, merged, created_at, closed_at, author_assoc)
pr_commits(repo_id, sha, pr_number, position_in_pr, committed_at, base_sha)
changed_files(repo_id, sha, base_sha, path, change_type, additions, deletions)
test_runs(run_key, repo_id, sha, role[head|base], attempt, python, os,
          status[ok|install_error|collect_error|timeout], wall_seconds,
          gha_run_id, collected_at)
test_results(run_key, nodeid, outcome[passed|failed|error|skipped], duration_s)
-- derived view
pr_induced_failure(sha, nodeid) := failed at head on attempt 1 AND failed on rerun
                                   AND passed at base_sha
```

What each field is for, especially the ones tied to leakage:
- `committed_at` orders history so selectors only see the past.
- `base_sha` is the merge-base with the default branch.

## What could go wrong
- **We test the commit, not what CI tested.** Actions tests the PR
  *merged into* the base, and historical merge commits aren't kept. We test
  the PR commit against its merge-base instead. A failure caused only by
  interaction with newer base changes would be invisible to us. This is
  written down as a known difference.
- **Install rot:** commits without a `uv.lock`, or with an incompatible
  one, are marked `install_error`, never silently dropped.
- **Lost commits:** force-pushed commits are gone from the PR. We get only
  the final series of each PR.
- **Too few failures:** this is the D-001 risk. The pilot exists to measure
  it before we invest further.
- **Fork mapping:** we start from the PR list, not from runs, so the empty
  `pull_requests` field doesn't matter.
- **Limits:** dispatching too much at once can hit the runner concurrency
  cap (20 jobs on free accounts). We batch and wait.
- **Artifacts expire in 90 days,** so the harvester downloads promptly. The
  raw copies live in `data/raw/` and are never re-downloaded.

## Cost
Free: GitHub-hosted runners for public repos, plus REST API within rate
limits. Nothing paid.

## Assumptions
- About 50 PRs gives roughly 100–200 head commits. I haven't measured this
  yet.
- Recent rich PRs all have `uv.lock` (main has it; I haven't checked older
  history).
- One environment (ubuntu-latest, Python 3.12) is enough for the pilot.
  CI's OS and Python matrix is out of scope.

## Needs from you before step 2
1. Install the GitHub CLI and run `gh auth login`.
2. Fork Textualize/rich under your account (needed by step 4).
