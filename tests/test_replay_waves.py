"""Tests for scripts/replay_waves.sh (D-017): every failed step stops it, the smoke run comes first,
and waves keep to the pace limit. gh, python and sleep are replaced by fakes; nothing is sent."""

import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "replay_waves.sh"

FAKE_PY = r'''#!/usr/bin/env bash
# fake "python -m mergeguard.<tool> ..." driven by files in $STATE
echo "$*" >> "$STATE/calls"
tool="$2"
case "$tool" in
  mergeguard.harvester) [ -e "$STATE/harvest_fails" ] && exit 1; echo h; echo h; echo "harvested"; exit 0 ;;
  mergeguard.parser) [ -e "$STATE/parse_fails" ] && exit 1; exit 0 ;;
  mergeguard.dispatcher)
    if [ "$5" = status ]; then
      n=$(cat "$STATE/needed"); echo "still needed under s1: $n"; echo "bases still needed under s1: $n"; exit 0
    fi
    [ -e "$STATE/dispatch_fails" ] && { echo "boom"; exit 1; }
    n=$(cat "$STATE/needed"); runs=$(cat "$STATE/runs" 2>/dev/null || echo 0); runs=$((runs + 1)); echo $runs > "$STATE/runs"
    echo $(( n > 0 ? n - 1 : 0 )) > "$STATE/needed"
    echo "batch 1 under s1: 1 commit(s)"; echo "  -> dispatched as run 10$runs: https://x"; exit 0 ;;
esac
'''

FAKE_GH = r'''#!/usr/bin/env bash
echo "gh $*" >> "$STATE/calls"
[ -e "$STATE/gh_fails" ] && exit 1
case "$1 $2" in
  "run list") echo 0 ;;
  "run view") cat "$STATE/conclusion" 2>/dev/null || echo success ;;
esac
'''

FAKE_SLEEP = '#!/usr/bin/env bash\necho "sleep $*" >> "$STATE/calls"\n'


@pytest.fixture
def env(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "needed").write_text("3")
    fakes = {}
    for name, body in (("py", FAKE_PY), ("gh", FAKE_GH), ("sleep", FAKE_SLEEP)):
        p = tmp_path / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
        fakes[name] = str(p)
    e = dict(os.environ, STATE=str(state), MERGEGUARD_PY=fakes["py"], MERGEGUARD_GH=fakes["gh"],
             MERGEGUARD_SLEEP=fakes["sleep"])
    return e, state


def run(env, *args):
    e, state = env
    r = subprocess.run(["bash", str(SCRIPT), "sympy/sympy", *args], env=e, capture_output=True, text=True,
                       timeout=60)
    calls = (state / "calls").read_text().splitlines() if (state / "calls").exists() else []
    return r, calls


def sends(calls):
    return [c for c in calls if "mergeguard.dispatcher" in c and " send " in f" {c} "]


def test_smoke_first_then_paced_waves_then_parse(env):
    r, calls = run(env, "1", "256")
    assert r.returncode == 0, r.stderr
    s = sends(calls)
    assert "--batch-size 1 --max-batches 1" in s[0]
    assert all("--batch-size 256 --max-batches 1" in c for c in s[1:]) and len(s) == 3
    assert any(c.startswith("gh run view 101") for c in calls)
    assert calls[-1].startswith("-m mergeguard.parser")
    assert sum(c.startswith("sleep ") and c != "sleep 120" for c in calls) >= 1  # pace waits happened


def test_only_bases_is_passed_through_and_counts_bases(env):
    r, calls = run(env, "2", "50", "--only-bases")
    assert r.returncode == 0, r.stderr
    assert all(c.endswith("--only-bases") for c in sends(calls))


@pytest.mark.parametrize("flag, needle", [
    ("harvest_fails", "harvester failed"),
    ("dispatch_fails", "dispatcher failed"),
    ("parse_fails", "parser failed"),
    ("gh_fails", "could not list runs"),
])
def test_any_failed_step_stops_with_an_error(env, flag, needle):
    _, state = env
    (state / flag).write_text("")
    if flag == "parse_fails":
        (state / "needed").write_text("1")  # smoke takes the last one, then the parser runs
    r, calls = run(env)
    assert r.returncode == 1 and needle in r.stderr
    if flag == "harvest_fails":
        assert len(sends(calls)) == 1  # nothing sent after the failed harvest


def test_a_smoke_run_that_does_not_succeed_stops_everything(env):
    _, state = env
    (state / "conclusion").write_text("failure\n")
    r, calls = run(env)
    assert r.returncode == 1 and "concluded 'failure'" in r.stderr
    assert len(sends(calls)) == 1 and not any("harvester" in c for c in calls)


@pytest.mark.parametrize("args", [("0",), ("x",), ("1", "300"), ("1", "10", "--all")])
def test_bad_arguments_are_refused_before_anything_runs(env, args):
    r, calls = run(env, *args)
    assert r.returncode == 2 and calls == []
