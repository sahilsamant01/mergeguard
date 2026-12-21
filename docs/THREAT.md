# Threat model

Status: DRAFT for pilot step 4 (replay workflow), awaiting approval.
The GitHub App threat model will be added when we build the App (build
order step 6).

## 1. Replay workflow (pilot steps 4 to 6)

### What happens
1. The laptop dispatches a workflow in the fork `sahilsamant01/rich` with a
   list of commit SHAs.
2. For each SHA, a fresh GitHub-hosted Ubuntu VM:
   - fetches that commit;
   - installs its dependencies (Poetry or uv);
   - runs its test suite twice (a full run, then a rerun of the failures);
   - uploads a results file.
3. The laptop downloads and parses the results.

**Installing and testing a commit runs code written by whoever opened that
PR.** That includes strangers and deleted accounts. 84% of the PRs were
never merged, so most of this code was never reviewed by a maintainer.

### Assets (what we protect)

| Asset | Where it lives | Why it matters |
|---|---|---|
| A1. The user's GitHub token (scopes `repo`, `workflow`) | Laptop keyring, via `gh` | Write access to all the user's repos |
| A2. The user's laptop and the MergeGuard repo | Laptop | Must never run PR code |
| A3. The fork's code and workflow file | `sahilsamant01/rich` | A tampered workflow could run anything on future dispatches |
| A4. Dataset integrity | Artifacts, then SQLite | The whole claim rests on it |
| A5. The user's GitHub account standing | GitHub | Abuse from our runners is attributed to this account |

### Actors

| Actor | Capability |
|---|---|
| **PR author** (main threat) | Arbitrary code that runs during install (build hooks, `conftest.py`, the package itself) and during tests, as the runner user, **with passwordless sudo and internet access** |
| Compromised dependency | Same as above, through an old lockfile pinning a bad version |
| Compromised third-party action | Runs with the job's privileges if we reference a mutable tag |
| Whoever controls the dispatch input | Us. It's still validated, because input becomes shell text |

### Threats and controls

| ID | Threat | Control | Residual risk |
|---|---|---|---|
| T1 | PR code steals a credential from the runner | The fork has **0 secrets and 0 environments** (verified). The workflow sets `permissions: contents: read`. Our own checkout uses `persist-credentials: false`. The PR commit is fetched with **anonymous git**, and no step passes `github.token` into PR code. | The Actions runtime token used for artifact upload exists in the job. At worst PR code could upload extra artifacts *in its own run*; existing artifacts can't be overwritten. |
| T2 | PR code pushes to the fork or edits the workflow | The token is read-only and isn't stored in `.git/config` | None known |
| T3 | **Cache poisoning**: PR code plants files in a shared cache that a later job trusts | **No `actions/cache`, and setup-uv caching turned off.** Every job installs from scratch. | Slower jobs (accepted) |
| T4 | **Fake results**: PR code rewrites its own results file to hide or invent failures | None fully possible, since results come from the job that runs PR code | Accepted, because these are historical PRs whose authors couldn't anticipate us. Step 8 flags anomalies: 0 tests collected, or a test count far below the base's. D-012: the pytest log is untrusted too. A PR could print pytest-timeout's exact wording to turn its own failure into an "indeterminate" one. Reasons only ever remove a label, every one is listed in `indeterminate_failure` and counted in the report, and the match is exact wording against node IDs already validated. |
| T5 | Resource abuse (crypto mining, fork bombs, hangs) | `timeout-minutes: 20` per job; `timeout 600` around each pytest run; `max-parallel` limit; `fail-fast: false` so one bad job doesn't hide others | Minutes are free on a public fork. Abuse could still be attributed to A5. Low likelihood. |
| T6 | Network misuse: PR code exfiltrates data or attacks third parties | Nothing worth stealing is on the VM (T1) | **Egress can't be blocked**: the runner user has sudo, so PR code could undo any firewall rule. Accepted and documented. |
| T7 | **Malicious output attacks the laptop** (implemented in `mergeguard/harvester.py`, D-008; tested with hostile zips) (path traversal in the zip, zip bomb, crafted JSON) | The laptop extracts **only the expected file names**, rejects absolute paths and `..`, caps the zip and its files in size, and parses with `json` against a strict schema. No pickle, no eval, never importing anything from artifacts. Test names are stored only through parameterised SQL (step 1). | Parser bugs, which step 7's tests target |
| T8 | A third-party action is compromised (a moved tag) | Pin every action to a **full commit SHA**, not `@v4` | A compromise of the pinned commit itself (very low) |
| T9 | **Script injection** through the dispatch input | Inputs reach the shell **only through `env:`**, never `${{ }}` inside `run:`. Every SHA is checked against `^[0-9a-f]{40}$` and every PR number against `^[0-9]+$` before use. Per-repo settings (D-011: `UPSTREAM`, `PYTHON_VERSION`, `INSTALL_MODE`, `CONSTRAINTS`, `PYTEST_ARGS`, `PYTEST_TIMEOUT_S`) are constants in each fork's workflow file, never dispatch inputs, and are validated too: `UPSTREAM` must be a github.com `.git` URL, and `PYTEST_ARGS` must be plain words with no `-p`, so our plugin is the only one we add. | None known |
| T10 | Our push to the fork triggers rich's own workflows | Disable rich's workflows in the fork (`gh workflow disable`) | None |
| T11 | Laptop runs PR code by accident | The laptop only dispatches, downloads and parses. No code path imports, installs or runs fetched code. D-014: PR source is read from bare git clones (never checked out) through `git cat-file`. It is only passed to `ast.parse`, which builds a syntax tree and executes nothing. Each file is capped at 1 MB, and parser crashes (syntax, recursion, memory errors) mark the file unparseable. Commits are fetched by validated 40-hex sha, with git called without a shell. | Human error; reviewed per step. A bug in CPython's parser itself. |

### What we deliberately do NOT claim
- That the runner is a strong sandbox. It's an **ephemeral VM with nothing
  valuable on it**, which is a different (and weaker) guarantee.
- That results can't be forged by a PR (see T4).

## 2. GitHub App (to be written at build step 6)
Webhook signature verification, least-privilege App permissions, and the
rule that the MergeGuard server never executes PR code.
