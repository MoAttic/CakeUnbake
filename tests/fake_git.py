"""Git repositories in memory. They answer each question the framework asks git, and no process starts.

A test writes its files to its own folder and calls `git(root, "add", ...)` as it would with git. `install` puts the
same repositories behind `subprocess.run`, which refuses every other program.
"""

from __future__ import annotations

import difflib
import fnmatch
import hashlib
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

DATE = "2026-01-02T03:04:05Z"


class GitError(Exception):
    """A command git answers with a failure."""


@dataclass
class Commit:
    sha: str
    message: str
    files: dict[str, bytes]
    parent: str | None


@dataclass
class Repository:
    root: Path
    index: dict[str, bytes] = field(default_factory=dict)
    commits: dict[str, Commit] = field(default_factory=dict)
    branches: dict[str, str] = field(default_factory=dict)
    branch: str = "main"


_REPOSITORIES: dict[Path, Repository] = {}


def _repository(folder: Path) -> Repository:
    for path in (folder.resolve(), *folder.resolve().parents):
        if path in _REPOSITORIES:
            return _REPOSITORIES[path]
    raise GitError("fatal: not a git repository")


def _work(repo: Repository) -> dict[str, bytes]:
    """Every file of the work tree, by its path below the root."""
    files = (p for p in sorted(repo.root.rglob("*")) if p.is_file() and ".git" not in p.relative_to(repo.root).parts)
    return {p.relative_to(repo.root).as_posix(): p.read_bytes() for p in files}


def _ignored(repo: Repository, path: str) -> bool:
    listed = repo.root / ".gitignore"
    rows = listed.read_text().split() if listed.is_file() else []
    folders = [part + "/" for part in path.split("/")[:-1]]
    return any(row in folders or fnmatch.fnmatch(path, row) for row in rows)


def _commit_of(repo: Repository, name: str) -> Commit:
    sha = repo.branches.get(repo.branch) if name == "HEAD" else repo.branches.get(name, name)
    if sha is None or sha not in repo.commits:
        raise GitError(f"fatal: bad revision '{name}'")
    return repo.commits[sha]


def _line(repo: Repository, name: str) -> list[Commit]:
    """A commit and all before it, the newest first."""
    commit: Commit | None = _commit_of(repo, name)
    found = []
    while commit is not None:
        found.append(commit)
        commit = repo.commits[commit.parent] if commit.parent else None
    return found


def _add(repo: Repository, args: Sequence[str]) -> str:
    work = _work(repo)
    paths = [a for a in args if not a.startswith("-") and a != "."]
    if paths:
        folders = tuple(p.rstrip("/") + "/" for p in paths)
        picked = [p for p in work if p in paths or p.startswith(folders)]
    else:
        picked = [p for p in work if p in repo.index or not _ignored(repo, p)]
        repo.index = {p: body for p, body in repo.index.items() if p in work}
    repo.index.update({p: work[p] for p in picked})
    return ""


def _commit(repo: Repository, args: Sequence[str]) -> str:
    if "-am" in args:
        work = _work(repo)
        repo.index = {p: work[p] for p in repo.index if p in work}
    message = args[-1] + "\n"
    parent = repo.branches.get(repo.branch)
    if "--amend" in args:
        parent = _commit_of(repo, "HEAD").parent
    sha = hashlib.sha1(repr((parent, message, sorted(repo.index.items()))).encode(), usedforsecurity=False).hexdigest()
    repo.commits[sha] = Commit(sha, message, dict(repo.index), parent)
    repo.branches[repo.branch] = sha
    return ""


def _checkout(repo: Repository, args: Sequence[str]) -> str:
    repo.branches[args[-1]] = _commit_of(repo, "HEAD").sha
    repo.branch = args[-1]
    return ""


def _rev_parse(repo: Repository, args: Sequence[str]) -> str:
    if args[0] == "--show-toplevel":
        return f"{repo.root}\n"
    if args[0] == "--git-path":
        return f".git/{args[1]}\n"
    return _commit_of(repo, args[-1].removesuffix("^{commit}")).sha + "\n"


def _ls_files(repo: Repository, args: Sequence[str]) -> str:
    if "--others" in args:
        return "".join(f"{p}\n" for p in _work(repo) if p not in repo.index and not _ignored(repo, p))
    return "".join(f"{p}\0" for p in sorted(repo.index))


def _rev_list(repo: Repository, args: Sequence[str]) -> str:
    if args[-1].endswith("..HEAD"):
        old = {c.sha for c in _line(repo, args[-1].removesuffix("..HEAD"))}
        return "".join(f"{c.sha}\n" for c in _line(repo, "HEAD") if c.sha not in old)
    return _commit_of(repo, "HEAD").sha + "\n"


def _show(repo: Repository, args: Sequence[str]) -> str:
    if "--format=%B" in args:
        return _commit_of(repo, args[-1]).message + "\n"
    ref, _, path = args[-1].partition(":")
    files = _commit_of(repo, ref).files
    path = path.removeprefix("./")
    if path not in files:
        raise GitError(f"fatal: path '{path}' does not exist in '{ref}'")
    return files[path].decode()


def _log(repo: Repository, args: Sequence[str]) -> str:
    path, rows = args[-1], []
    for commit in reversed(_line(repo, "HEAD")):
        before = repo.commits[commit.parent].files.get(path) if commit.parent else None
        if commit.files.get(path) != before:
            rows.append(f"{commit.sha}\x1f{DATE}\x1f{commit.message.strip()}\n")
    return "".join(rows)


def _diff(repo: Repository, args: Sequence[str]) -> str:
    """The tracked files that differ between a commit and the work tree, by name or with their changed lines alone."""
    old = _commit_of(repo, args[args.index("--") - 1]).files
    if "--diff-filter=A" in args:
        return "".join(f"{p}\n" for p in sorted(repo.index) if p not in old)
    work, out = _work(repo), []
    for path in sorted({*old, *repo.index}):
        new = work.get(path) if path in repo.index else None
        if old.get(path) == new:
            continue
        before, after = (
            (body or b"").decode(errors="replace").splitlines(keepends=True) for body in (old.get(path), new)
        )
        source = f"a/{path}" if path in old else "/dev/null"
        target = f"b/{path}" if new is not None else "/dev/null"
        rows = list(difflib.unified_diff(before, after, n=0))[2:]
        out += [f"diff --git a/{path} b/{path}\n", f"--- {source}\n", f"+++ {target}\n", *rows]
    return "".join(out)


def _remove(repo: Repository, args: Sequence[str]) -> str:
    del repo.index[args[-1]]
    return ""


_COMMANDS = {
    "add": _add,
    "checkout": _checkout,
    "commit": _commit,
    "diff": _diff,
    "log": _log,
    "ls-files": _ls_files,
    "rev-list": _rev_list,
    "rev-parse": _rev_parse,
    "rm": _remove,
    "show": _show,
}


def git(root: Path, *args: str) -> str:
    """Run one git command on the repository a folder lies in."""
    if args[0] == "init":
        _REPOSITORIES[root.resolve()] = Repository(root.resolve())
        (root / ".git").mkdir(exist_ok=True)
        return ""
    return _COMMANDS[args[0]](_repository(root), args[1:])


def answer(
    command: Sequence[str], **how: object
) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
    """What `subprocess.run` answers for a git command. Another program is a fault of the test."""
    if command[0] != "git":
        raise AssertionError(f"the test starts {command[0]}")
    words, root = list(command[1:]), Path.cwd()
    while words[0] in ("-c", "-C"):
        if words[0] == "-C":
            root = Path(words[1])
        words = words[2:]
    try:
        code, text, error = 0, git(root, *words), ""
    except GitError as failure:
        code, text, error = 128, "", str(failure)
    if code and how.get("check"):
        raise subprocess.CalledProcessError(code, list(command), text, error)
    if how.get("text"):
        return subprocess.CompletedProcess(list(command), code, text, error)
    return subprocess.CompletedProcess(list(command), code, text.encode(), error.encode())


@pytest.fixture
def repositories(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every git repository of the test is one in memory."""
    _REPOSITORIES.clear()
    monkeypatch.setattr(subprocess, "run", answer)
