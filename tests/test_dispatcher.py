"""Tests for the dispatcher (pilot step 5b).

`post` is always a fake, so no test talks to GitHub. The rules under test:
- claim, then POST, then record the run ID;
- never dispatch a commit twice;
- `pending` (unknown outcome) is never resent automatically;
- the POST can only reach the fork's one dispatch URL.
"""

import json
import sqlite3
from types import SimpleNamespace

import pytest

from mergeguard import db, dispatcher

NOW = "2026-12-20T15:00:00Z"


def S(n):
    """A valid 40-hex SHA for test number n."""
    return f"{n:040x}"


B1, B2 = S(901), S(902)
SETUP = dispatcher.Setup("s2", S(777), "test setup")
OLD = dispatcher.Setup("s1", S(776), "retired test setup")


def head_is(commit):
    """Fake run lookup: every run GitHub reports ran on `commit`."""
    return lambda run_id: commit


GOOD = head_is(SETUP.commit)


@pytest.fixture
def conn(tmp_path):
    """A small world:
    PR 10 unmerged, 3 commits on B1   PR 11 unmerged, c1 on B2
    PR 12 merged, m1 on B1            PR 13 unmerged, c1 again (same commit as PR 11)
    PR 14 unmerged, x1 on B1          PR 15 unmerged, y1 on x1 (x1 is a head AND a base)
    """
    c = db.init_db(tmp_path / "t.sqlite")
    c.execute("INSERT INTO repos (repo_id, full_name, default_branch) VALUES (1, 'Textualize/rich', 'main')")
    prs = {10: 0, 11: 0, 12: 1, 13: 0, 14: 0, 15: 0}
    for number, merged in prs.items():
        c.execute(
            "INSERT INTO pull_requests (repo_id, number, state, merged, created_at, closed_at)"
            " VALUES (1, ?, 'closed', ?, '2026-06-01T00:00:00Z', '2026-06-02T00:00:00Z')",
            (number, merged),
        )
    commits = [
        (10, S(1), 1, B1), (10, S(2), 2, B1), (10, S(3), 3, B1),
        (11, S(11), 1, B2), (12, S(12), 1, B1), (13, S(11), 1, B2),
        (14, S(14), 1, B1), (15, S(15), 1, S(14)),
    ]
    c.executemany(
        "INSERT INTO pr_commits (repo_id, pr_number, sha, position, committed_at, base_sha)"
        " VALUES (1, ?, ?, ?, '2026-06-01T12:00:00Z', ?)",
        commits,
    )
    c.commit()
    yield c
    c.close()


class FakePost:
    def __init__(self, status=200, body=None, error=None):
        self.status = status
        self.body = {"workflow_run_id": 555, "html_url": "https://x"} if body is None else body
        self.error = error
        self.calls = []

    def __call__(self, url, payload):
        self.calls.append((url, payload))
        if self.error:
            raise self.error
        return self.status, self.body


def states(conn):
    return dict(conn.execute("SELECT sha, state FROM replay_dispatches"))


# --- what still needs running --------------------------------------------------


def test_needed_commits_dedupes_and_marks_bases(conn):
    needed = dict(dispatcher.needed_commits(conn, 1, SETUP))
    assert len(needed) == 9  # 7 distinct heads + B1 + B2 (x1 counted once)
    assert needed[S(11)] == 11  # in PRs 11 and 13: the smaller PR number is kept
    assert needed[B1] == needed[B2] == 0  # pure base commits
    assert needed[S(14)] == 14  # head AND base: keeps its PR number for fetch fallback


def test_needed_excludes_claimed_and_already_tested_commits(conn):
    dispatcher.send(conn, 1, SETUP, GOOD, [(S(1), 10)], FakePost(), batch_id="b1", now=NOW)
    conn.execute(
        "INSERT INTO test_runs (repo_id, sha, python, os, attempt, scope, status)"
        " VALUES (1, ?, '3.12', 'ubuntu24', 1, 'full', 'ok')",
        (S(2),),
    )
    needed = dict(dispatcher.needed_commits(conn, 1, SETUP))
    assert S(1) not in needed and S(2) not in needed


# --- the happy path --------------------------------------------------------------


def test_send_posts_once_to_the_fork_and_records_run_id(conn):
    post = FakePost()
    run_id = dispatcher.send(conn, 1, SETUP, GOOD, [(S(1), 10), (B1, 0)], post, batch_id="b1", now=NOW)
    assert run_id == 555
    [(url, payload)] = post.calls
    assert url == dispatcher.DISPATCH_URL
    assert payload["ref"] == "mergeguard-s2" and payload["return_run_details"] is True
    assert json.loads(payload["inputs"]["commits"]) == [
        {"sha": S(1), "pr": 10},
        {"sha": B1, "pr": 0},
    ]
    rows = conn.execute("SELECT sha, setup, state, gha_run_id, batch_id FROM replay_dispatches ORDER BY sha")
    assert rows.fetchall() == [(S(1), "s2", "dispatched", 555, "b1"), (B1, "s2", "dispatched", 555, "b1")]


# --- never twice -------------------------------------------------------------


def test_same_commit_is_never_posted_twice(conn):
    dispatcher.send(conn, 1, SETUP, GOOD, [(S(1), 10)], FakePost(), batch_id="b1", now=NOW)
    second = FakePost()
    with pytest.raises(sqlite3.IntegrityError):
        dispatcher.send(conn, 1, SETUP, GOOD, [(S(2), 10), (S(1), 10)], second, batch_id="b2", now=NOW)
    assert second.calls == []  # refused at claim time, before any POST
    assert S(2) not in states(conn)  # and the claim of S(2) was rolled back too


def test_network_failure_leaves_rows_pending_and_blocks_further_sends(conn):
    with pytest.raises(OSError):
        dispatcher.send(conn, 1, SETUP, GOOD, [(S(1), 10)], FakePost(error=OSError("reset")), batch_id="b1", now=NOW)
    assert states(conn) == {S(1): "pending"}  # GitHub may or may not have received it
    with pytest.raises(dispatcher.DispatchError, match="pending"):
        dispatcher.require_clean_ledger(conn, repo_id=1)


def test_success_without_run_id_stays_pending(conn):
    with pytest.raises(dispatcher.DispatchError, match="run id"):
        dispatcher.send(conn, 1, SETUP, GOOD, [(S(1), 10)], FakePost(status=204, body={}), batch_id="b1", now=NOW)
    assert states(conn) == {S(1): "pending"}


def test_rejected_post_marks_failed_and_retry_is_opt_in(conn):
    with pytest.raises(dispatcher.DispatchError, match="422"):
        dispatcher.send(conn, 1, SETUP, GOOD, [(S(1), 10)], FakePost(status=422, body={"message": "bad"}), batch_id="b1", now=NOW)
    assert states(conn) == {S(1): "failed"}
    assert S(1) not in dict(dispatcher.needed_commits(conn, 1, SETUP))
    assert S(1) in dict(dispatcher.needed_commits(conn, 1, SETUP, retry_failed=True))
    dispatcher.send(conn, 1, SETUP, GOOD, [(S(1), 10)], FakePost(), batch_id="b2", now=NOW)  # retry reclaims it
    assert states(conn) == {S(1): "dispatched"}


# --- input safety --------------------------------------------------------------


@pytest.mark.parametrize(
    "sha, pr", [("abc", 1), (S(0xABCDEF).upper(), 1), (S(1), -1), (S(1), "7; rm -rf ~")]
)
def test_invalid_entries_are_refused_before_claiming(conn, sha, pr):
    post = FakePost()
    with pytest.raises(ValueError):
        dispatcher.send(conn, 1, SETUP, GOOD, [(sha, pr)], post, batch_id="b1", now=NOW)
    assert post.calls == [] and states(conn) == {}


def test_post_dispatch_refuses_any_other_url():
    def no_token():
        raise AssertionError("token must not be requested for a refused URL")

    for url in (
        "https://api.github.com/repos/Textualize/rich/actions/workflows/x.yml/dispatches",
        dispatcher.DISPATCH_URL + "?x=1",
        "https://evil.example/dispatches",
    ):
        with pytest.raises(ValueError):
            dispatcher.post_dispatch(url, {}, token_provider=no_token)


# --- first batch is hand-picked -------------------------------------------------


def test_smoke_batch_mixes_unmerged_heads_bases_and_an_intermediate_commit(conn):
    batch = dispatcher.smoke_batch(conn, 1, dispatcher.needed_commits(conn, 1, SETUP), size=6)
    shas = [sha for sha, _ in batch]
    assert len(shas) == len(set(shas)) <= 6
    assert S(2) in shas  # an intermediate commit of the multi-commit PR 10
    assert B1 in shas  # its base
    assert S(12) not in shas  # merged PRs are not smoke-test material


# --- recording a run that was dispatched by hand --------------------------------


def run_client(path=".github/workflows/mergeguard-replay.yml", job_shas=(S(12),), head=SETUP.commit):
    jobs = {"jobs": [{"name": f"replay {s}"} for s in job_shas], "total_count": len(job_shas)}

    class Client:
        def get(self, url, params=None):
            body = {"path": path, "head_sha": head} if url.endswith("/runs/777") else jobs
            return SimpleNamespace(status=200, body=body)

    return Client()


def test_record_existing_run_after_checking_it(conn):
    dispatcher.record_existing_run(conn, 1, SETUP, [(S(12), 12)], 777, run_client(), batch_id="trial", now=NOW)
    assert conn.execute("SELECT sha, setup, state, gha_run_id FROM replay_dispatches").fetchall() == [
        (S(12), "s2", "dispatched", 777)
    ]


@pytest.mark.parametrize(
    "client",
    [run_client(path=".github/workflows/other.yml"), run_client(job_shas=(S(1),)), run_client(head=S(5))],
    ids=["wrong workflow", "sha not in run", "other setup"],
)
def test_record_refuses_a_run_that_does_not_match(conn, client):
    with pytest.raises(dispatcher.DispatchError):
        dispatcher.record_existing_run(conn, 1, SETUP, [(S(12), 12)], 777, client, batch_id="trial", now=NOW)
    assert states(conn) == {}


# --- one run per commit per setup (D-007) ---------------------------------------


def test_new_setup_needs_every_commit_again_but_only_once(conn):
    dispatcher.send(conn, 1, OLD, head_is(OLD.commit), [(S(1), 10)], FakePost(), batch_id="old", now=NOW)
    assert S(1) not in dict(dispatcher.needed_commits(conn, 1, OLD))
    assert S(1) in dict(dispatcher.needed_commits(conn, 1, SETUP))  # new setup: once more
    dispatcher.send(conn, 1, SETUP, GOOD, [(S(1), 10)], FakePost(), batch_id="new", now=NOW)
    assert S(1) not in dict(dispatcher.needed_commits(conn, 1, SETUP))
    with pytest.raises(sqlite3.IntegrityError):
        dispatcher.send(conn, 1, SETUP, GOOD, [(S(1), 10)], FakePost(), batch_id="again", now=NOW)


def test_run_on_the_wrong_fork_commit_is_flagged_and_stops_sending(conn):
    with pytest.raises(dispatcher.DispatchError, match="setup"):
        dispatcher.send(conn, 1, SETUP, head_is(S(5)), [(S(1), 10)], FakePost(), batch_id="b1", now=NOW)
    assert conn.execute("SELECT state, gha_run_id FROM replay_dispatches").fetchall() == [("setup_mismatch", 555)]
    with pytest.raises(dispatcher.DispatchError, match="setup_mismatch"):
        dispatcher.require_clean_ledger(conn, repo_id=1)


def test_failed_run_lookup_leaves_rows_pending(conn):
    def lookup_fails(run_id):
        raise OSError("timeout")

    with pytest.raises(OSError):
        dispatcher.send(conn, 1, SETUP, lookup_fails, [(S(1), 10)], FakePost(), batch_id="b1", now=NOW)
    assert states(conn) == {S(1): "pending"}


def test_setup_without_a_commit_cannot_dispatch(conn):
    post = FakePost()
    with pytest.raises(dispatcher.DispatchError, match="commit"):
        dispatcher.send(conn, 1, dispatcher.Setup("s9", None, "not deployed"), GOOD, [(S(1), 10)], post, batch_id="b", now=NOW)
    assert post.calls == [] and states(conn) == {}


def test_only_the_newest_setup_is_current():
    assert dispatcher.current_setup() is dispatcher.SETUPS[-1]
    names = [s.name for s in dispatcher.SETUPS]
    assert names == [f"s{i}" for i in range(1, len(names) + 1)]


# --- more than one repo (D-011) ------------------------------------------------------------

from mergeguard import repos  # noqa: E402


def test_rich_settings_are_exactly_the_pilot_ones():
    assert dispatcher.FORK == "sahilsamant01/rich" and dispatcher.UPSTREAM_REPO == "Textualize/rich"
    assert dispatcher.DISPATCH_URL == (
        "https://api.github.com/repos/sahilsamant01/rich/actions/workflows/mergeguard-replay.yml/dispatches"
    )
    assert [(s.name, s.commit) for s in dispatcher.SETUPS] == [
        ("s1", "4df5b6ddceb1c19b7e8d6ee3a1165e82ea9ac30f"),
        ("s2", "473e23c5c4d00e811b002868498c4a60b6bea268"),
        ("s3", "a9ff4ad001dc0c91c3f308435920450ba3990fda"),
    ]
    assert (repos.RICH.python, repos.RICH.rootdir) == ("3.12", "tests")


def test_post_dispatch_allows_each_known_repo_and_nothing_else():
    class Asked(Exception):
        pass

    def asked():
        raise Asked

    for r in repos.REPOS.values():
        with pytest.raises(Asked):  # got past the URL check to the token
            dispatcher.post_dispatch(r.dispatch_url, {}, token_provider=asked)
    with pytest.raises(ValueError):
        dispatcher.post_dispatch(repos.SYMPY.dispatch_url.replace("sahilsamant01", "sympy"), {},
                                 token_provider=asked)


def test_undeployed_setup_cannot_be_sent_for_sympy(conn):
    with pytest.raises(dispatcher.DispatchError, match="no fork commit"):
        dispatcher.send(conn, 1, repos.Setup("s9", None, "not deployed"), GOOD, [(S(1), 10)],
                        lambda u, p: (204, {}), "b", NOW, repos.SYMPY)


def _freeze(conn, heldout=()):
    conn.executemany(
        "INSERT INTO eval_split (repo_id, pr_number, split, frozen_at) VALUES (1, ?, ?, ?)",
        [(n, "heldout" if n in heldout else "dev", NOW) for (n,) in conn.execute("SELECT number FROM pull_requests")],
    )


def test_sympy_refuses_to_dispatch_before_the_split_is_frozen(conn):
    with pytest.raises(dispatcher.DispatchError, match="not frozen"):
        dispatcher.require_frozen_split(conn, 1, repos.SYMPY)
    conn.execute("INSERT INTO eval_split VALUES (1, 10, 'dev', ?)", (NOW,))  # partial split
    with pytest.raises(dispatcher.DispatchError, match="not frozen"):
        dispatcher.require_frozen_split(conn, 1, repos.SYMPY)
    for n in (11, 12, 13, 14, 15):
        conn.execute("INSERT INTO eval_split VALUES (1, ?, 'dev', ?)", (n, NOW))
    dispatcher.require_frozen_split(conn, 1, repos.SYMPY)  # complete: allowed
    dispatcher.require_frozen_split(conn, 1, repos.RICH)  # rich predates the rule


def test_sympy_smoke_batch_never_picks_heldout_prs(conn):
    _freeze(conn, heldout={10, 11, 13})
    needed = dispatcher.needed_commits(conn, 1, SETUP)
    batch = dispatcher.smoke_batch(conn, 1, needed, size=20, dev_only=True)
    prs = {pr for _, pr in batch}
    assert prs and not prs & {10, 11, 13}
    assert {S(1), S(2), S(3), S(11)}.isdisjoint({sha for sha, _ in batch})


def test_send_posts_to_the_repos_own_fork(conn):
    deployed = repos.Setup("s1", S(555), "fake deployed sympy setup")
    seen = []

    def post(url, payload):
        seen.append(url)
        return 200, {"workflow_run_id": 4242}

    dispatcher.send(conn, 1, deployed, head_is(deployed.commit), [(S(1), 10)], post, "b", NOW, repos.SYMPY)
    assert seen == [repos.SYMPY.dispatch_url] and "sahilsamant01/sympy" in seen[0]


# --- bases first (D-017) ------------------------------------------------------------------------


def ran(c, *shas):
    for sha in shas:
        c.execute("INSERT INTO test_runs (repo_id, sha, python, os, attempt, scope, status, setup, rootdir)"
                  " VALUES (1, ?, '3.14', 'ubuntu24', 1, 'full', 'ok', 's2', '.')", (sha,))


def test_bases_come_first_ranked_by_how_many_run_heads_they_unlock(conn):
    ran(conn, S(1), S(2), S(12), S(11))  # three heads wait for B1, one for B2
    needed = dispatcher.needed_commits(conn, 1, SETUP)
    assert needed[:3] == [(B1, 0), (B2, 0), (S(14), 14)]  # x1 is a base (of y1) that unlocks nothing yet
    assert dispatcher.needed_commits(conn, 1, SETUP, only_bases=True) == needed[:3]
    assert {sha for sha, _ in needed[3:]} == {S(3), S(15)}


def test_a_failed_head_run_does_not_count_as_waiting(conn):
    conn.execute("INSERT INTO test_runs (repo_id, sha, python, os, attempt, scope, status, setup, rootdir)"
                 " VALUES (1, ?, '3.14', 'ubuntu24', 1, 'full', 'collect_error', 's2', '.')", (S(11),))
    ran(conn, S(1))
    bases = dispatcher.needed_commits(conn, 1, SETUP, only_bases=True)
    # B2's only head failed to collect, so B2 unlocks nothing and ties with x1 (broken by sha)
    assert bases == [(B1, 0), (S(14), 14), (B2, 0)]


def test_heads_whose_base_ran_or_is_claimed_come_before_the_rest(conn):
    ran(conn, B1)
    heads = [sha for sha, pr in dispatcher.needed_commits(conn, 1, SETUP) if sha not in (B2, S(14))]
    assert heads[:4] == [S(1), S(2), S(3), S(12)] and set(heads[4:]) == {S(11), S(15)}
    conn.execute("INSERT INTO replay_dispatches (repo_id, sha, setup, pr_number, state, batch_id, claimed_at, updated_at)"
                 " VALUES (1, ?, 's2', 0, 'pending', 'b', ?, ?)", (B2, NOW, NOW))
    heads = [sha for sha, pr in dispatcher.needed_commits(conn, 1, SETUP) if sha != S(14)]
    assert heads[:5] == [S(1), S(2), S(3), S(11), S(12)]  # each group by PR number: 10, 11, 12


# --- reconcile cancelled runs (D-017 amendment A) ------------------------------------------------


class FakeClient:
    def __init__(self, runs, jobs):
        self.runs, self.jobs, self.calls = runs, jobs, []

    def get(self, path, params=None, cache=True, cache_missing=True):
        self.calls.append(("get", path, cache))
        return SimpleNamespace(body=self.runs[int(path.rsplit("/", 1)[1])])

    def get_all(self, path, params=None, items_key=None):
        self.calls.append(("get_all", path))
        return [{"name": f"replay {sha}", "conclusion": c} for sha, c in self.jobs[int(path.split("/")[-2])].items()]


def dispatched(c, run_id, *shas):
    for sha in shas:
        c.execute("INSERT INTO replay_dispatches (repo_id, sha, setup, pr_number, batch_id, state, gha_run_id,"
                  " claimed_at, updated_at) VALUES (1, ?, 's2', 0, 'b', 'dispatched', ?, ?, ?)",
                  (sha, run_id, NOW, NOW))


REPO = SimpleNamespace(fork="me/rich")
CANCELLED = {"status": "completed", "conclusion": "cancelled"}


def test_reconcile_marks_only_unfinished_jobs_of_cancelled_runs(conn):
    dispatched(conn, 7, S(1), S(2), S(3), S(12))
    dispatched(conn, 8, S(11))
    ran(conn, S(12))  # has a result: never touched
    client = FakeClient({7: CANCELLED, 8: {"status": "completed", "conclusion": "success"}},
                        {7: {S(1): "cancelled", S(2): "success", S(12): "cancelled"}, 8: {S(11): "success"}})
    counts = dispatcher.reconcile(conn, 1, SETUP, client, REPO, NOW)
    assert counts == {"runs checked": 2, "cancelled": 2, "left: job succeeded": 1, "left: run not cancelled": 1}
    st = states(conn)
    assert st[S(1)] == st[S(3)] == "cancelled"  # S(3) had no job listed at all
    assert st[S(2)] == st[S(12)] == st[S(11)] == "dispatched"
    assert ("get", "/repos/me/rich/actions/runs/7", False) in client.calls  # run state is never cached
    hist = conn.execute("SELECT sha, gha_run_id, job_conclusion FROM dispatch_cancellations ORDER BY sha").fetchall()
    assert hist == [(S(1), 7, "cancelled"), (S(3), 7, None)]
    with pytest.raises(sqlite3.IntegrityError, match="insert-only"):
        conn.execute("DELETE FROM dispatch_cancellations")


def test_reconcile_leaves_runs_still_going(conn):
    dispatched(conn, 7, S(1))
    client = FakeClient({7: {"status": "in_progress", "conclusion": None}}, {7: {}})
    assert dispatcher.reconcile(conn, 1, SETUP, client, REPO, NOW)["left: run not cancelled"] == 1
    assert states(conn)[S(1)] == "dispatched"


def test_cancelled_commits_are_needed_again_and_can_be_claimed(conn):
    dispatched(conn, 7, S(1))
    assert S(1) not in dict(dispatcher.needed_commits(conn, 1, SETUP))
    dispatcher.reconcile(conn, 1, SETUP, FakeClient({7: CANCELLED}, {7: {S(1): "cancelled"}}), REPO, NOW)
    assert S(1) in dict(dispatcher.needed_commits(conn, 1, SETUP))
    post = FakePost(body={"workflow_run_id": 9, "html_url": "x"})
    dispatcher.send(conn, 1, SETUP, GOOD, [(S(1), 10)], post, "b2", NOW)
    assert states(conn)[S(1)] == "dispatched" and S(1) not in dict(dispatcher.needed_commits(conn, 1, SETUP))
