"""GitHub App login and check runs (build step 6b, decision D-019).

Login, as GitHub Apps do it:
  1. a JWT signed RS256 with the App's private key, valid 10 minutes (iat 60 s in the past for
     clock drift, exp 9 minutes ahead), says "I am App <id>";
  2. that JWT buys an installation token, which we narrow to the one repo and the three
     permissions the App uses. The token is kept in memory only and renewed 5 minutes early.

The private key file must live outside this project (so it can never be committed), and must be a
PEM private key. Nothing here logs or prints a key or a token.

Every request goes to https://api.github.com only, without following redirects. A 401 refreshes
the token once; 5xx is retried twice; anything else raises AppAPIError.

The only check-run conclusion MergeGuard ever posts is "neutral": it never blocks a merge.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import serialization

from mergeguard.github_client import NoRedirectHandler

API = "https://api.github.com"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
CHECK_NAME = "MergeGuard"
PERMISSIONS = {"checks": "write", "contents": "read", "pull_requests": "read"}
STATUSES = frozenset({"queued", "in_progress", "completed"})
MAX_OUTPUT = 65535  # GitHub's limit per output field
RENEW_BEFORE = 300

_APP_ID = re.compile(r"^[1-9][0-9]*$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_NAME = re.compile(r"^(?!\.+$)[A-Za-z0-9._-]{1,100}$")

HTTP = Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, dict[str, str], bytes]]


class KeyRefused(RuntimeError):
    pass


class AppAPIError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def parse_time(value: str) -> int:
    return int(datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp())


def _check_repo(repo: str) -> str:
    owner, _, name = repo.partition("/")
    if repo.count("/") != 1 or not _OWNER.match(owner) or not _NAME.match(name):
        raise ValueError(f"bad repo {repo!r}")
    return repo


def app_jwt(app_id: str, key_pem: bytes, now: int) -> str:
    if not _APP_ID.match(app_id):
        raise ValueError("bad app id")
    return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": app_id}, key_pem, algorithm="RS256")


def load_private_key(path: str | Path, project_root: Path = PROJECT_ROOT) -> bytes:
    real = Path(path).resolve()  # follows symlinks: a link into the project is still inside it
    if real.is_relative_to(project_root.resolve()):
        raise KeyRefused("the App private key is inside the project folder: move it outside, it must never be "
                         "committed")
    data = real.read_bytes()
    try:
        serialization.load_pem_private_key(data, password=None)
    except (ValueError, TypeError) as e:
        raise KeyRefused(f"{real.name} is not a PEM private key") from e
    return data


def credentials_from_env(project_root: Path = PROJECT_ROOT) -> tuple[str, bytes]:
    """(app id, private key) from the environment, which the user fills from their own .env."""
    values = {name: os.environ.get(name, "").strip() for name in ("GITHUB_APP_ID", "GITHUB_APP_PRIVATE_KEY_PATH")}
    for name, value in values.items():
        if not value:
            raise RuntimeError(f"{name} is not set")
    return values["GITHUB_APP_ID"], load_private_key(values["GITHUB_APP_PRIVATE_KEY_PATH"], project_root)


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "mergeguard-app"}


def _message(raw: bytes) -> str:
    try:
        msg = json.loads(raw).get("message", "")
    except (ValueError, AttributeError):
        msg = ""
    return str(msg)[:200]


def urllib_request(method: str, url: str, headers: dict[str, str], body: bytes | None,
                   timeout: float) -> tuple[int, dict[str, str], bytes]:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != "api.github.com" or parts.username or parts.port:
        raise ValueError("requests go only to https://api.github.com")
    req = urllib.request.Request(url, data=body, headers=headers | ({"Content-Type": "application/json"} if body else {}),
                                 method=method)
    opener = urllib.request.build_opener(NoRedirectHandler)
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read()


class InstallationAuth:
    """An installation token for one repo, renewed 5 minutes before it expires."""

    def __init__(self, app_id: str, key_pem: bytes, installation_id: int, repo: str,
                 http: HTTP = urllib_request, clock: Callable[[], float] = time.time):
        self.app_id = app_id
        self._key = key_pem
        self.installation_id = installation_id
        self.repo = _check_repo(repo)
        self._http = http
        self._clock = clock
        self._token: str | None = None
        self._expires = 0

    def __repr__(self) -> str:
        return f"InstallationAuth(app_id={self.app_id!r}, installation_id={self.installation_id}, repo={self.repo!r})"

    def invalidate(self) -> None:
        self._token = None

    def token(self) -> str:
        now = self._clock()
        if self._token is not None and now < self._expires - RENEW_BEFORE:
            return self._token
        body = json.dumps({"repositories": [self.repo.split("/")[1]], "permissions": PERMISSIONS}).encode()
        status, _, raw = self._http(
            "POST", f"{API}/app/installations/{self.installation_id}/access_tokens",
            _headers(app_jwt(self.app_id, self._key, int(now))), body, 30)
        if status != 201:
            raise AppAPIError(status, f"installation token refused: HTTP {status} {_message(raw)}")
        data = json.loads(raw)
        self._token, self._expires = data["token"], parse_time(data["expires_at"])
        return self._token


class AppClient:
    """Check runs on the auth's repo, as the App installation."""

    def __init__(self, auth: InstallationAuth, http: HTTP = urllib_request,
                 sleep: Callable[[float], None] = time.sleep):
        self.auth = auth
        self._http = http
        self._sleep = sleep

    def _api(self, method: str, path: str, body: dict[str, Any] | None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        refreshed = False
        attempt = 0
        while True:
            status, _, raw = self._http(method, f"{API}{path}", _headers(self.auth.token()), data, 30)
            if 200 <= status < 300:
                return json.loads(raw) if raw else None
            if status == 401 and not refreshed:
                refreshed = True
                self.auth.invalidate()
                continue
            if status >= 500 and attempt < 2:
                attempt += 1
                self._sleep(2 ** attempt)
                continue
            raise AppAPIError(status, f"{method} {path}: HTTP {status} {_message(raw)}")

    def get(self, path: str) -> Any:
        """GET an API path (with its query string) as the installation. Used by the analysis (6c)."""
        if not path.startswith("/repos/") or ".." in path:
            raise ValueError("bad API path")
        return self._api("GET", path, None)

    def _validate(self, repo: str, status: str, conclusion: str | None, output: dict[str, str] | None) -> None:
        _check_repo(repo)
        if repo != self.auth.repo:
            raise ValueError(f"the token is for {self.auth.repo}, not {repo}")
        if status not in STATUSES:
            raise ValueError(f"bad status {status!r}")
        if (status == "completed") != (conclusion is not None):
            raise ValueError("a conclusion is given exactly when the status is completed")
        if conclusion not in (None, "neutral"):
            raise ValueError("MergeGuard only posts the neutral conclusion: it never blocks a merge")
        for field, text in (output or {}).items():
            if len(text) > MAX_OUTPUT:
                raise ValueError(f"output {field} is longer than GitHub's 65535 characters")

    def create_check_run(self, repo: str, head_sha: str, status: str, conclusion: str | None = None,
                         output: dict[str, str] | None = None) -> int:
        if not _SHA.match(head_sha):
            raise ValueError("bad sha")
        self._validate(repo, status, conclusion, output)
        body: dict[str, Any] = {"name": CHECK_NAME, "head_sha": head_sha, "status": status}
        if conclusion:
            body["conclusion"] = conclusion
        if output:
            body["output"] = output
        return int(self._api("POST", f"/repos/{repo}/check-runs", body)["id"])

    def update_check_run(self, repo: str, check_run_id: int, status: str, conclusion: str | None = None,
                         output: dict[str, str] | None = None) -> None:
        if type(check_run_id) is not int or check_run_id <= 0:
            raise ValueError("bad check run id")
        self._validate(repo, status, conclusion, output)
        body: dict[str, Any] = {"status": status}
        if conclusion:
            body["conclusion"] = conclusion
        if output:
            body["output"] = output
        self._api("PATCH", f"/repos/{repo}/check-runs/{check_run_id}", body)
