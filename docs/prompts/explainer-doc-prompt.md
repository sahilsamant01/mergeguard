# Prompt: write the MergeGuard explainer doc

Paste everything below the line into a new Claude Code session opened in the
MergeGuard repo folder.

---

You are helping me understand my own project, **MergeGuard**, well enough to
explain and defend every part of it in a job interview. I am a beginner: a
Master of IT (AI) student. I built this project with an AI pair programmer,
and I need to understand what was built and why, not just that it exists.

Write one document, `docs/EXPLAINER.md`, that teaches me the whole project
from zero. Do not change any other file and do not run any network or
GitHub commands. Read files only.

## Ground rules
1. **Read before writing.** Use the repo as the source of truth, in this order:
   - `docs/BUILD_PROMPT.md`, `docs/CONSTRAINTS.md`, `docs/HANDOVER.md`
   - `docs/DECISIONS.md` (D-001 to D-011), `docs/ALTERNATIVES.md`, `docs/DATA.md`
   - `docs/THREAT.md`, `docs/bugs/001-stale-poetry-lock.md`
   - `docs/reports/pilot-rich.md`
   - the code: `mergeguard/*.py`, `mergeguard/schema.sql`,
     `mergeguard/migrations/*.sql`, `replay/*`, and `tests/`
   - `git log --stat` for the order things were built in
2. **Never invent.** Every number, decision and file name must come from those
   files. If something isn't written down, say "not recorded in the repo"
   instead of guessing. Facts in this prompt are a summary; where they
   disagree with the repo, trust the repo and point out the difference.
3. **Explain like a good teacher.** For every concept:
   - say what it is, in plain words, with a small concrete example;
   - say why this project needs it;
   - say what would go wrong without it.
   Define every term the first time it appears. No unexplained jargon.
4. **Diagrams in Mermaid** (fenced ```mermaid blocks), each followed by a
   short paragraph walking through it.
5. Use headings, short paragraphs and tables. Link files as
   `[name](relative/path)`.

## What the project is (summary to check against the repo)
- **The problem:** CI runs the whole test suite on every pull request, which
  is slow. Running only the tests a change could break is faster, but
  dangerous if it skips the one test that would have caught a bug.
- **MergeGuard:** a GitHub App that scores each PR's risk and picks which
  tests to run.
- **The claim it must earn:** "On real historical PRs, MergeGuard cut test
  time by X% while still catching Y% of the failures the full suite caught."
- **Safety principle:** never be the reason a bug ships; when unsure, run the
  full suite. Failure recall must be at least 99% before claiming anything.
- **Build order:**
  1. data
  2. replay harness
  3. baselines
  4. better selector
  5. risk score
  6. GitHub App
  7. demo and README

  So far only steps 1–2 (data and replay harness) are built, plus a full
  pilot on Textualize/rich and setup for sympy/sympy.

## Sections the doc must have

### 1. The idea in one page
- The problem, the claim, the safety principle.
- Why "time saved" means nothing without "failures still caught".
- What "recall" means here, with a worked example.

### 2. The big picture: architecture
Draw and explain:
- **(a) The data pipeline as built:**
  `pr_lister` → SQLite → `dispatcher` → GitHub Actions in my fork
  (`run_commit.sh` + the `mergeguard_report` pytest plugin) → artifacts →
  `harvester` → `parser` → SQLite → `labeller` → pilot report.
- **(b) Where the future parts fit:** baselines, selector, risk score, and
  the GitHub App receiving webhooks.
- **(c) A sequence diagram of one replay:** dispatch, then the job running
  attempt 1 (full suite) and attempt 2 (rerun of failures), then upload,
  harvest and parse.
- **(d) An entity-relationship diagram of the database tables:**
  `repos`, `pull_requests`, `pr_commits`, `changed_files`, `test_runs`,
  `test_results`, `replay_dispatches`, `eval_split`, and the views
  `pr_induced_failure` and `flaky_observation`.

### 3. Every module, file by file
For each of `github_client.py`, `pr_lister.py`, `db.py` with its migrations,
`repos.py`, `dispatcher.py`, `harvester.py`, `parser.py`, `labeller.py`,
`replay/run_commit.sh`, `replay/mergeguard_report.py` and the workflow
files, cover:
- what it does;
- its inputs and outputs;
- the key rules it enforces;
- one bug or design choice worth talking about in an interview.

### 4. Concepts I must understand
Explain each with an example from this project:
- **Test selection basics:** regression test selection; the test suite as
  ground truth; head commit vs base commit; merge base; intermediate commits.
- **Labels:** what a "PR-induced failure" is, and why it needs the base;
  regressions vs new tests.
- **Flaky tests:** why each test is rerun, and how flaky observations are
  kept out of the labels.
- **Replaying history:** re-running old commits instead of trusting old CI
  logs, and why. Install fidelity and bug 001 (the stale Poetry lock): what
  went wrong, how it was found by reading Poetry's source, and how setup s3
  fixed it.
- **Setups:** a setup is a fork commit plus a tag; each commit runs at most
  once per setup; checking that a run used the setup it was meant to use.
- **The ledger:** claim before send, the `pending` state, and why a dispatch
  is never retried automatically (idempotency).
- **Evaluation:** the three counting units (test case, commit, PR) and why
  the commit is the primary one; clustering by PR; data leakage; the
  held-out split by PR and by time, frozen before any selector exists; the
  held-out contamination disclosed in D-010 and the rule it led to; the
  rule of three (why ~300 failures are needed for a 99% claim); the yield
  projection.
- **Engineering practice:** test-first development; mutation testing and
  equivalent mutants; plan before code; decision records (DECISIONS.md);
  write-once raw data; caching to respect rate limits.
- **Databases:** SQLite STRICT tables, CHECK constraints, foreign keys,
  views, triggers that freeze a table, numbered migrations, and the
  table-rebuild migration with `foreign_key_check`.
- **Security (THREAT.md T1–T9 and the constraints):**
  - never running PR code on the MergeGuard server;
  - a read-only job token; no caches, so jobs can't poison each other;
  - script injection and input validation;
  - artifact downloads: the token sent to GitHub only, storage hosts
    allowlisted, sha256 digests checked, safe zip extraction with size and
    ratio caps;
  - least-privilege app permissions, webhook signature checks, and never
    committing secrets.
- **Parallel tests:** pytest-xdist, why the report plugin must record only
  in the controller process, and what was found when testing that.

### 5. How I built it: the story
A timeline from the git log and HANDOVER, one entry per step (feasibility,
then pilot steps 1–8, then D-011). For each step:
- what was built;
- what went wrong or was corrected;
- what was learned.

Include the honest corrections recorded in the docs: the wrong first
Poetry assumption, the wrong "held-out has 0 failures" claim, the projection
off by about 3.3 times, and the overstated xdist bug. Explain why recording
mistakes openly makes the project more credible, not less.

### 6. Results so far
- The rich pilot numbers, from `docs/reports/pilot-rich.md`.
- Why rich alone can't support the claim.
- Why sympy was chosen, and what the repo says about sympy's current status
  (listing, frozen split, smoke run). Say plainly which of these have
  happened and which haven't.

### 7. What happens next
The remaining build steps, each explained:
- baselines: run everything, run tests in changed files, and so on;
- the better selector, and why it must beat the simple baseline before any
  ML or LLM is added;
- the risk score;
- the GitHub App;
- the time-saved vs recall curve on the held-out set.

### 8. Interview preparation
- **At least 30 likely questions with model answers**, grounded in this
  repo. Mix:
  - "explain X" questions;
  - "why not Y" questions (use ALTERNATIVES.md and the "Why not" parts of
    the decisions);
  - "what would you do differently" questions;
  - skeptical ones, for example "Isn't 99% recall impossible with 11
    failures?", "How do you know your labels are right?", "What if the
    test suite itself is wrong?", "Couldn't you just use CI history?".
- **A 60-second pitch** and a **5-minute walkthrough** script.

### 9. Glossary
Every term used in the doc, one or two lines each, alphabetical.

## Finish
At the end of the doc, list any places where the repo was unclear or
contradicted itself, so I can fix them. Then reply in chat with a
5-line summary and the path to the file.
