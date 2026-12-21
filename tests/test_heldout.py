"""Tests for the one-time held-out evaluation (decision D-016), on the synthetic world of test_evaluate.

In that world PR 4 (commit h4) is the only held-out PR: it changes pkg/a/mod.py and breaks
tests/test_top.py, which nothing imports. S1 with an empty import graph selects nothing for it,
falls back to FULL ("empty selection") and so catches it.
"""

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from mergeguard import evaluate, heldout, selector
from test_evaluate import NOW, conn  # noqa: F401  (fixture)

HEAD = "a" * 40
DIGEST = heldout.FROZEN_S1_SHA256


def scan_heldout(c):
    for sha in evaluate.split_shas(c, 1, "heldout"):
        c.execute("INSERT INTO source_scans VALUES (1, ?, 'ok', ?)", (sha, NOW))
    c.commit()


# --- statistics ------------------------------------------------------------------------------------


@pytest.mark.parametrize("n", [1, 4, 8, 30, 300])
def test_all_caught_bound_is_alpha_to_the_one_over_n(n):
    assert heldout.exact_lower_bound(n, n) == pytest.approx(0.05 ** (1 / n), abs=1e-9)


def test_bound_with_misses_matches_known_values():
    # one-sided 95% Clopper-Pearson: 3 of 4 -> 0.2486, 1 of 4 -> 0.01274, 7 of 8 -> 0.5293
    assert heldout.exact_lower_bound(3, 4) == pytest.approx(0.24860, abs=1e-4)
    assert heldout.exact_lower_bound(1, 4) == pytest.approx(0.01274, abs=1e-4)
    assert heldout.exact_lower_bound(7, 8) == pytest.approx(0.52932, abs=1e-4)
    assert heldout.exact_lower_bound(0, 4) == 0.0
    with pytest.raises(ValueError):
        heldout.exact_lower_bound(5, 4)


def test_headline_wording_is_fixed():
    assert heldout.headline_text(4, 4, 0.7) == (
        "S1 caught all 4 held-out failing commits while saving 70.0% of test time. "
        "With n = 4 this only shows recall above about 47% at 95% confidence.")
    missed = heldout.headline_text(3, 4, 0.7)
    assert missed.startswith("**S1 missed 1 of 4 held-out failing commits**") and "25%" in missed
    assert "no recall can be stated" in heldout.headline_text(0, 0, 0.5)
    for text in (heldout.headline_text(4, 4, 0.7), missed):
        assert "99%" not in text and "safe" not in text.lower()


# --- guards -----------------------------------------------------------------------------------------


def test_loading_heldout_needs_the_key(conn):  # noqa: F811
    with pytest.raises(evaluate.HeldOutRefused):
        evaluate.load_commits(conn, 1, "heldout")
    with pytest.raises(evaluate.HeldOutRefused):
        evaluate.load_commits(conn, 1, "heldout", _key=object())
    assert [c.sha for c in evaluate.load_commits(conn, 1, "heldout", _key=evaluate._HELDOUT_KEY)] == ["h4"]
    with pytest.raises(ValueError):
        evaluate.load_commits(conn, 1, "test")


@pytest.mark.parametrize("head, clean, digest, scanned, needle", [
    (HEAD, False, DIGEST, True, "not clean"),
    (HEAD, True, "0" * 64, True, "digest"),
    (HEAD, True, DIGEST, False, "1 held-out commits are not scanned"),
    ("", True, DIGEST, True, "no git HEAD"),
])
def test_each_guard_refuses_and_scores_nothing(conn, head, clean, digest, scanned, needle):  # noqa: F811
    if scanned:
        scan_heldout(conn)
    with pytest.raises(heldout.Refused, match=needle):
        heldout.run(conn, 1, "o/r", head, clean, digest, NOW)
    assert conn.execute("SELECT count(*) FROM heldout_runs").fetchone()[0] == 0


def test_runs_once_and_the_record_is_permanent(conn):  # noqa: F811
    scan_heldout(conn)
    r = heldout.run(conn, 1, "o/r", HEAD, True, DIGEST, NOW)
    assert r["headline"] == {"caught": 1, "n": 1, "saved": 0.0, "caught_prs": 1, "n_prs": 1}
    with pytest.raises(heldout.Refused, match="already been scored"):
        heldout.run(conn, 1, "o/r", HEAD, True, DIGEST, NOW)
    with pytest.raises(sqlite3.IntegrityError, match="permanent"):
        conn.execute("UPDATE heldout_runs SET results = '{}'")
    with pytest.raises(sqlite3.IntegrityError, match="permanent"):
        conn.execute("DELETE FROM heldout_runs")
    head, digest, ran_at, stored = heldout.stored(conn, 1)
    assert (head, digest, ran_at) == (HEAD, DIGEST, NOW) and stored == json.loads(json.dumps(r))


def test_frozen_digest_matches_the_selector_file_and_its_test():
    assert heldout.selector_digest() == heldout.FROZEN_S1_SHA256
    assert hashlib.sha256(Path(selector.__file__).read_bytes()).hexdigest() == heldout.FROZEN_S1_SHA256
    from test_selector import FROZEN_S1_SHA256
    assert FROZEN_S1_SHA256 == heldout.FROZEN_S1_SHA256


def test_git_state_reads_head_and_cleanliness(tmp_path):
    import subprocess
    run = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    (tmp_path / "f").write_text("x")
    run("add", "f")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "c")
    head, clean = heldout.git_state(tmp_path)
    assert len(head) == 40 and clean
    (tmp_path / "f").write_text("y")
    assert heldout.git_state(tmp_path) == (head, False)


# --- scoring and the report -----------------------------------------------------------------------


def test_misses_are_recorded_with_what_the_selector_saw(conn, monkeypatch):  # noqa: F811
    scan_heldout(conn)
    commits = evaluate.load_commits(conn, 1, "heldout", _key=evaluate._HELDOUT_KEY)
    picky = lambda ctx: evaluate.Selection(frozenset({"pkg/a/tests/test_mod.py"}), "selected")  # noqa: E731
    [m] = heldout.misses(commits, picky)
    assert m == {"sha": "h4", "prs": [4], "failing_tests": ["tests/test_top.py::t"],
                 "changed": ["modified pkg/a/mod.py"], "reason": "selected", "selected_files": 1}
    assert heldout.misses(commits, evaluate.full_suite) == []


def test_report_puts_misses_first_and_carries_the_caveats(conn, monkeypatch):  # noqa: F811
    scan_heldout(conn)
    # only the miss list uses this stand-in; the score rows still come from the real selectors
    from types import SimpleNamespace
    monkeypatch.setattr(heldout, "selector", SimpleNamespace(
        s1=lambda: (lambda ctx: evaluate.Selection(frozenset(), "selected"))))
    r = heldout.run(conn, 1, "o/r", HEAD, True, DIGEST, NOW)
    text = heldout.render("Textualize/rich", NOW, HEAD, DIGEST, r)
    assert text.index("## Missed failing commits (S1)") < text.index("## Every strategy on held-out")
    assert "`h4`" in text and "`tests/test_top.py::t`" in text
    assert "before the split existed (D-010)" in text and "Held-out is now spent" in text
    assert "## Dev beside held-out" in text
    other = heldout.render("o/r", NOW, HEAD, DIGEST, r)
    assert "D-010" not in other and "Missed failing commits" in other


def test_report_without_misses_has_no_miss_section(conn):  # noqa: F811
    scan_heldout(conn)
    r = heldout.run(conn, 1, "o/r", HEAD, True, DIGEST, NOW)
    text = heldout.render("o/r", NOW, HEAD, DIGEST, r)
    assert "Missed failing commits" not in text
    assert "S1 caught all 1 held-out failing commits" in text
