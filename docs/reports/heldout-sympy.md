# Held-out result: sympy/sympy

Scored once, 2026-12-21T08:06:52Z, by `python -m mergeguard.heldout` (decision D-016) at commit `4aede4593e835c941e3d65594ff27a7da9128ae0`, selector digest `3dec4c5342c9`. This file is rebuilt from the stored run, never re-scored.

## Headline
S1 caught all 4 held-out failing commits while saving 66.9% of test time. With n = 4 this only shows recall above about 47% at 95% confidence.

- Held-out: 139 PR head commits with a full run; 4 with a PR-induced failure, in 3 PRs. S1 fully caught 3 of those PRs.

## Every strategy on held-out
Random rows are exact expectations. Rows other than S1 are reported, not used to choose anything.

| strategy | time saved | fallback to full | commits caught | commit recall | PRs fully caught |
|---|---|---|---|---|---|
| A: full suite | 0.0% | 139 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| random 5% of test files | 95.0% | 0 of 139 | 0.20 of 4 | 5.0% | 0.10 of 3 |
| random 10% of test files | 90.0% | 0 of 139 | 0.40 of 4 | 10.0% | 0.21 of 3 |
| random 20% of test files | 79.9% | 0 of 139 | 0.80 of 4 | 20.0% | 0.44 of 3 |
| random 30% of test files | 69.9% | 0 of 139 | 1.20 of 4 | 30.1% | 0.69 of 3 |
| random 50% of test files | 50.0% | 0 of 139 | 2.00 of 4 | 50.0% | 1.25 of 3 |
| random 70% of test files | 29.9% | 0 of 139 | 2.80 of 4 | 70.1% | 1.89 of 3 |
| random 90% of test files | 9.9% | 0 of 139 | 3.61 of 4 | 90.1% | 2.62 of 3 |
| random 100% of test files | 0.0% | 0 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| C: near L0 | 70.1% | 40 of 139 | 2 of 4 | 50.0% | 2 of 3 |
| C: near L1 | 78.3% | 27 of 139 | 2 of 4 | 50.0% | 2 of 3 |
| C: near L2 | 78.7% | 21 of 139 | 2 of 4 | 50.0% | 2 of 3 |
| C: near L3 | 77.0% | 21 of 139 | 2 of 4 | 50.0% | 2 of 3 |
| D: imports depth 1 | 68.1% | 24 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| D: imports depth 2 | 21.2% | 23 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| D: imports depth 3 | 7.1% | 23 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| D: imports depth 1 + near L2 | 68.2% | 21 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| S1 part: D1 + tree readers | 68.0% | 24 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| S1: D1 + tree readers + hub 15% | 66.9% | 35 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| S1 with hub 5% | 57.1% | 59 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| S1 with hub 10% | 59.9% | 54 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| S1 with hub 25% | 67.3% | 34 of 139 | 4 of 4 | 100.0% | 3 of 3 |
| S1 with hub 40% | 67.6% | 31 of 139 | 4 of 4 | 100.0% | 3 of 3 |

## Dev beside held-out
| strategy | dev saved | dev caught | held-out saved | held-out caught |
|---|---|---|---|---|
| A: full suite | 0.0% | 8 of 8 | 0.0% | 4 of 4 |
| random 5% of test files | 94.9% | 1.01 of 8 | 95.0% | 0.20 of 4 |
| random 10% of test files | 89.9% | 1.86 of 8 | 90.0% | 0.40 of 4 |
| random 20% of test files | 79.9% | 3.17 of 8 | 79.9% | 0.80 of 4 |
| random 30% of test files | 69.9% | 4.20 of 8 | 69.9% | 1.20 of 4 |
| random 50% of test files | 50.0% | 5.75 of 8 | 50.0% | 2.00 of 4 |
| random 70% of test files | 29.9% | 6.87 of 8 | 29.9% | 2.80 of 4 |
| random 90% of test files | 10.0% | 7.68 of 8 | 9.9% | 3.61 of 4 |
| random 100% of test files | 0.0% | 8 of 8 | 0.0% | 4 of 4 |
| C: near L0 | 53.0% | 3 of 8 | 70.1% | 2 of 4 |
| C: near L1 | 78.6% | 2 of 8 | 78.3% | 2 of 4 |
| C: near L2 | 81.9% | 3 of 8 | 78.7% | 2 of 4 |
| C: near L3 | 80.8% | 3 of 8 | 77.0% | 2 of 4 |
| D: imports depth 1 | 73.7% | 6 of 8 | 68.1% | 4 of 4 |
| D: imports depth 2 | 35.8% | 6 of 8 | 21.2% | 4 of 4 |
| D: imports depth 3 | 16.3% | 8 of 8 | 7.1% | 4 of 4 |
| D: imports depth 1 + near L2 | 74.1% | 6 of 8 | 68.2% | 4 of 4 |
| S1 part: D1 + tree readers | 73.3% | 8 of 8 | 68.0% | 4 of 4 |
| S1: D1 + tree readers + hub 15% | 72.3% | 8 of 8 | 66.9% | 4 of 4 |
| S1 with hub 5% | 62.9% | 8 of 8 | 57.1% | 4 of 4 |
| S1 with hub 10% | 69.5% | 8 of 8 | 59.9% | 4 of 4 |
| S1 with hub 25% | 72.8% | 8 of 8 | 67.3% | 4 of 4 |
| S1 with hub 40% | 72.9% | 8 of 8 | 67.6% | 4 of 4 |

## Fallbacks of S1 on held-out
- empty selection 12, hub module changed 11, unmapped file (config) 3, unmapped file (other) 9

## Caveats
- The tree-reader part of S1 came from studying the dev misses (D-015). Its dev score is optimistic by construction; this held-out score is the honest one.
- Held-out has very few failing commits. Nothing here supports a recall claim near 99%: that needs about 300 held-out failing commits.
- Held-out is now spent. Any later selector can be reported on it only as "seen held-out".
