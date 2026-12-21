# Baselines on dev data: Textualize/rich

Generated 2026-12-21T08:00:31Z by `python -m mergeguard.evaluate` from `data/mergeguard.sqlite` (decision D-013). **Dev only.** Held-out is refused by the code, so nothing here is a claim.

## Data
- 133 dev PR commits with a full attempt-1 run (the time set); 7 of them have a PR-induced failure (the recall set, labels per D-012).
- Summed test time per commit: median 4 s. pytest wall time: median 7 s.
- A selector picks test files from the changed files and the test files present; it never sees outcomes or durations.

## Time saved against recall
Time saved is pooled over commits: 1 - (selected test time / full test time). Recall counts a failing commit as caught when at least one of its failing tests is in a selected file. Random rows are exact expectations.

| strategy | time saved | median saved per commit | fallback to full | commits caught | commit recall | cases caught | PRs fully caught |
|---|---|---|---|---|---|---|---|
| A: full suite | 0.0% | 0.0% | 133 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| random 5% of test files | 93.6% | 93.5% | 0 of 133 | 0.45 of 7 | 6.5% | 0.97 of 15 | 0.06 of 2 |
| random 10% of test files | 88.7% | 88.7% | 0 of 133 | 0.79 of 7 | 11.3% | 1.69 of 15 | 0.11 of 2 |
| random 20% of test files | 79.1% | 79.0% | 0 of 133 | 1.47 of 7 | 21.0% | 3.15 of 15 | 0.21 of 2 |
| random 30% of test files | 69.4% | 69.4% | 0 of 133 | 2.15 of 7 | 30.6% | 4.60 of 15 | 0.31 of 2 |
| random 50% of test files | 50.0% | 50.0% | 0 of 133 | 3.50 of 7 | 50.0% | 7.50 of 15 | 0.52 of 2 |
| random 70% of test files | 29.0% | 29.0% | 0 of 133 | 4.97 of 7 | 71.0% | 10.65 of 15 | 0.84 of 2 |
| random 90% of test files | 9.7% | 9.7% | 0 of 133 | 6.32 of 7 | 90.3% | 13.55 of 15 | 1.45 of 2 |
| random 100% of test files | 0.0% | 0.0% | 0 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| C: near L0 | 54.8% | 82.2% | 56 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| C: near L1 | 59.6% | 84.3% | 48 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| C: near L2 | 1.5% | 0.0% | 45 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| C: near L3 | 1.5% | 0.0% | 45 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| D: imports depth 1 | 43.0% | 7.3% | 48 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| D: imports depth 2 | 14.7% | 0.0% | 48 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| D: imports depth 3 | 8.6% | 0.0% | 48 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| D: imports depth 1 + near L2 | 1.5% | 0.0% | 45 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| S1 part: D1 + tree readers | 43.0% | 7.3% | 48 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| S1: D1 + tree readers + hub 15% | 41.5% | 0.0% | 76 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| S1 with hub 5% | 39.2% | 0.0% | 80 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| S1 with hub 10% | 39.8% | 0.0% | 79 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| S1 with hub 25% | 41.5% | 0.0% | 76 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| S1 with hub 40% | 42.0% | 0.0% | 73 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |

With 7 failing commits, one commit moves recall by 14 points. Even 100% here bounds true recall only above 57% (rule of three), and this is dev data the rules were designed next to.

## Fallbacks of the path and import rules
- C: near L0: empty selection 27, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- C: near L1: empty selection 19, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- C: near L2: empty selection 16, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- C: near L3: empty selection 16, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- D: imports depth 1: empty selection 19, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- D: imports depth 2: empty selection 19, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- D: imports depth 3: empty selection 19, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- D: imports depth 1 + near L2: empty selection 16, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- S1 part: D1 + tree readers: empty selection 19, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- S1: D1 + tree readers + hub 15%: empty selection 19, hub module changed 28, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- S1 with hub 5%: empty selection 19, hub module changed 32, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- S1 with hub 10%: empty selection 19, hub module changed 31, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- S1 with hub 25%: empty selection 19, hub module changed 28, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.
- S1 with hub 40%: empty selection 19, hub module changed 25, unmapped file (config) 29. A "docs-only runs nothing" policy (not adopted) would save 11.7% more test time.

## Missed failing commits (dev)
| strategy | commit | failing tests not selected |
|---|---|---|

## End-to-end
Install, checkout and collection are not saved: the median replay job takes 37 s, of which pytest is 7 s. Saving a fraction f of test time saves about f x pytest time of the job, so the job-level saving is about 19% of the test-time figure. (Test time is summed per test; under pytest-xdist the wall clock is shorter.)
