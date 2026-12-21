# Risk score on dev data: sympy/sympy

Generated 2026-12-21T15:09:35Z by `python -m mergeguard.risk_report` from `data/mergeguard.sqlite` (decision D-018). **Dev only, and it describes; it claims nothing.** The weights were written in D-018 before any dev commit was scored. With this few failing commits, one commit moves every figure a lot.

## Data
- Ranking set: 55 labelable dev commits (head and base both have a full run); 8 of them have a PR-induced failure.
- Gate set: all 367 dev commits with a full run (the same set as the baselines report).

## Ranking: failing commits among the highest-scored
Ties at the cut are shared out by exact expectation over a random tie-break.

| scorer | top 10% (6 commits) | top 25% (14 commits) | top 50% (28 commits) |
|---|---|---|---|
| risk score (D-018) | 1 of 8 | 1 of 8 | 5.3 of 8 |
| (a) source lines changed | 0 of 8 | 1 of 8 | 4 of 8 |
| (b) files changed | 0 of 8 | 0.3 of 8 | 3.9 of 8 |
| (c) random (expectation) | 0.9 of 8 | 2.0 of 8 | 4.1 of 8 |

Exact one-sided 95% lower bound for the share of failing commits the risk score puts in its top 25%, from 1 of 8 (rounded down): 1%.

## Bands
| band | commits (ranking set) | failing commits |
|---|---|---|
| low | 7 | 0 |
| medium | 41 | 7 |
| high | 7 | 1 |

## Gate: S1, but the full suite at or above a threshold
50 is the a-priori threshold (D-018); 30 and 70 are shown beside it.

| strategy | time saved | median saved per commit | fallback to full | commits caught | commit recall | cases caught | PRs fully caught |
|---|---|---|---|---|---|---|---|
| S1 alone | 72.3% | 94.9% | 79 of 367 | 8 of 8 | 100.0% | 17 of 36 | 10 of 10 |
| S1 + full at risk >= 30 | 26.4% | 0.0% | 273 of 367 | 8 of 8 | 100.0% | 35 of 36 | 10 of 10 |
| S1 + full at risk >= 50 | 60.1% | 92.8% | 136 of 367 | 8 of 8 | 100.0% | 17 of 36 | 10 of 10 |
| S1 + full at risk >= 70 | 70.3% | 94.5% | 89 of 367 | 8 of 8 | 100.0% | 17 of 36 | 10 of 10 |

## Failing commits and their scores
| commit | score | band | reasons |
|---|---|---|---|
| `1121a8da71` | 58 | high | widely imported source changed 25, source lines changed 23, source files changed 5, test files changed 5 |
| `3258585b34` | 34 | medium | source lines changed 14, widely imported source changed 10, source files changed 5, test files changed 5 |
| `01a8cd73c5` | 33 | medium | source lines changed 23, source files changed 5, test files changed 5 |
| `2429844145` | 33 | medium | source lines changed 28, source files changed 5 |
| `30d9d169da` | 33 | medium | source lines changed 23, source files changed 5, test files changed 5 |
| `2f20736566` | 30 | medium | source lines changed 10, widely imported source changed 10, source files changed 5, test files changed 5 |
| `04ac4b4205` | 27 | medium | source lines changed 17, source files changed 5, test files changed 5 |
| `b47482db56` | 27 | medium | source lines changed 17, source files changed 5, test files changed 5 |
