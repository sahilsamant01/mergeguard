"""Tests for the PR lister (pilot step 3).

FakeClient stands in for GitHubClient and serves a tiny scripted repo, so
no test touches the network. Each test states one rule from decision D-004.
"""

from types import SimpleNamespace

import pytest

from mergeguard import db, pr_lister

REPO = "o/r"


def pr(number, base_ref="main", merged=True, closed_at="2026-06-02T00:00:00Z", head_repo="fork/r"):
    return {
        "number": number,
        "state": "closed",
        "base": {"ref": base_ref},
        "head": {"repo": None if head_repo is None else {"full_name": head_repo}},
        "merged_at": closed_at if merged else None,
        "created_at": "2026-06-01T00:00:00Z",
        "closed_at": closed_at,
        "author_association": "CONTRIBUTOR",
    }


def commit(sha, parents, date="2026-06-01T12:00:00Z"):
    return {
        "sha": sha,
        "parents": [{"sha": p} for p in parents],
        "commit": {"committer": {"date": date}, "author": {"date": date}},
    }


def files(*entries):
    return [
        {"filename": name, "status": status, "additions": 1, "deletions": 0}
        for name, status in entries
    ]


class FakeClient:
    """Serves pulls pages, PR commits and compare results from dicts."""

    def __init__(self, pages, commits, compares):
        self.pages = pages  # page number -> list of PRs
        self.commits = commits  # pr number -> list of commits
        self.compares = compares  # (base, head) -> (merge_base, files) or None for 404
        self.calls = []

    def get(self, path, params=None):
        self.calls.append(path)
        if path == f"/repos/{REPO}":
            return SimpleNamespace(status=200, body={"default_branch": "main"})
        if path == f"/repos/{REPO}/pulls":
            page = (params or {}).get("page", 1)
            return SimpleNamespace(status=200, body=self.pages.get(page, []))
        if "/compare/" in path:
            base, head = path.rsplit("/", 1)[1].split("...")
            result = self.compares.get((base, head))
            if result is None:
                return SimpleNamespace(status=404, body={"message": "Not Found"})
            merge_base, file_list = result
            return SimpleNamespace(
                status=200, body={"merge_base_commit": {"sha": merge_base}, "files": file_list}
            )
        raise AssertionError(f"unexpected GET {path}")

    def get_all(self, path, params=None, items_key=None):
        self.calls.append(path)
        number = int(path.split("/")[-2])
        return self.commits[number]


@pytest.fixture
def conn(tmp_path):
    c = db.init_db(tmp_path / "t.sqlite")
    yield c
    c.close()


def count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def simple_world(extra_prs=(), **overrides):
    """PR 1: one commit c1 on top of b0, touching two files."""
    prs = [pr(1)] + list(extra_prs)
    commits = {1: [commit("c1", ["b0"])]}
    compares = {("b0", "c1"): ("b0", files(("rich/text.py", "modified"), ("tests/test_text.py", "added")))}
    commits.update(overrides.get("commits", {}))
    compares.update(overrides.get("compares", {}))
    return FakeClient({1: prs}, commits, compares)


# --- base rule (pure function) ----------------------------------------------


def test_base_is_parent_of_first_commit_for_a_linear_branch():
    cs = [commit("c1", ["b0"]), commit("c2", ["c1"]), commit("c3", ["c2"])]
    assert [base for _, base in pr_lister.bases_for_commits(cs)] == ["b0", "b0", "b0"]


def test_merging_main_into_the_branch_moves_the_base():
    cs = [commit("c1", ["b0"]), commit("m1", ["c1", "b5"]), commit("c2", ["m1"])]
    assert [base for _, base in pr_lister.bases_for_commits(cs)] == ["b0", "b5", "b5"]


# --- happy path --------------------------------------------------------------


def test_writes_pr_commit_and_changed_files(conn):
    summary = pr_lister.collect(simple_world(), conn, REPO, limit=100)
    assert summary.prs_kept == 1 and summary.commits == 1
    assert conn.execute("SELECT number, merged FROM pull_requests").fetchall() == [(1, 1)]
    assert conn.execute("SELECT sha, base_sha, position FROM pr_commits").fetchall() == [
        ("c1", "b0", 1)
    ]
    assert sorted(conn.execute("SELECT path, change_type FROM changed_files")) == [
        ("rich/text.py", "modified"),
        ("tests/test_text.py", "added"),
    ]


def test_base_sha_comes_from_githubs_merge_base(conn):
    client = simple_world(compares={("b0", "c1"): ("b-true", files(("a.py", "modified")))})
    pr_lister.collect(client, conn, REPO, limit=100)
    assert conn.execute("SELECT base_sha FROM pr_commits").fetchone() == ("b-true",)
    assert conn.execute("SELECT DISTINCT base_sha FROM changed_files").fetchall() == [("b-true",)]


def test_master_is_accepted_and_other_branches_are_skipped(conn):
    client = simple_world(
        extra_prs=[pr(2, base_ref="master"), pr(3, base_ref="release-1.x")],
        commits={2: [commit("c2", ["b0"])]},
        compares={("b0", "c2"): ("b0", files(("a.py", "modified")))},
    )
    summary = pr_lister.collect(client, conn, REPO, limit=100)
    assert summary.prs_kept == 2
    assert summary.skipped == {"other_target_branch": 1}
    assert "/repos/o/r/pulls/3/commits" not in client.calls  # never fetched


def test_deleted_fork_still_loads(conn):
    client = simple_world()
    client.pages[1][0]["head"]["repo"] = None
    assert pr_lister.collect(client, conn, REPO, limit=100).prs_kept == 1


def test_limit_and_dedupe_across_pages(conn):
    client = FakeClient(
        pages={1: [pr(1), pr(2)], 2: [pr(2), pr(3)]},  # PR 2 shifted onto page 2 too
        commits={n: [commit(f"c{n}", ["b0"])] for n in (1, 2, 3)},
        compares={("b0", f"c{n}"): ("b0", files(("a.py", "modified"))) for n in (1, 2, 3)},
    )
    summary = pr_lister.collect(client, conn, REPO, limit=3, page_size=2)
    assert summary.prs_kept == 3
    assert count(conn, "pull_requests") == 3


def test_status_mapping_and_unchanged_is_skipped(conn):
    client = simple_world(
        compares={
            ("b0", "c1"): (
                "b0",
                files(
                    ("gone.py", "removed"),
                    ("perm.py", "changed"),
                    ("copy.py", "copied"),
                    ("new_name.py", "renamed"),
                    ("same.py", "unchanged"),
                ),
            )
        }
    )
    pr_lister.collect(client, conn, REPO, limit=100)
    assert dict(conn.execute("SELECT path, change_type FROM changed_files")) == {
        "gone.py": "deleted",
        "perm.py": "modified",
        "copy.py": "added",
        "new_name.py": "renamed",
    }


# --- leakage guard -----------------------------------------------------------


def test_future_commit_date_is_capped_at_pr_close_time(conn):
    client = simple_world(commits={1: [commit("c1", ["b0"], date="2031-01-01T00:00:00Z")]})
    pr_lister.collect(client, conn, REPO, limit=100)
    assert conn.execute("SELECT committed_at FROM pr_commits").fetchone() == (
        "2026-06-02T00:00:00Z",
    )


# --- incomplete data is skipped whole, never truncated -----------------------


def test_too_many_files_skips_the_whole_pr(conn):
    big = files(*[(f"f{i}.py", "modified") for i in range(pr_lister.MAX_COMPARE_FILES)])
    client = simple_world(compares={("b0", "c1"): ("b0", big)})
    summary = pr_lister.collect(client, conn, REPO, limit=100)
    assert summary.skipped == {"too_many_files": 1}
    assert count(conn, "pull_requests") == count(conn, "changed_files") == 0


def test_too_many_commits_skips_the_whole_pr(conn):
    many = [commit(f"c{i}", ["b0"]) for i in range(pr_lister.MAX_PR_COMMITS)]
    client = simple_world(commits={1: many})
    summary = pr_lister.collect(client, conn, REPO, limit=100)
    assert summary.skipped == {"too_many_commits": 1}
    assert count(conn, "pr_commits") == 0


def test_compare_404_on_second_commit_writes_nothing_for_that_pr(conn):
    client = simple_world(commits={1: [commit("c1", ["b0"]), commit("c2", ["c1"])]})
    # c1 compares fine (from simple_world); c2 has no compare entry -> 404
    summary = pr_lister.collect(client, conn, REPO, limit=100)
    assert summary.skipped == {"compare_not_found": 1}
    assert count(conn, "pull_requests") == count(conn, "pr_commits") == 0


def test_running_twice_does_not_duplicate_rows(conn):
    pr_lister.collect(simple_world(), conn, REPO, limit=100)
    before = [count(conn, t) for t in ("pull_requests", "pr_commits", "changed_files")]
    pr_lister.collect(simple_world(), conn, REPO, limit=100)
    after = [count(conn, t) for t in ("pull_requests", "pr_commits", "changed_files")]
    assert before == after == [1, 1, 2]


# --- a created-date window (D-011: sympy lists a fixed window, not "newest N") -------------


def dated(number, created):
    p = pr(number)
    p["created_at"] = created
    return p


def test_window_skips_newer_prs_and_stops_at_older_ones(conn):
    newest_first = [
        dated(5, "2026-11-03T00:00:00Z"),  # after the window: skipped, not counted
        dated(4, "2026-10-31T23:59:59Z"),  # last day of the window: kept
        dated(3, "2026-05-01T00:00:00Z"),
        dated(2, "2026-01-01T00:00:00Z"),  # first day: kept
        dated(1, "2025-12-31T23:59:59Z"),  # before: listing stops here
    ]
    client = FakeClient(
        # full pages of 2, so only the date rule can stop the paging
        pages={1: newest_first[:2], 2: newest_first[2:4], 3: [newest_first[4], dated(0, "2025-01-01T00:00:00Z")],
               4: [dated(9, "2024-01-01T00:00:00Z")]},
        commits={n: [commit(f"c{n}", ["b0"])] for n in range(10)},
        compares={("b0", f"c{n}"): ("b0", files(("a.py", "modified"))) for n in range(10)},
    )
    summary = pr_lister.collect(client, conn, REPO, limit=None, page_size=2,
                                created_from="2026-01-01", created_to="2026-10-31")
    kept = [n for (n,) in conn.execute("SELECT number FROM pull_requests ORDER BY number")]
    assert kept == [2, 3, 4]
    assert summary.skipped["after_window"] == 1
    assert f"/repos/{REPO}/pulls/1/commits" not in client.calls  # never fetched
    assert client.calls.count(f"/repos/{REPO}/pulls") == 3  # stops on page 3; page 4 is never requested


def test_window_requires_both_ends_as_dates(conn):
    with pytest.raises(ValueError):
        pr_lister.collect(simple_world(), conn, REPO, limit=None, created_from="2026-01-01")
    with pytest.raises(ValueError):
        pr_lister.collect(simple_world(), conn, REPO, limit=None,
                          created_from="2026-01-01", created_to="Oct 31")
