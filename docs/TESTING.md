# Testing

```bash
uv sync
uv run pytest -n auto
```

`-n auto` spreads the tests over the CPU cores; leave it out to run them one at a time. There are 737 tests. They
need no GitHub account, no secrets and no research database: GitHub is replaced by fakes, and databases are made
in temporary folders.

## What is covered

| area | test files | what they pin down |
|---|---|---|
| the App | `test_app_*.py` | signatures, replays, bad input, every fallback, login, token limits, check runs |
| the CI step | `test_ci_script.py` | each reason to refuse a selection, and the timeout |
| the selector | `test_selector.py`, `test_imports.py`, `test_risk.py` | S1's rules, import parsing, the frozen risk weights |
| the evaluation | `test_evaluate.py`, `test_heldout.py`, `test_testsets.py`, `test_curve.py` | scoring, held-out scored only once, the charts |
| the data pipeline | `test_db.py`, `test_pr_lister.py`, `test_github_client.py`, `test_dispatcher.py`, `test_harvester.py`, `test_parser.py`, `test_labeller.py`, `test_replay_*.py`, `test_run_commit_validation.py` | migrations, hostile archives, strict parsing, labels, never sending a commit twice |

`test_app_end_to_end.py` joins the real pieces: a signed webhook goes in, the worker analyses it, and the CI
step's own code reads the result. Only GitHub is faked.

## Do the tests catch bugs?

Passing tests can still be weak, so most build steps ended with a mutation check: break the code on purpose, one
small change at a time, and see whether a test fails. Mutants that survived led to new tests, or were shown to
make no difference. Some examples from [DECISIONS.md](DECISIONS.md):

| part | caught |
|---|---|
| worker, publisher and CI step (6d) | 38 of 38 |
| analysis (6c) | 21 of 22 |
| webhook receiver (6a) | 21 of 21 |
| curves (7b) | 20 of 20 |

The mutants were made by hand for each step. There is no mutation tool in the repo to re-run.

## Tested live

On 2026-12-22 the App ran against five real PRs on the demo repo: one selection, three kinds of full suite, and
one with the server off. The evidence is in [demo/README.md](demo/README.md).

## Two different questions

The tests show that the code does what it is meant to do. They do not show that S1 picks the right tests; that is
what the replay on real PRs measured, in [reports/](reports/).

## Not tested

- PRs from forks, live.
- Load: many PRs at once, or a very large repo's first scan.
- The server on anything but macOS.
- This repo has no CI of its own, so the tests are run by hand.
