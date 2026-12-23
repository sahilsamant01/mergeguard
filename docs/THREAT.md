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

## 2. GitHub App (D-019; steps 6a-6e built, live-tested 2026-12-22)

### What happens
1. GitHub sends a `pull_request` webhook to `POST /webhook`.
2. The receiver checks the size, the signature, the headers and the
   JSON shape, stores the delivery, and queues a job. It makes no
   GitHub calls.
3. **(6b-6c)** A worker logs in as the App installation. It reads the
   PR's files, the head tree and any uncached `.py` blobs, parses them
   with `ast` only, and runs the frozen S1 and the risk label.
4. **(6d)** It posts a neutral "MergeGuard" check run. A CI step in the
   user's repo reads it and runs either the selected test files or the
   full suite.

### Assets
- **The webhook secret** and **the App private key.** They live in the
  user's `.env` and a key file outside the repo. `*.pem` is in
  `.gitignore`, and neither is ever committed or logged.
- **Installation tokens:** held in memory only.
- **The integrity of the selection.** A wrong "run less" is how a bug
  ships.
- **`data/app.sqlite`:** deliveries and jobs, plus the parsed imports
  from 6c. It holds no source code.

### Actors
- **Anyone on the internet:** they can reach the webhook URL.
- **A PR author:** controls the PR's file contents and names, and can
  push often.
- **Another GitHub App on the same repo:** can create check runs with
  any name.
- **The webhook relay (6e):** smee.io or a Cloudflare tunnel. It sees
  the payloads, but not the secret.

### Threats and controls
| # | threat | control | status |
|---|---|---|---|
| A1 | Forged webhook queues work or fakes a PR | HMAC-SHA256 over the raw body, constant-time compare, checked before parsing; an empty secret refuses to start | built, tested (6a) |
| A2 | Replayed genuine delivery | `X-GitHub-Delivery` stored insert-only; a repeat is acknowledged and ignored | built, tested (6a) |
| A3 | Oversized body exhausts memory | 1 MB cap, both on the declared length and while streaming | built, tested (6a) |
| A4 | Unauthenticated requests fill the database | nothing is stored before the signature passes | built, tested (6a) |
| A5 | Malformed or hostile JSON fields (path tricks in the repo name, non-hex shas, bool as id) | strict validation of every job field; 400 and nothing stored | built, tested (6a) |
| A6 | Push storm on one PR | a newer head supersedes queued jobs of the same PR | built, tested (6a) |
| A7 | PR code runs on the server | the server only reads blobs and parses with `ast` (size-capped, errors caught). No checkout, no collection, no subprocess on PR content | built, tested (6c); same as T11 |
| A8 | Hostile repo shape (huge trees, too many files, parser bombs) | full suite with a stated reason: truncated tree, 3,000 or more PR files, more than 2,000 uncached blobs, unparseable file; files over 1 MB, symlinks and submodules are never downloaded | built, tested (6c) |
| A9 | Another App spoofs a tiny selection | the CI step accepts a check run only from the configured MergeGuard App id and only for the head sha | built, tested (6d) |
| A10 | Path injection into pytest | the CI step needs every path to exist in the checkout (symlinks followed), end in `.py` and not start with `-`; arguments are passed as a list, never through a shell | built, tested (6d) |
| A11 | MergeGuard down, slow or wrong | the CI step waits at most 3 min, then runs the full suite and says why; stale heads and failed jobs publish or fall back to full; the check run never blocks a merge | built, tested (6d); seen live: server off, full suite after 184 s (6e) |
| A12 | Leaked key or secret | `.env` and `*.pem` are git-ignored; the minimum permissions (PR read, contents read, checks write, metadata read) limit the damage | done: .gitignore (6a); registered with exactly these permissions, key outside the repo at mode 600 (6e) |
| A13 | Key committed or copied into the repo | the key loader refuses any path that resolves inside the project folder (symlinks followed) | built, tested (6b) |
| A14 | A stolen installation token does wide damage | tokens are narrowed to one repo and three permissions, kept in memory only, never logged, and expire within the hour | built, tested (6b) |
| A15 | Token sent to the wrong host | the transport allows only https://api.github.com, with no redirects, user info or port | built, tested (6b) |
| A16 | A MergeGuard check run blocks merges | only the `neutral` conclusion can be posted | built, tested (6b) |
| A17 | Cache poisoning (a wrong parse stored under a blob sha) | the content is checked against its git blob sha before parsing; a mismatch runs the full suite and caches nothing | built, tested (6c) |
| A18 | Stale analysis (a push lands mid-analysis) | the head is checked before and after listing files; if it moved, the job is `stale` and the newer job answers | built, tested (6c) |
| A19 | A pull request from a fork | the App reads the PR's files by commit through the base repo's API and posts the check run there; the workflow needs only `checks: read`, which a fork PR's read-only token has; GitHub asks maintainers to approve first-time contributors' workflows | designed for, **not tested live** |
| A20 | A pull request edits its own CI to skip tests | on `pull_request`, the PR's own workflow and `ci/mergeguard_ci.py` run, so MergeGuard cannot stop this; the target repo should require review of `.github/` and `ci/` (CODEOWNERS, branch protection) | not preventable by MergeGuard; documented in the README |

### What we deliberately do NOT claim
- **Selection quality on a new repo.** S1's numbers come from sympy
  and rich. On a new repo it is unmeasured, which is why every fallback
  runs the full suite.
- **Protection if the webhook secret leaks.** A forged webhook could
  then queue jobs. It still cannot choose the selection, because the
  worker reads everything from GitHub itself (6c).
