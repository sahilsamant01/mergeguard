"""Tests for replay/mergeguard_report.py, the pytest plugin used in replay jobs.

`pytester` runs pytest on small toy test files written here, in a temporary
directory. No rich code and no PR code is ever run by these tests.
"""

import json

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


@pytest.fixture
def run(pytester, monkeypatch, tmp_path):
    """Run pytest on TOY_TESTS with the plugin; return {nodeid: record}."""
    pytester.makepyfile(test_toy=TOY_TESTS)
    report = tmp_path / "results.jsonl"

    def _run(only=None):
        monkeypatch.setenv("MERGEGUARD_REPORT", str(report))
        if only is not None:
            only_file = tmp_path / "only.txt"
            only_file.write_text("".join(f"{n}\n" for n in only))
            monkeypatch.setenv("MERGEGUARD_ONLY", str(only_file))
        pytester.runpytest_inprocess("-p", "mergeguard_report")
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
