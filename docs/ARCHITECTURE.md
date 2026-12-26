# Architecture

MergeGuard is two systems that share one selector:

- **The GitHub App** decides, live, which tests a pull request needs.
- **The research pipeline** replayed real pull requests to measure whether that decision can be trusted.

This page says what the parts are and why they are separate. What happens step by step is in
[FLOW.md](FLOW.md).

## The shared core

| module | job |
|---|---|
| [`imports.py`](../mergeguard/imports.py) | parses Python source with `ast` into an import graph; never runs it |
| [`selector.py`](../mergeguard/selector.py) | S1: changed files + test files + import graph in, test files or "full suite" out |
| [`risk.py`](../mergeguard/risk.py) | a points score, shown as a label; it never changes the selection |
| [`evaluate.py`](../mergeguard/evaluate.py) | file classification, the baselines, and the scoring of a selector |

The App calls the same `s1()` that was scored on held-out data, so the measured code is the code that runs.
One input differs: in replay the list of test files comes from the files that ran at that commit; in the App
it comes from the file names in the commit's git tree.

## The GitHub App

```mermaid
flowchart TD
    GH[GitHub] -->|webhook, via a smee.io relay| W[webhook.py<br/>verify, dedupe, queue]
    subgraph laptop [One process on the laptop]
        W --> DB[(data/app.sqlite)]
        DB --> K[worker.py<br/>one thread]
        K --> A[analysis.py]
        A --> P[publish.py]
    end
    A -->|read-only API calls| GH
    P -->|neutral check run| GH
    CI[ci/mergeguard_ci.py<br/>in the target repo's workflow] -->|reads the check run| GH
```

| part | job | what it must never do |
|---|---|---|
| [`webhook.py`](../mergeguard/app/webhook.py) | check the signature, record the delivery, queue a job, answer | call GitHub, or store anything unsigned |
| [`store.py`](../mergeguard/app/store.py) | deliveries, jobs, results and the parse cache, in SQLite | hold source code |
| [`worker.py`](../mergeguard/app/worker.py) | take one job at a time and see it through | die because one job failed |
| [`analysis.py`](../mergeguard/app/analysis.py) | read the PR over the API, parse, run S1 | run PR code, or raise instead of answering "full" |
| [`github_app.py`](../mergeguard/app/github_app.py) | log in as the App, make API calls | send a token anywhere but `api.github.com` |
| [`publish.py`](../mergeguard/app/publish.py) | write the check run people and CI read | conclude anything but "neutral" |
| [`mergeguard_ci.py`](../ci/mergeguard_ci.py) | check the selection and run pytest | trust a selection it cannot verify |

**The server decides and the target repo's CI runs.** PR code only ever runs in the target repo's own GitHub
Actions job, where it would have run anyway.

## The research pipeline

| step | module | output |
|---|---|---|
| list PRs | `pr_lister.py`, `github_client.py` | PRs, commits and changed files |
| replay suites | `dispatcher.py`, `replay/` | GitHub Actions runs in a fork |
| collect | `harvester.py`, `parser.py` | validated test results |
| label and split | `labeller.py` | PR-caused failures; the frozen dev/held-out split |
| scan imports | `imports.py` | an import graph per commit |
| score | `evaluate.py`, `heldout.py`, `risk_report.py`, `curve.py` | [reports/](reports/) |

Its database, `data/mergeguard.sqlite`, is separate from the App's and is described in [DATA.md](DATA.md).
Neither database is in git.

## Main choices

| choice | why | cost |
|---|---|---|
| Import rules, not a model | cheap, explainable, and too few failures to train on | blind to anything not imported |
| Files, not single tests | listing tests means collecting them, which runs PR code | coarser selections |
| SQLite and one worker thread | no service to run or pay for; the queue survives a restart | one job at a time, one machine |
| A check run as the message to CI | GitHub stores it and records which App wrote it | CI has to poll for it |
| Fallback inside the CI step | it works even when the server is gone | up to 3 minutes of waiting |

The options rejected are in [ALTERNATIVES.md](ALTERNATIVES.md); the reasoning is in
[DECISIONS.md](DECISIONS.md), mainly D-014, D-015 and D-019.
