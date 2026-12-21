# Risk score on dev data: Textualize/rich

Generated 2026-12-21T15:09:37Z by `python -m mergeguard.risk_report` from `data/mergeguard.sqlite` (decision D-018). **Dev only, and it describes; it claims nothing.** The weights were written in D-018 before any dev commit was scored. With this few failing commits, one commit moves every figure a lot.

## Data
- Ranking set: 133 labelable dev commits (head and base both have a full run); 7 of them have a PR-induced failure.
- Gate set: all 133 dev commits with a full run (the same set as the baselines report).

## Ranking: failing commits among the highest-scored
Ties at the cut are shared out by exact expectation over a random tie-break.

| scorer | top 10% (14 commits) | top 25% (34 commits) | top 50% (67 commits) |
|---|---|---|---|
| risk score (D-018) | 0 of 7 | 0.6 of 7 | 2.5 of 7 |
| (a) source lines changed | 0 of 7 | 0 of 7 | 5.9 of 7 |
| (b) files changed | 0 of 7 | 0.5 of 7 | 4.2 of 7 |
| (c) random (expectation) | 0.7 of 7 | 1.8 of 7 | 3.5 of 7 |

Exact one-sided 95% lower bound for the share of failing commits the risk score puts in its top 25%, from 0 of 7 (rounded down): 0%.

## Bands
| band | commits (ranking set) | failing commits |
|---|---|---|
| low | 28 | 0 |
| medium | 77 | 7 |
| high | 28 | 0 |

## Gate: S1, but the full suite at or above a threshold
50 is the a-priori threshold (D-018); 30 and 70 are shown beside it.

| strategy | time saved | median saved per commit | fallback to full | commits caught | commit recall | cases caught | PRs fully caught |
|---|---|---|---|---|---|---|---|
| S1 alone | 41.5% | 0.0% | 76 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| S1 + full at risk >= 30 | 32.7% | 0.0% | 89 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| S1 + full at risk >= 50 | 40.4% | 0.0% | 78 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |
| S1 + full at risk >= 70 | 41.5% | 0.0% | 76 of 133 | 7 of 7 | 100.0% | 15 of 15 | 2 of 2 |

## Failing commits and their scores
| commit | score | band | reasons |
|---|---|---|---|
| `c3ba027c6a` | 43 | medium | widely imported source changed 25, source lines changed 13, source files changed 5 |
| `1ee3fb6561` | 25 | medium | source lines changed 15, source files changed 5, test files changed 5 |
| `33d56f1afa` | 25 | medium | source lines changed 15, source files changed 5, test files changed 5 |
| `69cee6e1be` | 25 | medium | source lines changed 15, source files changed 5, test files changed 5 |
| `9d0417b6d9` | 25 | medium | source lines changed 15, source files changed 5, test files changed 5 |
| `b4a85f5a1b` | 25 | medium | source lines changed 15, source files changed 5, test files changed 5 |
| `f261bfa863` | 24 | medium | source lines changed 14, source files changed 5, test files changed 5 |
