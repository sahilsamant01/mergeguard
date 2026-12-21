"""Static import scan of replayed commits (decision D-014).

Usage:
    uv run python -m mergeguard.imports --repo sympy/sympy        # scan dev commits not yet scanned

Source comes from a bare clone in data/raw/git/<owner>__<name>.git (made once
with `git clone --bare`). Commits the clone lacks (unmerged PR commits) are
fetched by sha from the same public repo. Files are read with `git cat-file`
and parsed with ast.parse ONLY: nothing is imported, installed or executed
(THREAT T11). A file over 1 MB or that does not parse is "unparseable": a
selector must then run it (test file) or run everything (changed source).

Resolution (per commit, from its own tree):
    module names come from paths: a/b/c.py -> a.b.c, a/b/__init__.py -> a.b
    relative imports resolve against the file's package
    `from pkg import name` -> pkg.name if that module exists; otherwise the
        module that pkg/__init__.py re-exports `name` from (up to 5 hops);
        a star import depends on the module it names
    importing a.b.c also runs a/b/__init__.py: an edge to the immediate parent
        package only (the rest of the chain is reached at greater depth)
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
from collections import defaultdict, deque
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path

from mergeguard import db
from mergeguard.repos import REPOS, Repo

GIT_ROOT = Path("data/raw/git")
MAX_BYTES = 1_000_000
MAX_REEXPORT_HOPS = 5
FETCH_BATCH = 50
_SHA = re.compile(r"^[0-9a-f]{40}$")

Statement = tuple[int, str, tuple[str, ...]]  # (level, module, names); names ("*",) = star


# --- parsing (pure) ------------------------------------------------------------------------------


TREE_CALLS = frozenset({"walk", "listdir", "scandir", "glob", "iglob", "rglob"})  # D-015


def _tree(data: bytes) -> ast.AST | None:
    if len(data) > MAX_BYTES:
        return None
    try:
        return ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def reads_tree(data: bytes) -> bool:
    """Does the file name a filesystem-walking call anywhere (os.walk, glob, Path.rglob, ...)?

    A name, not a resolved call: sympy's own `walk` matches too. Over-matching only
    runs a few more tests; under-matching could skip a failing one.
    """
    tree = _tree(data)
    if tree is None:
        return False
    for node in ast.walk(tree):
        name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else None
        if name in TREE_CALLS:
            return True
    return False


def parse_imports(data: bytes) -> list[Statement] | None:
    """Every import statement anywhere in the file, or None if it is unparseable."""
    tree = _tree(data)
    if tree is None:
        return None
    out: list[Statement] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(0, a.name, ()) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            out.append((node.level, node.module or "", tuple(a.name for a in node.names)))
    return out


def module_name(path: str) -> str | None:
    if not path.endswith(".py"):
        return None
    parts = path[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts and all(p.isidentifier() for p in parts) else None


# --- resolution (pure) ---------------------------------------------------------------------------


class Graph:
    """Import edges between the .py files of one commit."""

    def __init__(self, files: dict[str, list[Statement] | None], tree_readers: frozenset[str] = frozenset()):
        self.files = files
        self.tree_readers = tree_readers  # files that walk/list the filesystem (D-015)
        self.index = {m: p for p in files if (m := module_name(p)) is not None}
        self.unparseable = frozenset(p for p, s in files.items() if s is None)
        self.edges: dict[str, frozenset[str]] = {p: frozenset(self._edges(p)) for p in files}

    def _absolute(self, path: str, level: int, module: str) -> str | None:
        if level == 0:
            return module
        own = module_name(path)
        if own is None:
            return None
        package = own.split(".") if path.endswith("/__init__.py") or path == "__init__.py" else own.split(".")[:-1]
        if level - 1 > len(package):
            return None
        base = package[: len(package) - (level - 1)]
        return ".".join(base + ([module] if module else []))

    def _with_parent(self, module: str, out: set[str]) -> None:
        if module in self.index:
            out.add(self.index[module])
        if "." in module and (parent := module.rsplit(".", 1)[0]) in self.index:
            out.add(self.index[parent])

    def _reexport(self, package: str, name: str, hops: int) -> set[str]:
        """Where pkg/__init__.py gets `name` from, following from-imports."""
        init = self.index.get(package)
        if init is None or hops > MAX_REEXPORT_HOPS or not init.endswith("__init__.py"):
            return set()
        found: set[str] = set()
        for level, module, names in self.files.get(init) or []:
            if name in names or "*" in names:
                target = self._absolute(init, level, module)
                if target is None:
                    continue
                if f"{target}.{name}" in self.index:
                    found.add(self.index[f"{target}.{name}"])
                elif target in self.index:
                    found.add(self.index[target])  # star or re-export: the module runs either way
                    found |= self._reexport(target, name, hops + 1)
        return found

    def _edges(self, path: str) -> set[str]:
        out: set[str] = set()
        for level, module, names in self.files[path] or []:
            target = self._absolute(path, level, module)
            if not target:
                continue
            self._with_parent(target, out)
            for name in names:
                if name == "*":
                    continue
                sub = f"{target}.{name}"
                if sub in self.index:
                    out.add(self.index[sub])
                else:
                    out |= self._reexport(target, name, 1)
        out.discard(path)
        return out

    @cached_property
    def reverse(self) -> dict[str, set[str]]:
        """file -> the files that import it (built once per graph)."""
        out: dict[str, set[str]] = defaultdict(set)
        for src, dsts in self.edges.items():
            for d in dsts:
                out[d].add(src)
        return out

    def importers_within(self, targets: set[str], depth: int) -> set[str]:
        """Files that reach any target in at most `depth` import edges."""
        reverse = self.reverse
        seen = set(targets)
        frontier = deque((t, 0) for t in targets)
        found = set()
        while frontier:
            node, d = frontier.popleft()
            if d == depth:
                continue
            for importer in reverse.get(node, ()):
                found.add(importer)
                if importer not in seen:
                    seen.add(importer)
                    frontier.append((importer, d + 1))
        return found


# --- git (subprocess, fixed arguments, no shell) ---------------------------------------------------


def git_dir(repo: Repo, root: Path = GIT_ROOT) -> Path:
    return root / f"{repo.full_name.replace('/', '__')}.git"


def _git(gd: Path, *args: str, data: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", f"--git-dir={gd}", *args], input=data, capture_output=True, check=False)


def has_commit(gd: Path, sha: str) -> bool:
    return _git(gd, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def fetch_missing(gd: Path, repo: Repo, shas: list[str]) -> int:
    """Fetch commits the clone lacks, by sha, from the public upstream. Returns how many are still missing."""
    missing = [s for s in shas if _SHA.match(s) and not has_commit(gd, s)]
    url = f"https://github.com/{repo.full_name}.git"
    for i in range(0, len(missing), FETCH_BATCH):
        _git(gd, "fetch", "--quiet", "--no-tags", url, *missing[i:i + FETCH_BATCH])
    return sum(not has_commit(gd, s) for s in missing)


def py_tree(gd: Path, sha: str) -> dict[str, str]:
    """path -> blob for every .py file in the commit."""
    out = _git(gd, "ls-tree", "-r", "-z", "--full-tree", sha)
    if out.returncode != 0:
        raise RuntimeError(f"ls-tree failed for {sha}")
    files = {}
    for entry in out.stdout.split(b"\0"):
        if not entry:
            continue
        meta, path = entry.split(b"\t", 1)
        mode, kind, blob = meta.split(b" ")
        name = path.decode("utf-8", "replace")
        if kind == b"blob" and mode in (b"100644", b"100755") and name.endswith(".py"):
            files[name] = blob.decode()
    return files


def read_blobs(gd: Path, blobs: list[str]) -> dict[str, bytes]:
    if not blobs:
        return {}
    out = _git(gd, "cat-file", "--batch", data="".join(b + "\n" for b in blobs).encode())
    data, pos, result = out.stdout, 0, {}
    for blob in blobs:
        nl = data.index(b"\n", pos)
        header = data[pos:nl].split(b" ")
        if len(header) != 3:
            raise RuntimeError(f"cat-file: no blob {blob}")
        size = int(header[2])
        result[blob] = data[nl + 1: nl + 1 + size]
        pos = nl + 1 + size + 1
    return result


# --- database ------------------------------------------------------------------------------------


def store_commit(conn, repo_id: int, sha: str, files: dict[str, str] | None, blobs: dict[str, bytes], now: str):
    """One commit's tree and any new blob parses, in one transaction."""
    with conn:
        conn.execute("INSERT INTO source_scans VALUES (?, ?, ?, ?)", (repo_id, sha, "missing" if files is None else "ok", now))
        if files is None:
            return
        for blob, data in blobs.items():
            statements = parse_imports(data)
            conn.execute("INSERT OR IGNORE INTO py_blobs VALUES (?, ?)", (blob, int(statements is not None)))
            conn.execute("INSERT OR IGNORE INTO blob_reads_tree VALUES (?, ?)", (blob, int(reads_tree(data))))
            conn.executemany("INSERT OR IGNORE INTO blob_imports VALUES (?, ?, ?, ?, ?)",
                             [(blob, i, lvl, mod, json.dumps(list(names))) for i, (lvl, mod, names) in enumerate(statements or [])])
        conn.executemany("INSERT INTO py_files VALUES (?, ?, ?, ?)", [(repo_id, sha, p, b) for p, b in sorted(files.items())])


def load_graph(conn, repo_id: int, sha: str, cache: dict | None = None) -> Graph | None:
    """The commit's import graph from the database, or None if its source was not scanned."""
    status = conn.execute("SELECT status FROM source_scans WHERE repo_id = ? AND sha = ?", (repo_id, sha)).fetchone()
    if status is None or status[0] != "ok":
        return None
    cache = {} if cache is None else cache
    files = dict(conn.execute("SELECT path, blob FROM py_files WHERE repo_id = ? AND sha = ?", (repo_id, sha)))
    need = [b for b in set(files.values()) if b not in cache]
    for i in range(0, len(need), 500):
        chunk = need[i:i + 500]
        marks = ",".join("?" * len(chunk))
        for blob, parsed in conn.execute(f"SELECT blob, parsed FROM py_blobs WHERE blob IN ({marks})", chunk):
            cache[blob] = [] if parsed else None
        for blob, level, module, names in conn.execute(
            f"SELECT blob, level, module, names FROM blob_imports WHERE blob IN ({marks}) ORDER BY blob, seq", chunk
        ):
            cache[blob].append((level, module, tuple(json.loads(names))))
        for (blob,) in conn.execute(f"SELECT blob FROM blob_reads_tree WHERE blob IN ({marks}) AND reads_tree = 1", chunk):
            cache[("reads_tree", blob)] = True
    readers = frozenset(p for p, b in files.items() if cache.get(("reads_tree", b)))
    return Graph({p: cache.get(b) for p, b in files.items()}, readers)


def backfill_reads_tree(conn, repo_id: int, repo: Repo, root: Path = GIT_ROOT) -> int:
    """blob_reads_tree for blobs scanned before migration 009 (read again from the clone)."""
    blobs = [b for (b,) in conn.execute(
        "SELECT DISTINCT f.blob FROM py_files f WHERE f.repo_id = ?"
        " AND NOT EXISTS (SELECT 1 FROM blob_reads_tree r WHERE r.blob = f.blob)", (repo_id,))]
    gd = git_dir(repo, root)
    for i in range(0, len(blobs), 500):
        data = read_blobs(gd, blobs[i:i + 500])
        with conn:
            conn.executemany("INSERT INTO blob_reads_tree VALUES (?, ?)",
                             [(b, int(reads_tree(d))) for b, d in data.items()])
    return len(blobs)


def scan(conn, repo_id: int, repo: Repo, shas: list[str], root: Path = GIT_ROOT, now: str | None = None) -> dict[str, int]:
    gd = git_dir(repo, root)
    now = now or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    done = {s for (s,) in conn.execute("SELECT sha FROM source_scans WHERE repo_id = ?", (repo_id,))}
    todo = [s for s in shas if s not in done and _SHA.match(s)]
    still_missing = fetch_missing(gd, repo, todo)
    known = {b for (b,) in conn.execute("SELECT blob FROM py_blobs")}
    counts = {"scanned": 0, "missing": 0, "new blobs": 0, "fetch failures": still_missing}
    for sha in todo:
        if not has_commit(gd, sha):
            store_commit(conn, repo_id, sha, None, {}, now)
            counts["missing"] += 1
            continue
        files = py_tree(gd, sha)
        new = sorted(set(files.values()) - known)
        store_commit(conn, repo_id, sha, files, read_blobs(gd, new), now)
        known |= set(new)
        counts["scanned"] += 1
        counts["new blobs"] += len(new)
    return counts


def _main() -> None:
    p = argparse.ArgumentParser(prog="python -m mergeguard.imports")
    p.add_argument("--db", default=str(db.DEFAULT_PATH))
    p.add_argument("--repo", required=True, choices=sorted(REPOS))
    p.add_argument("--split", default="dev", choices=("dev", "heldout"),
                   help="whose commits to scan; reads source only, never labels (D-016)")
    args = p.parse_args()
    repo = REPOS[args.repo]
    conn = db.init_db(args.db)
    repo_id = conn.execute("SELECT repo_id FROM repos WHERE full_name = ?", (args.repo,)).fetchone()[0]
    from mergeguard.evaluate import split_shas
    print(scan(conn, repo_id, repo, split_shas(conn, repo_id, args.split)))
    print(f"tree-reader flags backfilled for {backfill_reads_tree(conn, repo_id, repo)} blobs")
    conn.close()


if __name__ == "__main__":
    _main()
