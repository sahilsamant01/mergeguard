"""Tests for publishing and the worker loop (build step 6d, decision D-019). Fake GitHub, no network."""

import json

import pytest

import mergeguard_ci as ci
from mergeguard.app import analysis, publish, store, worker
from mergeguard.app.analysis import Decision
from mergeguard.risk import Risk

HEAD = "c" * 40
RISK = Risk(34, "medium", (("source lines changed", 14), ("widely imported source changed", 10),
                           ("source files changed", 5), ("test files changed", 5)))
SELECT = Decision(HEAD, "select", ("tests/test_a.py", "tests/test_b.py"), "selected", RISK, 40, 3)
FULL = Decision(HEAD, "full", (), "hub module changed", RISK, 40, 0)
STALE = Decision(HEAD, "stale", (), "the pull request has a newer head")


# --- rendering ---------------------------------------------------------------------------------------------


def test_select_title_summary_and_machine_block():
    out = publish.render(SELECT)
    assert out["title"] == "Run 2 of 40 test files · risk medium (34)"
    assert "source lines changed: +14" in out["summary"] and "never blocks a merge" in out["summary"]
    assert "`tests/test_a.py`" in out["text"]
    block = ci.parse_block(out["text"])
    assert block == {"version": 1, "head_sha": HEAD, "mode": "select", "files": ["tests/test_a.py", "tests/test_b.py"],
                     "reason": "selected", "risk": {"score": 34, "band": "medium",
                                                    "reasons": [list(r) for r in RISK.reasons]}}


def test_a_full_result_never_lists_files_even_if_given_some():
    p = publish.payload(Decision(HEAD, "full", ("tests/test_a.py",), "hub module changed"))
    assert (p["mode"], p["files"]) == ("full", [])


def test_full_title_states_the_reason():
    out = publish.render(FULL)
    assert out["title"] == "Run the full suite: hub module changed · risk medium (34)"
    assert ci.parse_block(out["text"])["mode"] == "full"


def test_stale_is_published_as_full():
    out = publish.render(STALE)
    assert out["title"] == "Run the full suite: superseded by a newer push"
    block = ci.parse_block(out["text"])
    assert (block["mode"], block["files"], block["risk"]) == ("full", [], None)


def test_a_selection_too_large_to_publish_becomes_full():
    many = tuple(f"tests/{'x' * 200}_{i}.py" for i in range(400))
    out = publish.render(Decision(HEAD, "select", many, "selected", RISK, 500, 0))
    assert ci.parse_block(out["text"])["mode"] == "full"
    assert out["title"].startswith("Run the full suite: selection too large to publish")
    assert all(len(v) <= 65535 for v in out.values())


def test_the_title_never_exceeds_githubs_limit():
    out = publish.render(Decision(HEAD, "full", (), "x" * 70000))
    assert len(out["title"]) <= publish.MAX_TITLE


# --- the queue ------------------------------------------------------------------------------------------------


@pytest.fixture
def conn(tmp_path):
    c = store.open_store(tmp_path / "app.sqlite")
    yield c
    c.close()


def add_job(conn, delivery, pr=7, head=HEAD, state="queued", received="2026-12-21T00:00:00Z"):
    conn.execute("INSERT INTO deliveries VALUES (?, 'pull_request', 'opened', ?, 'queued')", (delivery, received))
    conn.execute("INSERT INTO jobs (delivery_id, installation_id, repo, pr_number, head_sha, base_sha, state, "
                 "received_at, updated_at) VALUES (?, 99, 'octo/demo', ?, ?, ?, ?, ?, ?)",
                 (delivery, pr, head, "b" * 40, state, received, received))


def states(conn):
    return [s for (s,) in conn.execute("SELECT state FROM jobs ORDER BY job_id")]


def test_claim_takes_the_oldest_queued_job_and_marks_it_running(conn):
    add_job(conn, "d1", state="superseded")
    add_job(conn, "d2")
    add_job(conn, "d3", pr=8)
    job = worker.claim_next(conn, "T")
    assert (job.delivery_id, job.pr_number) == ("d2", 7)
    assert states(conn) == ["superseded", "running", "queued"]
    assert worker.claim_next(conn, "T").delivery_id == "d3"
    assert worker.claim_next(conn, "T") is None


def test_interrupted_jobs_are_queued_again_at_start(conn):
    for i, s in enumerate(["running", "done", "failed", "superseded"]):
        add_job(conn, f"d{i}", state=s)
    assert worker.requeue_interrupted(conn, "T") == 1
    assert states(conn) == ["queued", "done", "failed", "superseded"]


# --- processing -----------------------------------------------------------------------------------------------


class FakeClient:
    def __init__(self, fail_create=False, fail_update=False):
        self.calls = []
        self.fail_create, self.fail_update = fail_create, fail_update

    def create_check_run(self, repo, head_sha, status, conclusion=None, output=None):
        self.calls.append(("create", repo, head_sha, status, conclusion, output))
        if self.fail_create:
            raise RuntimeError("create failed")
        return 555

    def update_check_run(self, repo, run_id, status, conclusion=None, output=None):
        self.calls.append(("update", repo, run_id, status, conclusion, output))
        if self.fail_update:
            raise RuntimeError("update failed")


class Clock:
    def __init__(self):
        self.t = ["2026-12-21T00:00:05Z", "2026-12-21T00:00:09Z", "2026-12-21T00:00:09Z"]

    def __call__(self):
        return self.t.pop(0) if len(self.t) > 1 else self.t[0]


def run_job(conn, monkeypatch, decision, client):
    monkeypatch.setattr(worker.analysis, "analyze", lambda *a, **k: decision)
    add_job(conn, "d1")
    job = worker.claim_next(conn, "T")
    return worker.process(conn, job, lambda inst, repo: client, Clock())


def result(conn):
    return conn.execute("SELECT mode, reason, files, risk_score, risk_band, check_run_id, latency_s "
                        "FROM job_results").fetchone()


def test_a_job_posts_in_progress_then_a_neutral_result(conn, monkeypatch):
    client = FakeClient()
    assert run_job(conn, monkeypatch, SELECT, client) == "done"
    assert [c[:5] for c in client.calls] == [("create", "octo/demo", HEAD, "in_progress", None),
                                             ("update", "octo/demo", 555, "completed", "neutral")]
    assert client.calls[1][5] == publish.render(SELECT)
    assert states(conn) == ["done"]
    assert result(conn) == ("select", "selected", json.dumps(list(SELECT.files)), 34, "medium", 555, 9.0)


def test_a_stale_head_is_published_as_full_so_ci_never_waits(conn, monkeypatch):
    client = FakeClient()
    run_job(conn, monkeypatch, STALE, client)
    assert ci.parse_block(client.calls[-1][5]["text"])["mode"] == "full"
    assert result(conn)[:2] == ("stale", "the pull request has a newer head")


def test_if_the_first_check_run_fails_the_result_is_still_posted(conn, monkeypatch):
    client = FakeClient(fail_create=True)
    run_job(conn, monkeypatch, FULL, client)
    assert [c[0] for c in client.calls] == ["create", "create"]
    assert client.calls[-1][3:] == ("completed", "neutral", publish.render(FULL))


def test_a_failed_publish_marks_the_job_failed_and_is_recorded(conn, monkeypatch):
    assert run_job(conn, monkeypatch, SELECT, FakeClient(fail_update=True)) == "failed"
    assert states(conn) == ["failed"] and result(conn)[0] == "select"


def test_no_github_login_fails_the_job_without_raising(conn, monkeypatch):
    monkeypatch.setattr(worker.analysis, "analyze", lambda *a, **k: SELECT)
    add_job(conn, "d1")
    job = worker.claim_next(conn, "T")

    def broken(inst, repo):
        raise RuntimeError("no key")

    assert worker.process(conn, job, broken, Clock()) == "failed"
    assert result(conn)[:2] == ("full", "MergeGuard could not log in to GitHub")


def test_an_analysis_that_raises_is_published_as_full(conn, monkeypatch):
    client = FakeClient()

    def boom(*a, **k):
        raise ZeroDivisionError()

    monkeypatch.setattr(worker.analysis, "analyze", boom)
    add_job(conn, "d1")
    worker.process(conn, worker.claim_next(conn, "T"), lambda i, r: client, Clock())
    assert ci.parse_block(client.calls[-1][5]["text"])["reason"] == "MergeGuard error (ZeroDivisionError)"


def test_run_once_processes_one_job_or_reports_idle(conn, monkeypatch):
    monkeypatch.setattr(worker.analysis, "analyze", lambda *a, **k: SELECT)
    assert worker.run_once(conn, lambda i, r: FakeClient(), Clock()) is False
    add_job(conn, "d1")
    assert worker.run_once(conn, lambda i, r: FakeClient(), Clock()) is True
    assert states(conn) == ["done"]


def test_job_results_are_insert_only(conn, monkeypatch):
    import sqlite3
    run_job(conn, monkeypatch, SELECT, FakeClient())
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE job_results SET mode = 'full'")


def test_latency_is_from_webhook_received_to_result_posted(conn, monkeypatch):
    run_job(conn, monkeypatch, SELECT, FakeClient())
    assert result(conn)[6] == 9.0  # received 00:00:00, posted 00:00:09


def test_client_cache_reuses_one_client_per_installation_and_repo(monkeypatch):
    made = []
    monkeypatch.setattr(worker, "credentials_from_env", lambda: ("1", b"key"))
    monkeypatch.setattr(worker, "InstallationAuth", lambda *a, **k: made.append(a) or object())
    monkeypatch.setattr(worker, "AppClient", lambda auth: ("client", auth))
    client_for = worker.clients_from_env()
    assert client_for(99, "octo/demo") is client_for(99, "octo/demo")
    client_for(99, "octo/other")
    assert len(made) == 2


def test_the_worker_thread_starts_requeues_and_stops(tmp_path, monkeypatch):
    path = tmp_path / "app.sqlite"
    c = store.open_store(path)
    add_job(c, "d1", state="running")
    c.close()
    monkeypatch.setattr(worker.analysis, "analyze", lambda *a, **k: SELECT)
    client = FakeClient()
    w = worker.Worker(path, lambda i, r: client, poll=0.01)
    w.start()
    import time
    for _ in range(200):
        if client.calls[-1:] and client.calls[-1][0] == "update":
            break
        time.sleep(0.01)
    w.stop()
    c = store.open_store(path)
    assert states(c) == ["done"]
    c.close()
