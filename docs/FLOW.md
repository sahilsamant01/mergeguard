# Flow: what happens to one pull request

The parts are described in [ARCHITECTURE.md](ARCHITECTURE.md), and what goes wrong in
[FAILURE.md](FAILURE.md).

## 1. The webhook arrives

A PR is opened, reopened or pushed to. GitHub sends a signed `pull_request` event and
[`webhook.py`](../mergeguard/app/webhook.py) checks it, cheapest first:

1. The body is at most 1 MB, else 413.
2. The HMAC-SHA256 signature matches, else 401. Nothing before this point is parsed or stored.
3. The headers and every field used are well formed, else 400.
4. The delivery id is new. A repeat is acknowledged and ignored.

It then queues a job and answers 202. Any job still queued for the same PR becomes `superseded`. Other signed
events are recorded and ignored.

## 2. The worker takes the job

[`worker.py`](../mergeguard/app/worker.py) claims the oldest queued job, logs in with a token limited to that
one repo, and posts an "in progress" check run.

```mermaid
stateDiagram-v2
    [*] --> queued: signed webhook
    queued --> superseded: newer push to the same PR
    queued --> running: worker claims it
    running --> queued: server restarted mid-job
    running --> done: result posted
    running --> failed: could not log in or post
```

## 3. The analysis

[`analysis.py`](../mergeguard/app/analysis.py) reads, and never runs:

1. the PR's current head, which must still be the job's commit;
2. the changed files, then the head again, in case a push landed meanwhile;
3. the full file tree at that commit;
4. each `.py` file not seen before, checked against its git hash, parsed with `ast` and cached as imports only.

## 4. The decision

[`selector.py`](../mergeguard/selector.py) answers with test files, or with the full suite and a reason:

| situation | answer |
|---|---|
| a config file or an unknown file type changed | full: `unmapped file (…)` |
| a source file was deleted or renamed | full: `source file deleted or renamed` |
| a changed file does not parse | full: `changed file does not parse` |
| a changed module is directly imported by at least 15% of test files | full: `hub module changed` |
| nothing was selected, for example a README-only PR | full: `empty selection` |
| otherwise | changed test files + direct importers + tree readers |

## 5. The check run

[`publish.py`](../mergeguard/app/publish.py) completes the check run, always as "neutral". It holds a title
("Run 1 of 8 test files · risk medium (28)"), the reasons, and a small JSON block for CI with the commit, the
mode and the files. The job's decision and its delay since the webhook are saved.

## 6. The CI step

Meanwhile the PR's own workflow has started [`mergeguard_ci.py`](../ci/mergeguard_ci.py). It asks GitHub for the
check run every 10 s, for up to 180 s, and accepts it only if it:

- comes from the configured App id, is completed, and names this exact commit;
- says "select", with a non-empty list;
- lists only `.py` files that exist inside the checkout and do not start with `-`.

If all of that holds, it runs `pytest` on those files. If anything does not, it runs the whole suite and prints
why. Either way the job passes or fails on pytest's own result.

## Timings seen live

On the small demo repo, results were posted 6 to 13 s after the webhook. With the server off, CI ran the full
suite after 184 s. The log lines are in [demo/README.md](demo/README.md).

## How the measurements were made

1. List closed PRs and replay each commit's full suite in a fork, rerunning failures once.
2. Label a failure as PR-caused only if it fails twice and passed, or did not exist, on the PR's base.
3. Freeze a split by date: the newest 30% of PRs are held out.
4. Build and compare selectors on dev only, then freeze S1.
5. Score held-out once. The code refuses a second run.
