"""The App's worker: take a job, analyse, post the check run (build step 6d, decision D-019).

One thread in the webhook process (webhook.app_from_env starts it). Per job:
  1. claim the oldest queued job (state running);
  2. post a check run "in_progress" so the PR shows MergeGuard is working;
  3. analyse (analysis.analyze; it never raises, and any error there is "full");
  4. complete the check run as neutral with the rendered result. If step 2 failed, create the
     completed run instead. A stale head is published as full;
  5. record what was decided and the latency (webhook received -> result posted).
If nothing could be posted, the job is "failed": the CI step then times out and runs the full suite.
Jobs left "running" by a crash are queued again at start.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from mergeguard.app import analysis, publish, store
from mergeguard.app.analysis import Decision
from mergeguard.app.github_app import AppClient, InstallationAuth, credentials_from_env

log = logging.getLogger(__name__)
ClientFor = Callable[[int, str], Any]


@dataclass(frozen=True)
class Job:
    job_id: int
    delivery_id: str
    installation_id: int
    repo: str
    pr_number: int
    head_sha: str
    received_at: str


def _seconds(start: str, end: str) -> float:
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return (datetime.strptime(end, fmt) - datetime.strptime(start, fmt)).total_seconds()


def claim_next(conn: sqlite3.Connection, now: str) -> Job | None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT job_id, delivery_id, installation_id, repo, pr_number, head_sha, received_at "
                           "FROM jobs WHERE state = 'queued' ORDER BY job_id LIMIT 1").fetchone()
        if row is not None:
            conn.execute("UPDATE jobs SET state = 'running', updated_at = ? WHERE job_id = ?", (now, row[0]))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return None if row is None else Job(*row)


def requeue_interrupted(conn: sqlite3.Connection, now: str) -> int:
    return conn.execute("UPDATE jobs SET state = 'queued', updated_at = ? WHERE state = 'running'", (now,)).rowcount


def _finish(conn: sqlite3.Connection, job: Job, state: str, d: Decision, run_id: int | None, started: str,
            finished: str) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("INSERT INTO job_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            job.job_id, d.mode, d.reason, json.dumps(list(d.files)), None if d.risk is None else d.risk.score,
            None if d.risk is None else d.risk.band, run_id, started, finished, _seconds(job.received_at, finished)))
        conn.execute("UPDATE jobs SET state = ?, updated_at = ? WHERE job_id = ?", (state, finished, job.job_id))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def process(conn: sqlite3.Connection, job: Job, client_for: ClientFor, now: Callable[[], str]) -> str:
    started = now()
    try:
        client = client_for(job.installation_id, job.repo)
    except Exception:  # noqa: BLE001
        log.exception("login failed for job %s", job.job_id)
        _finish(conn, job, "failed", Decision(job.head_sha, "full", (), "MergeGuard could not log in to GitHub"),
                None, started, now())
        return "failed"
    run_id = None
    try:
        run_id = client.create_check_run(job.repo, job.head_sha, status="in_progress")
    except Exception:  # noqa: BLE001
        log.warning("could not create the in-progress check run for job %s", job.job_id)
    try:
        decision = analysis.analyze(client, conn, job.repo, job.pr_number, job.head_sha)
    except Exception as e:  # noqa: BLE001  analyze should never raise; if it does, run everything
        decision = Decision(job.head_sha, "full", (), f"MergeGuard error ({type(e).__name__})")
    out = publish.render(decision)
    state = "done"
    try:
        if run_id is None:
            run_id = client.create_check_run(job.repo, job.head_sha, status="completed", conclusion="neutral",
                                             output=out)
        else:
            client.update_check_run(job.repo, run_id, status="completed", conclusion="neutral", output=out)
    except Exception:  # noqa: BLE001
        log.exception("could not post the result of job %s", job.job_id)
        state = "failed"
    _finish(conn, job, state, decision, run_id, started, now())
    return state


def run_once(conn: sqlite3.Connection, client_for: ClientFor, now: Callable[[], str]) -> bool:
    job = claim_next(conn, now())
    if job is None:
        return False
    process(conn, job, client_for, now)
    return True


def _utcnow() -> str:
    from datetime import UTC
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def clients_from_env() -> ClientFor:
    """One AppClient per (installation, repo), from the App id and key in the user's environment."""
    app_id, key = credentials_from_env()
    cache: dict[tuple[int, str], Any] = {}

    def client_for(installation_id: int, repo: str) -> Any:
        k = (installation_id, repo)
        if k not in cache:
            cache[k] = AppClient(InstallationAuth(app_id, key, installation_id, repo))
        return cache[k]

    return client_for


class Worker:
    def __init__(self, store_path: str | Path, client_for: ClientFor, poll: float = 1.0,
                 now: Callable[[], str] = _utcnow):
        self.store_path = store_path
        self.client_for = client_for
        self.poll = poll
        self.now = now
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="mergeguard-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)

    def _loop(self) -> None:
        conn = store.open_store(self.store_path)
        try:
            requeue_interrupted(conn, self.now())
            while not self._stop.is_set():
                try:
                    busy = run_once(conn, self.client_for, self.now)
                except Exception:  # noqa: BLE001  keep the worker alive; the job's CI falls back to full
                    log.exception("worker step failed")
                    busy = False
                if not busy:
                    self._stop.wait(self.poll)
        finally:
            conn.close()
