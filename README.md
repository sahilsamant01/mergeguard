# MergeGuard

Predicts pull request risk and selects which tests to run.

**[Website: explore the real pull requests and results](https://sahilsamant01.github.io/mergeguard/)**

MergeGuard is a GitHub App. When a pull request opens, it reads the changed files over the GitHub API,
works out which test files can be affected, and posts a check run saying "run these" or "run
everything, because …". A small CI step then runs exactly that. When MergeGuard is unsure, slow or
down, the full suite runs. It never skips tests silently and never blocks a merge.

## The result, on real history

The selector, **S1**, was built and tuned on one set of pull requests, frozen, and then scored **once** on
held-out pull requests it had never seen. Scoring means replaying each PR commit's real test suite in
GitHub Actions and checking whether S1's smaller selection would still have caught the failures the full
suite caught.

| repo | held-out PR commits | test time saved | failing commits caught | ran the full suite anyway | 95% lower bound on recall |
|---|---|---|---|---|---|
| sympy/sympy | 139 | **66.9%** | **4 of 4** | 35 (25%) | about 47% |
| Textualize/rich | 43 | 24.4% | 4 of 4 | 32 (74%) | about 47% |

**Against the baselines, held-out:**

| strategy | sympy: time saved | sympy: caught | rich: time saved | rich: caught |
|---|---|---|---|---|
| full suite | 0% | 4 of 4 | 0% | 4 of 4 |
| random test files, at about S1's saving | 69.9% | 1.2 of 4 | 29.0% | 2.8 of 4 |
| path rule (C), best level | 78.7% | 2 of 4 | 32.0% | 4 of 4 |
| direct importers only (D1) | 68.1% | 4 of 4 | 28.0% | 4 of 4 |
| **S1** (D1 + tree readers + hub fallback) | **66.9%** | **4 of 4** | **24.4%** | **4 of 4** |

Random rows are exact expectations, not samples. "Best level" is the path rule's level with the most time
saved on held-out, which flatters it. Every strategy, with every level and threshold, is in the reports.

![sympy: test time saved against failing commits caught, dev and held-out](docs/reports/curve-sympy.svg)

**What this shows:**
- **On sympy, S1 cut test time by two thirds and still caught every held-out failure.** Picking random test
  files to save the same time catches about 1.2 of the 4. On the curve, S1 sits far above the random line;
  the simpler path rule (C) saves a little more but misses half the failures.
- **On held-out, S1 does no better than its own core rule.** Direct importers alone (D1) also caught 4 of
  4 on sympy and saved slightly more (68.1% against 66.9%). S1's extra parts, the tree readers and the hub
  fallback, were added because D1 missed 2 of 8 failures on dev. On held-out they cost 1.2 points of saving
  and caught nothing extra. They are insurance that has not yet paid off, and 4 failures are too few to say
  whether it ever would.
- **What this does not show: that S1 is safe.** S1 missed none of the held-out failures, but with only 4
  failing commits per repo the data shows recall above about 47% at 95% confidence. Pooling both repos
  (8 of 8 caught) raises that to about 69%; the repos differ, so the per-repo figures stay the main
  result. This project's own bar is 99% before claiming safety, which would need roughly 300 held-out
  failing commits. That is why the full suite stays the default whenever anything is
  in doubt.
- **On rich, S1 is not the best rule.** The simpler path rule also catches all 4 and saves more (32.0%
  against 24.4%; [curve](docs/reports/curve-rich.svg)). S1 was chosen on sympy, where the path rule misses.
  Rich's suite also takes about 4 s, so saving any of it matters little.
- **Test time is not CI time.** Checkout, install and collection still run. For sympy, test time is about
  61% of a CI job, so 66.9% of test time is roughly 40% of the job.

Every number above is in [docs/reports/heldout-sympy.md](docs/reports/heldout-sympy.md) and
[heldout-rich.md](docs/reports/heldout-rich.md), rebuilt from the stored run and never re-scored. How the
selector was built: [DECISIONS.md](docs/DECISIONS.md), D-013 to D-016.

## It works on real GitHub

Installed on a small public demo repo, [sahilsamant01/mergeguard-demo](https://github.com/sahilsamant01/mergeguard-demo)
(8 modules, 8 test files):

| PR | what changed | MergeGuard's check run | what CI ran | decision time |
|---|---|---|---|---|
| [#1](https://github.com/sahilsamant01/mergeguard-demo/pull/1) | one module and its test | Run 1 of 8 test files | `tests/test_text.py` only | 13 s |
| [#2](https://github.com/sahilsamant01/mergeguard-demo/pull/2) | the package's `__init__.py` | Run the full suite: hub module changed | all 9 tests | 6 s |
| [#3](https://github.com/sahilsamant01/mergeguard-demo/pull/3) | `pyproject.toml` | Run the full suite: unmapped file (config) | all 9 tests | 7 s |
| [#4](https://github.com/sahilsamant01/mergeguard-demo/pull/4) | README only | Run the full suite: empty selection | all 9 tests | 7 s |
| [#5](https://github.com/sahilsamant01/mergeguard-demo/pull/5) | one module, **server switched off** | none | all 9 tests, after a 3-minute wait | n/a |

Decision time is from the webhook arriving to the check run being published. Screenshots and the CI
logs: [docs/demo](docs/demo/README.md).

![Demo: MergeGuard picks 1 of 8 test files, runs the full suite when unsure, and falls back when its server is off](docs/demo/demo.gif)

## How it works

```mermaid
flowchart TD
    GH[GitHub: PR opened or pushed] -->|signed webhook| W[Receiver: verify signature, dedupe]
    W --> Q[(SQLite job queue)]
    Q --> K[Worker]
    K -->|read-only API| A[Analysis: parse imports with ast,<br/>never run PR code]
    A --> S[S1 selection + risk label]
    S -->|neutral check run| CI[CI step in the PR's workflow]
    CI --> R{Valid selection<br/>for this commit?}
    R -->|yes| T1[Run the selected test files]
    R -->|no, unsure, or no answer in 3 min| T2[Run the full suite]
```

**The selector, S1** ([selector.py](mergeguard/selector.py)), for each changed file:
1. **Direct importers:** changed test files, plus the test files that directly import a changed module.
2. **Tree readers:** tests that walk or list the filesystem, added whenever source changes, because they
   can read any file without importing it.
3. **Hub fallback:** if a changed module is directly imported by at least 15% of the test files, run
   everything.

Anything it cannot map (config files, other unknown files, deleted or renamed source files, a change it
cannot parse, an empty selection) means the full suite, with the reason written in the check run.

**The risk score** ([risk.py](mergeguard/risk.py)) is a points score from the change (lines, files,
widely imported modules, test changes). On dev data it ranked failing commits **no better than random**,
so it is shown as a label only and changes nothing about which tests run (D-018).

## Safety design

The full list of threats and defences is in [THREAT.md](docs/THREAT.md). The main ones:

- **It never runs code from a pull request.** It reads files over the API and parses them with Python's
  `ast`. Every blob is checked against its git hash, and only the parsed imports are cached, never source.
- **Every webhook's signature is verified** (HMAC-SHA256, constant-time compare). Bodies are size-capped
  and deliveries de-duplicated.
- **Least privilege:** checks write, contents read, pull requests read, metadata read. Each installation
  token is narrowed to the one repo and expires within the hour. The private key must live outside the
  project folder, or it is refused.
- **Every doubt means the full suite:** a moved head, a truncated tree, a GitHub error, an internal error,
  or a selection the CI step cannot verify (a missing file, a path outside the checkout, a name that looks
  like a pytest option).
- **It never blocks a merge.** The check run's conclusion is always "neutral".

## How it was measured

1. **Data:** PRs from sympy and rich, each PR commit's full test suite replayed in GitHub Actions on my
   forks (public repos on standard runners are free). A failure counts only if the PR caused it: the test
   fails on the PR's commit in two separate runs, and passed (or did not exist) on its base. Flaky and
   environment failures are excluded (the `pr_induced_failure` view).
2. **Split by time, before looking:** each repo's PRs were ordered by creation date and the newest 30%
   were held out, then the split was frozen (the database refuses changes to it). Every held-out PR is
   newer than every dev PR: sympy's dev PRs end on 2026-08-09 and its held-out PRs start later that day;
   rich's split at 2026-04-23/24. Splitting by PR keeps a PR's near-identical commits on one side. The
   held-out set was scored once and cannot be reused (D-016). One caveat: rich's 4 held-out failures were
   looked at during the pilot, before the split existed and before any selector did (D-010).
3. **Baselines first:** random test files (exact expectations), a path-name rule (C) and import depths
   (D) were all scored before S1 was built, and S1 had to beat them on dev.
4. **No leakage:** a selector receives only the commit's changed files, its test files and its own import
   map, parsed at that commit. It never sees test outcomes, durations or any other commit; those are used
   only afterwards, to score it. The hub threshold (15%) is a safety prior, not a tuned value. The
   tree-reader rule came from studying dev misses, which is why the held-out score, not the dev score, is
   the one reported.

The dev set had 367 sympy and 133 rich PR commits; held-out had 139 and 43.

## Limitations

- **Too few failures to claim safety:** 4 held-out failing commits per repo. Recall is only shown above
  about 47%.
- **Two repos, Python only.** S1 relies on Python imports, and it lost to a simpler rule on rich.
- **Pull requests from forks are not tested live.** By design they should work: the App reads a fork PR's
  files by commit through the base repo's API and posts its check run there, and the workflow needs only
  `checks: read`, which a fork PR's read-only token has. GitHub makes maintainers approve workflows from
  first-time contributors.
- **A pull request can edit its own CI.** On `pull_request` events, GitHub runs the PR's own copy of the
  workflow and of `ci/mergeguard_ci.py`, so a malicious PR could change them to skip tests. That is true of
  any CI, and MergeGuard cannot prevent it; require review of changes to `.github/` and `ci/` (for example
  with CODEOWNERS) on the target repo.
- **The risk score is not predictive** on this data. It is kept as a label because the brief asked for
  one, and it is labelled honestly.
- **The server runs on a laptop** behind a smee.io relay for the demo. It is not hosted 24/7: hosting
  would put the App's private key on a third-party machine for a demo that the fallback already covers.

## Run it

- **Tests:** `uv sync`, then `uv run pytest` (744 tests).
- **The GitHub App:** follow [docs/SETUP_APP.md](docs/SETUP_APP.md): register an App with the four
  permissions above, keep the key outside the repo, write `.env`, start a relay and the server, and add
  [ci/example-workflow.yml](ci/example-workflow.yml) to the target repo.
- **The curves:** `uv run python -m mergeguard.curve`, which redraws them from the stored results.

## Where things are

| path | what |
|---|---|
| `mergeguard/selector.py`, `imports.py` | S1 and the import map |
| `mergeguard/evaluate.py`, `heldout.py` | the replay evaluator and the one-time held-out scoring |
| `mergeguard/risk.py` | the risk score (frozen) |
| `mergeguard/app/` | the GitHub App: receiver, queue, worker, analysis, publisher |
| `ci/` | the CI step and an example workflow |
| `replay/` | the replay harness that ran the suites in GitHub Actions |
| `site/` | the website, and the data it shows |
| `docs/DECISIONS.md` | every decision, the options rejected, and the results |
| `docs/reports/` | the dev, held-out and risk reports, and the curves |
