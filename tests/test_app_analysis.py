"""Tests for the App's analysis worker (build step 6c, decision D-019). A fake GitHub, no network."""

import base64
import hashlib

import pytest

from mergeguard.app import analysis, store
from mergeguard.app.github_app import AppAPIError

REPO = "octo/demo"
HEAD = "c" * 40
PR = 7

SOURCES = {
    "pkg/__init__.py": "",
    "pkg/core.py": "X = 1\n",
    "pkg/util.py": "from pkg import core\n",
    "tests/test_core.py": "from pkg import core\n",
    "tests/test_util.py": "from pkg import util\n",
    **{f"tests/test_{c}.py": "" for c in "abcdef"},
}  # 8 test files: one importer is 12.5%, under the 15% hub rule
UNIQUE_BLOBS = len(set(SOURCES.values()))  # files with identical content share one blob


def git_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class FakeGitHub:
    def __init__(self, sources=SOURCES, changed=(("pkg/core.py", "modified", 3, 1),), head=HEAD):
        self.sources = {p: t.encode() for p, t in sources.items()}
        self.changed = list(changed)
        self.heads = [head]  # the PR's head sha as each successive /pulls/{n} call sees it
        self.extra_tree = []
        self.truncated = False
        self.calls = []
        self.fail_on = None
        self.blob_override = {}

    def get(self, path):
        self.calls.append(path)
        if self.fail_on and self.fail_on in path:
            raise AppAPIError(502, "boom")
        if path == f"/repos/{REPO}/pulls/{PR}":
            head = self.heads.pop(0) if len(self.heads) > 1 else self.heads[0]
            return {"head": {"sha": head}}
        if path.startswith(f"/repos/{REPO}/pulls/{PR}/files"):
            page = int(path.split("&page=")[1])
            items = [{"filename": f, "status": s, "additions": a, "deletions": d} for f, s, a, d in self.changed]
            return items[(page - 1) * 100: page * 100]
        if path == f"/repos/{REPO}/git/trees/{HEAD}?recursive=1":
            tree = [{"path": p, "type": "blob", "mode": "100644", "sha": git_sha(d), "size": len(d)}
                    for p, d in self.sources.items()]
            tree += [{"path": "README.md", "type": "blob", "mode": "100644", "sha": "e" * 40, "size": 9},
                     {"path": "pkg", "type": "tree", "mode": "040000", "sha": "f" * 40}]
            return {"tree": tree + self.extra_tree, "truncated": self.truncated}
        if path.startswith(f"/repos/{REPO}/git/blobs/"):
            sha = path.rsplit("/", 1)[1]
            for d in self.sources.values():
                if git_sha(d) == sha:
                    data = self.blob_override.get(sha, d)
                    return {"encoding": "base64", "content": base64.encodebytes(data).decode(), "sha": sha}
        raise AssertionError(f"unexpected call {path}")

    def blob_calls(self):
        return [c for c in self.calls if "/git/blobs/" in c]


@pytest.fixture
def conn(tmp_path):
    c = store.open_store(tmp_path / "app.sqlite")
    yield c
    c.close()


def run(conn, gh, **kw):
    return analysis.analyze(gh, conn, REPO, PR, HEAD, **kw)


# --- the normal path ----------------------------------------------------------------------------------


def test_a_changed_module_selects_the_tests_that_import_it(conn):
    d = run(conn, FakeGitHub())
    assert (d.mode, d.files, d.reason) == ("select", ("tests/test_core.py",), "selected")
    assert d.head_sha == HEAD and d.test_files == 8
    assert d.risk.band in ("low", "medium", "high") and d.risk.score > 0


def test_every_python_blob_is_fetched_once_and_then_served_from_the_cache(conn):
    gh = FakeGitHub()
    assert run(conn, gh).blobs_fetched == UNIQUE_BLOBS == len(gh.blob_calls()) < len(SOURCES)
    gh2 = FakeGitHub()
    d = run(conn, gh2)
    assert d.blobs_fetched == 0 and gh2.blob_calls() == [] and d.files == ("tests/test_core.py",)


def test_only_a_changed_blob_is_fetched_again(conn):
    run(conn, FakeGitHub())
    gh = FakeGitHub(sources=SOURCES | {"pkg/core.py": "X = 2\n"})
    assert run(conn, gh).blobs_fetched == 1


def test_the_cache_keeps_parsed_imports_never_source(conn):
    run(conn, FakeGitHub(sources=SOURCES | {"pkg/core.py": "SECRET_MARKER = 1\nimport os\n"}))
    dump = "\n".join(map(str, conn.execute("SELECT * FROM blob_parse").fetchall()))
    assert "SECRET_MARKER" not in dump and "os" in dump
    assert [r[1] for r in conn.execute("PRAGMA table_info(blob_parse)")] == [
        "blob_sha", "imports", "reads_tree", "parsed_at"]


def test_tree_readers_are_found_and_added_by_s1(conn):
    gh = FakeGitHub(sources=SOURCES | {"tests/test_walk.py": "import os\nos.walk('.')\n"})
    assert run(conn, gh).files == ("tests/test_core.py", "tests/test_walk.py")


def test_a_changed_test_file_is_selected_with_line_counts_feeding_the_risk(conn):
    d = run(conn, FakeGitHub(changed=[("tests/test_a.py", "modified", 4, 0)]))
    assert d.files == ("tests/test_a.py",)
    assert dict(d.risk.reasons) == {"test files changed": 5}


# --- the full suite, with the reason stated -------------------------------------------------------------


def test_s1_fallbacks_pass_through(conn):
    d = run(conn, FakeGitHub(changed=[("setup.py", "modified", 1, 1)]))
    assert (d.mode, d.files, d.reason) == ("full", (), "unmapped file (config)")


@pytest.mark.parametrize("status", ["removed", "renamed"])
def test_a_deleted_or_renamed_source_runs_everything(conn, status):
    d = run(conn, FakeGitHub(changed=[("pkg/util.py", status, 0, 3)]))
    assert (d.mode, d.reason) == ("full", "source file deleted or renamed")


def test_an_unknown_file_status_runs_everything(conn):
    d = run(conn, FakeGitHub(changed=[("pkg/core.py", "teleported", 1, 1)]))
    assert (d.mode, d.reason) == ("full", "unknown file status from GitHub")


def test_unchanged_entries_are_skipped(conn):
    d = run(conn, FakeGitHub(changed=[("pkg/core.py", "modified", 1, 1), ("pkg/util.py", "unchanged", 0, 0)]))
    assert d.files == ("tests/test_core.py",)


def test_3000_changed_files_is_githubs_cap_and_runs_everything(conn):
    many = [(f"docs/f{i}.rst", "modified", 1, 0) for i in range(analysis.MAX_PR_FILES)]
    gh = FakeGitHub(changed=many)
    d = run(conn, gh)
    assert (d.mode, d.reason) == ("full", "too many changed files to list")
    assert sum("/files" in c for c in gh.calls) == analysis.MAX_PR_FILES // 100


def test_listing_stops_at_the_first_short_page(conn):
    gh = FakeGitHub(changed=[(f"docs/f{i}.rst", "modified", 1, 0) for i in range(150)]
                    + [("pkg/core.py", "modified", 1, 0)])
    assert run(conn, gh).files == ("tests/test_core.py",)
    assert sum("/files" in c for c in gh.calls) == 2


def test_a_truncated_tree_runs_everything_and_fetches_no_blobs(conn):
    gh = FakeGitHub()
    gh.truncated = True
    d = run(conn, gh)
    assert (d.mode, d.reason) == ("full", "file tree too large to list") and gh.blob_calls() == []


def test_too_many_uncached_blobs_runs_everything_before_fetching_any(conn):
    gh = FakeGitHub()
    d = run(conn, gh, max_new_blobs=UNIQUE_BLOBS - 1)
    assert (d.mode, d.reason) == ("full", "too many files to scan for the first time") and gh.blob_calls() == []
    assert run(conn, FakeGitHub(), max_new_blobs=UNIQUE_BLOBS).mode == "select"


def test_an_oversized_file_is_unparseable_without_being_fetched(conn):
    gh = FakeGitHub()
    gh.extra_tree = [{"path": "pkg/huge.py", "type": "blob", "mode": "100644", "sha": "1" * 40,
                      "size": analysis.MAX_BLOB_BYTES + 1}]
    gh.changed = [("pkg/huge.py", "modified", 1, 0)]
    d = run(conn, gh)
    assert (d.mode, d.reason) == ("full", "changed file does not parse")
    assert not any("1" * 40 in c for c in gh.calls)


def test_an_oversized_test_file_is_always_selected(conn):
    gh = FakeGitHub()
    gh.extra_tree = [{"path": "tests/test_huge.py", "type": "blob", "mode": "100644", "sha": "1" * 40,
                      "size": analysis.MAX_BLOB_BYTES + 1}]
    assert run(conn, gh).files == ("tests/test_core.py", "tests/test_huge.py")


def test_a_symlinked_python_file_is_unparseable_and_not_fetched(conn):
    gh = FakeGitHub()
    gh.extra_tree = [{"path": "pkg/link.py", "type": "blob", "mode": "120000", "sha": "2" * 40, "size": 7}]
    gh.changed = [("pkg/link.py", "modified", 1, 0)]
    assert run(conn, gh).reason == "changed file does not parse"
    assert not any("2" * 40 in c for c in gh.calls)


def test_a_blob_whose_content_does_not_match_its_sha_runs_everything_and_is_not_cached(conn):
    gh = FakeGitHub()
    gh.blob_override = {git_sha(b"X = 1\n"): b"import evil\n"}
    d = run(conn, gh)
    assert (d.mode, d.reason) == ("full", "GitHub returned a file that does not match its hash")
    assert conn.execute("SELECT COUNT(*) FROM blob_parse WHERE blob_sha = ?", (git_sha(b"X = 1\n"),)).fetchone() == (0,)


@pytest.mark.parametrize("where", ["/pulls/7/files", "/git/trees/", "/git/blobs/", "/pulls/7"])
def test_any_github_error_runs_everything(conn, where):
    gh = FakeGitHub()
    gh.fail_on = where
    d = run(conn, gh)
    assert (d.mode, d.reason) == ("full", "could not read the pull request from GitHub")


def test_an_unexpected_error_still_runs_everything(conn, monkeypatch):
    monkeypatch.setattr(analysis, "s1", lambda: (_ for _ in ()).throw(ZeroDivisionError()))
    d = run(conn, FakeGitHub())
    assert (d.mode, d.reason) == ("full", "MergeGuard error (ZeroDivisionError)")


def test_malformed_github_data_runs_everything(conn):
    gh = FakeGitHub()
    real = gh.get
    gh.get = lambda p: {"tree": "nope"} if "/git/trees/" in p else real(p)
    assert run(conn, gh).reason == "could not read the pull request from GitHub"


# --- a moving head ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("heads", [["d" * 40], [HEAD, "d" * 40]])
def test_a_head_that_moved_before_or_while_listing_is_stale(conn, heads):
    gh = FakeGitHub()
    gh.heads = heads
    d = run(conn, gh)
    assert (d.mode, d.reason) == ("stale", "the pull request has a newer head")
    assert gh.blob_calls() == []


def test_git_blob_sha_matches_git():
    assert analysis.git_blob_sha(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert analysis.git_blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


# --- gaps found by the mutation check ------------------------------------------------------------------


def test_a_page_of_99_files_is_the_last_page(conn):
    gh = FakeGitHub(changed=[(f"docs/f{i}.rst", "modified", 1, 0) for i in range(198)]
                    + [("pkg/core.py", "modified", 1, 0)])
    run(conn, gh)
    assert sum("/files" in c for c in gh.calls) == 2


def test_a_submodule_named_like_a_python_file_is_ignored(conn):
    gh = FakeGitHub()
    gh.extra_tree = [{"path": "vendor/lib.py", "type": "commit", "mode": "160000", "sha": "9" * 40}]
    assert run(conn, gh).files == ("tests/test_core.py",)


def test_line_counts_from_github_reach_the_risk_score(conn):
    d = run(conn, FakeGitHub(changed=[("pkg/core.py", "modified", 3, 1)]))
    assert dict(d.risk.reasons)["source lines changed"] == 12  # round(5 x log2(1 + 4))


def test_a_blob_that_is_not_base64_runs_everything(conn):
    gh = FakeGitHub()
    real = gh.get
    gh.get = lambda p: real(p) | {"encoding": "utf-8"} if "/git/blobs/" in p else real(p)  # valid content, odd label
    assert run(conn, gh).reason == "could not read the pull request from GitHub"


# --- the store stays free while files download (D-021) ------------------------------------------------


def test_the_store_is_never_locked_during_a_github_call(conn, tmp_path):
    """Another connection (the webhook receiver) can write at every point of a first scan."""
    other = store.open_store(tmp_path / "app.sqlite")
    other.execute("PRAGMA busy_timeout = 0")  # a held lock fails at once instead of waiting

    class Probing(FakeGitHub):
        def get(self, path):
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
            return super().get(path)

    gh = Probing()
    try:
        assert run(conn, gh).mode == "select"
        assert len(gh.blob_calls()) == UNIQUE_BLOBS > 1
    finally:
        other.close()


def test_files_parsed_before_an_error_stay_cached(conn):
    class FailsOnThird(FakeGitHub):
        def get(self, path):
            if "/git/blobs/" in path and len(self.blob_calls()) == 2:
                raise AppAPIError(502, "boom")
            return super().get(path)

    assert run(conn, FailsOnThird()).mode == "full"
    assert run(conn, FakeGitHub()).blobs_fetched == UNIQUE_BLOBS - 2
