# Pilot report: sympy/sympy

Generated 2026-12-21T06:09:39Z by `python -m mergeguard.labeller` from `data/mergeguard.sqlite`. Every number below is a database query (decision D-010); nothing is typed in by hand.

## Data
- PRs: 1151 (805 dev, 346 held-out; split by PR creation time, newest 30% held out, frozen before any selector exists).
- PR commits by label coverage: head not run 3833, base not run 448, labelable 95, head collect_error 9.
- Installers (attempt 1): pip 563; stale Poetry lock (warned, installed as locked): 0.

## Time
- Test suite (pytest only, attempt 1): mean 670.5 s, max 1177.0 s, over 554 commits.
- Whole replay job (checkout, install, test, upload): median 1076 s, max 23635 s, over 927 jobs.

## PR-induced failures
Failed at the commit, failed again on the rerun, and passed or did not exist at the PR's base.

| unit | dev | held-out | all |
|---|---|---|---|
| failing test cases | 36 | 4 | 40 |
| failing commits | 8 | 4 | 12 |
| failing PRs | 10 | 3 | 13 |
| labelable commits | 55 | 27 | 82 |
| labelable PRs | 50 | 23 | 73 |

- Yield: 14.6% of labelable commits fail; 17.8% of PRs.
- Kinds: 39 regressions (passed at base), 1 new tests (absent at base).
- Flaky observations (failed, then passed on the rerun; not labels): 140.
- Each commit is counted once, even when it belongs to several PRs. A commit in any dev PR is dev, so held-out only scores commits no dev PR contains (D-012).

## Excluded as indeterminate (D-012)
Would have been PR-induced, but pytest's own summary line says the failure was a pytest-timeout or a Hypothesis flakiness report: about the runner or randomness, not the change. A real regression that makes a test hang would also land here, so the counts are shown, not hidden.

| reason | dev cases | held-out cases |
|---|---|---|
| timeout | 18 | 0 |
| hypothesis_flaky | 1 | 0 |

- Commits whose only would-be labels were excluded: 13 dev, 0 held-out.
- Log reading: runs read 850, logs missing 0, failures without a summary line 0, runs not read 0. A failure without a summary line has no reason, so it still counts as a real failure.

## Held-out
The held-out set has 4 failing commits in 3 PRs. Their identities are not listed here; they stay unseen until the baselines are scored.

## What a 99% recall claim would need
If a selector caught all n failures, the 95% lower bound on its recall is about 1 - 3/n (rule of three). A claim is made on the held-out set, so that is the n that counts:

| unit | held-out n | best possible lower bound | all-data n |
|---|---|---|---|
| failing commits (primary) | 4 | 25.0% | 12 |
| failing PRs | 3 | 0.0% | 13 |
| failing test cases | 4 | 25.0% | 40 |

Reaching 99% needs about 300 held-out failures of the chosen unit.

At this yield, with 30% held out, 300 held-out failing commits would take about 6,834 labelable commits in total, and 300 held-out failing PRs about 5,616 PRs. At the median job time that is about 2,043 runner-hours. This assumes the yield measured here holds for more data, the largest uncertainty here.

## Dev only: is the failing test in a changed file?
8 of 36 dev failing test cases are in a file the commit changed (dev only; the held-out set is not looked at). This is a description of the data, not a selector result.

## Dev failing cases
| PRs | commit | test | kind |
|---|---|---|---|
| #29149, #29246 | `01a8cd73c5` | `sympy/series/tests/test_series.py::test_issue_12791` | regression |
| #29149, #29246 | `01a8cd73c5` | `sympy/simplify/tests/test_trigsimp.py::test_hyperbolic_simp` | regression |
| #29149, #29246 | `01a8cd73c5` | `sympy/simplify/tests/test_trigsimp.py::test_trigsimp1` | regression |
| #29149, #29246 | `01a8cd73c5` | `sympy/simplify/tests/test_trigsimp.py::test_trigsimp_issue_4032` | regression |
| #29149, #29246 | `01a8cd73c5` | `sympy/simplify/tests/test_trigsimp.py::test_trigsimp_noncommutative` | regression |
| #28967 | `04ac4b4205` | `sympy/core/tests/test_sympify.py::test_evaluate_false` | regression |
| #28967 | `04ac4b4205` | `sympy/polys/tests/test_polytools.py::test_cancel` | regression |
| #29414 | `1121a8da71` | `sympy/physics/continuum_mechanics/tests/test_beam.py::test_max_shear_force` | regression |
| #29414 | `1121a8da71` | `sympy/simplify/tests/test_simplify.py::test_besselsimp` | regression |
| #29414 | `1121a8da71` | `sympy/solvers/tests/test_solveset.py::test_issue_10158` | regression |
| #29323 | `2429844145` | `sympy/testing/tests/test_code_quality.py::test_files` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/codegen/tests/test_scipy_nodes.py::test_powm1` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/integrals/tests/test_heurisch.py::test_heurisch_mixed` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/integrals/tests/test_heurisch.py::test_heurisch_wrapper` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/integrals/tests/test_manual.py::test_nested_pow` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/physics/mechanics/tests/test_actuator.py::TestCoulombKineticFriction::test_block_on_surface_all` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/physics/mechanics/tests/test_actuator.py::TestCoulombKineticFriction::test_block_on_surface_default` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/physics/mechanics/tests/test_actuator.py::TestCoulombKineticFriction::test_block_on_surface_stribeck` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/physics/mechanics/tests/test_actuator.py::TestCoulombKineticFriction::test_block_on_surface_viscous` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/physics/mechanics/tests/test_actuator.py::TestLinearDamper::test_valid_constructor_force` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/physics/mechanics/tests/test_pathway.py::TestLinearPathway::test_2D_pathway_extension_velocity` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/solvers/ode/tests/test_lie_group.py::test_heuristic_abaco2_unique_unknown` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/solvers/ode/tests/test_lie_group.py::test_heuristic_linear` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/solvers/ode/tests/test_ode.py::test_dsolve_all_hint` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/solvers/tests/test_pde.py::test_pdsolve_variable_coeff` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/tensor/tests/test_tensor_operators.py::test_eval_partial_derivative_expr1` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/tensor/tests/test_tensor_operators.py::test_eval_partial_derivative_expr_by_symbol` | regression |
| #30058, #30059, #30060 | `2f20736566` | `sympy/tensor/tests/test_tensor_operators.py::test_eval_partial_derivative_single_tensors_by_scalar` | regression |
| #29149, #29246 | `30d9d169da` | `sympy/series/tests/test_series.py::test_issue_12791` | regression |
| #29149, #29246 | `30d9d169da` | `sympy/simplify/tests/test_trigsimp.py::test_hyperbolic_simp` | regression |
| #29149, #29246 | `30d9d169da` | `sympy/simplify/tests/test_trigsimp.py::test_trigsimp1` | regression |
| #29149, #29246 | `30d9d169da` | `sympy/simplify/tests/test_trigsimp.py::test_trigsimp_issue_4032` | regression |
| #29149, #29246 | `30d9d169da` | `sympy/simplify/tests/test_trigsimp.py::test_trigsimp_noncommutative` | regression |
| #29149, #29246 | `30d9d169da` | `sympy/testing/tests/test_code_quality.py::test_files` | regression |
| #28956 | `3258585b34` | `sympy/testing/tests/test_code_quality.py::test_files` | regression |
| #30200 | `b47482db56` | `sympy/printing/tests/test_pycode.py::test_issue_16535_16536` | regression |

## Recommendation
- sympy/sympy's whole suite takes about 670 s per commit, so test selection has real time to save here.
- sympy/sympy gives only 4 held-out failing commits (3 PRs): even a perfect selector could claim at best 25.0% recall at 95% confidence, far from 99%. sympy/sympy cannot support a recall claim on its own; the next repo should be chosen for a slow suite and a high failure rate per PR, measured with this same pipeline before anything is claimed.
