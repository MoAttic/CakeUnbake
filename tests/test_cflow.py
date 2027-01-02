"""The pointer flow finds every way that C code can reach a range of bytes without naming a field of it."""

from __future__ import annotations

import re

import pytest

from cakeunbake.guard.cflow.graph import Graph
from cakeunbake.guard.cflow.program import Program
from cakeunbake.guard.cflow.reach import Reach
from cakeunbake.guard.cflow.sources import Readings
from cakeunbake.guard.layout import Layouts, Unproven
from cakeunbake.guard.source import strip

TYPES = """
typedef struct Vec { f32 x, y, z; } Vec;
typedef struct Item { s32 count; s32 cost; } Item;
typedef struct Player {
    f32 speed;
    s32 health;
    u8 unread8[8];
    Vec at;
    u8 name[4];
    struct Player *next;
    void (*think)(void *, s32);
} Player;
typedef struct Ghost { s32 a[2]; s32 haunt; s32 b; } Ghost;
typedef struct Head { s32 first; s32 second; } Head;
typedef struct Team { s32 size; Player members[2]; } Team;
typedef struct Slot { s32 kind; void *data; } Slot;
typedef union Any { void *raw; Player *player; Ghost *ghost; } Any;
extern Player g_player;
extern Slot g_slot;
extern void *g_current;
extern void Hardware(void *bytes);
extern void *memcpy(void *, const void *, u32);
extern void bzero(void *, u32);
"""
BYTES = "void Clear(void *raw) {\n    s32 i;\n    for (i = 0; i < 8; i++) ((u8 *)raw)[i] = 0;\n}\n"


DEFINED = re.compile(r"^(?:static |__attribute__\(\(.*?\)\) )*\w+ \**(\w+)\(([^()]*)\) \{", re.M)


def called(code: str) -> str:
    """A caller for each function that has none but `Lost`, so that it is known what each parameter holds."""
    out: list[str] = []
    calls = ["g_player.speed = 0;", "g_player.next = &g_player;", "g_current = &g_player;"]
    for name, params in DEFINED.findall(code):
        given = []
        for one in params.split(",") if params not in ("", "void") else []:
            kind = one.split("*")[0].split()[-1]
            if "*" not in one or kind in ("u8", "s32", "f32", "u32"):
                given.append("0")
            elif kind in ("void", "Player"):
                given.append("&g_player")
            else:
                given.append(f"&g_for{kind}")
                out.append(f"{kind} g_for{kind};")
        if name != "Lost" and len(re.findall(rf"\b{name}\b", code)) == 1:
            calls.append(f"{name}({', '.join(given)});")
    return "\n" + "\n".join(dict.fromkeys(out)) + "\nvoid Callers(void) { " + " ".join(calls) + " }\n"


def judge(code: str, record: str = "Player", name: str = "unread8", assembly: str = "") -> str:
    """Why the range is refused, or an empty string."""
    text = strip(TYPES + code + called(code))
    layouts = Layouts([text], 4)
    program = Program([("game.c", text, text)], [("low.s", assembly)] if assembly else [], lambda _: "not judged")
    slot = next(f for f in layouts.shape(record).fields if f.name == name)
    named = {w for w in ("count", "cost", "haunt", "first", "second", "health", "name", "at", "x") if w in code}
    try:
        Reach(program, layouts, named.__contains__, lambda _: "").refuse(record, slot)
    except Unproven as why:
        return str(why)
    return ""


@pytest.mark.parametrize(
    "code",
    [
        "void Run(Player *p) { p->health = 1; p->next->at.x = 2.0f; }",
        "void Run(void *p) { ((Player *)p)->health = 1; }\nvoid Go(void) { Run(&g_player); }",
        "void Run(Player *p, s32 n) { p[n].health = 1; p++; p->health--; }",
        "void Run(Player *p) { p->name[3] = 1; p->at.x = p->name[0]; }",
        "void Run(Player *a, Player *b) { *a = *b; memcpy(a, b, sizeof(Player)); bzero(a, sizeof(*a)); }",
        "void Run(Player *p) { p->think(p, 1); }\nvoid Think(void *p, s32 n) { ((Player *)p)->health = n; }",
        "void Run(Player *p) { ((Head *)p)->second = 1; }",
        "void Bump(s32 *n) { *n += 1; }\nvoid Run(Player *p) { Bump(&p->health); }",
        "void Run(Player *p) { if (p == (Player *)g_current || !p) return; switch (p->health) { case 1: break; } }",
        "s32 Sum(Vec *v) { return v->x; }\nvoid Run(Player *p) { Sum(&p->at); }",
        "#define SELF(p) ((Player *)(p))\nvoid Run(void *p) { SELF(p)->health = 1; }",
        "void Run(u8 *bytes) { bytes[9] = 1; *(s32 *)(bytes + 8) = 1; }",
        "Player g_pair[2] = { { 1.0f, 2, { 0 }, { 0 } }, { 1.0f, 3 } };\nvoid Run(void) { g_pair[1].health = 1; }",
    ],
    ids=[
        "fields", "void parameter", "whole elements", "index in bounds", "whole copies", "callback", "short view",
        "field pointer", "compare", "inner struct", "macro", "unrelated bytes", "values",
    ],
)  # fmt: skip
def test_code_that_stays_on_the_fields_is_cleared(code: str) -> None:
    assert judge(code) == ""


@pytest.mark.parametrize(
    ("code", "why"),
    [
        ("void Run(Player *p) { ((u8 *)p)[9] = 1; }", "a byte cast of Player"),
        ("s32 Run(Player *p) { return *((s32 *)p + 2); }", "a byte cast of Player"),
        ("s32 Run(Player *p) { u32 *words = (u32 *)p; return words[2]; }", "a byte cast of Player"),
        (BYTES + "void Run(Player *p) { Clear(p); }", "a byte cast of Player"),
        ("void Walk(s32 p) { *(f32 *)(p + 8) = 0; }\nvoid Run(void *p) { ((Player *)p)->health = 1; Walk((s32)p); }",
         "arithmetic on a pointer to Player"),
        ("s32 Run(Player *p) { return *(s32 *)((u32)p + 8); }", "arithmetic on a pointer to Player"),
        ("void Run(Player *p) { g_current = p; }\nvoid Go(void) { ((u8 *)g_current)[8] = 1; }", "a byte cast"),
        ("void Run(Player *p) { g_slot.data = p; }\nvoid Go(Slot *s) { ((u8 *)s->data)[8] = 1; }", "a byte cast"),
        ("#ifdef A\nvoid Run(Player *p) { p->health = 1; }\n#else\nvoid Go(Player *p) { ((u8 *)p)[8] = 1; }\n#endif",
         "a byte cast of Player"),
        ("void Run(Player *p) {\n#ifdef A\n    p->health = 1;\n#else\n    ((u8 *)p)[8] = 1;\n#endif\n}", "a byte cast"),
        ("#define RAW(p) ((u8 *)(p))\nvoid Run(Player *p) { RAW(p)[8] = 1; }", "a byte cast of Player"),
        ("void *g_table[] = { &g_player };\nvoid Run(void) { *(s32 *)g_table[0] = 1; }", "a byte cast of Player"),
        ("void Run(Player *p) { p->think(p, 1); }\nvoid Think(void *p, s32 n) { ((u8 *)p)[n] = 1; }", "a byte cast"),
        ("void Run(Player *p) { memcpy(g_current, p, 12); }", "leaves the C code"),
        ("void Run(Player *p) { Hardware(p); }", "Hardware has no C source here"),
        ('void Run(Player *p) { asm("nop" : : "r"(p)); }', "leaves the C code: assembly"),
    ],
    ids=[
        "byte index", "word step", "word pointer", "bytes in a callee", "number walk", "number cast", "global",
        "field", "other branch", "branch in a body", "macro", "table", "callback", "part copy", "no source", "asm",
    ],
)  # fmt: skip
def test_a_byte_view_or_a_walk_refuses(code: str, why: str) -> None:
    assert why in judge(code)


@pytest.mark.parametrize(
    "code",
    [
        "void Run(Player *p) { ((Ghost *)p)->haunt = 1; }",
        "void Run(Ghost *g) { g->haunt = 1; ((Player *)g)->health = 1; }",
        "void Haunt(void *g) { ((Ghost *)g)->haunt = 1; }\nvoid Run(Player *p) { Haunt(p); }",
        "void Run(void *p) { ((Player *)p)->health = 1; ((Ghost *)p)->haunt = 1; }",
        "void Run(Player *p) { Any any; any.player = p; any.ghost->haunt = 1; }",
        "Ghost *Find(void) { return (Ghost *)g_current; }\nvoid Run(Player *p) { g_current = p; Find()->haunt = 1; }",
        "void Run(void) { Ghost *g = (Ghost *)((u8 *)g_current + 4); g_current = g; "
        "((Player *)g_current)->health = g->haunt; }",
    ],
    ids=["cast", "from the other struct", "callee", "one pointer", "union", "global", "at an offset"],
)
def test_a_second_view_with_a_field_there_refuses(code: str) -> None:
    assert judge(code)


def test_a_second_view_that_steps_refuses() -> None:
    assert "steps over Player" in judge("void Run(Player *p, s32 n) { ((Head *)p)[n].first = 1; }")


@pytest.mark.parametrize(
    "code",
    [
        "void Run(Player *p) { (&p->health)[1] = 3; }",
        "void Fill(s32 *n, s32 i) { n[i] = 0; }\nvoid Run(Player *p) { Fill(&p->health, 1); }",
        "void Run(Player *p) { s32 *n = &p->health; n++; *n = 1; }",
        "void Run(Player *p) { p->name[-14] = 1; }",
        "void Run(Player *p) { Hardware(&p->health); }",
        "void Run(Player *p) { ((Ghost *)&p->speed)->haunt = 1; }",
        "void Run(Player *p) { *(s32 *)((u8 *)&p->speed + 8) = 1; }",
    ],
    ids=["index", "callee index", "step", "backwards", "no source", "wide view", "bytes"],
)
def test_a_step_out_of_a_field_refuses(code: str) -> None:
    assert judge(code)


def test_an_array_before_the_range_needs_every_index_in_bounds() -> None:
    types = "typedef struct Row { s32 cells[2]; u8 unread8[4]; s32 last; } Row;\n"
    assert judge(types + "void Run(Row *r) { r->cells[0] = r->cells[1]; }", "Row") == ""
    for index in ("n", "2", "n - 1"):
        assert "an index past Row.cells" in judge(
            types + f"void Run(Row *r, s32 n) {{ r->cells[{index}] = 1; }}", "Row"
        )


def test_a_struct_that_holds_the_struct_is_checked_too() -> None:
    assert judge("void Run(Team *t, s32 n) { t->members[n].health = t->size; }") == ""
    assert "a byte cast of Team" in judge("void Run(Team *t) { ((u8 *)t)[20] = 1; }")


def test_a_pointer_kept_in_a_struct_with_two_views_is_followed() -> None:
    types = "typedef struct Keep { s32 n; Player *who; } Keep;\ntypedef struct Look { s32 n; u8 *raw; } Look;\n"
    use = "void Run(Keep *k, Player *p) { k->who = p; ((Look *)k)->n = 1; }\n"
    assert judge(types + use) == ""
    assert "a byte cast of Player" in judge(types + use + "void Go(Look *l) { l->raw[9] = 1; }")


def test_a_field_of_a_struct_written_in_place_is_followed() -> None:
    types = "typedef struct Row { struct { s32 n; s32 cells[2]; } in; u8 unreadC[4]; } Row;\n"
    assert judge(types + "void Run(Row *r) { r->in.cells[1] = 1; }", "Row", "unreadC") == ""
    assert "an index past" in judge(types + "void Run(Row *r, s32 n) { r->in.cells[n] = 1; }", "Row", "unreadC")


def test_code_that_cannot_be_followed_refuses() -> None:
    assert "cannot be followed" in judge("void Run(Player *p) { p->health = = 1; }")
    assert judge("void Run(void) { }", assembly="lw $v0, 8($a0) # next health") == ""
    assert "low.s is assembly" in judge("void Run(void) { }", assembly="la $a0, g_current")
    assert "Low has no C source" in judge(
        "extern void Low(Player *p);\nvoid Run(Player *p) { Low(p); }", assembly="Low:"
    )
    assert judge("void Run(void) { g_player.health = 1; }", assembly="la $a0, g_player")


def test_every_branch_is_read_the_way_a_build_takes_it() -> None:
    code = "a\n#if defined(X)\nb\n#ifdef Y\nc\n#else\nd\n#endif\n#elif Z > 0\ne\n#endif\nf\n"
    texts = [one.text for one in Readings(code, {})]
    assert {"abdf", "aef", "abcf"} <= {"".join(text.split()) for text in texts}
    assert all(text.count("\n") == code.count("\n") for text in texts)


def test_a_way_no_build_takes_loses_nothing() -> None:
    body = "#if defined(US)\n    if (p->health) {\n#elif defined(EU)\n    if (!p->health) {\n#endif\n"
    body += "    p->health = 1; }\n"
    macros = (
        "#if defined(US)\n#define SET(p) p->health = 2\n#elif defined(EU)\n#define SET(p) ((u8 *)p)[8] = 2\n#endif\n"
    )
    assert judge("void Run(Player *p) {\n" + body + "}\n") == ""
    assert "a byte cast" in judge(macros + "void Run(Player *p) { SET(p); }")


def tree(files: dict[str, str]) -> str:
    """Why the range of `Player` is refused in a tree of these files."""
    use = '#include "game.h"\nvoid Callers(void) { g_player.speed = 0; g_player.next = &g_player; }\n'
    every = {"include/game.h": TYPES, "callers.c": use, **files}
    texts = [(path, text, strip(text)) for path, text in every.items()]
    program = Program(texts, [], lambda _: "not judged", ["include"])
    layouts = Layouts([one.code for one in program.sources.files], 4)
    slot = next(f for f in layouts.shape("Player").fields if f.name == "unread8")
    try:
        Reach(program, layouts, {"health", "haunt", "level", "wins"}.__contains__, lambda _: "").refuse("Player", slot)
    except Unproven as why:
        return str(why)
    return ""


def test_one_global_with_two_types_is_two_views() -> None:
    main = '#include "game.h"\nPlayer *g_now;\nvoid Run(void) { g_now = &g_player; g_now->health = 1; }\n'
    ghost = '#include "game.h"\nextern Ghost *g_now;\nvoid Go(void) { g_now->haunt = 1; }\n'
    number = '#include "game.h"\nextern s32 *g_now;\nvoid Go(void) { g_now[2] = 1; }\n'
    assert tree({"a.c": main}) == ""
    assert "the second view Ghost" in tree({"a.c": main, "b.c": ghost})
    assert "a byte cast of Player" in tree({"a.c": main, "b.c": number})


def test_a_value_is_no_second_definition_and_a_field_may_share_a_type_name() -> None:
    first = "struct Packet { s32 size; };\n"
    other = "struct Packet { s32 size; s32 kind; };\nstruct Pool { struct Packet *Packet; s32 level; };\n"
    use = '#include "game.h"\n#include "Other.h"\nstruct Packet g_packet = { 1, 2 };\n'
    use += "void Run(struct Pool *l, Player *p) { l->Packet->kind = 1; g_packet.kind = 2; p->health = 1; }\n"
    use += "void Main(void) { Run(0, &g_player); }\n"
    assert tree({"include/First.h": first, "include/Other.h": other, "a.c": use}) == ""


def test_a_name_means_what_the_file_includes() -> None:
    low = "typedef struct Score { s32 level; } Score;\n#define at $1\n"
    high = "typedef struct Score { s32 wins; s32 level; } Score;\n"
    use = '#include "game.h"\n#include "{0}.h"\nvoid {0}(Score *s, Player *p) {{ s->{1} = 1; p->at.x = 0; }}\n'
    use += "void Main{0}(void) {{ {0}(0, &g_player); }}\n"
    files = {"include/High.h": high, "a.c": use.format("High", "wins")}
    assert tree(files) == ""
    assert tree(files | {"include/Low.h": low, "b.c": use.format("Low", "level").replace("p->at.x = 0;", "")}) == ""


def test_masks_join_what_each_value_flows_to() -> None:
    graph = Graph()
    nodes = [graph.node(name) for name in "abcdef"]
    for source, target in ("ab", "bc", "ca", "cd", "ed"):
        graph.flow(nodes["abcdef".index(source)], nodes["abcdef".index(target)])
    own = {nodes[0]: 1, nodes[3]: 2, nodes[4]: 4}
    assert graph.masks(own) == {1 | 2, 2, 2 | 4, 0}


def test_an_array_of_numbers_that_holds_addresses_is_no_view_of_them() -> None:
    code = "s32 g_script[3] = { (s32)&g_player, 0, 0 };\nvoid Run(void) { ((Player *)g_script[0])->health = 1; }\n"
    assert judge(code) == ""
    assert "a byte cast of Player" in judge(code + "void Go(void) { *(s32 *)g_script[0] = 1; }")
    table = "Player *g_table[2] = { &g_player, 0 };\n"
    assert judge(table + "void Run(s32 n) { g_table[n]->health = 1; }") == ""
    assert "the second view Ghost" in judge(table + "void Run(s32 n) { ((Ghost *)g_table[n])->haunt = 1; }")


def test_a_float_beside_a_pointer_in_another_view_carries_nothing() -> None:
    types = "typedef struct Pair { Player *who; s32 n; } Pair;\ntypedef struct Flat { f32 x; s32 n; } Flat;\n"
    types += "typedef struct Loose { s32 x; s32 n; } Loose;\n"
    use = "void Run({0} *f, Pair *l) {{ l->who->health = 1; ((Pair *)f)->n = 1; }}\n"
    use += "void Go({0} *f) {{ s32 y = f->x + 1; }}\nvoid Set(Pair *l) {{ l->who = &g_player; }}"
    assert judge(types + use.format("Flat")) == ""
    assert "arithmetic on a pointer to Player" in judge(types + use.format("Loose"))


def test_what_an_outside_function_gets_shares_nothing_with_its_other_arguments() -> None:
    code = "Player *g_list[2];\ns32 g_count[2];\n"
    code += "void Run(void) { g_list[1] = &g_player; g_list[0]->health = 1; g_count[0]++; Hardware(g_count); }\n"
    assert judge(code) == ""
    assert "leaves the C code" in judge(code + "void Go(void) { Hardware(g_list); }")


def test_an_object_that_no_code_names_or_an_address_that_is_a_number_refuses() -> None:
    assert "no code names the object g_lost" in judge("Player g_lost = { 1.0f, 2 };")
    held = "struct { s32 kind; Player who; } g_wrapped = { 1 };\nvoid Run(void) { g_wrapped.who.health = 1; }"
    assert judge(held)
    assert "the fixed address 0x80100000" in judge("void Run(void) { ((Player *)0x80100000)->health = 1; }")
    assert judge("void Run(Player *p) { p->next = (Player *)0; p->next = 0; }") == ""


def test_a_pointer_that_no_code_sets_refuses() -> None:
    code = "extern void *g_lights;\nvoid Run(void) { Player *p = g_lights; p->health = 1; }\n"
    assert "no code gives global g_lights a value" in judge(code)
    assert judge(code + "void Set(void) { g_lights = &g_player; }") == ""


def test_a_pointer_to_one_field_that_steps_by_a_number_not_known_refuses() -> None:
    code = "void Run(Player *p, s32 n) { f32 *x = &p->next->at.z; x[n] = 0; p->next = &g_player; }"
    assert "an index past" in judge(code)


def test_a_refusal_names_the_cast_of_the_struct_before_a_shared_place() -> None:
    shared = "void *g_any;\nvoid Put(void) { g_any = &g_player; ((Player *)g_any)->health = 1; }\n"
    other = "Item g_item = { 0 };\nvoid Add(void) { g_any = &g_item; g_item.cost = ((s32)g_any + 4); }\n"
    why = judge(
        "void *g_any;\nItem g_item;\nvoid Get(void) { Player *p = g_any; p->health = 1; }\n"
        "void Add(void) { g_any = &g_item; g_item.cost = (s32)g_any + 4; }"
    )
    assert "through a place that other objects share" in why
    own = judge(shared + other + "void Cast(Player *p) { ((u8 *)p)[8] = 1; }")
    assert "other objects share" not in own


def test_other_shapes_of_c_are_followed() -> None:
    byte = "void Run(Player *p) { u32 byte; byte = 1; p->health = (byte << 8) | byte; }\n"
    assert judge(byte) == ""
    section = '__attribute__((section(".text.hot"))) void Run(Player *p) {\n    '
    assert judge(section + "p->health = 1;\n}\n") == ""
    assert "a byte cast" in judge(section + "((u8 *)p)[8] = 1;\n}\n")
    versions = "#if defined(EU)\nextern f32 g_table;\n#else\nextern Item g_table[];\n#endif\n"
    assert judge(versions + "void Run(Player *p) { p->health = g_table[1].cost; }\n") == ""


def test_a_pointer_that_only_holds_named_functions_calls_no_other() -> None:
    code = "typedef void (*Step)(void *);\nvoid Walk(void *p) { ((Player *)p)->health = 1; }\n"
    code += "void Lost(void *p) { ((u8 *)p)[9] = 1; }\nstatic Step s_step = Walk;\nvoid Run(Player *p) { s_step(p); }\n"
    assert judge(code) == ""
    assert "a byte cast" in judge(code + "extern s32 g_address;\nvoid Set(void) { s_step = (Step)g_address; }")
