# Baselines on dev data: sympy/sympy

Generated 2026-12-21T08:00:30Z by `python -m mergeguard.evaluate` from `data/mergeguard.sqlite` (decision D-013). **Dev only.** Held-out is refused by the code, so nothing here is a claim.

## Data
- 367 dev PR commits with a full attempt-1 run (the time set); 8 of them have a PR-induced failure (the recall set, labels per D-012).
- Summed test time per commit: median 2,033 s. pytest wall time: median 657 s.
- A selector picks test files from the changed files and the test files present; it never sees outcomes or durations.

## Time saved against recall
Time saved is pooled over commits: 1 - (selected test time / full test time). Recall counts a failing commit as caught when at least one of its failing tests is in a selected file. Random rows are exact expectations.

| strategy | time saved | median saved per commit | fallback to full | commits caught | commit recall | cases caught | PRs fully caught |
|---|---|---|---|---|---|---|---|
| A: full suite | 0.0% | 0.0% | 367 of 367 | 8 of 8 | 100.0% | 36 of 36 | 10 of 10 |
| random 5% of test files | 94.9% | 94.9% | 0 of 367 | 1.01 of 8 | 12.7% | 1.82 of 36 | 1.55 of 10 |
| random 10% of test files | 89.9% | 89.9% | 0 of 367 | 1.86 of 8 | 23.2% | 3.64 of 36 | 2.73 of 10 |
| random 20% of test files | 79.9% | 79.9% | 0 of 367 | 3.17 of 8 | 39.7% | 7.22 of 36 | 4.41 of 10 |
| random 30% of test files | 69.9% | 69.9% | 0 of 367 | 4.20 of 8 | 52.5% | 10.83 of 36 | 5.63 of 10 |
| random 50% of test files | 50.0% | 50.0% | 0 of 367 | 5.75 of 8 | 71.9% | 18.00 of 36 | 7.44 of 10 |
| random 70% of test files | 29.9% | 29.9% | 0 of 367 | 6.87 of 8 | 85.9% | 25.22 of 36 | 8.76 of 10 |
| random 90% of test files | 10.0% | 10.0% | 0 of 367 | 7.68 of 8 | 96.0% | 32.42 of 36 | 9.67 of 10 |
| random 100% of test files | 0.0% | 0.0% | 0 of 367 | 8 of 8 | 100.0% | 36 of 36 | 10 of 10 |
| C: near L0 | 53.0% | 96.7% | 166 of 367 | 3 of 8 | 37.5% | 9 of 36 | 3 of 10 |
| C: near L1 | 78.6% | 99.6% | 74 of 367 | 2 of 8 | 25.0% | 8 of 36 | 2 of 10 |
| C: near L2 | 81.9% | 97.0% | 52 of 367 | 3 of 8 | 37.5% | 9 of 36 | 3 of 10 |
| C: near L3 | 80.8% | 96.0% | 52 of 367 | 3 of 8 | 37.5% | 9 of 36 | 3 of 10 |
| D: imports depth 1 | 73.7% | 95.5% | 61 of 367 | 6 of 8 | 75.0% | 13 of 36 | 8 of 10 |
| D: imports depth 2 | 35.8% | 7.7% | 55 of 367 | 6 of 8 | 75.0% | 33 of 36 | 8 of 10 |
| D: imports depth 3 | 16.3% | 0.7% | 55 of 367 | 8 of 8 | 100.0% | 35 of 36 | 10 of 10 |
| D: imports depth 1 + near L2 | 74.1% | 92.8% | 54 of 367 | 6 of 8 | 75.0% | 13 of 36 | 8 of 10 |
| S1 part: D1 + tree readers | 73.3% | 94.9% | 61 of 367 | 8 of 8 | 100.0% | 16 of 36 | 10 of 10 |
| S1: D1 + tree readers + hub 15% | 72.3% | 94.9% | 79 of 367 | 8 of 8 | 100.0% | 17 of 36 | 10 of 10 |
| S1 with hub 5% | 62.9% | 94.9% | 130 of 367 | 8 of 8 | 100.0% | 33 of 36 | 10 of 10 |
| S1 with hub 10% | 69.5% | 94.9% | 95 of 367 | 8 of 8 | 100.0% | 17 of 36 | 10 of 10 |
| S1 with hub 25% | 72.8% | 94.9% | 75 of 367 | 8 of 8 | 100.0% | 16 of 36 | 10 of 10 |
| S1 with hub 40% | 72.9% | 94.9% | 73 of 367 | 8 of 8 | 100.0% | 16 of 36 | 10 of 10 |

With 8 failing commits, one commit moves recall by 12 points. Even 100% here bounds true recall only above 62% (rule of three), and this is dev data the rules were designed next to.

## Fallbacks of the path and import rules
- C: near L0: empty selection 146, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- C: near L1: empty selection 54, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- C: near L2: empty selection 32, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- C: near L3: empty selection 32, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- D: imports depth 1: changed file does not parse 2, empty selection 39, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- D: imports depth 2: changed file does not parse 2, empty selection 33, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- D: imports depth 3: changed file does not parse 2, empty selection 33, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- D: imports depth 1 + near L2: changed file does not parse 2, empty selection 32, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- S1 part: D1 + tree readers: changed file does not parse 2, empty selection 39, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- S1: D1 + tree readers + hub 15%: changed file does not parse 2, empty selection 39, hub module changed 18, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- S1 with hub 5%: changed file does not parse 2, empty selection 39, hub module changed 69, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- S1 with hub 10%: changed file does not parse 2, empty selection 39, hub module changed 34, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- S1 with hub 25%: changed file does not parse 2, empty selection 39, hub module changed 14, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.
- S1 with hub 40%: changed file does not parse 2, empty selection 39, hub module changed 12, unmapped file (config) 9, unmapped file (other) 11. A "docs-only runs nothing" policy (not adopted) would save 8.7% more test time.

## Missed failing commits (dev)
| strategy | commit | failing tests not selected |
|---|---|---|
| C: near L0 | `04ac4b4205` | 2 in `sympy/core/tests/test_sympify.py`, `sympy/polys/tests/test_polytools.py` |
| C: near L0 | `1121a8da71` | 3 in `sympy/physics/continuum_mechanics/tests/test_beam.py`, `sympy/simplify/tests/test_simplify.py`, `sympy/solvers/tests/test_solveset.py` |
| C: near L0 | `2f20736566` | 17 in `sympy/codegen/tests/test_scipy_nodes.py`, `sympy/integrals/tests/test_heurisch.py`, `sympy/integrals/tests/test_manual.py`, `sympy/physics/mechanics/tests/test_actuator.py`, `sympy/physics/mechanics/tests/test_pathway.py`, `sympy/solvers/ode/tests/test_lie_group.py`, `sympy/solvers/ode/tests/test_ode.py`, `sympy/solvers/tests/test_pde.py`, `sympy/tensor/tests/test_tensor_operators.py` |
| C: near L0 | `3258585b34` | 1 in `sympy/testing/tests/test_code_quality.py` |
| C: near L0 | `b47482db56` | 1 in `sympy/printing/tests/test_pycode.py` |
| C: near L1 | `04ac4b4205` | 2 in `sympy/core/tests/test_sympify.py`, `sympy/polys/tests/test_polytools.py` |
| C: near L1 | `1121a8da71` | 3 in `sympy/physics/continuum_mechanics/tests/test_beam.py`, `sympy/simplify/tests/test_simplify.py`, `sympy/solvers/tests/test_solveset.py` |
| C: near L1 | `2429844145` | 1 in `sympy/testing/tests/test_code_quality.py` |
| C: near L1 | `2f20736566` | 17 in `sympy/codegen/tests/test_scipy_nodes.py`, `sympy/integrals/tests/test_heurisch.py`, `sympy/integrals/tests/test_manual.py`, `sympy/physics/mechanics/tests/test_actuator.py`, `sympy/physics/mechanics/tests/test_pathway.py`, `sympy/solvers/ode/tests/test_lie_group.py`, `sympy/solvers/ode/tests/test_ode.py`, `sympy/solvers/tests/test_pde.py`, `sympy/tensor/tests/test_tensor_operators.py` |
| C: near L1 | `3258585b34` | 1 in `sympy/testing/tests/test_code_quality.py` |
| C: near L1 | `b47482db56` | 1 in `sympy/printing/tests/test_pycode.py` |
| C: near L2 | `04ac4b4205` | 2 in `sympy/core/tests/test_sympify.py`, `sympy/polys/tests/test_polytools.py` |
| C: near L2 | `1121a8da71` | 3 in `sympy/physics/continuum_mechanics/tests/test_beam.py`, `sympy/simplify/tests/test_simplify.py`, `sympy/solvers/tests/test_solveset.py` |
| C: near L2 | `2429844145` | 1 in `sympy/testing/tests/test_code_quality.py` |
| C: near L2 | `2f20736566` | 17 in `sympy/codegen/tests/test_scipy_nodes.py`, `sympy/integrals/tests/test_heurisch.py`, `sympy/integrals/tests/test_manual.py`, `sympy/physics/mechanics/tests/test_actuator.py`, `sympy/physics/mechanics/tests/test_pathway.py`, `sympy/solvers/ode/tests/test_lie_group.py`, `sympy/solvers/ode/tests/test_ode.py`, `sympy/solvers/tests/test_pde.py`, `sympy/tensor/tests/test_tensor_operators.py` |
| C: near L2 | `3258585b34` | 1 in `sympy/testing/tests/test_code_quality.py` |
| C: near L3 | `04ac4b4205` | 2 in `sympy/core/tests/test_sympify.py`, `sympy/polys/tests/test_polytools.py` |
| C: near L3 | `1121a8da71` | 3 in `sympy/physics/continuum_mechanics/tests/test_beam.py`, `sympy/simplify/tests/test_simplify.py`, `sympy/solvers/tests/test_solveset.py` |
| C: near L3 | `2429844145` | 1 in `sympy/testing/tests/test_code_quality.py` |
| C: near L3 | `2f20736566` | 17 in `sympy/codegen/tests/test_scipy_nodes.py`, `sympy/integrals/tests/test_heurisch.py`, `sympy/integrals/tests/test_manual.py`, `sympy/physics/mechanics/tests/test_actuator.py`, `sympy/physics/mechanics/tests/test_pathway.py`, `sympy/solvers/ode/tests/test_lie_group.py`, `sympy/solvers/ode/tests/test_ode.py`, `sympy/solvers/tests/test_pde.py`, `sympy/tensor/tests/test_tensor_operators.py` |
| C: near L3 | `3258585b34` | 1 in `sympy/testing/tests/test_code_quality.py` |
| D: imports depth 1 | `2429844145` | 1 in `sympy/testing/tests/test_code_quality.py` |
| D: imports depth 1 | `3258585b34` | 1 in `sympy/testing/tests/test_code_quality.py` |
| D: imports depth 2 | `2429844145` | 1 in `sympy/testing/tests/test_code_quality.py` |
| D: imports depth 2 | `3258585b34` | 1 in `sympy/testing/tests/test_code_quality.py` |

## End-to-end
Install, checkout and collection are not saved: the median replay job takes 1,076 s, of which pytest is 657 s. Saving a fraction f of test time saves about f x pytest time of the job, so the job-level saving is about 61% of the test-time figure. (Test time is summed per test; under pytest-xdist the wall clock is shorter.)
