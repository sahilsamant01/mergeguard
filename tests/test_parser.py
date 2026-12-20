"""Tests for the parser (pilot step 7, decision D-009).

Artifact contents were written on runners that ran PR code, so every
field is checked before anything reaches SQLite, and a commit is loaded
whole or not at all. Folders are built in tmp_path from a known-good
commit that each test then damages in one way.
"""

import json

import pytest

from mergeguard import db, dispatcher, parser

NOW = "2026-12-20T17:00:00Z"
SETUP = dispatcher.Setup("s3", "a" * 40, "test setup")
RUN = 777
SHA, BASE = "1" * 40, "2" * 40


def meta(sha=SHA, pr=10, **over):
    m = {
        "sha": sha, "pr_number": pr, "fetch_ok": True, "installer": "poetry", "lock_stale": False,
        "setup_sha": SETUP.commit,
        "attempt1": {"status": "ok", "exit_code": 1, "wall_seconds": 6.0, "scope": "full"},
        "attempt2": {"status": "ok", "exit_code": 1, "wall_seconds": 1.0, "scope": "rerun_failed"},
        "python": "3.12.16", "os": "ubuntu24", "uv_version": "uv 0.14.0", "poetry_version": "Poetry (version 1.3.1)",
        "gha_run_id": RUN,
    }
    m.update(over)
    return m


def line(nodeid, outcome="passed", duration=0.01):
    return json.dumps({"nodeid": nodeid, "outcome": outcome, "duration_s": duration})


A1 = [line("test_a.py::test_ok"), line("test_a.py::test_bad", "failed"), line("test_b.py::test_skip[x]", "skipped")]
A2 = [line("test_a.py::test_bad", "failed")]


def write_commit(root, sha=SHA, m=None, a1=A1, a2=A2, failed=("test_a.py::test_bad",), extra=None):
    d = root / str(RUN) / sha
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps(meta(sha) if m is None else m))
    (d / "install.log").write_text("ok\n")
    if a1 is not None:
        (d / "results-attempt1.jsonl").write_text("".join(x + "\n" for x in a1))
        (d / "pytest-attempt1.log").write_text("1 failed\n")
    if failed is not None:
        (d / "failed-attempt1.txt").write_text("".join(f + "\n" for f in failed))
    if a2 is not None:
        (d / "results-attempt2.jsonl").write_text("".join(x + "\n" for x in a2))
    for name, text in (extra or {}).items():
        (d / name).write_text(text)
    return d


@pytest.fixture
def conn(tmp_path):
    c = db.init_db(tmp_path / "t.sqlite")
    c.execute("INSERT INTO repos (repo_id, full_name, default_branch) VALUES (1, 'Textualize/rich', 'main')")
    for sha, pr in ((SHA, 10), (BASE, 0)):
        c.execute(
            "INSERT INTO replay_dispatches (repo_id, sha, setup, pr_number, batch_id, state, gha_run_id,"
            " claimed_at, updated_at) VALUES (1, ?, 's3', ?, 'b', 'dispatched', ?, ?, ?)",
            (sha, pr, RUN, NOW, NOW),
        )
    c.commit()
    yield c
    c.close()


class Ini:
    """Fake 'does tests/pytest.ini exist at this commit' lookup."""

    def __init__(self, missing=()):
        self.missing = set(missing)
        self.asked = []

    def __call__(self, sha):
        self.asked.append(sha)
        return sha not in self.missing


def run(conn, root, ini=None):
    return parser.parse_all(conn, 1, SETUP, root, ini or Ini(), NOW)


def rows(conn):
    return conn.execute(
        "SELECT sha, attempt, scope, status, python, os, setup, installer, lock_stale, rootdir, gha_run_id"
        " FROM test_runs ORDER BY sha, attempt"
    ).fetchall()


# --- the happy path ----------------------------------------------------------------


def test_good_commit_loads_both_attempts_with_provenance(conn, tmp_path):
    write_commit(tmp_path)
    s = run(conn, tmp_path)
    assert (s.loaded, s.skipped, s.rejected) == (1, 0, {})
    assert rows(conn) == [
        (SHA, 1, "full", "ok", "3.12", "ubuntu24", "s3", "poetry", 0, "tests", RUN),
        (SHA, 2, "rerun_failed", "ok", "3.12", "ubuntu24", "s3", "poetry", 0, "tests", RUN),
    ]
    results = conn.execute(
        "SELECT r.attempt, t.nodeid, t.outcome FROM test_results t JOIN test_runs r USING (run_id) ORDER BY 1, 2"
    ).fetchall()
    assert results == [
        (1, "test_a.py::test_bad", "failed"), (1, "test_a.py::test_ok", "passed"),
        (1, "test_b.py::test_skip[x]", "skipped"), (2, "test_a.py::test_bad", "failed"),
    ]


def test_install_error_loads_one_row_without_results(conn, tmp_path):
    m = meta(attempt1={"status": "install_error", "exit_code": None, "wall_seconds": None, "scope": "full"},
             attempt2=None, python=None)
    write_commit(tmp_path, m=m, a1=None, a2=None, failed=None)
    s = run(conn, tmp_path)
    assert s.loaded == 1
    assert rows(conn) == [(SHA, 1, "full", "install_error", "3.12", "ubuntu24", "s3", "poetry", 0, "tests", RUN)]
    assert conn.execute("SELECT COUNT(*) FROM test_results").fetchone()[0] == 0


def test_all_passing_commit_has_no_second_attempt(conn, tmp_path):
    m = meta(attempt2=None)
    write_commit(tmp_path, m=m, a1=[line("test_a.py::test_ok")], a2=None, failed=())
    assert run(conn, tmp_path).loaded == 1
    assert [r[1] for r in rows(conn)] == [1]


def test_loading_is_write_once(conn, tmp_path):
    write_commit(tmp_path)
    run(conn, tmp_path)
    again = run(conn, tmp_path)
    assert (again.loaded, again.skipped) == (0, 1)
    assert len(rows(conn)) == 2


def test_hostile_node_id_is_stored_verbatim(conn, tmp_path):
    evil = "test_a.py::test_x[Robert'); DROP TABLE test_runs;--]"
    m = meta(attempt2=None)
    write_commit(tmp_path, m=m, a1=[line(evil)], a2=None, failed=())
    assert run(conn, tmp_path).loaded == 1
    assert conn.execute("SELECT nodeid FROM test_results").fetchone()[0] == evil


def test_commit_not_harvested_is_reported(conn, tmp_path):
    s = run(conn, tmp_path)  # ledger has SHA and BASE, disk has nothing
    assert s.not_harvested == sorted([SHA, BASE]) and s.loaded == 0


def test_missing_pytest_ini_rejects_instead_of_guessing_rootdir(conn, tmp_path):
    write_commit(tmp_path)
    s = run(conn, tmp_path, Ini(missing={SHA}))
    assert "pytest.ini" in s.rejected[SHA] and rows(conn) == []


def test_fetch_failure_is_a_harness_failure_not_loaded(conn, tmp_path):
    m = meta(fetch_ok=False, attempt1={"status": "install_error", "exit_code": None, "wall_seconds": None,
             "scope": "full"}, attempt2=None, python=None, installer="none")
    write_commit(tmp_path, m=m, a1=None, a2=None, failed=None)
    s = run(conn, tmp_path)
    assert s.harness_failures == [SHA] and rows(conn) == []


# --- rejection: meta.json -------------------------------------------------------------


@pytest.mark.parametrize(
    "over",
    [
        {"setup_sha": "b" * 40},  # produced by another setup
        {"sha": "3" * 40},  # does not match its folder
        {"pr_number": 11},  # does not match the ledger
        {"pr_number": True},
        {"gha_run_id": 778},
        {"python": "3.11.9"},
        {"python": "3.12"},
        {"os": "ubuntu 24; rm"},
        {"installer": "conda"},
        {"lock_stale": "no"},
        {"attempt1": {"status": "ok", "exit_code": 1, "wall_seconds": -1.0, "scope": "full"}},
        {"attempt1": {"status": "passed", "exit_code": 1, "wall_seconds": 1.0, "scope": "full"}},
        {"attempt1": {"status": "ok", "exit_code": 1, "wall_seconds": 1.0, "scope": "rerun_failed"}},
        {"attempt1": {"status": "ok", "exit_code": 1, "wall_seconds": 1.0, "scope": "full", "x": 1}},
        {"attempt2": {"status": "ok", "exit_code": 1, "wall_seconds": 1.0, "scope": "full"}},
        {"surprise": 1},  # unknown key
    ],
    ids=lambda o: next(iter(o)),
)
def test_bad_meta_rejects_the_whole_commit(conn, tmp_path, over):
    write_commit(tmp_path, m=meta(**over))
    s = run(conn, tmp_path)
    assert SHA in s.rejected and rows(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM test_results").fetchone()[0] == 0


def test_missing_meta_key_rejects(conn, tmp_path):
    m = meta()
    del m["lock_stale"]
    write_commit(tmp_path, m=m)
    assert SHA in run(conn, tmp_path).rejected


def test_meta_that_is_not_json_rejects(conn, tmp_path):
    d = write_commit(tmp_path)
    (d / "meta.json").write_text("{not json")
    assert SHA in run(conn, tmp_path).rejected


def test_folder_not_in_ledger_is_rejected(conn, tmp_path):
    stranger = "9" * 40
    write_commit(tmp_path, sha=stranger, m=meta(sha=stranger))
    s = run(conn, tmp_path)
    assert stranger in s.rejected


# --- rejection: results lines ------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "{not json",
        json.dumps(["test_a.py::x", "passed", 0.1]),
        json.dumps({"nodeid": "test_a.py::x", "outcome": "passed"}),  # missing key
        json.dumps({"nodeid": "test_a.py::x", "outcome": "passed", "duration_s": 0.1, "extra": 1}),
        json.dumps({"nodeid": "", "outcome": "passed", "duration_s": 0.1}),
        json.dumps({"nodeid": "no_separator", "outcome": "passed", "duration_s": 0.1}),
        json.dumps({"nodeid": "test_a.py::x\nforged", "outcome": "passed", "duration_s": 0.1}),
        json.dumps({"nodeid": "test_a.py::x\u0000", "outcome": "passed", "duration_s": 0.1}),
        json.dumps({"nodeid": "../etc.py::x", "outcome": "passed", "duration_s": 0.1}),
        json.dumps({"nodeid": "/abs.py::x", "outcome": "passed", "duration_s": 0.1}),
        json.dumps({"nodeid": "t.py::" + "x" * 5000, "outcome": "passed", "duration_s": 0.1}),
        json.dumps({"nodeid": "test_a.py::x", "outcome": "xfailed", "duration_s": 0.1}),
        json.dumps({"nodeid": "test_a.py::x", "outcome": "passed", "duration_s": -1}),
        json.dumps({"nodeid": "test_a.py::x", "outcome": "passed", "duration_s": True}),
        json.dumps({"nodeid": "test_a.py::x", "outcome": "passed", "duration_s": "0.1"}),
        '{"nodeid": "test_a.py::x", "outcome": "passed", "duration_s": NaN}',
        '{"nodeid": "test_a.py::x", "outcome": "passed", "duration_s": Infinity}',
        "",  # blank line in the middle
    ],
)
def test_bad_result_line_rejects_the_whole_commit(conn, tmp_path, bad):
    write_commit(tmp_path, a1=[A1[0], bad, *A1[1:]])
    s = run(conn, tmp_path)
    assert SHA in s.rejected and rows(conn) == []


def test_duplicate_node_ids_reject(conn, tmp_path):
    write_commit(tmp_path, a1=[*A1, A1[0]])
    assert SHA in run(conn, tmp_path).rejected


def test_too_many_lines_reject(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(parser, "MAX_LINES", 2)
    write_commit(tmp_path)
    assert "lines" in run(conn, tmp_path).rejected[SHA]


# --- rejection: files and statuses must agree ------------------------------------------------


@pytest.mark.parametrize(
    "case",
    [
        dict(failed=("test_a.py::test_ok",)),  # rerun list is not attempt 1's failures
        dict(failed=()),  # attempt 1 failed but nothing was rerun
        dict(failed=None),  # rerun list missing
        dict(a2=[line("test_a.py::test_ok", "passed")]),  # attempt 2 ran a test that never failed
        dict(a2=None),  # meta says attempt 2 ran, file missing
        dict(a1=None),  # status ok but no results
        dict(extra={"results-attempt3.jsonl": ""}),  # unknown file
    ],
)
def test_files_inconsistent_with_statuses_reject(conn, tmp_path, case):
    write_commit(tmp_path, **case)
    assert SHA in run(conn, tmp_path).rejected and rows(conn) == []


def test_install_error_with_results_rejects(conn, tmp_path):
    m = meta(attempt1={"status": "install_error", "exit_code": None, "wall_seconds": None, "scope": "full"},
             attempt2=None, python=None)
    write_commit(tmp_path, m=m, a2=None, failed=None)  # results-attempt1 present
    assert SHA in run(conn, tmp_path).rejected


def test_one_bad_commit_does_not_block_the_others(conn, tmp_path):
    write_commit(tmp_path, m=meta(setup_sha="b" * 40))
    write_commit(tmp_path, sha=BASE, m=meta(sha=BASE, pr=0, attempt2=None),
                 a1=[line("test_a.py::test_ok")], a2=None, failed=())
    s = run(conn, tmp_path)
    assert s.loaded == 1 and list(s.rejected) == [SHA]
    assert {r[0] for r in rows(conn)} == {BASE}


def test_database_error_midway_leaves_no_partial_commit(conn, tmp_path, monkeypatch):
    write_commit(tmp_path)
    real = parser._insert_results

    def explode_on_second_attempt(c, run_id, results):
        if c.execute("SELECT attempt FROM test_runs WHERE run_id = ?", (run_id,)).fetchone()[0] == 2:
            raise RuntimeError("disk full")
        real(c, run_id, results)

    monkeypatch.setattr(parser, "_insert_results", explode_on_second_attempt)
    with pytest.raises(RuntimeError):
        run(conn, tmp_path)
    assert rows(conn) == [] and conn.execute("SELECT COUNT(*) FROM test_results").fetchone()[0] == 0


# --- sympy (D-011) ---------------------------------------------------------------------------

import base64  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from mergeguard import repos  # noqa: E402


def sympy_run(conn, root, ini=None):
    return parser.parse_all(conn, 1, SETUP, root, ini or Ini(), NOW, repos.SYMPY)


def test_sympy_commit_loads_with_its_python_installer_and_repo_root(conn, tmp_path):
    write_commit(tmp_path, m=meta(python="3.14.2", installer="pip", poetry_version=None))
    s = sympy_run(conn, tmp_path)
    assert s.loaded == 1 and not s.rejected
    assert {(r[4], r[7], r[9]) for r in rows(conn)} == {("3.14", "pip", ".")}


def test_sympy_rejects_a_run_on_richs_python(conn, tmp_path):
    write_commit(tmp_path, m=meta(python="3.12.16", installer="pip"))
    s = sympy_run(conn, tmp_path)
    assert "is not 3.14.x" in s.rejected[SHA] and rows(conn) == []


def test_rich_still_rejects_python_314(conn, tmp_path):
    write_commit(tmp_path, m=meta(python="3.14.2"))
    assert "is not 3.12.x" in run(conn, tmp_path).rejected[SHA]


def _contents(text):
    return SimpleNamespace(status=200, body={"encoding": "base64", "content": base64.b64encode(text.encode()).decode()})


class FakeClient:
    def __init__(self, response):
        self.response, self.asked = response, []

    def get(self, path, params=None, **_):
        self.asked.append((path, params))
        return self.response


@pytest.mark.parametrize("response, ok", [
    (_contents('[project]\nname="sympy"\n[tool.pytest.ini_options]\ntestpaths=["sympy"]\n'), True),
    (_contents('[project]\nname="sympy"\n'), False),  # pyproject without pytest config: rootdir unknown
    (SimpleNamespace(status=404, body={}), False),
], ids=["has section", "no section", "no file"])
def test_sympy_rootdir_marker_needs_the_pytest_section(response, ok):
    client = FakeClient(response)
    assert parser.github_has_ini(client, repos.SYMPY)(SHA) is ok
    assert client.asked == [("/repos/sympy/sympy/contents/pyproject.toml", {"ref": SHA})]


def test_rich_rootdir_marker_is_unchanged():
    client = FakeClient(SimpleNamespace(status=200, body={}))
    assert parser.github_has_ini(client)(SHA) is True
    assert client.asked == [("/repos/Textualize/rich/contents/tests/pytest.ini", {"ref": SHA})]
