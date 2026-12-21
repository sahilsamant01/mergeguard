# Held-out result: Textualize/rich

Scored once, 2026-12-21T08:07:35Z, by `python -m mergeguard.heldout` (decision D-016) at commit `963509146299039192ea814bccf17749f527e1d8`, selector digest `3dec4c5342c9`. This file is rebuilt from the stored run, never re-scored.

## Headline
S1 caught all 4 held-out failing commits while saving 24.4% of test time. With n = 4 this only shows recall above about 47% at 95% confidence.

- Held-out: 43 PR head commits with a full run; 4 with a PR-induced failure, in 3 PRs. S1 fully caught 3 of those PRs.

## Every strategy on held-out
Random rows are exact expectations. Rows other than S1 are reported, not used to choose anything.

| strategy | time saved | fallback to full | commits caught | commit recall | PRs fully caught |
|---|---|---|---|---|---|
| A: full suite | 0.0% | 43 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| random 5% of test files | 93.5% | 0 of 43 | 0.26 of 4 | 6.5% | 0.13 of 3 |
| random 10% of test files | 88.7% | 0 of 43 | 0.45 of 4 | 11.3% | 0.24 of 3 |
| random 20% of test files | 79.0% | 0 of 43 | 0.84 of 4 | 21.0% | 0.46 of 3 |
| random 30% of test files | 69.4% | 0 of 43 | 1.23 of 4 | 30.6% | 0.71 of 3 |
| random 50% of test files | 50.0% | 0 of 43 | 2 of 4 | 50.0% | 1.25 of 3 |
| random 70% of test files | 29.0% | 0 of 43 | 2.84 of 4 | 71.0% | 1.92 of 3 |
| random 90% of test files | 9.7% | 0 of 43 | 3.61 of 4 | 90.3% | 2.62 of 3 |
| random 100% of test files | 0.0% | 0 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| C: near L0 | 23.6% | 32 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| C: near L1 | 32.0% | 28 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| C: near L2 | 0.0% | 27 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| C: near L3 | 0.0% | 27 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| D: imports depth 1 | 28.0% | 28 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| D: imports depth 2 | 4.9% | 28 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| D: imports depth 3 | 0.4% | 28 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| D: imports depth 1 + near L2 | 0.0% | 27 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| S1 part: D1 + tree readers | 28.0% | 28 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| S1: D1 + tree readers + hub 15% | 24.4% | 32 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| S1 with hub 5% | 22.2% | 33 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| S1 with hub 10% | 22.2% | 33 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| S1 with hub 25% | 26.2% | 31 of 43 | 4 of 4 | 100.0% | 3 of 3 |
| S1 with hub 40% | 28.0% | 30 of 43 | 4 of 4 | 100.0% | 3 of 3 |

## Dev beside held-out
| strategy | dev saved | dev caught | held-out saved | held-out caught |
|---|---|---|---|---|
| A: full suite | 0.0% | 7 of 7 | 0.0% | 4 of 4 |
| random 5% of test files | 93.6% | 0.45 of 7 | 93.5% | 0.26 of 4 |
| random 10% of test files | 88.7% | 0.79 of 7 | 88.7% | 0.45 of 4 |
| random 20% of test files | 79.1% | 1.47 of 7 | 79.0% | 0.84 of 4 |
| random 30% of test files | 69.4% | 2.15 of 7 | 69.4% | 1.23 of 4 |
| random 50% of test files | 50.0% | 3.50 of 7 | 50.0% | 2 of 4 |
| random 70% of test files | 29.0% | 4.97 of 7 | 29.0% | 2.84 of 4 |
| random 90% of test files | 9.7% | 6.32 of 7 | 9.7% | 3.61 of 4 |
| random 100% of test files | 0.0% | 7 of 7 | 0.0% | 4 of 4 |
| C: near L0 | 54.8% | 7 of 7 | 23.6% | 4 of 4 |
| C: near L1 | 59.6% | 7 of 7 | 32.0% | 4 of 4 |
| C: near L2 | 1.5% | 7 of 7 | 0.0% | 4 of 4 |
| C: near L3 | 1.5% | 7 of 7 | 0.0% | 4 of 4 |
| D: imports depth 1 | 43.0% | 7 of 7 | 28.0% | 4 of 4 |
| D: imports depth 2 | 14.7% | 7 of 7 | 4.9% | 4 of 4 |
| D: imports depth 3 | 8.6% | 7 of 7 | 0.4% | 4 of 4 |
| D: imports depth 1 + near L2 | 1.5% | 7 of 7 | 0.0% | 4 of 4 |
| S1 part: D1 + tree readers | 43.0% | 7 of 7 | 28.0% | 4 of 4 |
| S1: D1 + tree readers + hub 15% | 41.5% | 7 of 7 | 24.4% | 4 of 4 |
| S1 with hub 5% | 39.2% | 7 of 7 | 22.2% | 4 of 4 |
| S1 with hub 10% | 39.8% | 7 of 7 | 22.2% | 4 of 4 |
| S1 with hub 25% | 41.5% | 7 of 7 | 26.2% | 4 of 4 |
| S1 with hub 40% | 42.0% | 7 of 7 | 28.0% | 4 of 4 |

## Fallbacks of S1 on held-out
- empty selection 13, hub module changed 4, unmapped file (config) 2, unmapped file (other) 13

## Caveats
- rich's held-out failures (PRs #4133, #4142, #4146) were seen in pilot steps 6-7, before the split existed (D-010). No selector existed then, so nothing was tuned on them, but they were not unseen.
- The tree-reader part of S1 came from studying the dev misses (D-015). Its dev score is optimistic by construction; this held-out score is the honest one.
- Held-out has very few failing commits. Nothing here supports a recall claim near 99%: that needs about 300 held-out failing commits.
- Held-out is now spent. Any later selector can be reported on it only as "seen held-out".
