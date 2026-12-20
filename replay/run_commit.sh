#!/usr/bin/env bash
# MergeGuard replay: install and test ONE commit inside a GitHub-hosted job.
# Threat model: docs/THREAT.md section 1. Design: decision D-005.
#
# Inputs (environment only, never interpolated by the workflow):
#   SHA         40-hex commit to test
#   PR_NUMBER   PR the commit came from, or 0 for a default-branch base commit
#   OUT         directory for results (uploaded as the artifact)
#   PLUGIN_DIR  directory containing mergeguard_report.py
#
# Per-repo settings (D-011): constants in the fork's workflow file, never
# dispatch inputs; validated anyway. Defaults are rich's pilot values.
#   UPSTREAM          https://github.com/<owner>/<repo>.git
#   PYTHON_VERSION    major.minor
#   INSTALL_MODE      auto (uv.lock or poetry.lock, as rich) | pip-constraints
#   CONSTRAINTS       pip-constraints only: file pinning every tool version
#   PYTEST_ARGS       fixed arguments, e.g. "tests" or "-n auto --timeout 60"
#   PYTEST_TIMEOUT_S  whole-suite limit per attempt, seconds
#
# Outputs in $OUT:
#   meta.json, results-attempt1.jsonl, results-attempt2.jsonl (only if
#   attempt 1 had failures), install.log, pytest-attempt{1,2}.log
#
# Exit status: 0 whenever a result was recorded, including test failures and
# install errors. Non-zero only for bad input, which is a bug on our side.

set -uo pipefail

: "${SHA:?}" "${PR_NUMBER:?}" "${OUT:?}" "${PLUGIN_DIR:?}"
UPSTREAM="${UPSTREAM:-https://github.com/Textualize/rich.git}"
PYTHON_VERSION="${PYTHON_VERSION:-3.12}"
INSTALL_MODE="${INSTALL_MODE:-auto}"
CONSTRAINTS="${CONSTRAINTS:-}"
PYTEST_ARGS="${PYTEST_ARGS:-tests}"
PYTEST_TIMEOUT_S="${PYTEST_TIMEOUT_S:-600}"

# T9: validate before the values are used anywhere.
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "invalid SHA" >&2; exit 2; }
[[ "$PR_NUMBER" =~ ^[0-9]+$ ]] || { echo "invalid PR number" >&2; exit 2; }
[[ "$UPSTREAM" =~ ^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git$ ]] \
  || { echo "invalid UPSTREAM" >&2; exit 2; }
[[ "$PYTHON_VERSION" =~ ^3\.[0-9]{1,2}$ ]] || { echo "invalid PYTHON_VERSION" >&2; exit 2; }
case "$INSTALL_MODE" in
  auto) ;;
  pip-constraints) [ -n "$CONSTRAINTS" ] && [ -f "$CONSTRAINTS" ] || { echo "pip-constraints needs CONSTRAINTS" >&2; exit 2; } ;;
  *) echo "invalid INSTALL_MODE" >&2; exit 2 ;;
esac
# Plain words only (no shell syntax), and no -p: the only plugin we load is our own.
[[ "$PYTEST_ARGS" =~ ^[A-Za-z0-9_./=\ -]+$ ]] && ! [[ " $PYTEST_ARGS" =~ \ -p ]] \
  || { echo "invalid PYTEST_ARGS" >&2; exit 2; }
[[ "$PYTEST_TIMEOUT_S" =~ ^[1-9][0-9]{0,4}$ ]] || { echo "invalid PYTEST_TIMEOUT_S" >&2; exit 2; }
read -r -a PYTEST_ARGV <<<"$PYTEST_ARGS"

mkdir -p "$OUT"
WORK="${RUNNER_TEMP:-/tmp}/target"
export PYTHONDONTWRITEBYTECODE=1
fetch_ok=0 installer=none install_ok=0 lock_stale=0
a1_status="" a1_exit="" a1_seconds="" a2_status="" a2_exit="" a2_seconds=""

status_from_exit() {  # pytest exit code -> schema status
  case "$1" in
    0|1) echo ok ;;           # 0 all passed, 1 some tests failed
    124) echo timeout ;;      # from `timeout`
    *) echo collect_error ;;  # 2 interrupted, 3 internal, 4 usage, 5 no tests
  esac
}

# --- 1. fetch the commit anonymously (no credentials in this repo) --------
rm -rf "$WORK" && git init -q "$WORK" && cd "$WORK" || exit 3
if git fetch -q --depth=1 "$UPSTREAM" "$SHA" 2>>"$OUT/install.log"; then
  fetch_ok=1
elif [ "$PR_NUMBER" != "0" ] && git fetch -q "$UPSTREAM" "refs/pull/$PR_NUMBER/head" 2>>"$OUT/install.log"; then
  fetch_ok=1  # e.g. commit only reachable through the PR ref
fi
if [ "$fetch_ok" = 1 ] && git -c advice.detachedHead=false checkout -q "$SHA" 2>>"$OUT/install.log" \
   && [ "$(git rev-parse HEAD)" = "$SHA" ]; then
  :
else
  fetch_ok=0
fi

# --- 2. install the way the commit's own CI did ----------------------------
if [ "$fetch_ok" = 1 ] && [ "$INSTALL_MODE" = pip-constraints ]; then
  # D-011 (sympy): one frozen set of tool versions for every commit, so a PR's
  # base and head always share them. The venv lives outside the checkout.
  installer=pip
  VENV="${RUNNER_TEMP:-/tmp}/mg-venv"
  { "python$PYTHON_VERSION" -m venv "$VENV" \
    && timeout 900 "$VENV/bin/python" -m pip install -c "$CONSTRAINTS" -r requirements-dev.txt \
    && timeout 900 "$VENV/bin/python" -m pip install -c "$CONSTRAINTS" . ; } >>"$OUT/install.log" 2>&1 && install_ok=1
  RUN=(env "PATH=$VENV/bin:$PATH")
elif [ "$fetch_ok" = 1 ]; then
  if [ -f uv.lock ]; then
    installer=uv
    timeout 900 uv sync --locked --python "$PYTHON_VERSION" >>"$OUT/install.log" 2>&1 && install_ok=1
    RUN=(uv run --no-sync)
  elif [ -f poetry.lock ]; then
    installer=poetry
    { poetry env use "python$PYTHON_VERSION" && timeout 900 poetry install --no-interaction; } \
      >>"$OUT/install.log" 2>&1 && install_ok=1
    RUN=(poetry run)
    # D-007: Poetry 1.x warns instead of failing when pyproject.toml changed
    # after the lock was written; record it so these commits can be studied apart.
    grep -q "not consistent with pyproject.toml" "$OUT/install.log" && lock_stale=1
  fi
fi

run_pytest() {  # $1 = attempt number; remaining env set by caller
  local start end code
  start=$(date +%s)
  MERGEGUARD_REPORT="$OUT/results-attempt$1.jsonl" \
  PYTHONPATH="$PLUGIN_DIR${PYTHONPATH:+:$PYTHONPATH}" \
    timeout "$PYTEST_TIMEOUT_S" "${RUN[@]}" pytest "${PYTEST_ARGV[@]}" -p mergeguard_report -p no:cacheprovider -q \
    >"$OUT/pytest-attempt$1.log" 2>&1
  code=$?
  end=$(date +%s)
  echo "$code $((end - start))"
}

# --- 3. attempt 1: full suite; attempt 2: rerun only what failed ----------
if [ "$install_ok" = 1 ]; then
  read -r a1_exit a1_seconds < <(run_pytest 1)
  a1_status=$(status_from_exit "$a1_exit")
  if [ "$a1_status" = ok ] && [ -f "$OUT/results-attempt1.jsonl" ]; then
    python3 - "$OUT/results-attempt1.jsonl" >"$OUT/failed-attempt1.txt" <<'PY'
import json, sys
for line in open(sys.argv[1], encoding="utf-8"):
    r = json.loads(line)
    if r["outcome"] in ("failed", "error"):
        print(r["nodeid"])
PY
    if [ -s "$OUT/failed-attempt1.txt" ]; then
      read -r a2_exit a2_seconds < <(MERGEGUARD_ONLY="$OUT/failed-attempt1.txt" run_pytest 2)
      a2_status=$(status_from_exit "$a2_exit")
    fi
  fi
else
  a1_status=install_error
fi

# --- 4. meta.json (values passed through the environment, not quoted shell) -
SHA="$SHA" PR_NUMBER="$PR_NUMBER" FETCH_OK="$fetch_ok" INSTALLER="$installer" LOCK_STALE="$lock_stale" \
A1_STATUS="$a1_status" A1_EXIT="$a1_exit" A1_SECONDS="$a1_seconds" \
A2_STATUS="$a2_status" A2_EXIT="$a2_exit" A2_SECONDS="$a2_seconds" \
UV_VERSION="$(uv --version 2>/dev/null)" POETRY_VERSION="$(poetry --version 2>/dev/null)" \
PY_USED="$([ "$install_ok" = 1 ] && "${RUN[@]}" python -c 'import platform; print(platform.python_version())' 2>/dev/null)" \
python3 - >"$OUT/meta.json" <<'PY'
import json, os
e = os.environ
def num(v):
    return float(v) if v else None
def attempt(n):
    status = e[f"A{n}_STATUS"]
    if not status:
        return None
    return {"status": status, "exit_code": int(e[f"A{n}_EXIT"]) if e[f"A{n}_EXIT"] else None,
            "wall_seconds": num(e[f"A{n}_SECONDS"]),
            "scope": "full" if n == 1 else "rerun_failed"}
print(json.dumps({
    "sha": e["SHA"], "pr_number": int(e["PR_NUMBER"]),
    "fetch_ok": e["FETCH_OK"] == "1", "installer": e["INSTALLER"],
    "lock_stale": e["LOCK_STALE"] == "1",
    "setup_sha": e.get("GITHUB_SHA") or None,  # D-007: fork commit holding these scripts
    "attempt1": attempt(1), "attempt2": attempt(2),
    "python": e.get("PY_USED") or None, "os": e.get("ImageOS", "unknown"),
    "uv_version": e.get("UV_VERSION") or None, "poetry_version": e.get("POETRY_VERSION") or None,
    "gha_run_id": int(e["GITHUB_RUN_ID"]) if e.get("GITHUB_RUN_ID") else None,
}, indent=2))
PY
echo "done: sha=$SHA installer=$installer attempt1=$a1_status attempt2=${a2_status:-none}"
exit 0
