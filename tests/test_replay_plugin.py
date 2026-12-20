"""Tests for replay/mergeguard_report.py, the pytest plugin used in replay jobs.

`pytester` runs pytest on small toy test files written here, in a temporary
directory. No rich code and no PR code is ever run by these tests.
"""

import json
from pathlib import Path

import pytest

TOY_TESTS = """
import pytest

def test_pass():
    pass

def test_fail():
    assert 1 == 2

@pytest.fixture
def broken():
    raise RuntimeError("setup blew up")

def test_setup_error(broken):
    pass

@pytest.fixture
def bad_teardown():
    yield
    raise RuntimeError("teardown blew up")

def test_teardown_error(bad_teardown):
    pass

@pytest.mark.skip(reason="not today")
def test_skipped():
    pass

@pytest.mark.xfail(reason="known bug")
def test_expected_failure():
    assert False

@pytest.mark.parametrize("value", ["a b", "x[1]"])
def test_param(value):
    assert value != "x[1]"
"""


REPLAY_DIR = Path(__file__).resolve().parent.parent / "replay"


@pytest.fixture(params=["serial", "xdist"])
def run(request, pytester, monkeypatch, tmp_path):
    """Run pytest on TOY_TESTS with the plugin; return {nodeid: record}.

    Every test using this runs twice: once in-process, and once as a real
    `pytest -n 2` subprocess (D-011: sympy's CI runs under pytest-xdist, where
    each worker also loads the plugin).
    """
    pytester.makepyfile(test_toy=TOY_TESTS)
    report = tmp_path / "results.jsonl"

    def _run(only=None):
        monkeypatch.setenv("MERGEGUARD_REPORT", str(report))
        if only is not None:
            only_file = tmp_path / "only.txt"
            only_file.write_text("".join(f"{n}\n" for n in only))
            monkeypatch.setenv("MERGEGUARD_ONLY", str(only_file))
        if request.param == "serial":
            pytester.runpytest_inprocess("-p", "mergeguard_report")
        else:
            monkeypatch.setenv("PYTHONPATH", str(REPLAY_DIR))
            pytester.runpytest_subprocess("-p", "mergeguard_report", "-n", "2", "-p", "no:cacheprovider")
        lines = report.read_text().splitlines()
        records = [json.loads(line) for line in lines]
        return {r["nodeid"]: r for r in records}

    return _run


def test_records_every_outcome_with_exact_node_ids(run):
    results = run()
    assert {n: r["outcome"] for n, r in results.items()} == {
        "test_toy.py::test_pass": "passed",
        "test_toy.py::test_fail": "failed",
        "test_toy.py::test_setup_error": "error",
        "test_toy.py::test_teardown_error": "error",
        "test_toy.py::test_skipped": "skipped",
        "test_toy.py::test_expected_failure": "skipped",  # xfail counts as skipped
        "test_toy.py::test_param[a b]": "passed",
        "test_toy.py::test_param[x[1]]": "failed",
    }


def test_each_line_has_exactly_the_schema_fields(run):
    for record in run().values():
        assert set(record) == {"nodeid", "outcome", "duration_s"}
        assert isinstance(record["duration_s"], float) and record["duration_s"] >= 0


def test_only_runs_the_listed_tests(run):
    listed = ["test_toy.py::test_fail", "test_toy.py::test_param[x[1]]"]
    results = run(only=listed)
    assert set(results) == set(listed)
    assert all(r["outcome"] == "failed" for r in results.values())


def test_without_env_vars_the_plugin_does_nothing(pytester, monkeypatch):
    monkeypatch.delenv("MERGEGUARD_REPORT", raising=False)
    monkeypatch.delenv("MERGEGUARD_ONLY", raising=False)
    pytester.makepyfile(test_toy="def test_ok():\n    pass\n")
    result = pytester.runpytest_inprocess("-p", "mergeguard_report")
    result.assert_outcomes(passed=1)
    assert not list(pytester.path.glob("*.jsonl"))


def test_under_xdist_only_the_controller_writes_the_report(pytester, monkeypatch, tmp_path):
    """Workers must not write: each would overwrite the file with its own share."""
    pytester.makepyfile(**{f"test_{i}": f"def test_{i}():\n    pass\n" for i in range(8)})
    report = tmp_path / "results.jsonl"
    monkeypatch.setenv("MERGEGUARD_REPORT", str(report))
    monkeypatch.setenv("PYTHONPATH", str(REPLAY_DIR))
    pytester.runpytest_subprocess("-p", "mergeguard_report", "-n", "4", "-p", "no:cacheprovider")
    lines = report.read_text().splitlines()
    assert len(lines) == 8 and len({json.loads(line)["nodeid"] for line in lines}) == 8


def test_under_xdist_workers_never_register_the_recorder(pytester, monkeypatch, tmp_path):
    """No MERGEGUARD_ONLY here, so workers have nothing to do. (Filtering under xdist
    is covered by test_only_runs_the_listed_tests[xdist].) The controller happens to
    write last today, which hid worker writes; this checks the cause, not the luck."""
    marks = tmp_path / "marks"
    marks.mkdir()
    pytester.makeconftest(f"""
import os, pathlib
def pytest_sessionfinish(session):
    wi = getattr(session.config, "workerinput", None)
    if wi is not None:
        has = session.config.pluginmanager.get_plugin("mergeguard-recorder") is not None
        pathlib.Path({str(marks)!r}, wi["workerid"]).write_text(str(has))
""")
    pytester.makepyfile(**{f"test_{i}": f"def test_{i}():\n    pass\n" for i in range(4)})
    monkeypatch.setenv("MERGEGUARD_REPORT", str(tmp_path / "results.jsonl"))
    monkeypatch.setenv("PYTHONPATH", str(REPLAY_DIR))
    pytester.runpytest_subprocess("-p", "mergeguard_report", "-n", "2", "-p", "no:cacheprovider")
    seen = {f.name: f.read_text() for f in marks.iterdir()}
    assert len(seen) == 2 and set(seen.values()) == {"False"}
