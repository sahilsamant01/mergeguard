# Live demo: MergeGuard on real GitHub (2026-12-22)

The App `mergeguard-dev-sahil` was installed on the public repo
[sahilsamant01/mergeguard-demo](https://github.com/sahilsamant01/mergeguard-demo): 8 small modules, each with its
own test file, and a workflow that runs [the CI step](../../ci/mergeguard_ci.py). The server ran on a laptop,
behind a smee.io relay. Setup: [SETUP_APP.md](../SETUP_APP.md). Decision: D-019, "As built, 6e".

![The live demo as a 27-second GIF](demo.gif)

The GIF is built from the screenshots on this page and the CI log lines below by
[scripts/make_demo_gif.py](../../scripts/make_demo_gif.py). PR #5's long log line is wrapped onto two lines.

## One module changed: one test file runs

[PR #1](https://github.com/sahilsamant01/mergeguard-demo/pull/1) changes `calc/text.py` and its test.
MergeGuard's check run selects `tests/test_text.py` out of 8 test files, and shows the risk as a label only:

![PR 1: MergeGuard's check run, Run 1 of 8 test files](1-check-run-selects-one-file.jpg)

## A widely imported module changed: the full suite runs

[PR #2](https://github.com/sahilsamant01/mergeguard-demo/pull/2) changes `calc/__init__.py`, which every
module sits under, so MergeGuard chooses the full suite and says why:

![PR 2: MergeGuard's check run, Run the full suite: hub module changed](2-check-run-hub-full-suite.jpg)

## What the CI step printed

GitHub shows workflow logs only to signed-in users, so these are the lines from each run's log, unedited
(timestamps in UTC, fractions of a second removed; PR #5's step header shown without its `##[group]` marker):

```text
PR #1  calc/text.py
2026-12-22T17:26:00Z MergeGuard: running 1 selected test file (selected)
2026-12-22T17:26:00Z 1 passed in 0.01s

PR #2  calc/__init__.py
2026-12-22T17:30:54Z MergeGuard: running the full suite: MergeGuard chose the full suite: hub module changed
2026-12-22T17:30:55Z 9 passed in 0.02s

PR #3  pyproject.toml
2026-12-22T17:30:51Z MergeGuard: running the full suite: MergeGuard chose the full suite: unmapped file (config)
2026-12-22T17:30:52Z 9 passed in 0.02s

PR #4  README.md only
2026-12-22T17:30:47Z MergeGuard: running the full suite: MergeGuard chose the full suite: empty selection
2026-12-22T17:30:47Z 9 passed in 0.01s

PR #5  calc/text.py, with the MergeGuard server switched off
2026-12-22T17:33:59Z Run python ci/mergeguard_ci.py -q
2026-12-22T17:37:03Z MergeGuard: running the full suite: no MergeGuard result in time
2026-12-22T17:37:04Z 9 passed in 0.02s
```

- **PR #5 is the safety case.** No check run arrived, so the CI step waited its 3 minutes (184 s, the last
  10 s poll included) and ran everything, saying why.
- PRs #2 to #4 ran before the wording fix in D-020 (7a). The CI step now prints
  `running the full suite: hub module changed (MergeGuard's choice)`.

## Recording a 60-second video (optional)

With the server and relay running ([SETUP_APP.md](../SETUP_APP.md), step 8), record the screen:

1. **0-10 s:** the demo repo's `calc/` folder: eight modules, eight test files.
2. **10-20 s:** edit `calc/units.py` on a new branch and open a pull request.
3. **20-30 s:** the server terminal logs the webhook; the PR shows the **MergeGuard** check in progress.
4. **30-40 s:** open the check run: "Run 1 of 8 test files", and the reason.
5. **40-55 s:** open the **tests** job log: `running 1 selected test file`, `1 passed`.
6. **55-60 s:** say the safety rule: anything unsure, slow or down means the full suite.
