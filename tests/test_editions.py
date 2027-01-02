"""A struct whose body differs by edition has a layout in each, and a range must hold in all of them."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import Tree
from test_cflow import judge, tree
from test_clean_exact import graded_tree
from test_unread_slot import HEADER_TEXT, SLOT, cleared, make, refused

from cakeunbake.guard.editions import Unproven
from cakeunbake.guard.layout import Layouts
from cakeunbake.guard.source import strip

__all__ = ["graded_tree"]
SETS = "    s32 health;\n"


def offsets(text: str) -> dict[str, dict[str, int]]:
    """Where each field of `Box` lies, by the names that a build defines."""
    found = Layouts([strip(text)], 4).editions("Box")
    return {"+".join(sorted(build)): {f.name: f.offset for f in shape.fields} for build, shape in found.items()}


def test_a_conditional_in_a_body_gives_one_layout_for_each_edition() -> None:
    text = "typedef struct Box {\n    u8 a;\n#ifndef EU\n    u32 b[2];\n#endif\n    u32 c;\n} Box;"
    assert offsets(text) == {"": {"a": 0, "b": 4, "c": 12}, "EU": {"a": 0, "c": 4}}


def test_an_array_length_and_a_whole_definition_may_hang_on_the_edition() -> None:
    length = "#if defined(EU)\n#define N 2\n#else\n#define N 4\n#endif\ntypedef struct Box { u8 a[N]; u8 b; } Box;"
    assert offsets(length) == {"": {"a": 0, "b": 4}, "EU": {"a": 0, "b": 2}}
    whole = "#ifdef EU\ntypedef struct Box { u8 b; } Box;\n#else\ntypedef struct Box { u32 a; u8 b; } Box;\n#endif"
    assert offsets(whole) == {"": {"a": 0, "b": 4}, "EU": {"b": 0}}


def test_a_struct_takes_the_editions_of_what_it_holds() -> None:
    inner = "typedef struct In {\n#ifdef EU\n    u32 x;\n#endif\n    u32 y;\n} In;\n"
    other = "typedef struct Far {\n#ifdef US\n u8 a;\n#endif\n} Far;"
    found = offsets(inner + "typedef struct Box { In in; u8 b; } Box;\n" + other)
    assert found == {"": {"in": 0, "b": 4}, "EU": {"in": 0, "b": 8}}


def test_an_edition_without_the_struct_is_left_out_and_a_header_guard_is_no_edition() -> None:
    body = "#ifdef US\nstruct Box { u8 a; };\n#elif defined(EU)\nstruct Box { u16 a; };\n#endif\n"
    text = f"#ifndef BOX_H\n#define BOX_H\n{body}#endif"
    assert sorted(offsets(text)) == ["EU", "EU+US", "US"]


@pytest.mark.parametrize(
    "text",
    [
        "struct Box {\n#if VERSION == 2\n    u8 a;\n#endif\n    u8 b;\n};",
        "struct Box {\n#pragma pack(1)\n    u8 a;\n    u32 b;\n};",
        "#ifdef EU\nstruct Box {\n    u8 a;\n#else\nstruct Box {\n    u16 a;\n#endif\n    u8 b;\n};",
        "struct Box {\n#ifdef EU\n    Mystery a;\n#endif\n    u8 b;\n};",
        "struct Box {\n" + "".join(f"#ifdef E{n}\n    u8 a{n};\n#endif\n" for n in range(6)) + "};",
    ],
    ids=["a value", "pragma", "a body cut in two", "an unknown type in one edition", "too many names"],
)
def test_a_body_that_is_not_certain_in_every_edition_refuses(text: str) -> None:
    with pytest.raises(Unproven):
        offsets(text)


END = "} Row;\nRow g_row;\n"
ROW = "typedef struct Row {\n    s32 size;\n#ifndef EU\n    u32 glow[2];\n#endif\n    s32 cost;\n    %s\n" + END
BOTH = ROW % "\n#ifdef EU\n    u8 unread8[4];\n#else\n    u8 unread10[4];\n#endif"
LOOK = "typedef struct Look { s32 a[2]; s32 %s; s32 c; s32 d; } Look;\nvoid Peek(void) { ((Look *)&g_row)->%s = 1; }\n"


def test_a_range_is_proven_in_each_edition_that_has_it() -> None:
    use = "void Run(void) { g_row.cost = 1; }\n"
    for name in ("unread8", "unread10"):
        assert judge(BOTH + use, "Row", name) == ""
    look = LOOK % ("haunt", "haunt")
    assert "the second view Look" in judge(BOTH + use + look, "Row", "unread8")
    assert judge(BOTH + use + look, "Row", "unread10") == ""


def test_a_range_reached_in_one_edition_alone_refuses() -> None:
    types = "typedef struct Row {\n    s32 size;\n    u8 unread4[4];\n} Row;\nRow g_row;\n"
    view = "typedef struct Look {\n#ifdef EU\n    s32 more;\n#endif\n    s32 haunt;\n} Look;\n"
    use = "void Peek(void) { g_row.size = 1; ((Look *)&g_row)->haunt = 1; }\n"
    assert "the second view Look" in judge(types + view + use, "Row", "unread4")
    assert judge(types + view.replace("    s32 more;\n", "") + use, "Row", "unread4") == ""


def test_an_index_past_an_array_of_one_edition_refuses() -> None:
    types = "#ifdef EU\n#define N 2\n#else\n#define N 3\n#endif\n"
    types += "typedef struct Row {\n    s32 cells[N];\n#ifdef EU\n    u8 unread8[4];\n#endif\n    s32 cost;\n" + END
    assert judge(types + "void Run(void) { g_row.cells[1] = 1; }", "Row") == ""
    assert "an index past Row.cells" in judge(types + "void Run(void) { g_row.cells[2] = 1; }", "Row")


def test_a_field_with_two_types_refuses() -> None:
    types = "typedef struct Row {\n#ifdef EU\n    Player *who;\n#else\n    u8 *who;\n#endif\n    u8 unread4[4];\n" + END
    assert "has two types in the editions" in judge(types + "void Run(void) { g_row.who = 0; }", "Row", "unread4")


def test_a_tag_that_is_also_a_variable_loses_no_code() -> None:
    first = "struct packet { s32 size; };\n"
    other = "struct packet { s32 size; s32 kind; };\n"
    use = '#include "game.h"\n#include "Other.h"\nstruct packet g_packet;\n'
    use += "s32 Size(struct packet *packet) { return packet->kind + sizeof(struct packet); }\n"
    use += "void Run(Player *p) { p->health = Size(&g_packet); }\n"
    use += "s32 Last(s32 a, struct packet *packet) { return Size(packet) + Last(a, packet); }\n"
    use += "s32 Next(struct packet *packet) { if (packet) { Size(packet); } packet->size = 1; return 0; }\n"
    use += "void Main(void) { Next(&g_packet); Run(&g_player); Last(1, &g_packet); }\n"
    assert tree({"include/First.h": first, "include/Other.h": other, "a.c": use}) == ""
    alias = other.replace("struct packet {", "typedef struct packet {").replace("};", "} packet;")
    assert tree({"include/First.h": first, "include/Other.h": alias, "a.c": use}) == ""


def edition(tree_root: Tree, before: str, after: str = "") -> Path:
    """The graded tree with lines of one edition before its range."""
    return make(tree_root, HEADER_TEXT.replace(SETS, SETS + before).replace(SLOT, SLOT + after))


def test_a_header_with_a_field_of_one_edition_is_cleared(graded_tree: Tree) -> None:
    cleared(edition(graded_tree, "", "\n#ifndef VERSION_EU\n    f32 glow;\n#endif"))


def test_a_range_that_moves_with_the_edition_needs_a_name_for_each(graded_tree: Tree) -> None:
    refused(edition(graded_tree, "#ifdef VERSION_EU\n    f32 glow;\n#endif\n"), "call it unreadC")


@pytest.mark.parametrize("kind", ["s32", "f32"])
def test_a_struct_defined_once_for_each_edition_is_cleared(graded_tree: Tree, kind: str) -> None:
    start, end = HEADER_TEXT.index("typedef struct Player"), HEADER_TEXT.index("} Player;") + len("} Player;")
    body = HEADER_TEXT[start:end]
    other = body.replace("    s32 score;\n", f"    {kind} score;\n    f32 glow;\n").replace(SLOT, "s32 more[4];")
    text = HEADER_TEXT.replace(body, f"#ifdef VERSION_EU\n{other}\n#else\n{body}\n#endif")
    if kind == "s32":
        cleared(make(graded_tree, text))
    else:
        refused(make(graded_tree, text), "has two types in the editions")
