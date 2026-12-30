"""The `/** ... */` docblock and its tags, as the lint and spec commands both read them.

`@authenticity <kind>: <plain reason>` says why a symbol behaves as it does in the original ROM. CakeUnbake checks
decomps only, so the kind is `original_bug`, `original_quirk` or `original_timing`: a port bug or a hardware
artifact is not in the ROM. Any other kind and an empty reason are refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from cakeunbake.guard.source import line_of

PARAM_TAG = re.compile(r"^@param(?:\[\s*(?:in|out|in\s*,\s*out)\s*\])?\s*(\w*)\s*(.*)$", re.S)
TAG = re.compile(r"^@(\w+)\b\s*(.*)$", re.S)
BLOCK = re.compile(r"/\*\*(?!/)(.*?)\*/", re.S)
OPENER = "/**"
AUTHENTICITY_RULE = "style.authenticity"
AUTHENTICITY_KINDS = ("original_bug", "original_quirk", "original_timing")
AUTHENTICITY_TAG = re.compile(r"^@authenticity\b\s*(.*)$", re.S)
AUTHENTICITY_LINE = re.compile(r"[\s*]*@authenticity\b")


class AuthenticityError(ValueError):
    """An `@authenticity` tag that a decomp refuses."""


def docblock(text: str, start: int) -> str | None:
    """The body of the `/** ... */` block that ends right before `start`, or None when another thing precedes."""
    before = text[:start].rstrip()
    if not before.endswith("*/"):
        return None
    open_at = before.rfind("/*")
    if open_at < 0 or not before.startswith(OPENER, open_at) or before.startswith("/**/", open_at):
        return None
    return before[open_at + len(OPENER) : -len("*/")]


def doc_parts(body: str) -> tuple[str, list[str]]:
    """The summary text and the list of tag texts (each starting with `@`) of a docblock body."""
    lines = [re.sub(r"^\s*\*+ ?", "", line).strip() for line in body.splitlines()]
    summary: list[str] = []
    tags: list[str] = []
    for line in lines:
        if line.startswith("@"):
            tags.append(line)
        elif tags:
            tags[-1] += " " + line
        else:
            summary.append(line)
    return "\n".join(summary).strip(), [t.strip() for t in tags]


def flat(text: str) -> str:
    """The text on one line, each run of white space as one space."""
    return re.sub(r"\s+", " ", text).strip()


def parse_authenticity(value: str) -> tuple[str, str]:
    """The kind and the plain reason of the text after `@authenticity`, written `<kind>: <plain reason>`."""
    kind, _, reason = value.partition(":")
    kind, reason = kind.strip(), flat(reason)
    if kind not in AUTHENTICITY_KINDS:
        named = f"kind {kind}" if kind else "an empty kind"
        raise AuthenticityError(f"@authenticity has {named}, a decomp takes only {', '.join(AUTHENTICITY_KINDS)}")
    if not reason:
        raise AuthenticityError(f"@authenticity {kind} has an empty reason, write `{kind}: <plain reason>`")
    return kind, reason


def authenticity_problems(text: str) -> list[tuple[int, str]]:
    """The line and the message of every refused `@authenticity` tag of every docblock of a file."""
    out: list[tuple[int, str]] = []
    for block in BLOCK.finditer(text):
        body = block.group(1)
        at = [i for i, line in enumerate(body.splitlines()) if AUTHENTICITY_LINE.match(line)]
        values = [m.group(1) for tag in doc_parts(body)[1] if (m := AUTHENTICITY_TAG.match(tag))]
        for offset, value in zip(at, values, strict=True):
            try:
                parse_authenticity(value)
            except AuthenticityError as error:
                out.append((line_of(text, block.start()) + offset, str(error)))
    return out


@dataclass
class Doc:
    """The tags of one docblock."""

    summary: str = ""
    params: list[tuple[str, str]] = field(default_factory=list)
    returns: str = ""
    notes: list[str] = field(default_factory=list)
    behaviors: list[str] = field(default_factory=list)
    invariants: list[str] = field(default_factory=list)
    authenticity: list[tuple[str, str]] = field(default_factory=list)
    bugs: list[str] = field(default_factory=list)
    hazards: list[str] = field(default_factory=list)
    blobs: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        """True when the docblock says nothing."""
        return not any(vars(self).values())

    @property
    def stamps(self) -> list[str]:
        """One rendered line per `@authenticity` tag."""
        return [f"Authenticity: `{kind}`: {reason}" for kind, reason in self.authenticity]

    @property
    def stamp_paragraphs(self) -> list[str]:
        """The stamps, each as its own Markdown paragraph."""
        return [line for stamp in self.stamps for line in (stamp, "")]


def parse_doc(body: str) -> Doc:
    """The tags of one docblock body."""
    summary, tags = doc_parts(body)
    doc = Doc(summary=flat(summary))
    for tag in tags:
        if m := PARAM_TAG.match(tag):
            doc.params.append((m.group(1), flat(m.group(2))))
            continue
        found = TAG.match(tag)
        if not found:
            continue
        name, text = found.group(1), flat(found.group(2))
        if name in ("return", "returns"):
            doc.returns = text
        elif name == "note":
            doc.notes.append(text)
        elif name == "authenticity":
            doc.authenticity.append(parse_authenticity(text))
        elif name in ("behavior", "invariant", "bug", "hazard", "blob"):
            getattr(doc, f"{name}s").append(text)
    return doc
