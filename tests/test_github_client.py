"""Tests for the cached GitHub client (pilot step 2).

No test touches the network: the client takes a `fetch` function, and these
tests pass in FakeGitHub, which serves scripted responses and records every
request it receives. Sleeping and the clock are faked too, so rate-limit
tests run instantly.
"""

import json
import os

import pytest

from mergeguard import github_client as gc

TOKEN = "SECRET-TOKEN-123"
API = "https://api.github.com"


class FakeGitHub:
    """Scripted stand-in for the network. `routes` maps URL -> list of responses."""

    def __init__(self, routes):
        self.routes = {url: list(resps) for url, resps in routes.items()}
        self.calls = []  # (url, headers) for every request made

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        queue = self.routes.get(url)
        if not queue:
            raise AssertionError(f"unexpected request to {url}")
        status, resp_headers, body = queue.pop(0) if len(queue) > 1 else queue[0]
        return status, resp_headers, json.dumps(body).encode()


def ok(body, remaining=4000, reset=0, link=None):
    headers = {"x-ratelimit-remaining": str(remaining), "x-ratelimit-reset": str(reset)}
    if link:
        headers["link"] = link
    return (200, headers, body)


class Clock:
    def __init__(self, now=1000.0):
        self.now = now
        self.slept = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock():
    return Clock()


def make_client(tmp_path, fake, clock, tokens=(TOKEN,)):
    token_iter = iter(tokens)
    return gc.GitHubClient(
        cache_dir=tmp_path / "cache",
        fetch=fake,
        token_provider=lambda: next(token_iter),
        sleep=clock.sleep,
        clock=clock.time,
    )


def cache_files(tmp_path):
    return [p for p in (tmp_path / "cache").rglob("*") if p.is_file()]


# --- caching -----------------------------------------------------------------


def test_second_call_is_served_from_disk_without_network(tmp_path, clock):
    fake = FakeGitHub({f"{API}/repos/o/r": [ok({"name": "r"})]})
    client = make_client(tmp_path, fake, clock)
    first = client.get("/repos/o/r")
    second = client.get("/repos/o/r")
    assert first.body == second.body == {"name": "r"}
    assert (first.from_cache, second.from_cache) == (False, True)
    assert len(fake.calls) == 1


def test_cache_survives_a_new_client_instance(tmp_path, clock):
    fake = FakeGitHub({f"{API}/repos/o/r": [ok({"name": "r"})]})
    make_client(tmp_path, fake, clock).get("/repos/o/r")
    again = make_client(tmp_path, fake, clock).get("/repos/o/r")
    assert again.from_cache and len(fake.calls) == 1


def test_query_parameter_order_does_not_matter(tmp_path, clock):
    url = f"{API}/repos/o/r/pulls?per_page=100&state=closed"
    fake = FakeGitHub({url: [ok([])]})
    client = make_client(tmp_path, fake, clock)
    client.get("/repos/o/r/pulls", params={"state": "closed", "per_page": 100})
    client.get("/repos/o/r/pulls?per_page=100&state=closed")
    assert len(fake.calls) == 1


def test_404_can_be_refused_instead_of_cached_for_just_created_resources(tmp_path, clock):
    # A run GitHub has just created may briefly 404; caching that would be permanent.
    url = f"{API}/repos/o/r/actions/runs/7"
    fake = FakeGitHub({url: [(404, {}, {"message": "Not Found"}), ok({"id": 7})]})
    client = make_client(tmp_path, fake, clock)
    with pytest.raises(gc.GitHubError, match="404"):
        client.get("/repos/o/r/actions/runs/7", cache_missing=False)
    assert cache_files(tmp_path) == []
    assert client.get("/repos/o/r/actions/runs/7", cache_missing=False).body == {"id": 7}


def test_uncached_get_neither_reads_nor_writes_the_cache(tmp_path, clock):
    # A run's status changes while it runs; a cached "in_progress" would be permanent.
    url = f"{API}/repos/o/r/actions/runs/7"
    fake = FakeGitHub({url: [ok({"status": "in_progress"}), ok({"status": "completed"})]})
    client = make_client(tmp_path, fake, clock)
    assert client.get("/repos/o/r/actions/runs/7", cache=False).body["status"] == "in_progress"
    assert cache_files(tmp_path) == []
    assert client.get("/repos/o/r/actions/runs/7", cache=False).body["status"] == "completed"


def test_404_is_cached_as_a_real_answer(tmp_path, clock):
    fake = FakeGitHub({f"{API}/repos/o/gone": [(404, {}, {"message": "Not Found"})]})
    client = make_client(tmp_path, fake, clock)
    assert client.get("/repos/o/gone").status == 404
    assert client.get("/repos/o/gone").from_cache
    assert len(fake.calls) == 1


def test_server_error_is_not_cached(tmp_path, clock):
    fake = FakeGitHub({f"{API}/repos/o/r": [(502, {}, {"message": "Bad Gateway"})]})
    client = make_client(tmp_path, fake, clock)
    with pytest.raises(gc.GitHubError):
        client.get("/repos/o/r")
    assert cache_files(tmp_path) == []


def test_interrupted_write_leaves_no_cache_file(tmp_path, clock, monkeypatch):
    fake = FakeGitHub({f"{API}/repos/o/r": [ok({"name": "r"})]})
    client = make_client(tmp_path, fake, clock)

    def crash(src, dst):
        raise KeyboardInterrupt  # e.g. Ctrl-C between writing and renaming

    monkeypatch.setattr(gc.os, "replace", crash)
    with pytest.raises(KeyboardInterrupt):
        client.get("/repos/o/r")
    assert cache_files(tmp_path) == []  # neither the final file nor a temp file


# --- security ----------------------------------------------------------------


def test_token_is_sent_but_never_written_to_disk(tmp_path, clock):
    fake = FakeGitHub({f"{API}/repos/o/r": [ok({"name": "r"})]})
    client = make_client(tmp_path, fake, clock)
    client.get("/repos/o/r")
    assert fake.calls[0][1]["Authorization"] == f"Bearer {TOKEN}"
    for path in cache_files(tmp_path):
        assert TOKEN not in path.read_text()
    assert TOKEN not in repr(client)


def test_refuses_hosts_other_than_api_github_com(tmp_path, clock):
    fake = FakeGitHub({})
    client = make_client(tmp_path, fake, clock)
    for bad in ("https://evil.example/repos/o/r", "http://api.github.com/repos/o/r"):
        with pytest.raises(ValueError):
            client.get(bad)
    assert fake.calls == []


def test_pagination_refuses_next_link_to_another_host(tmp_path, clock):
    fake = FakeGitHub(
        {f"{API}/items": [ok([1], link='<https://evil.example/steal>; rel="next"')]}
    )
    client = make_client(tmp_path, fake, clock)
    with pytest.raises(ValueError):
        client.get_all("/items")
    assert [url for url, _ in fake.calls] == [f"{API}/items"]


def test_redirect_within_api_github_com_is_followed_and_cached(tmp_path, clock):
    new = f"{API}/repositories/42"
    fake = FakeGitHub(
        {f"{API}/repos/o/old-name": [(301, {"location": new}, {})], new: [ok({"id": 42})]}
    )
    client = make_client(tmp_path, fake, clock)
    assert client.get("/repos/o/old-name").body == {"id": 42}
    assert client.get("/repos/o/old-name").from_cache
    assert len(fake.calls) == 2


def test_redirect_to_another_host_is_refused(tmp_path, clock):
    fake = FakeGitHub(
        {f"{API}/repos/o/r": [(302, {"location": "https://evil.example/x"}, {})]}
    )
    client = make_client(tmp_path, fake, clock)
    with pytest.raises(ValueError):
        client.get("/repos/o/r")
    assert len(fake.calls) == 1  # the token never went to evil.example
    assert cache_files(tmp_path) == []


def test_no_cache_hit_needs_a_token(tmp_path, clock):
    fake = FakeGitHub({f"{API}/repos/o/r": [ok({"name": "r"})]})
    make_client(tmp_path, fake, clock).get("/repos/o/r")
    offline = make_client(tmp_path, fake, clock, tokens=())  # no token available
    assert offline.get("/repos/o/r").from_cache


# --- pagination --------------------------------------------------------------


def test_get_all_follows_next_links_and_caches_each_page(tmp_path, clock):
    p2 = f"{API}/items?page=2"
    fake = FakeGitHub(
        {
            f"{API}/items": [ok([1, 2], link=f'<{p2}>; rel="next", <{p2}>; rel="last"')],
            p2: [ok([3])],
        }
    )
    client = make_client(tmp_path, fake, clock)
    assert client.get_all("/items") == [1, 2, 3]
    assert client.get_all("/items") == [1, 2, 3]  # second time fully offline
    assert len(fake.calls) == 2


def test_get_all_can_unwrap_list_inside_object(tmp_path, clock):
    fake = FakeGitHub({f"{API}/runs": [ok({"total_count": 2, "workflow_runs": ["a", "b"]})]})
    client = make_client(tmp_path, fake, clock)
    assert client.get_all("/runs", items_key="workflow_runs") == ["a", "b"]


# --- rate limits and retries -------------------------------------------------


def test_waits_for_reset_when_remaining_is_low(tmp_path, clock):
    fake = FakeGitHub(
        {
            f"{API}/a": [ok({}, remaining=5, reset=1600)],
            f"{API}/b": [ok({})],
        }
    )
    client = make_client(tmp_path, fake, clock)
    client.get("/a")  # leaves only 5 requests, reset at t=1600
    client.get("/b")  # must wait ~600s first
    assert clock.slept and 600 <= clock.slept[0] <= 602


def test_retry_after_is_honoured(tmp_path, clock):
    fake = FakeGitHub(
        {f"{API}/a": [(429, {"retry-after": "30"}, {"message": "slow down"}), ok({"x": 1})]}
    )
    client = make_client(tmp_path, fake, clock)
    assert client.get("/a").body == {"x": 1}
    assert clock.slept == [30]


def test_401_refreshes_token_once_then_succeeds(tmp_path, clock):
    fake = FakeGitHub({f"{API}/a": [(401, {}, {"message": "Bad credentials"}), ok({"x": 1})]})
    client = make_client(tmp_path, fake, clock, tokens=("old", "new"))
    assert client.get("/a").body == {"x": 1}
    assert [h["Authorization"] for _, h in fake.calls] == ["Bearer old", "Bearer new"]


def test_persistent_401_gives_up(tmp_path, clock):
    fake = FakeGitHub({f"{API}/a": [(401, {}, {"message": "Bad credentials"})]})
    client = make_client(tmp_path, fake, clock, tokens=("t1", "t2", "t3"))
    with pytest.raises(gc.GitHubError, match="401"):
        client.get("/a")
    assert len(fake.calls) == 2  # original + exactly one refresh
