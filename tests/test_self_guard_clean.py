"""Each clean code rule of the self guard finds its violation, counts it, and passes clean code."""

from __future__ import annotations

import ast

import pytest
from guard_tree import CONFIG, limited, page, python, sources

from self_guard import duplicate, expressions, measures
from self_guard.finding import Finding
from self_guard.source import Function, Tree

CLEAN = '''
"""A module."""

RATE = 48


def double(value: int) -> int:
    """Twice the value."""
    if value > RATE:
        return 0
    return value * 2
'''


def function(text: str) -> Function:
    return python(text).functions[0]


def rules(findings: list[Finding]) -> list[tuple[str, int, int]]:
    return [(one.rule, one.line, one.amount) for one in findings]


@pytest.mark.parametrize("check", [measures.check, expressions.check, duplicate.check])
def test_clean_code_passes_every_rule(check: object) -> None:
    assert callable(check)
    assert check(sources(low=CLEAN), CONFIG) == []


@pytest.mark.parametrize(
    ("text", "rule", "amount"),
    [
        ("def f():\n    a = [\n        1,\n        1,\n        1,\n        1,\n    ]\n    return a\n", "lines", 2),
        ("def f():\n    a = 1\n    a = 1\n    a = 1\n    a = 1\n    return a\n", "statements", 1),
        ("def f(a, b, *c, d=1, **e): ...\n", "parameters", 3),
        ("def f(a):\n    with a:\n        with a:\n            with a: ...\n", "nesting", 1),
        ("def f(a):\n    return [x for x in a if x if a if a]\n", "cyclomatic", 2),
        (
            "def f(a):\n    for x in a:\n        if x:\n            a()\n        else:\n            x()\n",
            "cognitive",
            1,
        ),
    ],
)
def test_a_function_over_a_limit_counts_what_lies_over(text: str, rule: str, amount: int) -> None:
    name = f"clean.function-{rule}" if rule in ("lines", "statements") else f"clean.{rule}"
    assert (name, 1, amount) in rules(measures.check(sources(low=text), CONFIG))


def test_a_docstring_counts_for_no_line_and_no_statement() -> None:
    found = function('def f():\n    """One.\n\n    Two.\n    """\n    return 1\n')
    assert measures.lines_of(found) == 2
    assert measures.statements_of(found) == 1


def test_self_is_no_parameter() -> None:
    assert measures.parameters_of(function("def f(self, a, /, b, *, c): ...\n")) == 3


@pytest.mark.parametrize(
    ("body", "paths", "effort"),
    [
        ("return a and b and c", 3, 1),
        ("return a and b or c", 3, 2),
        ("return 1 if a else 2", 2, 1),
        ("if a: ...\n    elif b: ...\n    elif c: ...\n    else: ...", 4, 4),
        ("while a:\n        if b: ...", 3, 3),
        ("for x in a:\n        for y in b:\n            if y: ...", 4, 6),
        ("try: ...\n    except OSError: ...", 2, 1),
        ("match a:\n        case 1: ...\n        case _: ...", 2, 1),
        ("def g():\n        if a: ...\n    return g", 1, 0),
        ("if a: ...\n    else:\n        if b: ...\n        c()", 3, 4),
    ],
)
def test_the_two_complexities(body: str, paths: int, effort: int) -> None:
    found = function(f"def f(a, b, c):\n    {body}\n")
    assert (measures.cyclomatic(found), measures.cognitive(found)) == (paths, effort)


def test_an_elif_nests_no_deeper_than_its_if() -> None:
    assert measures.nesting(function("def f(a):\n    if a: ...\n    elif a: ...\n    elif a: ...\n")) == 1


def test_a_long_file_counts_the_lines_over_its_limit() -> None:
    tree = Tree(
        source=[python("x = 1\n" * 23)], tests=[python("x = 1\n" * 22, "tests/test_a.py")], docs=[page("a\n" * 21)]
    )
    assert [(one.path, one.rule, one.amount) for one in measures.check(tree, CONFIG)] == [
        ("core/low.py", "clean.file-lines", 3),
        ("tests/test_a.py", "clean.file-lines", 2),
        ("docs/Page.md", "clean.file-lines", 1),
    ]


@pytest.mark.parametrize(
    ("line", "bad"),
    [
        ("a and b and c", False),
        ("a and b and c and d", True),
        ("a or b or c or d", True),
        ("a and (b or c)", True),
        ("not (a and b) or c", True),
        ("a and call(b or c)", False),
        ("a and [x for x in b if x or c]", False),
    ],
)
def test_a_boolean_chain_is_short_and_never_mixed(line: str, bad: bool) -> None:
    found = expressions.boolean_findings(python(f"value = {line}\n"), CONFIG.limits)
    assert rules(found) == ([("clean.boolean-chain", 1, 1)] if bad else [])


def test_a_stacked_ternary_is_one_finding() -> None:
    text = "a = 1 if b else 2 if c else 0\nd = 1 if b else 2\ne = 1 if b else 2\n"
    assert rules(expressions.ternary_findings(python(text), CONFIG.limits)) == [("clean.ternary", 1, 1)]


def test_a_ternary_in_a_nested_statement_is_not_the_outer_one() -> None:
    text = "if (1 if b else 2):\n    a = 1 if b else 2\n"
    assert expressions.ternary_findings(python(text), CONFIG.limits) == []


def test_a_repeated_string_counts_each_copy_past_the_limit() -> None:
    text = 'a = ["name", "name"]\nb = ["name", "name"]\nc = ["abc", "abc", "abc"]\nd = ["both", "both"]\n'
    assert rules(expressions.literal_findings(python(text), CONFIG.limits)) == [("clean.repeated-literal", 1, 2)]


def test_docstrings_and_the_pieces_of_f_strings_do_not_repeat() -> None:
    text = '"""text"""\na = f"text{b}" + f"text{b}" + f"text{b}"\nc: Literal["text"] = "text"\nd = "text"\n'
    assert expressions.literal_findings(python(text), CONFIG.limits) == []


def test_a_number_inside_a_function_needs_a_name() -> None:
    text = "A = 7\n\n\ndef f(a=9):\n    return a[0] + 1 + 2 + 0.5 - 1 + True + 7 + 7.5\n"
    found = expressions.number_findings(python(text))
    assert rules(found) == [("clean.magic-number", 5, 1)] * 2
    assert {one.message.split()[0] for one in found} == {"7", "7.5"}


COPY = """
def one(rows):
    total = 0
    for row in rows:
        total += row.size
        row.close()
    return total
"""
RENAMED = """
def two(items):
    spare = 1
    print(spare)
    count = 5
    for item in items:
        count += item.size
        item.close()
    return count
"""


def test_a_copy_with_other_names_and_numbers_is_found_in_both_places() -> None:
    found = duplicate.check(sources(low=COPY, high=RENAMED), CONFIG)
    assert [(one.path, one.line, one.amount) for one in found] == [("core/high.py", 4, 4), ("core/low.py", 2, 4)]
    assert "repeat core/low.py:2" in found[0].message


@pytest.mark.parametrize(
    ("old", "new"), [("row.size", "row.width"), ("row.close()", "drop(row)"), ("total += row", "rows += row")]
)
def test_another_member_call_or_name_order_is_no_copy(old: str, new: str) -> None:
    assert duplicate.check(sources(low=COPY, high=COPY.replace(old, new)), limited(duplicate_tokens=16)) == []


def test_a_list_of_like_calls_is_no_copy() -> None:
    text = "def one(a):\n" + "    a.add(1)\n" * 12
    assert duplicate.check(sources(low=text), CONFIG) == []


def test_a_syntax_tree_is_read_once() -> None:
    file = python(CLEAN)
    assert file.tree is file.tree
    assert isinstance(file.nodes[0], ast.Module)
