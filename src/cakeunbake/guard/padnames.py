"""The names of struct fields: which ones admit a pad, and which ones only open with a pad word.

A pad passes for a field when it takes a name that says nothing about what it holds, such as `unused`, `m_Unread`,
`dummy4` or `padBeforeValue`. `hides_pad` reads the name by its words, so `reservedCount`, `unreadMessages`, `paddr`
and `joypad` are not pads by name. `opens_as_pad` picks the scalars among them that code has to read to be fields.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Member:
    """One declared field: its type with any stars, its name, whether it is an array, and where its name starts."""

    type: str
    name: str
    array: bool
    at: int
    union: bool = False


_UNREAD = re.compile(r"unread[0-9A-F]+(?:_[1-7])?")
_STEMS = ("padding", "pad", "gap", "unknown", "unk", "unused", "unread", "reserved", "dummy", "spacer", "filler")
_LAYOUT = frozenset({"padding", "pad", "gap", "dummy", "spacer", "filler"})
"""The stems that are also things: a controller pad, a list dummy or a widget spacer is a struct or points at one."""
_ANY_STEM = "|".join([*_STEMS, *(s.capitalize() for s in _STEMS), *(s.upper() for s in _STEMS)])
_PREFIX = r"_*(?:[a-z]_+(?:[a-z]{1,2}(?=[A-Z]))?)?"
_HIDDEN = re.compile(rf"{_PREFIX}(?P<stems>(?:(?:{_ANY_STEM})_*)+)(?P<rest>.*)", re.S)
_OFFSET = re.compile(r"(?:0[xX])?[0-9A-F]+|(?:0x)?[0-9a-f]*\d[0-9a-f]*|[a-f]{1,2}|[a-f][A-F]")
_WORDS = re.compile(r"0[xX][0-9A-Fa-f]+|\d[0-9A-Fa-f]*|[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_UNIT_WORDS = frozenset(
    {
        "byte",
        "half",
        "halfword",
        "short",
        "word",
        "long",
        "int",
        "float",
        "double",
        "vector",
        "pointer",
        "ptr",
        "field",
        "first",
        "second",
        "third",
        "fourth",
        "fifth",
        "prefix",
        "suffix",
        "tail",
        "trailer",
        "header",
    }
)
_BULK_WORDS = frozenset(
    {
        "bytes",
        "halfwords",
        "shorts",
        "words",
        "floats",
        "pointers",
        "fields",
        "elements",
        "data",
        "space",
        "area",
        "block",
    }
)
_PLACE_WORDS = frozenset({"before", "after", "between"})
_ALIGN_PAD = re.compile(
    rf"{_PREFIX}(?:\w*(?:[Aa]lign(?:ment)?|[Ss]tride)_?)(?:[Pp]ad(?:ding)?|[Ff]ill(?:er)?)(?:_?\d+)?"
)
_LAST_PAD = re.compile(
    r"\w*?(?:[a-z0-9](?:Padding|Filler|Spacer|Unused|Unread)|_(?:padding|filler|spacer|unused|unread))"
)
_ARITHMETIC = re.compile(
    r"n?v?[usfUSF](?:8|16|32|64|128)|u?int(?:\d+)?(?:_t)?|UINT\d*|INT\d*|char|short|long|float|double|signed|unsigned"
    r"|_?[Bb]ool|BOOL|byte|BYTE|word|WORD|DWORD|u?char|ushort|ulong|undefined\d*|u_(?:char|short|int|long)|size_t"
)
_BYTE = re.compile(r"[us]8|v[us]8|u?int8_t|char|u_char|uchar|byte|BYTE|undefined1?")
_QUALIFIER = frozenset({"const", "volatile", "mutable", "static", "register"})


def _type_words(kind: str) -> list[str]:
    return [w for w in re.findall(r"\w+", kind) if w not in _QUALIFIER]


def _holds_bits(kind: str) -> bool:
    """True for a number or a `void *`: a type that says nothing about what it holds."""
    words = _type_words(kind)
    if "*" in kind:
        return words == ["void"]
    return bool(words) and all(_ARITHMETIC.fullmatch(w) for w in words)


def holds_bytes(kind: str) -> bool:
    """True for one byte of a number, the element of a raw byte array."""
    words = [w for w in _type_words(kind) if w not in ("signed", "unsigned")]
    return "*" not in kind and len(words) == 1 and _BYTE.fullmatch(words[0]) is not None


def _is_offset(word: str) -> bool:
    return _OFFSET.fullmatch(word) is not None or re.fullmatch(r"[A-H]", word) is not None


def _split(name: str) -> tuple[str, str] | None:
    """The stems a name opens with and what follows them, or None when it opens with no stem."""
    found = _HIDDEN.fullmatch(name)
    return (found.group("stems"), found.group("rest")) if found else None


def _glued(stems: str, rest: str) -> bool:
    """True when the stem only starts a longer word, as in `paddr` or `PADDLE`."""
    if stems.endswith("_"):
        return False
    shouted = rest[:1].isupper() and stems.isupper()
    return rest[:1].islower() or shouted


def _says_nothing(stems: str, rest: str, array: bool) -> bool:
    """True when what follows the stem is only an offset, a unit of storage or a place beside another field."""
    if not rest or _OFFSET.fullmatch(rest):
        return True
    if _glued(stems, rest):
        return False
    words = [w if _is_offset(w) else w.lower() for w in _WORDS.findall(rest)]
    if words and words[0] in _PLACE_WORDS:
        return True
    allowed = _UNIT_WORDS | _BULK_WORDS if array else _UNIT_WORDS
    return all(w in allowed or _is_offset(w) for w in words)


def _named_as_pad(member: Member) -> bool:
    """True when the name starts with a stem and says nothing more. A stem that is also a thing needs a number."""
    split = _split(member.name)
    if split is None or not _says_nothing(*split, member.array):
        return False
    parts = {p.lower() for p in re.findall(_ANY_STEM, split[0])}
    return member.array or not parts <= _LAYOUT or _holds_bits(member.type)


def hides_pad(member: Member) -> bool:
    """True when the name of a field admits a pad.

    That is a stem such as `unused` or `pad`, in any case and behind any prefix, with nothing after it that says what
    the field holds. An array may also end in one (`slotPadding`). A struct written in place is judged by its own
    fields.
    """
    if "{" in member.type:
        return False
    if _ALIGN_PAD.fullmatch(member.name) and _holds_bits(member.type):
        return True
    ends_as_pad = member.array and holds_bytes(member.type) and _LAST_PAD.fullmatch(member.name) is not None
    return ends_as_pad or _named_as_pad(member)


def is_unread_name(name: str) -> bool:
    """True for the name of a range that no code reads: `unread` and its offset, as in `unread634`."""
    return _UNREAD.fullmatch(name) is not None


def opens_as_pad(member: Member) -> bool:
    """True for a scalar number or `void *` whose first word is a stem, such as `padValue` or `reservedState`.

    A pad renamed that way reads like a field, so only code that reads it shows that it is one.
    """
    split = _split(member.name)
    if member.array or split is None or not _holds_bits(member.type):
        return False
    return bool(split[1]) and not _glued(*split)
