"""The `cakeunbake` commands over the tracked tree of a repository: hygiene, the commit hook and the wiki mirror."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cakeunbake import wiki_mirror
from cakeunbake.guard import hygiene, umbrella


def _tree(args: argparse.Namespace) -> Path:
    return Path(args.project).resolve() if args.project else Path.cwd()


def _hygiene(args: argparse.Namespace) -> int:
    findings = umbrella.tree_findings(_tree(args))
    for finding in findings:
        print(finding.text())
    print(f"hygiene: {len(findings)} findings")
    return 1 if findings else 0


def _commit_msg(args: argparse.Namespace) -> int:
    message = Path(args.message).read_text(encoding="utf-8", errors="replace")
    findings = hygiene.hook_findings(_tree(args), message)
    for finding in findings:
        print(f"commit-msg: {finding.text()}", file=sys.stderr)
    return 1 if findings else 0


def _wiki_mirror(args: argparse.Namespace) -> int:
    try:
        pages = wiki_mirror.mirror(Path(args.docs), Path(args.wiki))
    except wiki_mirror.MirrorError as error:
        print(f"cakeunbake: {error}", file=sys.stderr)
        return 1
    print(f"wiki-mirror: {pages} pages")
    return 0


def add_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add `hygiene`, `commit-msg` and `wiki-mirror` to the `cakeunbake` command."""
    tree = sub.add_parser("hygiene", help="the tracked files and commits of a decomp, with no dump and no build")
    tree.set_defaults(run=_hygiene)

    hook = sub.add_parser("commit-msg", help="the commit-msg hook: refuse a message that breaks a commit rule")
    hook.add_argument("message", help="the message file git hands to the hook")
    hook.set_defaults(run=_commit_msg)

    wiki = sub.add_parser("wiki-mirror", help="write docs/ into a GitHub Wiki checkout under flat page names")
    wiki.add_argument("docs", help="the documentation folder")
    wiki.add_argument("wiki", help="the folder of the wiki checkout")
    wiki.set_defaults(run=_wiki_mirror)
