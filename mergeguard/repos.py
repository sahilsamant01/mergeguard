"""Per-repo replay settings (decision D-011).

Everything that used to be a rich constant lives here, one `Repo` per
upstream. rich's values are exactly the ones its pilot ran with.

A setup is a fork commit holding the replay workflow and scripts. Setups are
per repo and append only; the last one is the only one ever dispatched.
"""

from __future__ import annotations

from dataclasses import dataclass

WORKFLOW_FILE = "mergeguard-replay.yml"
WORKFLOW_PATH = f".github/workflows/{WORKFLOW_FILE}"


@dataclass(frozen=True)
class Setup:
    name: str  # s1, s2, ... (the ledger CHECKs this shape)
    commit: str | None  # fork commit holding the workflow and scripts; None = not deployed
    note: str

    @property
    def ref(self) -> str:
        return f"mergeguard-{self.name}"  # tag in the fork pointing at `commit`


@dataclass(frozen=True)
class Repo:
    full_name: str  # upstream, e.g. "Textualize/rich"
    fork: str  # where the replay workflow runs
    python: str  # major.minor the replay installs; meta.json must report <python>.x
    rootdir: str  # what pytest node IDs are relative to, from the repo root ("." = the root)
    rootdir_marker: tuple[str, str | None]  # (file, text it must contain) proving `rootdir` at a commit
    setups: tuple[Setup, ...]
    split_before_replay: bool  # refuse to dispatch until the PR split is frozen (D-011)

    @property
    def dispatch_url(self) -> str:
        return f"https://api.github.com/repos/{self.fork}/actions/workflows/{WORKFLOW_FILE}/dispatches"

    def current_setup(self) -> Setup:
        return self.setups[-1]

    def test_path(self, nodeid_file: str) -> str:
        """Repo-relative path of a node ID's file part."""
        return nodeid_file if self.rootdir == "." else f"{self.rootdir}/{nodeid_file}"


RICH = Repo(
    full_name="Textualize/rich",
    fork="sahilsamant01/rich",
    python="3.12",
    rootdir="tests",  # tests/pytest.ini makes node IDs relative to tests/
    rootdir_marker=("tests/pytest.ini", None),
    setups=(
        Setup("s1", "4df5b6ddceb1c19b7e8d6ee3a1165e82ea9ac30f", "Poetry 2.5.3; retired, see docs/bugs/001"),
        Setup("s2", "473e23c5c4d00e811b002868498c4a60b6bea268", "Poetry 1.8.5; retired, also refuses stale locks"),
        Setup("s3", "a9ff4ad001dc0c91c3f308435920450ba3990fda", "Poetry 1.3.1 as rich's CI pinned (D-007 amendment)"),
    ),
    split_before_replay=False,  # the pilot predates the rule; its contamination is disclosed in D-010
)

SYMPY = Repo(
    full_name="sympy/sympy",
    fork="sahilsamant01/sympy",
    python="3.14",  # sympy's main CI test job, 2026-12
    rootdir=".",  # [tool.pytest.ini_options] in pyproject.toml makes the repo root pytest's rootdir
    rootdir_marker=("pyproject.toml", "[tool.pytest.ini_options]"),
    setups=(
        Setup("s1", "2f4935354665abc9778056f0f98a00c32c8ada4c",
              "pip + one frozen constraints file, Python 3.14, -n auto, 60 s per test (D-011)"),
    ),
    split_before_replay=True,
)

REPOS: dict[str, Repo] = {r.full_name: r for r in (RICH, SYMPY)}


def get(full_name: str) -> Repo:
    try:
        return REPOS[full_name]
    except KeyError:
        raise SystemExit(f"unknown repo {full_name!r}; known: {', '.join(REPOS)}") from None
