#!/usr/bin/env bash
# Replay in paced waves (D-011, revised by D-017).
#
# GitHub runs at most 20 jobs at once on this account, a job queued for more
# than 24 hours fails, and heavy use got the sympy fork blocked on
# 2026-12-21. So each wave dispatches a few runs of up to 256 commits, waits
# until the fork is idle, harvests, and repeats, no faster than the pace limit.
#
# Stops (exit 1) on ANY failed step: harvester, parser, dispatcher, listing
# runs, or a smoke run that does not succeed. Every step is the normal tool,
# so the ledger rules (claim before send, no automatic resend of pending,
# setup check on every run) still apply.
#
# Usage: bash scripts/replay_waves.sh REPO [RUNS_PER_DAY] [BATCH_SIZE] [--only-bases]
#   RUNS_PER_DAY  pace limit: runs of BATCH_SIZE commits sent per 24 h (default 2)
#   --only-bases  send base commits only, most unlocking first
# Starts with a 1-commit smoke run and waits for it to succeed before anything else.
set -uo pipefail

REPO="${1:?usage: replay_waves.sh REPO [RUNS_PER_DAY] [BATCH_SIZE] [--only-bases]}"
RUNS_PER_DAY="${2:-2}"
BATCH_SIZE="${3:-256}"
ONLY_BASES="${4:-}"
FORK="sahilsamant01/${REPO#*/}"
DAY="${MERGEGUARD_DAY:-86400}"
PY="${MERGEGUARD_PY:-uv run python}"
GH="${MERGEGUARD_GH:-gh}"
SLEEP="${MERGEGUARD_SLEEP:-sleep}"
cd "$(dirname "$0")/.."

[ "$ONLY_BASES" = "" ] || [ "$ONLY_BASES" = "--only-bases" ] || { echo "4th argument must be --only-bases"; exit 2; }
[[ "$RUNS_PER_DAY" =~ ^[1-9][0-9]*$ ]] || { echo "RUNS_PER_DAY must be a positive integer"; exit 2; }
{ [[ "$BATCH_SIZE" =~ ^[1-9][0-9]*$ ]] && [ "$BATCH_SIZE" -le 256 ]; } || { echo "BATCH_SIZE must be 1..256"; exit 2; }

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*"; }
fail() { log "STOPPED: $*" >&2; exit 1; }

busy() {  # runs of this fork not yet finished; returns 1 if gh fails
  local n=0 s c
  for s in queued in_progress waiting pending requested; do
    c="$($GH run list -R "$FORK" --status "$s" --limit 100 --json databaseId --jq length)" || return 1
    n=$((n + c))
  done
  echo "$n"
}

wait_idle() {
  local n
  while :; do
    n="$(busy)" || fail "could not list runs of $FORK"
    [ "$n" = 0 ] && return 0
    $SLEEP 600
  done
}

harvest() {
  local out
  log "harvesting"
  out="$($PY -m mergeguard.harvester --repo "$REPO" 2>&1)" || { echo "$out" | tail -20; fail "harvester failed"; }
  echo "$out" | tail -n +3 | grep -v " 0       0       0     0$" || true
}

dispatch() {  # $@ = dispatcher send arguments; prints the last run id on stdout
  local out
  out="$($PY -m mergeguard.dispatcher --repo "$REPO" send "$@" $ONLY_BASES 2>&1)" \
    || { echo "$out" | tail -20 >&2; fail "dispatcher failed"; }
  echo "$out" | grep -E "^batch|dispatched as run|ledger|nothing left" >&2
  echo "$out" | sed -n 's/.*dispatched as run \([0-9][0-9]*\).*/\1/p' | tail -1
}

needed() {
  local out
  out="$($PY -m mergeguard.dispatcher --repo "$REPO" status)" || return 1
  if [ -n "$ONLY_BASES" ]; then
    echo "$out" | sed -n 's/^bases still needed under s[0-9]*: //p'
  else
    echo "$out" | sed -n 's/^still needed under s[0-9]*: //p'
  fi
}

# 1. smoke: one commit, which must succeed, before any wave (D-017)
wait_idle
log "smoke run: 1 commit"
run="$(dispatch --batch-size 1 --max-batches 1)" || exit 1
[ -n "$run" ] || fail "smoke run was not dispatched"
$SLEEP 120
wait_idle
concl="$($GH run view "$run" -R "$FORK" --json conclusion --jq .conclusion)" || fail "could not read smoke run $run"
[ "$concl" = success ] || fail "smoke run $run concluded '$concl', not success"
harvest

# 2. paced waves
wave=0
while :; do
  n="$(needed)" || fail "dispatcher status failed"
  [ -n "$n" ] || fail "could not read how many commits are still needed"
  log "still needed: $n"
  [ "$n" = 0 ] && break
  wave=$((wave + 1))
  start=$(date +%s)
  log "wave $wave: up to $RUNS_PER_DAY x $BATCH_SIZE"
  run="$(dispatch --batch-size "$BATCH_SIZE" --max-batches "$RUNS_PER_DAY")" || exit 1
  [ -n "$run" ] || { log "nothing dispatched"; break; }
  $SLEEP 120
  wait_idle
  harvest
  left=$((DAY - ($(date +%s) - start)))
  if [ "$left" -gt 0 ]; then log "pace limit: waiting ${left}s"; $SLEEP "$left"; fi
done

log "parsing"
$PY -m mergeguard.parser --repo "$REPO" > /dev/null || fail "parser failed"
log "done"
