#!/usr/bin/env bash
# Full replay in waves (D-011, approved 2026-12-20).
#
# GitHub runs at most 20 jobs at once on this account, and a job queued for
# more than 24 hours fails. So, rather than dispatching all ~4,347 commits at
# once, each wave dispatches WAVE_BATCHES runs of up to 256 commits (about
# 9 hours at 20 parallel), waits until the fork is idle, harvests, and repeats.
# Every step is the normal tool, so the ledger rules (claim before send, no
# automatic resend of pending, setup check on every run) still apply: any
# dispatcher error stops the loop.
#
# Usage: bash scripts/replay_waves.sh [repo] [wave_batches]
set -uo pipefail

REPO="${1:-sympy/sympy}"
WAVE_BATCHES="${2:-4}"
FORK="sahilsamant01/${REPO#*/}"
cd "$(dirname "$0")/.."

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*"; }

busy() {  # runs of this fork not yet finished
  local n=0 s
  for s in queued in_progress waiting pending requested; do
    n=$((n + $(gh run list -R "$FORK" --status "$s" --limit 100 --json databaseId --jq length)))
  done
  echo "$n"
}

wait_idle() {
  while [ "$(busy)" != 0 ]; do sleep 600; done
}

needed() {
  uv run python -m mergeguard.dispatcher --repo "$REPO" status | sed -n 's/^still needed under s[0-9]*: //p'
}

wave=0
while :; do
  wait_idle
  log "fork idle; harvesting"
  uv run python -m mergeguard.harvester --repo "$REPO" | tail -n +3 | grep -v " 0       0       0     0$" || true
  n="$(needed)"
  log "still needed: $n"
  if [ "$n" = 0 ]; then break; fi
  wave=$((wave + 1))
  log "wave $wave: dispatching up to $WAVE_BATCHES x 256"
  if ! uv run python -m mergeguard.dispatcher --repo "$REPO" send --batch-size 256 --max-batches "$WAVE_BATCHES" \
       | grep -E "^batch|dispatched as run|ledger"; then
    log "dispatcher stopped with an error; not continuing (check: python -m mergeguard.dispatcher --repo $REPO status)"
    exit 1
  fi
  sleep 120
done

log "all dispatched and harvested; parsing"
uv run python -m mergeguard.parser --repo "$REPO"
log "done"
