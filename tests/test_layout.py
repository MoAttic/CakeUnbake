"""A field sits where the MIPS compiler puts it, bitfields included, and a layout that is not certain is refused."""

from __future__ import annotations

import pytest

from cakeunbake.guard.editions import Unproven
from cakeunbake.guard.layout import Layouts, Shape
from cakeunbake.guard.source import strip


def shape(text: str, long_bytes: int = 4) -> Shape:
    return Layouts([strip(text)], long_bytes).shape("Box")


def test_layout_follows_the_mips_rules() -> None:
    box = shape("""
    #define COUNT 3
    typedef unsigned char Byte;
    typedef struct Vec { f32 x, y, z; } Vec;
    typedef struct Box {
        u8 flag;
        Vec at[COUNT - 1];
        u16 half;
        Byte tail[3];
        double wide;
        struct { s16 a; void (*done)(void); } inner;
        union { u8 raw[6]; u32 word; };
        char *name, last;
    } Box;
    """)
    assert [(f.name, f.offset, f.size) for f in box.fields] == [
        ("flag", 0, 1),
        ("at", 4, 24),
        ("half", 28, 2),
        ("tail", 30, 3),
        ("wide", 40, 8),
        ("inner", 48, 8),
        ("raw", 56, 6),
        ("word", 56, 4),
        ("name", 64, 4),
        ("last", 68, 1),
    ]
    assert (box.size, box.align) == (72, 8)
    at = box.fields[1]
    assert (at.stride, at.kind, [p.offset for p in at.parts]) == (12, "Vec", [0, 4, 8])


def test_a_long_takes_the_bytes_of_its_console() -> None:
    text = "typedef struct Box { u8 a; long b; } Box;"
    assert (shape(text).size, shape(text, 8).size) == (8, 16)


@pytest.mark.parametrize(
    ("fields", "expected", "size"),
    [
        ("u32 a : 3; u32 b : 29; s32 c;", [("a", 0, 1, 0), ("b", 0, 4, 3), ("c", 4, 4, None)], 8),
        ("u32 a : 30; u32 b : 4;", [("a", 0, 4, 0), ("b", 4, 1, 0)], 8),
        ("u8 a; u32 b : 8; u8 c;", [("a", 0, 1, None), ("b", 1, 1, 0), ("c", 2, 1, None)], 4),
        ("u32 a : 4; u32 : 4; u32 b : 8;", [("a", 0, 1, 0), ("b", 1, 1, 0)], 4),
        ("u32 a : 4; unsigned int : 0; u32 b : 4;", [("a", 0, 1, 0), ("b", 4, 1, 0)], 8),
        ("u32 a : 4, b : 12;", [("a", 0, 1, 0), ("b", 0, 2, 4)], 4),
        ("u16 a : 9; u16 b : 9;", [("a", 0, 2, 0), ("b", 2, 2, 0)], 4),
    ],
)
def test_bitfields_pack_into_units_of_their_type(
    fields: str, expected: list[tuple[str, int, int, int | None]], size: int
) -> None:
    box = shape(f"typedef struct Box {{ {fields} }} Box;")
    assert [(f.name, f.offset, f.size, f.bit) for f in box.fields] == expected
    assert box.size == size


def test_an_alignment_moves_a_field_and_widens_a_type() -> None:
    box = shape("typedef struct Box { u8 a; u8 b __attribute__((aligned(8))); int (*rows)[4]; } Box;")
    assert [(f.name, f.offset, f.size) for f in box.fields] == [("a", 0, 1), ("b", 8, 1), ("rows", 12, 4)]
    assert (box.size, box.align) == (16, 8)
    assert shape("struct Box { u32 a; } __attribute__((aligned(16)));").size == 16


@pytest.mark.parametrize(
    "text",
    [
        "typedef struct Box { u8 a[sizeof(int)]; } Box;",
        "typedef struct Box { u8 a __attribute__((mode(SI))); } Box;",
        "struct Box { u8 a; u32 b; } __attribute__((packed));",
        "typedef struct Box {\n#if VERSION\n    u8 a;\n#endif\n} Box;",
        "typedef struct Box { u8 a; } Box;\ntypedef struct Box { u16 a; } Box;",
        "typedef struct Box { u32 a : WIDTH; } Box;",
    ],
)
def test_layout_refuses_what_it_cannot_read(text: str) -> None:
    with pytest.raises(Unproven):
        shape(text)
