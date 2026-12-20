"""Download each replay artifact once and extract only the files we expect (pilot step 6, D-008).

Usage:
    uv run python -m mergeguard.harvester              # every dispatched run of the current setup
    uv run python -m mergeguard.harvester --run-id N   # one run

Artifacts come from jobs that ran PR code, so every zip is hostile input
(THREAT T7):
- The API call carries the token and is never auto-redirected. The storage
  URL it points to must be https on GitHub's artifact storage, and is
  fetched WITHOUT the token. The signed URL is never stored or printed.
- The download must match GitHub's sha256 digest and is capped in size.
- Extraction is all or nothing, in Python, and accepts only a fixed set of
  top-level regular files with byte-counted size caps. Anything else
  quarantines the whole zip.

Layout under data/raw/artifacts/<run_id>/:
    <sha>.zip            the raw download, write-once
    <sha>.json           sidecar: artifact id, size, sha256, storage host, fetched_at
    <sha>/               extracted files (exists only if extraction succeeded)
    <sha>.rejected.txt   quarantine reason (the zip is kept, never extracted)

Nothing is parsed or loaded into SQLite here; that is step 7.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

from mergeguard import db
from mergeguard.dispatcher import FORK
from mergeguard.repos import REPOS, RICH, Repo, Setup
from mergeguard.github_client import GitHubClient, NoRedirectHandler, gh_token

DEFAULT_ROOT = Path("data/raw/artifacts")
EXPECTED_FILES = frozenset({
    "meta.json",
    "results-attempt1.jsonl",
    "results-attempt2.jsonl",
    "failed-attempt1.txt",
    "install.log",
    "pytest-attempt1.log",
    "pytest-attempt2.log",
})
# Seen on 2026-12-20: GitHub redirects artifact downloads to productionresultssa<N>.
STORAGE_HOST = re.compile(r"^productionresultssa[0-9]{1,3}\.blob\.core\.windows\.net$")
MAX_ZIP_BYTES = 10 * 1024 * 1024
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
MAX_RATIO = 100
_SHA = re.compile(r"^[0-9a-f]{40}$")
_DIGEST = re.compile(r"^sha256:([0-9a-f]{64})$")
_CHUNK = 64 * 1024

Http = Callable[[str, dict, int], tuple[int, dict, bytes]]  # (url, headers, max_bytes) -> status, headers, body


class HarvestError(RuntimeError):
    """Something a human must look at; the harvest of this run stops."""


class Expired(HarvestError):
    """GitHub has already deleted the artifact."""


class TooLarge(HarvestError):
    """A download exceeded its size cap."""


class UnsafeArtifact(ValueError):
    """The zip breaks a T7 rule; it is quarantined, never extracted."""


# --- extraction ---------------------------------------------------------------------


def _check_entry(info: zipfile.ZipInfo, seen: set[str]) -> str:
    name = info.filename
    if name in seen:
        raise UnsafeArtifact(f"duplicate entry {name!r}")
    seen.add(name)
    if name not in EXPECTED_FILES:  # also excludes /, \\, .., absolute and nested paths
        raise UnsafeArtifact(f"unexpected entry {name!r}")
    mode = info.external_attr >> 16
    if info.is_dir() or stat.S_IFMT(mode) not in (0, stat.S_IFREG):  # 0 = no type recorded
        raise UnsafeArtifact(f"{name!r} is not a regular file")
    if info.flag_bits & 0x1:
        raise UnsafeArtifact(f"{name!r} is encrypted")
    if info.file_size > MAX_FILE_BYTES:
        raise UnsafeArtifact(f"{name!r} is too large ({info.file_size} bytes)")
    if info.file_size > max(info.compress_size, 1) * MAX_RATIO:
        raise UnsafeArtifact(f"{name!r} has compression ratio above {MAX_RATIO}")
    return name


def safe_extract(zip_path: Path, dest: Path) -> list[str]:
    """Extract the expected files of `zip_path` into `dest`, all or nothing."""
    if dest.exists():
        raise HarvestError(f"{dest} already exists")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".extract-", dir=dest.parent))
    try:
        try:
            zf = zipfile.ZipFile(zip_path)
        except (zipfile.BadZipFile, OSError) as err:
            raise UnsafeArtifact(f"not a readable zip: {err}") from err
        with zf:
            seen: set[str] = set()
            infos = [(info, _check_entry(info, seen)) for info in zf.infolist()]
            total = 0
            for info, name in infos:
                written = 0
                # `name` is our constant, never a path taken from the zip.
                with zf.open(info) as src, open(tmp / name, "xb") as out:
                    while chunk := src.read(_CHUNK):
                        written += len(chunk)  # count real bytes; headers can lie
                        total += len(chunk)
                        if written > MAX_FILE_BYTES:
                            raise UnsafeArtifact(f"{name!r} is too large (over {MAX_FILE_BYTES} bytes)")
                        if total > MAX_TOTAL_BYTES:
                            raise UnsafeArtifact(f"total size over {MAX_TOTAL_BYTES} bytes")
                        out.write(chunk)
        os.replace(tmp, dest)
        return [name for _, name in infos]
    except (zipfile.BadZipFile, EOFError, NotImplementedError, ValueError) as err:
        if isinstance(err, UnsafeArtifact):
            raise
        raise UnsafeArtifact(f"corrupt zip: {err}") from err
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)


# --- downloading -----------------------------------------------------------------------


def api_zip_url(artifact_id: int, fork: str = FORK) -> str:
    if isinstance(artifact_id, bool) or not isinstance(artifact_id, int) or artifact_id <= 0:
        raise HarvestError(f"invalid artifact id {artifact_id!r}")
    if fork not in {r.fork for r in REPOS.values()}:
        raise HarvestError(f"unknown fork {fork!r}")
    return f"https://api.github.com/repos/{fork}/actions/artifacts/{artifact_id}/zip"


def _storage_url(location: str) -> str:
    parts = urllib.parse.urlsplit(location)
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or parts.port is not None
        or not STORAGE_HOST.match(parts.hostname or "")
    ):
        raise HarvestError(f"refusing artifact redirect to host {parts.hostname!r}")
    return location


def download_artifact(
    http: Http, token_provider: Callable[[], str], artifact_id: int, digest: str, fork: str = FORK
) -> bytes:
    """Fetch one artifact zip and check it against GitHub's sha256 digest."""
    return _download(http, token_provider, artifact_id, digest, fork)[0]


def _download(http: Http, token_provider, artifact_id: int, digest: str, fork: str = FORK) -> tuple[bytes, str]:
    """As download_artifact, also returning the storage host (only the host: the URL is signed)."""
    match = _DIGEST.match(digest or "")
    if not match:
        raise HarvestError(f"artifact {artifact_id} has no usable digest: {digest!r}")
    status, headers, _ = http(
        api_zip_url(artifact_id, fork),
        {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token_provider()}",
            "User-Agent": "mergeguard-research",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        64 * 1024,  # the redirect's own body; small
    )
    if status == 410:
        raise Expired(f"artifact {artifact_id} has expired")
    if status != 302:
        raise HarvestError(f"artifact {artifact_id}: expected a redirect, got HTTP {status}")
    url = _storage_url(headers.get("location", ""))
    status, _, body = http(url, {"User-Agent": "mergeguard-research"}, MAX_ZIP_BYTES)  # no token
    if status != 200:
        raise HarvestError(f"artifact {artifact_id}: storage returned HTTP {status}")
    if hashlib.sha256(body).hexdigest() != match.group(1):
        raise HarvestError(f"artifact {artifact_id}: digest mismatch")
    return body, urllib.parse.urlsplit(url).hostname


def urllib_http(url: str, headers: dict, max_bytes: int) -> tuple[int, dict, bytes]:
    """The real network: never follows redirects, never reads more than max_bytes + 1."""
    opener = urllib.request.build_opener(NoRedirectHandler)
    try:
        resp = opener.open(urllib.request.Request(url, headers=headers), timeout=60)
    except urllib.error.HTTPError as err:
        resp = err
    with resp:
        body = resp.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise TooLarge(f"response from {urllib.parse.urlsplit(url).hostname} over {max_bytes} bytes")
        return resp.status, {k.lower(): v for k, v in resp.headers.items()}, body


# --- harvesting a run ---------------------------------------------------------------------


@dataclass
class RunSummary:
    run_id: int
    expected: int = 0
    not_finished: bool = False
    downloaded: int = 0
    already: int = 0
    extracted: int = 0
    missing: list[str] = field(default_factory=list)
    expired: list[str] = field(default_factory=list)
    quarantined: list[str] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def harvest_run(
    conn, repo_id, setup: Setup, run_id: int, client, http: Http, token_provider, root: Path, now: str,
    repo: Repo = RICH,
) -> RunSummary:
    expected = sorted(
        sha for (sha,) in conn.execute(
            "SELECT sha FROM replay_dispatches WHERE repo_id = ? AND setup = ? AND gha_run_id = ?"
            " AND state = 'dispatched'",
            (repo_id, setup.name, run_id),
        )
    )
    summary = RunSummary(run_id, expected=len(expected))
    if not all(_SHA.match(s) for s in expected):
        raise HarvestError(f"ledger has a malformed sha for run {run_id}")
    run = client.get(f"/repos/{repo.fork}/actions/runs/{run_id}", cache=False).body
    if run.get("status") != "completed":
        summary.not_finished = True
        return summary

    by_sha = {}
    for art in client.get_all(f"/repos/{repo.fork}/actions/runs/{run_id}/artifacts", params={"per_page": 100}, items_key="artifacts"):
        wr = art.get("workflow_run") or {}
        if wr.get("id") != run_id or wr.get("head_sha") != setup.commit:
            raise HarvestError(
                f"artifact {art.get('id')} is not from run {run_id} on setup {setup.name}; stopping"
            )
        name = art.get("name", "")
        sha = name.removeprefix("replay-")
        if name.startswith("replay-") and sha in expected and sha not in by_sha:
            by_sha[sha] = art
        else:
            summary.unexpected.append(name)

    run_dir = root / str(run_id)
    for sha in expected:
        zip_path, extracted, rejected = run_dir / f"{sha}.zip", run_dir / sha, run_dir / f"{sha}.rejected.txt"
        if extracted.exists():
            summary.already += 1
            continue
        if rejected.exists():
            summary.quarantined.append(sha)
            continue
        if not zip_path.exists():
            art = by_sha.get(sha)
            if art is None:
                summary.missing.append(sha)
                continue
            if art.get("expired"):
                summary.expired.append(sha)
                continue
            try:
                data, host = _download(http, token_provider, art["id"], art.get("digest", ""), repo.fork)
            except Expired:
                summary.expired.append(sha)
                continue
            run_dir.mkdir(parents=True, exist_ok=True)
            _write_atomic(zip_path, data)
            sidecar = {
                "artifact_id": art["id"], "run_id": run_id, "sha": sha, "setup": setup.name,
                "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                "host": host, "fetched_at": now,
            }
            _write_atomic(run_dir / f"{sha}.json", json.dumps(sidecar, indent=2).encode())
            summary.downloaded += 1
        try:
            safe_extract(zip_path, extracted)
            summary.extracted += 1
        except UnsafeArtifact as err:
            _write_atomic(rejected, f"{now} {err}\n".encode())
            summary.quarantined.append(sha)
    return summary


# --- command line ----------------------------------------------------------------------------


def _main() -> None:
    parser = argparse.ArgumentParser(prog="python -m mergeguard.harvester")
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--db", default=str(db.DEFAULT_PATH))
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--repo", default=RICH.full_name, choices=sorted(REPOS))
    args = parser.parse_args()

    repo = REPOS[args.repo]
    conn = db.init_db(args.db)
    setup = repo.current_setup()
    repo_id = conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (repo.full_name,)).fetchone()[0]
    runs = [args.run_id] if args.run_id else [r for (r,) in conn.execute(
        "SELECT DISTINCT gha_run_id FROM replay_dispatches WHERE repo_id = ? AND setup = ?"
        " AND state = 'dispatched' ORDER BY gha_run_id",
        (repo_id, setup.name),
    )]
    client, http = GitHubClient(), urllib_http
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"setup {setup.name} ({setup.commit[:7]}), {len(runs)} run(s), into {args.root}/")
    print(f"{'run':>12} {'expect':>6} {'new':>4} {'had':>4} {'extr':>4} {'missing':>7} {'expired':>7} {'quarant':>7} {'unexp':>5}")
    for run_id in runs:
        s = harvest_run(conn, repo_id, setup, run_id, client, http, gh_token, args.root, now, repo)
        if s.not_finished:
            print(f"{run_id:>12} {s.expected:>6}  not finished yet")
            continue
        print(f"{run_id:>12} {s.expected:>6} {s.downloaded:>4} {s.already:>4} {s.extracted:>4} "
              f"{len(s.missing):>7} {len(s.expired):>7} {len(s.quarantined):>7} {len(s.unexpected):>5}")
        for label, items in (("missing", s.missing), ("expired", s.expired),
                             ("quarantined", s.quarantined), ("unexpected", s.unexpected)):
            for item in items:
                print(f"{'':>14}{label}: {item}")
    conn.close()


if __name__ == "__main__":
    _main()
