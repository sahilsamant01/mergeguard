"""Tests for the harvester (pilot step 6, decision D-008).

Artifacts were produced by jobs that ran PR code, so every zip is treated as
hostile (THREAT T7). Nothing here touches the network: `http` and the GitHub
client are fakes, and the zips are built in memory.
"""

import hashlib
import io
import json
import stat
import zipfile

import pytest

from mergeguard import db, dispatcher, harvester

NOW = "2026-12-20T16:00:00Z"
SETUP = dispatcher.Setup("s3", "a" * 40, "test setup")
RUN = 4242
SHA1, SHA2 = "1" * 40, "2" * 40
HOST = "productionresultssa8.blob.core.windows.net"
TOKEN = "SECRET-TOKEN-xyz"


# --- building zips -------------------------------------------------------------


def make_zip(files, mode=0o100644):
    """files: {name: bytes}. `mode` goes in the unix bits of external_attr."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return buf.getvalue()


GOOD_FILES = {
    "meta.json": b'{"sha": "x"}',
    "results-attempt1.jsonl": b'{"nodeid": "t.py::a", "outcome": "passed", "duration_s": 0.1}\n',
    "install.log": b"ok\n",
    "pytest-attempt1.log": b"1 passed\n",
}


def write(tmp_path, data, name="a.zip"):
    p = tmp_path / name
    p.write_bytes(data)
    return p


# --- safe extraction ---------------------------------------------------------------


def test_good_zip_extracts_only_expected_files(tmp_path):
    dest = tmp_path / "out"
    names = harvester.safe_extract(write(tmp_path, make_zip(GOOD_FILES)), dest)
    assert sorted(names) == sorted(GOOD_FILES)
    assert sorted(p.name for p in dest.iterdir()) == sorted(GOOD_FILES)
    assert (dest / "install.log").read_bytes() == b"ok\n"


@pytest.mark.parametrize(
    "name",
    ["../evil.sh", "/etc/passwd", "sub/meta.json", "meta.json/", "..\\evil", "conftest.py", "META.JSON"],
)
def test_any_unexpected_or_unsafe_name_rejects_the_whole_zip(tmp_path, name):
    dest = tmp_path / "out"
    data = make_zip({**GOOD_FILES, name: b"x"})
    with pytest.raises(harvester.UnsafeArtifact):
        harvester.safe_extract(write(tmp_path, data), dest)
    assert not dest.exists()  # all or nothing
    assert not (tmp_path / "evil.sh").exists()


def test_symlink_entry_is_rejected(tmp_path):
    data = make_zip({"install.log": b"/home/runner/.ssh/id_rsa"}, mode=stat.S_IFLNK | 0o777)
    with pytest.raises(harvester.UnsafeArtifact, match="regular file"):
        harvester.safe_extract(write(tmp_path, data), tmp_path / "out")


def test_duplicate_names_are_rejected(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("meta.json", b"{}")
        with pytest.warns(UserWarning):
            zf.writestr("meta.json", b'{"evil": 1}')
    with pytest.raises(harvester.UnsafeArtifact, match="duplicate"):
        harvester.safe_extract(write(tmp_path, buf.getvalue()), tmp_path / "out")


def test_zip_bomb_by_ratio_is_rejected(tmp_path, monkeypatch):
    data = make_zip({"install.log": b"\0" * 2_000_000})  # tiny when compressed
    with pytest.raises(harvester.UnsafeArtifact, match="ratio"):
        harvester.safe_extract(write(tmp_path, data), tmp_path / "out")


def test_oversized_file_is_rejected_by_counting_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(harvester, "MAX_FILE_BYTES", 1000)
    monkeypatch.setattr(harvester, "MAX_RATIO", 10**9)
    data = make_zip({"install.log": bytes(range(256)) * 10})
    with pytest.raises(harvester.UnsafeArtifact, match="too large"):
        harvester.safe_extract(write(tmp_path, data), tmp_path / "out")


def test_total_size_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(harvester, "MAX_TOTAL_BYTES", 30)
    monkeypatch.setattr(harvester, "MAX_RATIO", 10**9)
    data = make_zip({"install.log": b"a" * 20, "pytest-attempt1.log": b"b" * 20})
    with pytest.raises(harvester.UnsafeArtifact, match="total"):
        harvester.safe_extract(write(tmp_path, data), tmp_path / "out")


def test_not_a_zip_is_rejected(tmp_path):
    with pytest.raises(harvester.UnsafeArtifact):
        harvester.safe_extract(write(tmp_path, b"<html>not a zip</html>"), tmp_path / "out")


# --- downloading -----------------------------------------------------------------------


class FakeHttp:
    """Scripted network. Records (url, headers, max_bytes) for every request."""

    def __init__(self, zips, location=f"https://{HOST}/c/blob.zip?sig=SIGNED", api_status=302):
        self.zips = zips  # artifact id -> zip bytes
        self.location = location
        self.api_status = api_status
        self.calls = []
        self.last_artifact = None

    def __call__(self, url, headers, max_bytes):
        self.calls.append((url, dict(headers), max_bytes))
        if url.startswith("https://api.github.com/"):
            self.last_artifact = int(url.split("/artifacts/")[1].split("/")[0])
            return self.api_status, {"location": self.location}, b""
        body = self.zips[self.last_artifact]
        if len(body) > max_bytes:
            raise harvester.TooLarge(url)
        return 200, {}, body


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def test_download_sends_token_to_api_only_and_checks_digest():
    data = make_zip(GOOD_FILES)
    http = FakeHttp({7: data})
    assert harvester.download_artifact(http, lambda: TOKEN, 7, digest(data)) == data
    (api_url, api_headers, _), (blob_url, blob_headers, cap) = http.calls
    assert api_url == "https://api.github.com/repos/sahilsamant01/rich/actions/artifacts/7/zip"
    assert api_headers["Authorization"] == f"Bearer {TOKEN}"
    assert blob_url.startswith(f"https://{HOST}/")
    assert not any(TOKEN in v for v in blob_headers.values())
    assert "Authorization" not in blob_headers
    assert cap == harvester.MAX_ZIP_BYTES


@pytest.mark.parametrize(
    "location",
    [
        "http://productionresultssa8.blob.core.windows.net/x",  # not https
        "https://evil.example/x",
        "https://productionresultssa8.blob.core.windows.net.evil.example/x",
        "https://user@productionresultssa8.blob.core.windows.net/x",
        "https://productionresultssa8.blob.core.windows.net:8443/x",
        "",
    ],
)
def test_redirect_to_anywhere_else_is_refused(location):
    http = FakeHttp({7: b"zip"}, location=location)
    with pytest.raises(harvester.HarvestError):
        harvester.download_artifact(http, lambda: TOKEN, 7, digest(b"zip"))
    assert len(http.calls) == 1  # never fetched


def test_digest_mismatch_is_refused():
    http = FakeHttp({7: b"zip"})
    with pytest.raises(harvester.HarvestError, match="digest"):
        harvester.download_artifact(http, lambda: TOKEN, 7, digest(b"other"))


def test_expired_artifact_is_reported_not_retried():
    with pytest.raises(harvester.Expired):
        harvester.download_artifact(FakeHttp({}, api_status=410), lambda: TOKEN, 7, digest(b""))


# --- harvesting a run ------------------------------------------------------------------


@pytest.fixture
def conn(tmp_path):
    c = db.init_db(tmp_path / "t.sqlite")
    c.execute("INSERT INTO repos (repo_id, full_name, default_branch) VALUES (1, 'Textualize/rich', 'main')")
    for sha in (SHA1, SHA2):
        c.execute(
            "INSERT INTO replay_dispatches (repo_id, sha, setup, pr_number, batch_id, state, gha_run_id,"
            " claimed_at, updated_at) VALUES (1, ?, 's3', 0, 'b', 'dispatched', ?, ?, ?)",
            (sha, RUN, NOW, NOW),
        )
    c.commit()
    yield c
    c.close()


class FakeClient:
    def __init__(self, artifacts, status="completed"):
        self.artifacts = artifacts
        self.status = status
        self.uncached = []

    def get(self, url, params=None, cache=True, cache_missing=True):
        assert url == f"/repos/sahilsamant01/rich/actions/runs/{RUN}"
        if not cache:
            self.uncached.append(url)
        return type("R", (), {"status": 200, "body": {"status": self.status, "path": dispatcher.WORKFLOW_PATH}})()

    def get_all(self, path, params=None, items_key=None):
        assert path == f"/repos/sahilsamant01/rich/actions/runs/{RUN}/artifacts"
        return self.artifacts


def artifact(aid, sha, data, head=SETUP.commit, expired=False, run=RUN):
    return {
        "id": aid, "name": f"replay-{sha}", "expired": expired, "digest": digest(data),
        "size_in_bytes": len(data), "workflow_run": {"id": run, "head_sha": head},
    }


def harvest(conn, client, http, root):
    return harvester.harvest_run(conn, 1, SETUP, RUN, client, http, lambda: TOKEN, root, NOW)


def test_harvest_downloads_extracts_and_is_write_once(conn, tmp_path):
    z1, z2 = make_zip(GOOD_FILES), make_zip({**GOOD_FILES, "install.log": b"two"})
    client = FakeClient([artifact(1, SHA1, z1), artifact(2, SHA2, z2)])
    http = FakeHttp({1: z1, 2: z2})
    root = tmp_path / "artifacts"
    s = harvest(conn, client, http, root)
    assert (s.expected, s.downloaded, s.extracted, s.already) == (2, 2, 2, 0)
    assert client.uncached  # run status was read fresh, not from cache
    assert (root / str(RUN) / SHA2 / "install.log").read_bytes() == b"two"
    side = json.loads((root / str(RUN) / f"{SHA1}.json").read_text())
    assert side["sha256"] == hashlib.sha256(z1).hexdigest() and side["host"] == HOST
    assert "SIGNED" not in (root / str(RUN) / f"{SHA1}.json").read_text()  # signed URL never stored
    calls = len(http.calls)
    s2 = harvest(conn, client, http, root)
    assert (s2.downloaded, s2.already) == (0, 2) and len(http.calls) == calls


def test_unfinished_run_is_skipped_without_listing_artifacts(conn, tmp_path):
    client = FakeClient([], status="in_progress")
    s = harvest(conn, client, FakeHttp({}), tmp_path / "a")
    assert s.not_finished and s.downloaded == 0


def test_hostile_zip_is_quarantined_and_never_extracted(conn, tmp_path):
    bad, good = make_zip({**GOOD_FILES, "../x": b"!"}), make_zip(GOOD_FILES)
    client = FakeClient([artifact(1, SHA1, bad), artifact(2, SHA2, good)])
    root = tmp_path / "a"
    s = harvest(conn, client, FakeHttp({1: bad, 2: good}), root)
    assert s.quarantined == [SHA1] and s.extracted == 1
    assert not (root / str(RUN) / SHA1).exists()
    assert (root / str(RUN) / f"{SHA1}.rejected.txt").exists()
    again = harvest(conn, client, FakeHttp({}), root)  # stays quarantined, nothing fetched
    assert again.quarantined == [SHA1] and again.downloaded == 0


def test_missing_expired_and_unexpected_are_reported(conn, tmp_path):
    z = make_zip(GOOD_FILES)
    stranger = "9" * 40
    client = FakeClient([artifact(1, SHA1, z, expired=True), artifact(3, stranger, z)])
    s = harvest(conn, client, FakeHttp({}), tmp_path / "a")
    assert s.expired == [SHA1] and s.missing == [SHA2] and s.unexpected == [f"replay-{stranger}"]
    assert s.downloaded == 0


@pytest.mark.parametrize("field", ["head", "run"])
def test_artifact_from_another_setup_or_run_stops_the_harvest(conn, tmp_path, field):
    z = make_zip(GOOD_FILES)
    bad = artifact(1, SHA1, z, head="b" * 40) if field == "head" else artifact(1, SHA1, z, run=999)
    http = FakeHttp({1: z})
    with pytest.raises(harvester.HarvestError):
        harvest(conn, FakeClient([bad]), http, tmp_path / "a")
    assert http.calls == []


def test_zip_whose_header_lies_about_size_is_rejected(tmp_path):
    # zipfile stops at the declared size and fails the CRC; we must turn that
    # into a rejection, not a crash (our own byte counting is a second layer).
    import struct

    raw = bytearray(make_zip({"install.log": b"A" * 5000}))
    struct.pack_into("<I", raw, 22, 10)  # local header: uncompressed size
    struct.pack_into("<I", raw, raw.rfind(b"PK\x01\x02") + 24, 10)  # central directory
    with pytest.raises(harvester.UnsafeArtifact):
        harvester.safe_extract(write(tmp_path, bytes(raw)), tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_zip_downloaded_before_a_crash_is_extracted_without_downloading_again(conn, tmp_path):
    z1, z2 = make_zip(GOOD_FILES), make_zip(GOOD_FILES)
    root = tmp_path / "a"
    (root / str(RUN)).mkdir(parents=True)
    (root / str(RUN) / f"{SHA1}.zip").write_bytes(z1)  # downloaded, never extracted
    http = FakeHttp({2: z2})
    s = harvest(conn, FakeClient([artifact(1, SHA1, z1), artifact(2, SHA2, z2)]), http, root)
    assert (s.downloaded, s.extracted) == (1, 2)
    assert all("/artifacts/1/" not in url for url, _, _ in http.calls)


def test_artifact_url_only_for_known_forks():
    from mergeguard import repos
    for r in repos.REPOS.values():
        assert harvester.api_zip_url(5, r.fork).startswith(f"https://api.github.com/repos/{r.fork}/")
    with pytest.raises(harvester.HarvestError, match="unknown fork"):
        harvester.api_zip_url(5, "someone/else")
