"""structure.stub-file: which C, C++ and header files are stubs."""

from __future__ import annotations

import pytest
from conftest import Tree
from test_guard import write

from cakeunbake.guard.lint import lint
from cakeunbake.guard.stubfile import stub_reason
from cakeunbake.project import load
from cakeunbake_n64 import plugin as n64



@pytest.mark.parametrize("header", [False, True])
def test_a_stub_file_has_fewer_than_two_lines_of_code(header: bool) -> None:
    assert "one line" in stub_reason("void F(void) { }\n", header)
    assert "one line" in stub_reason("/* big comment */\nint x;\n", header)
    assert "no code" in stub_reason('#pragma once\n#include "a.h"\n#ifdef X\n#endif\n', header)
    assert "no code" in stub_reason('extern "C" {\n}\n', header)
    assert "no code" in stub_reason("", header)
    assert "no code" in stub_reason("/* only a comment */\n// and another\n", header)
    assert "no code" in stub_reason('#include "a.h"\n#include <b.h>\n', header)
    assert stub_reason("void F(void) {\n}\n\nvoid G(void) {\n}\n", header) == ""
    assert stub_reason("typedef struct {\n    int x;\n} Vec;\n", header) == ""


@pytest.mark.parametrize(
    "text",
    [
        '#define SYNC() __asm__ volatile("sync")\n',
        "#ifndef A_H\n#define A_H\n#define TWICE(x) ((x) * 2)\n#endif\n",
        "  #  define TWICE(x) ((x) * 2)\n",
        "#define TWICE(x) \\\n    ((x) * 2)\n",
    ],
)
def test_a_header_with_a_function_like_macro_is_not_a_stub(text: str) -> None:
    assert stub_reason(text, True) == ""


@pytest.mark.parametrize(
    "text",
    [
        "#define A_H\n",
        "#define LIMIT (4)\n",
        "#define LIMIT/* gap */(4)\n",
        "// #define TWICE(x) ((x) * 2)\n",
        "/*\n#define TWICE(x) ((x) * 2)\n*/\n",
    ],
)
def test_a_header_without_a_function_like_macro_is_still_a_stub(text: str) -> None:
    assert "no code" in stub_reason(text, True)


def test_a_unit_with_only_a_function_like_macro_is_a_stub() -> None:
    assert "no code" in stub_reason("#define TWICE(x) ((x) * 2)\n", False)


def test_lint_rejects_stub_files_of_every_kind(n64_tree: Tree) -> None:
    root = n64_tree.root
    write(root, "src/game/one.c", "void One(void) { }\n", pad=False)
    write(root, "src/game/two.cpp", "int Two(void) { return 2; }\n", pad=False)
    write(root, "include/game/three.h", "void Three(void);\n", pad=False)
    write(root, "include/game/empty.h", "#pragma once\n", pad=False)
    write(root, "include/game/comment.h", "/* nothing yet */\n", pad=False)
    write(root, "include/game/only.h", '#include "three.h"\n', pad=False)
    write(root, "include/game/macro.h", "#define TWICE(x) ((x) * 2)\n", pad=False)
    write(root, "src/game/real.c", "void RealA(void) {\n}\n\nvoid RealB(void) {\n}\n")
    report = lint(load(root), n64)
    stubs = sorted(f.path for f in report.errors if f.rule == "structure.stub-file")
    assert stubs == [
        "include/game/comment.h",
        "include/game/empty.h",
        "include/game/only.h",
        "include/game/three.h",
        "src/game/one.c",
        "src/game/two.cpp",
    ]
