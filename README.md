Predicts pull request risk and selects which tests to run.

## Result so far (held-out, scored once, 2026-12-21)

MergeGuard's test selector, S1, was frozen before the held-out data was
scored. It was then scored once on PRs it had never seen, by replaying
each PR commit's real test suite in GitHub Actions.

| repo | held-out PR commits | test time saved | failing commits caught | 95% lower bound on recall |
|---|---|---|---|---|
| sympy/sympy | 139 | 66.9% | 4 of 4 | about 47% |
| Textualize/rich | 43 | 24.4% | 4 of 4 | about 47% |

**What this shows:**
- **On sympy, S1 cut test time by 67% and still caught every held-out
  failure the full suite caught.** Picking random test files to save
  the same time would catch about 1.2 of the 4.
- **Only 4 failing commits per repo.** So the data only shows recall
  above about 47% at 95% confidence. It **does not** show the 99%
  this project requires before claiming the selector is safe. That
  needs about 300 held-out failing commits.
- **Rich's 4 s suite makes its saving matter little.** Its held-out
  failures were also seen before the split was frozen (see
  `docs/DECISIONS.md`, D-010).

Full reports:
- `docs/reports/heldout-sympy.md`
- `docs/reports/heldout-rich.md`

How the selector was built and why: `docs/DECISIONS.md`, D-013 to D-016.
