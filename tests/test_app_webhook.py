"""Tests for the GitHub App webhook receiver (build step 6a, decision D-019). No network."""

import hashlib
import hmac
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from mergeguard.app import store, webhook

SECRET = b"test-secret-not-real"
HEAD = "a" * 40
BASE = "b" * 40


def pr_payload(action="opened", number=7, head=HEAD, base=BASE, repo="octo/demo", installation=99):
    return {
        "action": action,
        "number": number,
        "installation": {"id": installation},
        "repository": {"full_name": repo},
        "pull_request": {"number": number, "head": {"sha": head}, "base": {"sha": base}},
    }


def sign(body: bytes, secret: bytes = SECRET) -> str:
    return "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "app.sqlite"


@pytest.fixture
def client(db_path):
    return TestClient(webhook.create_app(db_path, SECRET, now=lambda: "2026-12-21T00:00:00Z"))


def post(client, payload, event="pull_request", delivery="d-1", signature=None, raw=None):
    body = raw if raw is not None else json.dumps(payload).encode()
    headers = {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery, "Content-Type": "application/json"}
    sig = sign(body) if signature is None else signature
    if sig is not False:
        headers["X-Hub-Signature-256"] = sig
    return client.post("/webhook", content=body, headers=headers)


def rows(db_path, sql):
    conn = store.open_store(db_path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def jobs(db_path):
    return rows(db_path, "SELECT delivery_id, installation_id, repo, pr_number, head_sha, base_sha, state "
                         "FROM jobs ORDER BY job_id")


# --- signatures ------------------------------------------------------------------------------------


def test_signature_accepts_only_the_exact_hmac_sha256():
    body = b'{"x":1}'
    assert webhook.verify_signature(SECRET, body, sign(body))
    assert not webhook.verify_signature(SECRET, body, sign(body, b"other"))
    assert not webhook.verify_signature(SECRET, body + b" ", sign(body))
    assert not webhook.verify_signature(SECRET, body, None)
    assert not webhook.verify_signature(SECRET, body, "")
    assert not webhook.verify_signature(SECRET, body, sign(body).replace("sha256=", "sha1="))
    assert not webhook.verify_signature(SECRET, body, sign(body).upper())
    assert not webhook.verify_signature(SECRET, body, "sha256=" + "zz" * 32)


@pytest.mark.parametrize("signature", [False, "", "sha256=" + "0" * 64, "sha1=abc"])
def test_unsigned_or_badly_signed_requests_are_refused_and_store_nothing(client, db_path, signature):
    r = post(client, pr_payload(), signature=signature)
    assert r.status_code == 401
    assert rows(db_path, "SELECT * FROM deliveries") == [] and jobs(db_path) == []


def test_signature_is_checked_before_the_body_is_parsed(client, db_path):
    r = post(client, None, raw=b"not json", signature="sha256=" + "0" * 64)
    assert r.status_code == 401  # not 400: an unsigned body is never parsed


def test_a_signature_from_another_secret_is_refused(client):
    body = json.dumps(pr_payload()).encode()
    assert post(client, None, raw=body, signature=sign(body, b"guess")).status_code == 401


# --- queueing ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
def test_a_signed_pull_request_event_queues_one_job(client, db_path, action):
    r = post(client, pr_payload(action=action))
    assert r.status_code == 202 and r.json() == {"status": "queued"}
    assert jobs(db_path) == [("d-1", 99, "octo/demo", 7, HEAD, BASE, "queued")]
    assert rows(db_path, "SELECT delivery_id, event, action, outcome FROM deliveries") == [
        ("d-1", "pull_request", action, "queued")]


def test_a_repeated_delivery_is_acknowledged_and_ignored(client, db_path):
    assert post(client, pr_payload()).status_code == 202
    r = post(client, pr_payload(head="c" * 40))
    assert r.status_code == 200 and r.json() == {"status": "duplicate"}
    assert [j[4] for j in jobs(db_path)] == [HEAD]


def test_a_newer_head_supersedes_queued_jobs_of_the_same_pr_only(client, db_path):
    post(client, pr_payload(), delivery="d-1")
    post(client, pr_payload(number=8), delivery="d-2")
    post(client, pr_payload(repo="octo/other"), delivery="d-3")
    post(client, pr_payload(action="synchronize", head="c" * 40), delivery="d-4")
    assert [(j[0], j[6]) for j in jobs(db_path)] == [
        ("d-1", "superseded"), ("d-2", "queued"), ("d-3", "queued"), ("d-4", "queued")]


def test_a_running_job_is_not_superseded(client, db_path):
    post(client, pr_payload(), delivery="d-1")
    conn = store.open_store(db_path)
    conn.execute("UPDATE jobs SET state = 'running'")
    conn.commit()
    conn.close()
    post(client, pr_payload(action="synchronize", head="c" * 40), delivery="d-2")
    assert [j[6] for j in jobs(db_path)] == ["running", "queued"]


@pytest.mark.parametrize("event, payload", [
    ("pull_request", pr_payload(action="closed")),
    ("pull_request", pr_payload(action="labeled")),
    ("ping", {"zen": "hi"}),
    ("issues", {"action": "opened"}),
])
def test_other_events_and_actions_are_recorded_as_ignored(client, db_path, event, payload):
    r = post(client, payload, event=event)
    assert r.status_code == 200 and r.json() == {"status": "ignored"}
    assert jobs(db_path) == []
    assert rows(db_path, "SELECT outcome FROM deliveries") == [("ignored",)]


# --- malformed input ---------------------------------------------------------------------------------


def _bad(**changes):
    p = pr_payload()
    for path, value in changes.items():
        node = p
        *parents, last = path.split("__")
        for key in parents:
            node = node[key]
        node[last] = value
    return p


@pytest.mark.parametrize("payload", [
    _bad(pull_request__head={"sha": "a" * 39}),
    _bad(pull_request__head={"sha": "g" * 40}),
    _bad(pull_request__base={"sha": None}),
    _bad(repository={"full_name": "no-slash"}),
    _bad(repository={"full_name": "a/b/c"}),
    _bad(repository={"full_name": "../x"}),
    _bad(installation={"id": "99"}),
    _bad(number=0),
    _bad(number=True),
    {"action": "opened"},
    [],
])
def test_a_signed_but_malformed_payload_is_400_and_stores_nothing(client, db_path, payload):
    r = post(client, payload)
    assert r.status_code == 400
    assert rows(db_path, "SELECT * FROM deliveries") == [] and jobs(db_path) == []


def test_signed_invalid_json_is_400(client, db_path):
    assert post(client, None, raw=b"{nope").status_code == 400
    assert rows(db_path, "SELECT * FROM deliveries") == []


@pytest.mark.parametrize("delivery", ["", "x" * 101, "bad id!"])
def test_a_missing_or_odd_delivery_id_is_400(client, db_path, delivery):
    assert post(client, pr_payload(), delivery=delivery).status_code == 400
    assert jobs(db_path) == []


def test_a_body_over_1_mb_is_refused_before_anything_else(client, db_path):
    body = b"{" + b" " * webhook.MAX_BODY + b"}"
    assert post(client, None, raw=body).status_code == 413
    assert rows(db_path, "SELECT * FROM deliveries") == []


def test_a_body_just_under_the_cap_is_read(client):
    body = json.dumps(pr_payload()).encode()
    body = body[:-1] + b" " * (webhook.MAX_BODY - len(body)) + b"}"
    assert len(body) == webhook.MAX_BODY
    assert post(client, None, raw=body).status_code == 202


# --- store and startup -------------------------------------------------------------------------------


def test_deliveries_are_insert_only(client, db_path):
    post(client, pr_payload())
    conn = store.open_store(db_path)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE deliveries SET outcome = 'ignored'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM deliveries")
    conn.close()


def test_store_reaches_the_latest_version_and_reopening_changes_nothing(db_path):
    conn = store.open_store(db_path)
    v = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    assert v == store.latest_version() >= 1
    conn = store.open_store(db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == v
    conn.close()


def test_a_store_newer_than_the_code_is_refused(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute(f"PRAGMA user_version = {store.latest_version() + 1}")
    conn.close()
    with pytest.raises(RuntimeError, match="newer"):
        store.open_store(db_path)


@pytest.mark.parametrize("value", [None, "", "   "])
def test_app_refuses_to_start_without_a_webhook_secret(monkeypatch, tmp_path, value):
    if value is None:
        monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
    else:
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", value)
    with pytest.raises(RuntimeError, match="GITHUB_WEBHOOK_SECRET"):
        webhook.app_from_env()


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_get_on_the_webhook_is_not_allowed(client):
    assert client.get("/webhook").status_code == 405


# --- gaps found by the mutation check ------------------------------------------------------------------


def test_a_non_ascii_signature_header_is_refused_not_an_error():
    # compare_digest raises on non-ASCII text: the format check must reject it first
    assert not webhook.verify_signature(SECRET, b"{}", "sha256=" + "é" * 64)


def test_create_app_refuses_an_empty_secret(db_path):
    with pytest.raises(RuntimeError, match="empty"):
        webhook.create_app(db_path, b"  ")


def test_a_repo_name_of_only_dots_is_400(client, db_path):
    assert post(client, _bad(repository={"full_name": "octo/.."})).status_code == 400


class FakeRequest:
    def __init__(self, chunks, length=None):
        self.headers = {} if length is None else {"content-length": length}
        self._chunks = chunks

    async def stream(self):
        for c in self._chunks:
            yield c


def read(req):
    import asyncio
    return asyncio.run(webhook._read_capped(req))


def test_the_declared_length_alone_refuses_an_oversized_body():
    assert read(FakeRequest([b"{}"], length=str(webhook.MAX_BODY + 1))) is None
    assert read(FakeRequest([b"{}"], length="12abc")) is None
    assert read(FakeRequest([b"{}"], length=str(webhook.MAX_BODY))) == b"{}"


def test_a_body_without_a_length_is_cut_off_while_streaming():
    chunk = b" " * 100_000
    assert read(FakeRequest([chunk] * 10)) == chunk * 10  # exactly 1 MB
    assert read(FakeRequest([chunk] * 10 + [b"x"])) is None
