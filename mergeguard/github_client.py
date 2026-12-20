"""Read-only GitHub REST client with a write-once disk cache (decision D-003).

What it guarantees:
- Every successful (200) or "not found" (404) response is saved under
  `cache_dir`, and the same URL is never requested again.
- It only ever sends requests to https://api.github.com. Links and
  redirects that point anywhere else are refused, so the token can't leak.
- The token comes from `gh auth token`, is held only in memory, and is
  never written to disk or shown in repr().
- It waits before the rate limit runs out, honours Retry-After, retries
  5xx errors a few times, and refreshes the token once on a 401.

Every outside effect (network, token, sleep, clock) is a constructor
argument, so tests can replace them and never touch the network.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

log = logging.getLogger(__name__)

API_HOST = "api.github.com"
API_ROOT = f"https://{API_HOST}"
DEFAULT_CACHE_DIR = Path("data/raw/github")
CACHED_STATUSES = {200, 404}
REDIRECT_STATUSES = {301, 302, 307, 308}
MAX_ATTEMPTS = 3
MAX_REDIRECTS = 3
KEPT_HEADERS = ("link", "etag")  # the only response headers worth caching

# fetch(url, request_headers) -> (status, lowercase response headers, body bytes)
Fetch = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


class GitHubError(RuntimeError):
    """A GitHub request failed in a way the caller must handle."""


@dataclass(frozen=True)
class Response:
    url: str
    status: int
    body: Any
    headers: dict[str, str]
    fetched_at: str
    from_cache: bool


# --- pieces with no state ----------------------------------------------------


def canonical_url(path_or_url: str, params: dict[str, Any] | None = None) -> str:
    """Return one canonical https://api.github.com URL, or raise ValueError.

    Query parameters are sorted so `?a=1&b=2` and `?b=2&a=1` share a cache
    entry. Anything that isn't exactly https on api.github.com is refused.
    """
    url = API_ROOT + path_or_url if path_or_url.startswith("/") else path_or_url
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != API_HOST:
        raise ValueError(f"refusing non-GitHub-API URL: {url!r}")
    query = parse_qsl(parts.query, keep_blank_values=True)
    query += [(k, str(v)) for k, v in (params or {}).items()]
    return urlunsplit(("https", API_HOST, parts.path, urlencode(sorted(query)), ""))


def next_link(link_header: str) -> str | None:
    """Extract the rel="next" URL from a GitHub Link header, if any."""
    for part in link_header.split(","):
        url, *attrs = part.split(";")
        url = url.strip()
        if url.startswith("<") and url.endswith(">"):
            if any(a.strip() == 'rel="next"' for a in attrs):
                return url[1:-1]
    return None


def gh_token() -> str:
    """Ask the GitHub CLI for the logged-in user's token (memory only)."""
    try:
        out = subprocess.run(
            ["gh", "auth", "token"], capture_output=True, text=True, check=True, timeout=30
        )
    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise GitHubError("could not get a token: run `gh auth login` first") from None
    token = out.stdout.strip()
    if not token:
        raise GitHubError("`gh auth token` returned nothing: run `gh auth login`")
    return token


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Stop urllib following redirects by itself.

    urllib would copy the Authorization header to the redirect target, even
    on another host. Returning None makes the 3xx come back to us as an
    HTTPError, and the client decides whether to follow it.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(NoRedirectHandler)


def urllib_fetch(url: str, headers: dict[str, str], timeout: float = 30) -> tuple[int, dict[str, str], bytes]:
    """The real network call. Non-2xx responses are returned, not raised."""
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _opener.open(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()


def _write_atomic(path: Path, text: str) -> None:
    """Write via a temp file plus rename, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)  # atomic on the same filesystem
    except BaseException:  # includes Ctrl-C
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


# --- the client --------------------------------------------------------------


class GitHubClient:
    def __init__(
        self,
        cache_dir: str | Path = DEFAULT_CACHE_DIR,
        *,
        fetch: Fetch = urllib_fetch,
        token_provider: Callable[[], str] = gh_token,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        min_remaining: int = 100,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self._fetch = fetch
        self._token_provider = token_provider
        self._sleep = sleep
        self._clock = clock
        self.min_remaining = min_remaining
        self._token: str | None = None  # fetched lazily: cache hits need none
        self._remaining: int | None = None
        self._reset: float | None = None

    def __repr__(self) -> str:
        return f"GitHubClient(cache_dir={str(self.cache_dir)!r}, token=<hidden>)"

    # public API

    def get(
        self,
        path_or_url: str,
        params: dict[str, Any] | None = None,
        cache_missing: bool = True,
        cache: bool = True,
    ) -> Response:
        """GET one URL: from disk if seen before, otherwise from GitHub once.

        cache_missing=False: a 404 raises instead of being cached. Use it for
        resources that may not be visible yet, such as a run GitHub has just
        created; a cached 404 would be permanent (D-007).

        cache=False: neither read nor write the cache, and only a 200 is
        accepted. Only for state that changes, such as a run's status (D-008).
        """
        url = canonical_url(path_or_url, params)
        cache_path = self._cache_path(url)
        if cache and cache_path.exists():
            return self._read_cache(cache_path, url)

        status, headers, raw = self._request(url)
        if not cache:
            if status != 200:
                raise GitHubError(f"GET {url} failed: HTTP {status} {_message(raw)}")
            return Response(
                from_cache=False, url=url, status=status,
                fetched_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                headers={k: headers[k] for k in KEPT_HEADERS if k in headers},
                body=_parse_json(raw, url),
            )
        if status not in CACHED_STATUSES or (status == 404 and not cache_missing):
            raise GitHubError(f"GET {url} failed: HTTP {status} {_message(raw)}")
        record = {
            "url": url,
            "status": status,
            "fetched_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "headers": {k: headers[k] for k in KEPT_HEADERS if k in headers},
            "body": _parse_json(raw, url),
        }
        _write_atomic(cache_path, json.dumps(record, ensure_ascii=False))
        return Response(from_cache=False, **record)

    def get_all(
        self, path: str, params: dict[str, Any] | None = None, items_key: str | None = None
    ) -> list[Any]:
        """Follow rel="next" links and return every item from every page.

        `items_key` is for endpoints that wrap the list in an object, such as
        {"total_count": ..., "workflow_runs": [...]}. De-duplicating items is
        left to the caller, which knows the item's identity.
        """
        items: list[Any] = []
        url: str | None = path
        while url:
            resp = self.get(url, params=params)
            params = None  # next links already carry the query
            if resp.status != 200:
                raise GitHubError(f"GET {resp.url} returned HTTP {resp.status}")
            page = resp.body if items_key is None else resp.body[items_key]
            if not isinstance(page, list):
                raise GitHubError(f"GET {resp.url}: expected a list, got {type(page).__name__}")
            items.extend(page)
            url = next_link(resp.headers.get("link", ""))
        return items

    # internals

    def _cache_path(self, url: str) -> Path:
        key = hashlib.sha256(url.encode()).hexdigest()
        return self.cache_dir / key[:2] / f"{key}.json"

    def _read_cache(self, path: Path, url: str) -> Response:
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("url") != url:  # corrupt or mismatched file: never guess
            raise GitHubError(f"cache file {path} does not belong to {url}")
        return Response(from_cache=True, **record)

    def _request_headers(self) -> dict[str, str]:
        if self._token is None:
            self._token = self._token_provider()
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "User-Agent": "mergeguard-research",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _note_rate_limit(self, headers: dict[str, str]) -> None:
        if "x-ratelimit-remaining" in headers:
            self._remaining = int(headers["x-ratelimit-remaining"])
        if "x-ratelimit-reset" in headers:
            self._reset = float(headers["x-ratelimit-reset"])

    def _wait_if_low(self) -> None:
        if self._remaining is None or self._reset is None:
            return
        if self._remaining < self.min_remaining:
            wait = self._reset - self._clock() + 1
            if wait > 0:
                log.warning(
                    "rate limit low (%d left); sleeping %.0fs until reset", self._remaining, wait
                )
                self._sleep(wait)
            self._remaining = None  # unknown until the next response tells us

    def _request(self, url: str) -> tuple[int, dict[str, str], bytes]:
        """One logical GET, including the redirect, retry and auth-refresh rules."""
        target = url
        attempts = redirects = 0
        refreshed = False
        while True:
            attempts += 1
            self._wait_if_low()
            status, headers, raw = self._fetch(target, self._request_headers())
            self._note_rate_limit(headers)

            if status in REDIRECT_STATUSES:
                redirects += 1
                if redirects > MAX_REDIRECTS:
                    raise GitHubError(f"too many redirects from {url}")
                target = canonical_url(headers.get("location", ""))  # refuses other hosts
                continue
            if status == 401 and not refreshed:
                refreshed = True
                self._token = self._token_provider()
                continue
            if attempts < MAX_ATTEMPTS:
                if status in (403, 429) and "retry-after" in headers:
                    self._sleep(float(headers["retry-after"]))
                    continue
                if status == 403 and headers.get("x-ratelimit-remaining") == "0":
                    reset = float(headers.get("x-ratelimit-reset", self._clock() + 60))
                    self._sleep(max(reset - self._clock() + 1, 1))
                    continue
                if status >= 500:
                    self._sleep(2**attempts)
                    continue
            return status, headers, raw


def _parse_json(raw: bytes, url: str) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise GitHubError(f"GET {url} did not return JSON") from None


def _message(raw: bytes) -> str:
    """GitHub's error message, if the body has one (never includes the token)."""
    try:
        return str(json.loads(raw).get("message", ""))[:200]
    except (json.JSONDecodeError, AttributeError):
        return ""
