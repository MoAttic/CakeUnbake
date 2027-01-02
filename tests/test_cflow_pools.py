"""A call of an allocator is a new object only when the code shows that no other code can hold the same bytes."""

from __future__ import annotations

import pytest
from test_cflow import judge

HEAP = """
typedef struct Block { s32 tag; s32 size; s8 *self; } Block;
u8 g_heap[0x1000];
s32 g_at = 0;
s32 g_end = 0;
s32 g_left = 0;
s8 *g_top;
u8 *g_base;
s32 g_room;
void exit(s32 code) { while (1) ; }
void Mark(u8 *from, u8 *to) { while (from < to) { from[0] = 0; from += 8; } }
void Start(u8 *heap, s32 size) {
    g_base = heap;
    g_room = size;
    g_at = (s32)(heap + 0x100);
    g_end = (s32)(heap + size);
    g_left = g_end - g_at;
    g_top = (s8 *)g_end;
    Mark((u8 *)g_at, (u8 *)g_end);
}
void Restart(void) {
    u8 *from = g_base + 0x100;
    u8 *to = g_base + g_room;
    g_at = (s32)from;
    g_end = (s32)to;
    g_left = to - from;
    memset(from, 0, g_room - 0x100);
    g_top = (s8 *)g_end;
    Mark((u8 *)g_at, (u8 *)g_end);
}
void *Alloc(s32 size, s32 kind) {
    void *out;
    Block *block;
    switch (kind) {
    case 0: {
        s32 total = size + sizeof(Block);
        if (g_left < total) exit(1);
        block = (Block *)(g_top - total);
        block->tag = 7;
        out = block + 1;
        g_top = (s8 *)block;
        block->size = size;
        g_left -= sizeof(Block);
        g_left -= size;
        block->self = (s8 *)block;
        break;
    }
    case 1:
        if (g_left < size) exit(1);
        out = (void *)g_at;
        g_left -= size;
        g_at += size;
        break;
    default:
        out = 0;
    }
    return out;
}
void Align(s32 kind) {
    s32 d;
    switch (kind) {
    case 1:
        d = ((g_at + 63) & 0xffffffc0) - g_at;
        g_at += d;
        g_left -= d;
        break;
    }
}
void Free(void *ptr) {
    Block *block = (Block *)ptr - 1;
    if (block->tag != 7 || block->self != g_top) exit(1);
    g_top = block->self + (block->size + sizeof(Block));
    Mark((u8 *)block, (u8 *)ptr + block->size);
}
s32 Left(void) { return g_end - g_at; }
void Main(void) { Start(g_heap, 0x1000); Restart(); Align(1); Left(); Free(Alloc(16, 0)); }
"""
OWNER = """
Player *g_all;
void Fill(s32 n) { g_all = Alloc(n * sizeof(Player), 1); g_all[n].health = 1; }
"""
OTHER = "Ghost *g_ghosts;\nvoid Haunt(s32 n) { g_ghosts = Alloc(n * sizeof(Ghost), 1); g_ghosts[n].haunt = 1; }\n"
BUMP = """
u8 g_heap[0x1000];
u8 *g_pool = g_heap;
void *Alloc(s32 size, s32 kind) { void *out = g_pool; g_pool += size; return out; }
"""


def test_an_array_of_an_allocator_with_one_owner_is_cleared() -> None:
    assert judge(HEAP + OWNER) == ""
    assert judge(BUMP + OWNER) == ""


def test_a_pool_that_hands_its_bytes_back_or_an_unknown_kind_refuses() -> None:
    assert "an address of the pool of g_top" in judge(HEAP + OWNER.replace(", 1)", ", 0)"))
    unknown = OWNER.replace(", 1)", ", n)")
    assert "moves no cursor over the bytes" in judge(HEAP + unknown)


def test_another_struct_from_the_same_allocator_is_another_object() -> None:
    assert judge(HEAP + OWNER + OTHER) == ""
    assert judge(BUMP + OWNER + OTHER) == ""


def test_one_object_of_an_allocator_still_has_two_views() -> None:
    assert "the second view Ghost" in judge(BUMP + OWNER + "void Go(void) { ((Ghost *)g_all)->haunt = 1; }")
    assert "a byte cast" in judge(BUMP + OWNER + "void Go(void) { ((u8 *)g_all)[9] = 1; }")


@pytest.mark.parametrize(
    "body",
    [
        "{ return g_pool; }",
        "{ void *out = g_pool; if (size > 64) g_pool += size; return out; }",
        "{ void *out = g_pool; g_pool += size - 8; return out; }",
        "{ void *out = g_pool; g_pool += 8; return out; }",
        "{ void *out = g_pool; g_last = out; g_pool += size; return out; }",
        "{ void *out = g_pool; if (kind) return g_heap; g_pool += size; return out; }",
        "{ static u8 *at; void *out = at; at += size; return out; }",
        "{ void *out = g_pool + 8; g_pool += size; return out; }",
    ],
    ids=[
        "no move",
        "a move on one path",
        "a short move",
        "a fixed move",
        "kept",
        "the start",
        "static",
        "past the end",
    ],
)
def test_an_allocator_that_may_give_the_same_bytes_twice_refuses(body: str) -> None:
    heap = BUMP[: BUMP.index("{ void")] + body + "\nu8 *g_last;\n"
    assert "gives no new object" in judge(heap + OWNER + OTHER)


@pytest.mark.parametrize(
    "code",
    [
        "void Rewind(s32 n) { g_pool -= n; }",
        "void Skip(s32 n) { g_pool += n; }",
        "u8 *g_mark;\nvoid Save(void) { g_mark = g_pool; }\nvoid Load(void) { g_pool = g_mark; }",
        "void Peek(void) { g_pool[-20] = 1; }",
        "void Poke(void) { g_heap[20] = 1; }",
        "u8 *Look(void) { return g_pool; }",
        "void Send(void) { Hardware(g_pool); }",
        "void Wipe(s32 n) { memset(g_heap, 0, n); }",
        "u8 *g_twin = g_heap;\nvoid *Second(s32 size) { void *out = g_twin; g_twin += size; return out; }",
        "u8 *g_table[] = { g_heap };",
        "void Point(void) { u8 **at = &g_pool; *at = 0; }",
        "void Loop(s32 n) { while (n--) g_pool += 4; }",
    ],
    ids=[
        "back", "by a number not known", "mark", "read before the cursor", "the heap itself", "given away", "no source",
        "wiped while in use", "two cursors from one start", "table", "address", "loop",
    ],
)  # fmt: skip
def test_code_that_reaches_the_pool_of_an_allocator_refuses(code: str) -> None:
    assert "gives no new object" in judge(BUMP + OWNER + code)


def test_a_pool_that_starts_over_gives_its_bytes_again() -> None:
    code = "void Restart(void) { g_pool = g_heap; memset(g_heap, 0, 0x1000); }\n"
    assert judge(BUMP + OWNER + code) == ""
    early = "void Restart(void) { memset(g_heap, 0, 0x1000); g_pool = g_heap; }\n"
    assert "uses an address of the pool" in judge(BUMP + OWNER + early)


def test_a_pool_that_no_code_or_an_unknown_value_starts_refuses() -> None:
    lost = BUMP.replace(" = g_heap;", ";")
    assert "no code starts the pool" in judge(lost + OWNER)
    assert "is not known" in judge(lost + OWNER + "extern u8 *Ask(void);\nvoid Begin(void) { g_pool = Ask(); }")


def test_the_size_must_be_a_whole_number_of_the_struct() -> None:
    sized = BUMP + "Player *g_all;\nvoid Fill(s32 n) { g_all = Alloc(SIZE, 1); g_all->health = 1; }\n"
    assert judge(sized.replace("SIZE", "80")) == ""
    assert judge(sized.replace("SIZE", "sizeof(Player) * 4")) == ""
    for size in ("60", "n", "n * sizeof(Ghost)", "sizeof(Player) - 8"):
        assert "no whole number of Player" in judge(sized.replace("SIZE", size))
