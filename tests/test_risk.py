"""Tests for the risk score (build step 5, decision D-018). Weights are the ones written in D-018."""

import math

import pytest

from mergeguard import evaluate, imports, risk, selector
from test_evaluate import commits, conn  # noqa: F401  (fixtures)

# 20 test files. pkg/hub.py is imported by 3 of them (15%), pkg/mid.py by 1 (5%), pkg/leaf.py by none directly.
TESTS = frozenset(f"tests/test_{i}.py" for i in range(20))
SOURCES = {
    "pkg/__init__.py": "",
    "pkg/hub.py": "",
    "pkg/mid.py": "",
    "pkg/leaf.py": "",
    "pkg/broken.py": "def (",
    "tests/test_0.py": "from pkg import hub",
    "tests/test_1.py": "import pkg.hub",
    "tests/test_2.py": "from pkg.hub import x",
    "tests/test_3.py": "from pkg import mid",
    "pkg/via.py": "from pkg import leaf",  # leaf reaches a test only through via (depth 2)
    "tests/test_5.py": "from pkg import via",
}


@pytest.fixture
def graph():
    parsed = {p: imports.parse_imports(SOURCES.get(p, "").encode()) for p in set(SOURCES) | TESTS}
    return imports.Graph(parsed)


def ctx(graph, *changed, tests=TESTS):
    return evaluate.Context(tuple(evaluate.Changed(*c) for c in changed), tests, graph)


def points(r):
    return dict(r.reasons)


# --- each feature, alone ---------------------------------------------------------------------------


def test_docs_only_change_is_zero_and_low(graph):
    r = risk.score(ctx(graph, ("docs/index.rst", "modified", 40, 2), ("README.md", "modified", 3, 0)))
    assert (r.score, r.band, r.reasons) == (0, "low", ())


@pytest.mark.parametrize("lines, expected", [(1, 5), (3, 10), (15, 20), (255, 40), (10_000, 40)])
def test_source_lines_are_5_log2_of_1_plus_lines_capped_at_40(graph, lines, expected):
    r = risk.score(ctx(graph, ("pkg/leaf.py", "modified", lines, 0)))
    assert points(r)["source lines changed"] == expected == min(40, round(5 * math.log2(1 + lines)))


def test_lines_count_additions_plus_deletions_of_source_files_only(graph):
    r = risk.score(ctx(graph, ("pkg/leaf.py", "modified", 2, 1), ("tests/test_9.py", "modified", 500, 500),
                       ("docs/a.rst", "modified", 900, 0)))
    assert points(r)["source lines changed"] == 10  # 3 source lines


@pytest.mark.parametrize("n, expected", [(1, 5), (4, 20), (6, 20)])
def test_source_files_are_5_each_capped_at_20(graph, n, expected):
    changed = [(f"pkg/new{i}.py", "added", 0, 0) for i in range(n)]
    assert points(risk.score(ctx(graph, *changed)))["source files changed"] == expected


@pytest.mark.parametrize("n, expected", [(1, 5), (3, 15), (5, 15)])
def test_test_files_are_5_each_capped_at_15(graph, n, expected):
    changed = [(f"tests/test_{i}.py", "modified", 1, 0) for i in range(n)]
    r = risk.score(ctx(graph, *changed))
    assert points(r) == {"test files changed": expected}


@pytest.mark.parametrize("path, expected", [("pkg/hub.py", 25), ("pkg/mid.py", 10), ("pkg/leaf.py", None)])
def test_fan_in_is_25_at_15_percent_and_10_at_5_percent(graph, path, expected):
    assert points(risk.score(ctx(graph, (path, "modified", 0, 0)))).get("widely imported source changed") == expected


def test_fan_in_takes_the_most_imported_changed_file_once(graph):
    r = risk.score(ctx(graph, ("pkg/mid.py", "modified", 0, 0), ("pkg/hub.py", "modified", 0, 0)))
    assert points(r)["widely imported source changed"] == 25


def test_fan_in_ignores_tests_that_import_the_file_only_indirectly(graph):
    assert graph.importers_within({"pkg/leaf.py"}, 2) & TESTS == {"tests/test_5.py"}  # 5% at depth 2
    assert "widely imported source changed" not in points(risk.score(ctx(graph, ("pkg/leaf.py", "modified", 0, 0))))


def test_fan_in_counts_direct_importers_among_test_files_only(graph):
    # 3 test importers of 21 test files is 14.3%: below 15%, so 10 points
    r = risk.score(ctx(graph, ("pkg/hub.py", "modified", 0, 0), tests=TESTS | {"tests/test_20.py"}))
    assert points(r)["widely imported source changed"] == 10


def test_without_a_scanned_graph_fan_in_is_unknown_and_scores_nothing(graph):
    r = risk.score(evaluate.Context((evaluate.Changed("pkg/hub.py", "modified", 3, 0),), TESTS))
    assert points(r) == {"source lines changed": 10, "source files changed": 5, "imports not scanned": 0}


@pytest.mark.parametrize("path", ["conftest.py", "pkg/tests/conftest.py", "setup.py", "setup.cfg", "pyproject.toml",
                                  "tox.ini", "pytest.ini", "requirements-dev.txt", ".github/workflows/ci.yml"])
def test_config_and_ci_changes_are_20(graph, path):
    assert points(risk.score(ctx(graph, (path, "modified", 1, 1)))) == {"config or CI changed": 20}


def test_config_points_are_given_once(graph):
    r = risk.score(ctx(graph, ("setup.py", "modified", 1, 1), ("tox.ini", "modified", 1, 1)))
    assert r.score == 20


@pytest.mark.parametrize("change_type, expected", [("deleted", 10), ("renamed", 10), ("modified", None),
                                                   ("added", None)])
def test_deleted_or_renamed_source_is_10(graph, change_type, expected):
    r = risk.score(ctx(graph, ("pkg/leaf.py", change_type, 0, 0), ("pkg/gone.py", change_type, 0, 0)))
    assert points(r).get("source file deleted or renamed") == expected


def test_a_deleted_test_file_is_not_a_deleted_source(graph):
    assert "source file deleted or renamed" not in points(risk.score(ctx(graph, ("tests/test_9.py", "deleted", 0, 5))))


def test_an_unparseable_changed_file_is_10(graph):
    r = risk.score(ctx(graph, ("pkg/broken.py", "modified", 0, 0)))
    assert points(r)["changed file does not parse"] == 10


# --- totals and bands ------------------------------------------------------------------------------


def test_reasons_add_up_to_the_score_and_are_listed_largest_first(graph):
    r = risk.score(ctx(graph, ("pkg/hub.py", "modified", 3, 0), ("tests/test_0.py", "modified", 1, 0)))
    assert r.reasons == (("widely imported source changed", 25), ("source lines changed", 10),
                         ("source files changed", 5), ("test files changed", 5))
    assert r.score == 45 and r.band == "medium"


def test_score_is_clamped_at_100(graph):
    changed = [(f"pkg/new{i}.py", "deleted", 100, 100) for i in range(5)]
    changed += [("pkg/hub.py", "modified", 0, 0), ("setup.py", "modified", 1, 0), ("pkg/broken.py", "modified", 0, 0)]
    changed += [(f"tests/test_{i}.py", "modified", 1, 0) for i in range(4, 8)]
    r = risk.score(ctx(graph, *changed))
    assert sum(p for _, p in r.reasons) > 100 and r.score == 100 and r.band == "high"


@pytest.mark.parametrize("value, band", [(0, "low"), (19, "low"), (20, "medium"), (49, "medium"), (50, "high"),
                                         (100, "high")])
def test_bands(value, band):
    assert risk.band(value) == band


# --- the gate ----------------------------------------------------------------------------------------


def test_gate_runs_everything_at_or_above_the_threshold_and_otherwise_defers_to_s1(graph):
    c = ctx(graph, ("pkg/hub.py", "modified", 3, 0), ("tests/test_0.py", "modified", 1, 0))  # score 45
    assert risk.gated(45)(c) == evaluate.Selection(None, "high risk")
    assert risk.gated(46)(c) == selector.s1()(c)


def test_default_gate_threshold_is_the_high_band():
    assert risk.GATE_THRESHOLD == risk.HIGH == 50 and risk.MEDIUM == 20


# --- line counts reach the context -------------------------------------------------------------------


def test_load_commits_carries_additions_and_deletions(commits):
    assert all((c.additions, c.deletions) == (1, 1) for cd in commits for c in cd.context.changed)


# --- the dev report ------------------------------------------------------------------------------------

from itertools import permutations  # noqa: E402

from mergeguard import risk_report  # noqa: E402


@pytest.mark.parametrize("values, positive", [
    ([5, 5, 5, 1], [True, False, False, True]),
    ([3, 2, 2, 2, 1], [False, True, True, False, True]),
    ([1, 1, 1, 1], [True, False, True, False]),
    ([9, 7, 4, 4, 0], [True, False, False, True, False]),
])
@pytest.mark.parametrize("fraction", [0.10, 0.25, 0.50, 0.75])
def test_top_hits_is_the_exact_expectation_over_tie_breaks(values, positive, fraction):
    k = math.ceil(fraction * len(values))
    orders = list(permutations(range(len(values))))
    brute = 0.0
    for order in orders:  # a random tie-break = sort by value, then by a random permutation
        ranked = sorted(range(len(values)), key=lambda i: (-values[i], order.index(i)))
        brute += sum(positive[i] for i in ranked[:k])
    assert risk_report.top_hits(values, positive, fraction) == pytest.approx(brute / len(orders))


def test_baseline_scorers_read_only_the_context(graph):
    c = ctx(graph, ("pkg/leaf.py", "modified", 4, 3), ("tests/test_0.py", "modified", 50, 0), ("a.md", "added", 9, 0))
    assert risk_report.source_lines(c) == 7 and risk_report.files_changed(c) == 3


def test_report_has_every_section_and_scorer(commits):
    text = risk_report.render("x/y", "NOW", commits, commits)
    for needle in ("Dev only", "## Ranking", "risk score (D-018)", "(a) source lines changed", "(b) files changed",
                   "(c) random", "## Bands", "S1 alone", "S1 + full at risk >= 50", "## Failing commits",
                   "claims nothing"):
        assert needle in text


# --- frozen (D-018) ----------------------------------------------------------------------------------

FROZEN_RISK_SHA256 = "a6c6746e6143a34015ecc6a56c1b75b0dfa0bbcebebeed56ed2cc05aa92646eb"


def test_risk_score_is_frozen():
    """The weights were fixed before dev was scored. Changing them needs a new DECISIONS entry first."""
    import hashlib
    import pathlib
    assert hashlib.sha256(pathlib.Path(risk.__file__).read_bytes()).hexdigest() == FROZEN_RISK_SHA256
