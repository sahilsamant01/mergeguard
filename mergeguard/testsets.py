"""Named test sets (decision D-017).

Usage:
    uv run python -m mergeguard.testsets --repo sympy/sympy freeze-d016   # once, right after D-016
    uv run python -m mergeguard.testsets --repo sympy/sympy freeze-d016-recall
    uv run python -m mergeguard.testsets --repo sympy/sympy status        # counts only, never labels

d016-scored         the held-out commits the one-time D-016 run scored (time saved). A record.
d016-recall-scored  the subset D-016 could judge for recall: commits whose base had a full run, so a
                    label could exist (amendment B). Never counted again.
ts2                 by rule, fixed before its data exists: held-out PR heads with a full run that are
                    not in d016-recall-scored. That covers (a) held-out heads that become labelable
                    once their base runs, and (b) PRs created after the current listing, frozen into
                    eval_split as held-out (newer than every listed PR) before any is replayed.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

from mergeguard import db
from mergeguard.evaluate import split_shas
from mergeguard.repos import REPOS

D016 = "d016-scored"
D016_RECALL = "d016-recall-scored"


class FreezeRefused(RuntimeError):
    pass


def frozen(conn, repo_id: int, name: str) -> bool:
    return conn.execute("SELECT 1 FROM test_set_freezes WHERE name = ? AND repo_id = ?", (name, repo_id)).fetchone() \
        is not None


def _freeze(conn, repo_id: int, name: str, shas, now: str) -> int:
    shas = sorted(shas)
    with conn:
        conn.execute("INSERT INTO test_set_freezes VALUES (?, ?, ?, ?)", (name, repo_id, len(shas), now))
        conn.executemany("INSERT INTO test_sets VALUES (?, ?, ?, ?)", [(name, repo_id, s, now) for s in shas])
    return len(shas)


def members(conn, repo_id: int, name: str) -> set[str]:
    return {s for (s,) in conn.execute("SELECT sha FROM test_sets WHERE name = ? AND repo_id = ?", (name, repo_id))}


def freeze_d016(conn, repo_id: int, now: str) -> int:
    """Record exactly the commits D-016 scored; refuse if that cannot be shown to be the same set."""
    if frozen(conn, repo_id, D016):
        raise FreezeRefused("d016-scored is already frozen for this repo")
    row = conn.execute("SELECT results FROM heldout_runs WHERE repo_id = ?", (repo_id,)).fetchone()
    if row is None:
        raise FreezeRefused("no D-016 run for this repo")
    shas = split_shas(conn, repo_id, "heldout")
    scored = json.loads(row[0])["commits"]
    if len(shas) != scored:
        raise FreezeRefused(f"held-out now has {len(shas)} commits with a run, D-016 scored {scored}: "
                            "new runs arrived first, so the scored set cannot be rebuilt")
    return _freeze(conn, repo_id, D016, shas, now)


def labelable(conn, repo_id: int, shas: set[str]) -> set[str]:
    """Heads that can carry a label: some PR containing the head has a base with a full (ok) run."""
    ran = {s for (s,) in conn.execute(
        "SELECT sha FROM test_runs WHERE repo_id = ? AND attempt = 1 AND status = 'ok'", (repo_id,))}
    return {sha for sha, base in conn.execute("SELECT sha, base_sha FROM pr_commits WHERE repo_id = ?", (repo_id,))
            if sha in shas and base in ran}


def freeze_d016_recall(conn, repo_id: int, now: str) -> int:
    """The part of d016-scored that D-016 could judge for recall, as the data stood when it ran."""
    if frozen(conn, repo_id, D016_RECALL):
        raise FreezeRefused("d016-recall-scored is already frozen for this repo")
    if not frozen(conn, repo_id, D016):
        raise FreezeRefused("freeze d016-scored first")
    scored = members(conn, repo_id, D016)
    ran_at = conn.execute("SELECT ran_at FROM heldout_runs WHERE repo_id = ?", (repo_id,)).fetchone()[0]
    later = conn.execute("SELECT COUNT(*) FROM replay_dispatches WHERE repo_id = ? AND claimed_at > ?",
                         (repo_id, ran_at)).fetchone()[0]
    if later:
        raise FreezeRefused(f"{later} commits were claimed for replay after D-016 ran: base runs may have "
                            "arrived, so labelability at D-016 time cannot be rebuilt")
    return _freeze(conn, repo_id, D016_RECALL, labelable(conn, repo_id, scored), now)


def ts2(conn, repo_id: int) -> list[str]:
    """The ts2 rule: held-out heads with a full run, minus what D-016 could judge for recall."""
    if not (frozen(conn, repo_id, D016) and frozen(conn, repo_id, D016_RECALL)):
        raise FreezeRefused("freeze d016-scored and d016-recall-scored before ts2 can be defined")
    scored = members(conn, repo_id, D016_RECALL)
    return [s for s in split_shas(conn, repo_id, "heldout") if s not in scored]


def _main() -> None:
    p = argparse.ArgumentParser(prog="python -m mergeguard.testsets")
    p.add_argument("--db", default=str(db.DEFAULT_PATH))
    p.add_argument("--repo", required=True, choices=sorted(REPOS))
    p.add_argument("command", choices=("freeze-d016", "freeze-d016-recall", "status"))
    args = p.parse_args()
    conn = db.init_db(args.db)
    repo_id = conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (args.repo,)).fetchone()[0]
    if args.command == "freeze-d016":
        try:
            print(f"froze {freeze_d016(conn, repo_id, datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ'))} "
                  "commits as d016-scored")
        except FreezeRefused as e:
            raise SystemExit(f"refused: {e}")
    if args.command == "freeze-d016-recall":
        try:
            print(f"froze {freeze_d016_recall(conn, repo_id, datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ'))} "
                  "commits as d016-recall-scored")
        except FreezeRefused as e:
            raise SystemExit(f"refused: {e}")
    print(f"d016-scored: {len(members(conn, repo_id, D016))} commits")
    print(f"d016-recall-scored: {len(members(conn, repo_id, D016_RECALL))} commits")
    try:
        print(f"ts2 so far (held-out heads with a run, not scored by D-016): {len(ts2(conn, repo_id))}")
    except FreezeRefused as e:
        print(f"ts2: {e}")
    conn.close()


if __name__ == "__main__":
    _main()
