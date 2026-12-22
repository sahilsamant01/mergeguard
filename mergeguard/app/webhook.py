"""Webhook receiver of the GitHub App (build step 6a, decision D-019).

Run (the user starts it; the shell loads their own .env, which Claude never reads):
    set -a; source .env; set +a
    uv run uvicorn --factory mergeguard.app.webhook:app_from_env --host 127.0.0.1 --port 8000

Order of checks on POST /webhook, cheapest and safest first:
  1. body size: over 1 MB is refused (413) while reading, before anything else;
  2. signature: X-Hub-Signature-256 must be the HMAC-SHA256 of the raw body under the webhook
     secret, compared in constant time (401). Nothing unsigned is parsed or stored;
  3. delivery id and JSON shape (400);
  4. a repeated X-GitHub-Delivery is acknowledged and ignored (a replay);
  5. pull_request opened / synchronize / reopened queues a job (202), and supersedes queued jobs of
     the same PR; every other signed event is recorded as ignored (200).
It makes no GitHub calls: the worker does that later, so the reply is well inside GitHub's 10 s.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from mergeguard.app import store

MAX_BODY = 1_000_000
QUEUED_ACTIONS = frozenset({"opened", "synchronize", "reopened"})
_DELIVERY = re.compile(r"^[A-Za-z0-9-]{1,100}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_NAME = re.compile(r"^(?!\.+$)[A-Za-z0-9._-]{1,100}$")
_SIG = re.compile(r"^sha256=[0-9a-f]{64}$")


class BadPayload(ValueError):
    pass


def verify_signature(secret: bytes, body: bytes, header: str | None) -> bool:
    if not header or not _SIG.match(header):
        return False
    expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


def _utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _positive_int(value: Any) -> int:
    if type(value) is not int or value <= 0:  # bool is an int subclass: refused on purpose
        raise BadPayload("expected a positive integer")
    return value


def _sha(value: Any) -> str:
    if not isinstance(value, str) or not _SHA.match(value):
        raise BadPayload("expected a 40-character hex sha")
    return value


def _repo(value: Any) -> str:
    if not isinstance(value, str) or value.count("/") != 1:
        raise BadPayload("expected owner/name")
    owner, name = value.split("/")
    if not _OWNER.match(owner) or not _NAME.match(name):
        raise BadPayload("expected owner/name")
    return value


def parse_job(payload: Any) -> dict[str, Any]:
    """The job fields of a pull_request payload, every one validated."""
    try:
        pr = payload["pull_request"]
        return {
            "installation_id": _positive_int(payload["installation"]["id"]),
            "repo": _repo(payload["repository"]["full_name"]),
            "pr_number": _positive_int(payload["number"]),
            "head_sha": _sha(pr["head"]["sha"]),
            "base_sha": _sha(pr["base"]["sha"]),
        }
    except (KeyError, TypeError) as e:
        raise BadPayload("missing field") from e


async def _read_capped(request: Request) -> bytes | None:
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY):
        return None
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _record(conn: sqlite3.Connection, delivery: str, event: str, action: str | None, outcome: str,
            job: dict[str, Any] | None, now: str) -> bool:
    """Store the delivery (and its job) in one transaction. False if the delivery was seen before."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        try:
            conn.execute("INSERT INTO deliveries VALUES (?, ?, ?, ?, ?)", (delivery, event, action, now, outcome))
        except sqlite3.IntegrityError:
            conn.execute("ROLLBACK")
            return False
        if job is not None:
            conn.execute("UPDATE jobs SET state = 'superseded', updated_at = ? "
                         "WHERE repo = ? AND pr_number = ? AND state = 'queued'",
                         (now, job["repo"], job["pr_number"]))
            conn.execute(
                "INSERT INTO jobs (delivery_id, installation_id, repo, pr_number, head_sha, base_sha, state, "
                "received_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?)",
                (delivery, job["installation_id"], job["repo"], job["pr_number"], job["head_sha"],
                 job["base_sha"], now, now))
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def create_app(store_path: str | Path, secret: bytes, now: Callable[[], str] = _utcnow,
               worker: Any = None) -> FastAPI:
    """`worker` (6d) has start() and stop(); it runs for the life of the app."""
    if not secret.strip():
        raise RuntimeError("an empty webhook secret would accept anything")
    store.open_store(store_path).close()  # create or upgrade before the first request

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if worker is not None:
            worker.start()
        try:
            yield
        finally:
            if worker is not None:
                worker.stop()

    app = FastAPI(title="MergeGuard", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/webhook")
    async def receive(request: Request) -> JSONResponse:
        body = await _read_capped(request)
        if body is None:
            return JSONResponse({"error": "body too large"}, status_code=413)
        if not verify_signature(secret, body, request.headers.get("x-hub-signature-256")):
            return JSONResponse({"error": "bad signature"}, status_code=401)
        delivery = request.headers.get("x-github-delivery", "")
        event = request.headers.get("x-github-event", "")
        if not _DELIVERY.match(delivery) or not _DELIVERY.match(event.replace("_", "-")):
            return JSONResponse({"error": "bad delivery or event header"}, status_code=400)
        try:
            payload = json.loads(body)
        except ValueError:
            return JSONResponse({"error": "invalid JSON"}, status_code=400)
        action = payload.get("action") if isinstance(payload, dict) else None
        action = action if isinstance(action, str) else None
        job = None
        if event == "pull_request" and action in QUEUED_ACTIONS:
            try:
                job = parse_job(payload)
            except BadPayload as e:
                return JSONResponse({"error": str(e)}, status_code=400)
        elif not isinstance(payload, dict):
            return JSONResponse({"error": "expected a JSON object"}, status_code=400)
        outcome = "queued" if job else "ignored"
        conn = store.open_store(store_path)
        try:
            fresh = _record(conn, delivery, event, action, outcome, job, now())
        finally:
            conn.close()
        if not fresh:
            return JSONResponse({"status": "duplicate"}, status_code=200)
        return JSONResponse({"status": outcome}, status_code=202 if job else 200)

    return app


def app_from_env() -> FastAPI:
    """uvicorn factory: the receiver plus the worker thread. Settings come from the user's own .env."""
    secret = os.environ.get("GITHUB_WEBHOOK_SECRET", "")
    if not secret.strip():
        raise RuntimeError("GITHUB_WEBHOOK_SECRET is not set: refusing to start without signature checks")
    path = os.environ.get("MERGEGUARD_APP_DB", str(store.DEFAULT_PATH))
    from mergeguard.app.worker import Worker, clients_from_env  # needs the App id and key (6d)
    return create_app(path, secret.encode(), worker=Worker(path, clients_from_env()))
