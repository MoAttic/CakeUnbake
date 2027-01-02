"""A table that code finds in front of a header is an object of its own, and no view of the header."""

from __future__ import annotations

import pytest
from test_cflow import judge

TYPES = """
typedef struct Part { s32 kind; u8 unread4[4]; s32 cost; } Part;
typedef struct Model { s32 parts; s32 haunt; void *data; } Model;
typedef struct Flat { s32 words[3]; } Flat;
typedef struct File { Part parts[2]; Model model; } File;
typedef struct Loose { s32 words[6]; Model model; } Loose;
File g_file;
Model *g_model;
"""
LOAD = "void Load(void) { g_model = &g_file.model; g_model->haunt = 2; }\n"
FIND = (
    "void Find(Model *m) { Part *part = (Part *)m - m->parts; part[1].cost = 1; }\nvoid Go(void) { Find(g_model); }\n"
)


def refused(code: str, record: str = "Part", name: str = "unread4") -> str:
    return judge(TYPES + code, record, name)


@pytest.mark.parametrize(
    "code",
    [
        FIND,
        "void Go(void) { Model *m = g_model; s32 n = m->parts; Part *part = (Part *)m - n; part->cost = 1; }",
        "void Go(void) { const Part *part = (const Part *)g_model - g_model->parts + 1; g_model->haunt = part->cost; }",
        "void Go(void) { Part *p = (Part *)g_model - g_model->parts; while (p < (Part *)g_model) p++->cost = 1; }",
        "#define PARTS(m) ((Part *)(m) - (m)->parts)\nvoid Go(void) { PARTS(g_model)[1].cost = 1; }",
    ],
    ids=["parameter", "count in a local", "one part", "walk to the header", "macro"],
)
def test_a_table_in_front_of_its_header_is_no_second_view(code: str) -> None:
    assert refused(LOAD + code) == ""


def test_a_header_at_an_offset_of_loaded_bytes_has_a_table_too() -> None:
    load = "u8 g_bytes[64];\nu8 *g_data = g_bytes;\n"
    load += "void Load(void) { g_model = (Model *)(g_data + 24); g_model->haunt = 2; }\n"
    load += "void First(void) { g_file.model.haunt = 1; }\n"
    assert refused(load + FIND) == ""
    other = "void Look(void) { Flat *flat = (Flat *)g_data; flat->words[1] = 1; }\n"
    assert "lies inside Flat" in refused(load + FIND + other)


@pytest.mark.parametrize(
    ("code", "why"),
    [
        ("void Look(void) { ((Part *)g_model)->cost = 1; }", "is found in front of Part"),
        ("void Look(s32 n) { ((Part *)g_model - n)->cost = 1; }", "its count is no field of Model"),
        ("void Look(void) { s32 n = g_model->parts; n = -1; ((Part *)g_model - n)->cost = 1; }", "its count"),
        ("void Look(void) { s32 n = g_model->parts; n--; ((Part *)g_model - n)->cost = 1; }", "its count"),
        ("void Look(void) { ((Part *)g_model + g_model->parts)->cost = 1; }", "is found in front of Part"),
        ("void Look(void) { ((Flat *)g_model - g_model->parts)->words[1] = 1; }", "another table"),
        ("void Look(void) { ((u8 *)g_model)[-4] = 1; }", "the header steps"),
        ("void Look(s32 n) { g_model[n].haunt = 1; }", "the header steps"),
        ("void Look(void) { Hardware(g_model); }", "leaves the C code"),
        ("Model g_bare;\nvoid Look(void) { g_model = &g_bare; }", "what lies in front of"),
        ("Loose g_loose;\nvoid Look(void) { g_model = &g_loose.model; }", "holds no array of Part"),
    ],
    ids=[
        "plain cast", "count from elsewhere", "count set to a number", "count that moves", "forward", "two tables",
        "bytes in front", "header that steps", "no source", "nothing known in front", "another field in front",
    ],
)  # fmt: skip
def test_a_table_that_may_share_its_bytes_refuses(code: str, why: str) -> None:
    assert why in refused(LOAD + FIND + code)


def test_the_header_itself_stays_refused() -> None:
    types = "typedef struct Top { s32 parts; u8 unread4[4]; } Top;\nTop g_top;\n"
    use = "void Go(void) { Part *part = (Part *)&g_top - g_top.parts; part->cost = 1; }\n"
    assert "a table of Part is found in front of Top" in refused(types + use, "Top")


def test_a_range_in_front_of_a_header_in_one_struct_refuses() -> None:
    types = "typedef struct Pack { u8 unread0[8]; Part parts[2]; Model model; } Pack;\nPack g_pack;\n"
    use = "void Go(void) { Model *m = &g_pack.model; Part *part = (Part *)m - m->parts; part->cost = 1; }\n"
    assert "a table of Part in front of Pack.model may reach it" in refused(types + use, "Pack", "unread0")


def test_a_cast_that_is_only_compared_reads_nothing() -> None:
    assert judge("void Run(Player *p, void *end) { if ((u8 *)p < (u8 *)end) p->health = 1; }") == ""
    assert "a byte cast" in judge("void Run(Player *p) { u8 *at = (u8 *)p; if (at == 0) at[9] = 1; }")
