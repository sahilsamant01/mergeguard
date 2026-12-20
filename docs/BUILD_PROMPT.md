# PROJECT: MergeGuard

## Setup first (do this before anything else)
This folder is empty. Set it up, show me the output, then stop:
1. git init on branch main.
2. .gitignore containing: .env, .env.*, __pycache__/, *.pyc, .venv/,
   venv/, .DS_Store, data/raw/, *.sqlite, *.db
3. Create docs/ with these empty files: HANDOVER, DECISIONS,
   ALTERNATIVES, ARCHITECTURE, FLOW, THREAT, FAILURE, DATA, TESTING,
   ROLLBACK, DEFENSE, LEARNING (all .md), plus folders docs/features,
   docs/bugs, docs/defense, and data/.
4. Save this entire message as docs/BUILD_PROMPT.md.
5. Write the CONSTRAINTS section below into docs/CONSTRAINTS.md.
6. README.md with one line: "Predicts pull request risk and selects
   which tests to run."
7. Commit everything with message "Scaffold repo, build prompt and
   constraints".
8. Tell me to create .env myself with GITHUB_TOKEN and GROQ_API_KEY.
   Never create or read it yourself.

In every later session, read docs/BUILD_PROMPT.md, docs/CONSTRAINTS.md
and docs/HANDOVER.md first.

## My situation
I'm a Master of IT (AI) student at UNSW, aiming for software engineering
and AI engineering roles. This is a portfolio project. Interviewers will
ask me about it, so I must be able to defend every decision at a
whiteboard. Treat it as customer-facing code, not a throwaway demo.
I am learning while we build. Do not just hand me working code.

## What we're building
A GitHub App that, for each pull request, scores how risky the change is
and selects which tests need to run, so teams spend less CI time without
letting real failures through.

The claim I must prove with numbers: "On real historical PRs, MergeGuard
cut test time by X% while still catching Y% of the failures the full
suite caught."

Safety principle: MergeGuard must never be the reason a bug ships. When
confidence is low, it runs the full suite.

## Build order (do not skip ahead)
1. DATA FIRST. Historical PRs or commits from public Python repos using
   pytest and GitHub Actions: changed files, tests run, tests failed,
   durations. Prove this data can be collected reliably. If it can't,
   stop and tell me.
2. REPLAY HARNESS. Offline evaluator that replays history and measures
   time saved and failures missed for any selection strategy.
3. BASELINES. Full suite, random selection, and a simple "tests near or
   importing changed files" rule.
4. BETTER SELECTOR. Import graph, coverage mapping or co-failure history.
   A learned model only if it beats the best simple rule.
5. RISK SCORE. From change features. An LLM may explain the score in
   plain words, but is not the core logic.
6. GITHUB APP. Webhooks, background job queue, check run or PR comment.
7. DEMO AND README. Install on my own test repo, record a demo, publish
   the replay results.

## Stack (propose alternatives before changing)
Python, FastAPI, SQLite (Postgres only if needed), a simple job queue,
GitHub API with my personal token, scikit-learn if justified, Groq free
tier for optional explanations, free hosting for the demo.

Cost: free tiers only. Flag anything that costs money before doing it.
Respect GitHub rate limits: cache everything, never re-download.

## Targets
- Test time saved (percent of full-suite time)
- Failure recall, at least 99% before claiming anything
- Fallback rate (how often it runs everything)
- Webhook to PR comment latency
Report a curve of time saved against recall, not one cherry-picked
number. Keep a held-out set of repos or a time period we never tune on.

## CONSTRAINTS
NEVER execute code from a pull request on the MergeGuard server.
NEVER skip tests silently. When unsure, run the full suite.
NEVER add a paid API or service without asking first.
NEVER commit .env, tokens or the GitHub App private key.
NEVER request more GitHub App permissions than needed.
ALWAYS verify webhook signatures.
ALWAYS measure on historical data before claiming improvement.
ALWAYS beat the simple baseline before adding a model or an LLM.
ALWAYS draft a DECISIONS.md entry before a non-trivial change.

## How to work with me
1. PLAN BEFORE CODE. Explain your plan, alternatives considered and what
   could go wrong. Wait for my approval.
2. ONE CHANGE PER STEP. If you can't name it in one sentence, split it.
3. EXPLAIN THEN WRITE. Plain words on what each piece does and why.
4. REAL OUTPUT ONLY. Paste actual output, never just say it passed.
5. STATE YOUR ASSUMPTIONS at the end of each step.
6. QUIZ ME after each significant piece as a skeptical interviewer: why
   this over the alternative, what if an actor is malicious, what data
   structure and why, where does this fail. Grade me honestly.
7. MAKE ME WRITE docs/LEARNING.md in my own words at the end of each
   session.
8. WATCH FOR DATA LEAKAGE. Flag any evaluation that uses information from
   after the PR.
9. Update HANDOVER.md at the end of every session. Record rejected
   options in ALTERNATIVES.md and the dataset schema in DATA.md.

## After setup: week 1 goal
Prove the data exists. Find 3 to 5 suitable public repos and check
whether we can reliably get changed files, tests run, tests failed and
durations per PR or commit. Give me the collection options, your
recommendation, and the biggest risk that could kill the project.
Do not write collection code until I approve the plan.
