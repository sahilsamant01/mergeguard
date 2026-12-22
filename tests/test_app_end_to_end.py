"""End to end without the network (6d, D-019): signed webhook -> queue -> worker thread -> analysis ->
check run -> the CI script's decision. Only GitHub is faked; every MergeGuard piece is the real one."""

import json
import time

from fastapi.testclient import TestClient

import mergeguard_ci as ci
from mergeguard.app import store, webhook, worker
from test_app_analysis import HEAD, PR, REPO, FakeGitHub
from test_app_webhook import SECRET, pr_payload, sign


class GitHubWithChecks(FakeGitHub):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.runs = {}

    def create_check_run(self, repo, head_sha, status, conclusion=None, output=None):
        rid = len(self.runs) + 1
        self.runs[rid] = {"id": rid, "name": "MergeGuard", "status": status, "app": {"id": 4242},
                          "head_sha": head_sha, "output": output or {}}
        return rid

    def update_check_run(self, repo, rid, status, conclusion=None, output=None):
        self.runs[rid] |= {"status": status, "conclusion": conclusion, "output": output}


def wait_until(pred, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_a_pull_request_flows_from_webhook_to_the_ci_selection(tmp_path):
    gh = GitHubWithChecks()
    path = tmp_path / "app.sqlite"
    app = webhook.create_app(path, SECRET, worker=worker.Worker(path, lambda inst, repo: gh, poll=0.01))
    body = json.dumps(pr_payload(number=PR, head=HEAD, repo=REPO)).encode()
    with TestClient(app) as client:  # the context runs the lifespan: the worker thread starts and stops
        r = client.post("/webhook", content=body, headers={
            "X-GitHub-Event": "pull_request", "X-GitHub-Delivery": "e2e-1", "X-Hub-Signature-256": sign(body)})
        assert r.status_code == 202
        assert wait_until(lambda: any(x["status"] == "completed" for x in gh.runs.values()))
    (run,) = gh.runs.values()
    assert run["conclusion"] == "neutral" and run["output"]["title"].startswith("Run 1 of 8 test files")

    checkout = tmp_path / "checkout"
    (checkout / "tests").mkdir(parents=True)
    (checkout / "tests" / "test_core.py").write_text("")
    assert ci.decide(ci.find_run([run], 4242), HEAD, checkout) == (["tests/test_core.py"], "selected")

    conn = store.open_store(path)
    state, latency = conn.execute("SELECT j.state, r.latency_s FROM jobs j JOIN job_results r USING (job_id)").fetchone()
    conn.close()
    assert state == "done" and latency >= 0
