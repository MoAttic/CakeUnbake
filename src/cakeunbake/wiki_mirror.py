"""Mirror the `docs/` folder of a repository into a GitHub Wiki checkout.

The wiki serves every page from one flat namespace. A page under a code folder takes its path joined by `--` as its
name, and every other page takes its stem. Relative links are rewritten to those names. A link that resolves to
nothing, or two pages that take one name, stop the mirror.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

CODE_ROOTS = frozenset({"src", "Source", "include", "Include"})
EXTERNAL = ("http://", "https://", "#", "mailto:")
# Fenced blocks and code spans are matched first so that code which looks like a link stays as it is.
TOKEN = re.compile(r"(?P<code>^```.*?^```|`[^`\n]*`)|(?P<pre>\]\()(?P<target>[^)\s]+)\)", re.M | re.S)


class MirrorError(ValueError):
    """A docs folder that one flat wiki cannot hold."""


def page_names(docs: Path) -> dict[str, str]:
    """The wiki name of every page, by its path below `docs`."""
    names: dict[str, str] = {}
    taken: dict[str, str] = {}
    for page in sorted(docs.rglob("*.md")):
        rel = page.relative_to(docs)
        name = "--".join(rel.with_suffix("").parts) if rel.parts[0] in CODE_ROOTS else page.stem
        other = taken.setdefault(name.lower(), rel.as_posix())
        if other != rel.as_posix():
            raise MirrorError(f"wiki page {name!r} is both {other} and {rel.as_posix()}")
        names[rel.as_posix()] = name
    return names


def resolve(docs: Path, names: dict[str, str], rel: Path, target: str) -> str:
    """The wiki form of a relative link that stands on the page `rel`."""
    base, mark, fragment = target.partition("#")
    path = os.path.normpath(os.path.join(rel.parent.as_posix(), base))
    for key in (path, f"{path}.md"):
        if key in names:
            return names[key] + mark + fragment
    if base in names.values():
        return target
    if not path.startswith("..") and (docs / path).is_file():
        return path + mark + fragment
    raise MirrorError(f"broken link {target!r} in {rel.as_posix()}")


def _page(docs: Path, names: dict[str, str], rel: Path) -> str:
    def rewrite(match: re.Match[str]) -> str:
        target = match.group("target")
        if match.group("code") or target.startswith(EXTERNAL):
            return match.group(0)
        return f"]({resolve(docs, names, rel, target)})"

    return TOKEN.sub(rewrite, (docs / rel).read_text(encoding="utf-8"))


def mirror(docs: Path, wiki: Path) -> int:
    """Write every file of `docs` into the wiki checkout.

    @param docs the documentation folder
    @param wiki the folder of the wiki checkout
    @return the number of pages written
    """
    if not docs.is_dir():
        raise MirrorError(f"{docs} is not a folder")
    names = page_names(docs)
    for source in sorted(p for p in docs.rglob("*") if p.is_file()):
        rel = source.relative_to(docs)
        if source.suffix != ".md":
            (wiki / rel).parent.mkdir(parents=True, exist_ok=True)
            # @PersistentWrite: an image or data file of the docs keeps its place in the wiki
            shutil.copy2(source, wiki / rel)
            continue
        wiki.mkdir(parents=True, exist_ok=True)
        # @PersistentWrite: the wiki page under its flat name
        (wiki / f"{names[rel.as_posix()]}.md").write_text(_page(docs, names, rel), encoding="utf-8")
    return len(names)
