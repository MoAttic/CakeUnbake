"""The core owns no suffix list: every guardrail that asks what a file is asks the installed language plugins."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fakes import FakeEntry, Zig, install

from cakeunbake import language
from cakeunbake.dig.strings import classify
from cakeunbake.language import LanguagePlugin
from cakeunbake.phase1.model import Unit
from cakeunbake.plugin import PluginError


class Quill(LanguagePlugin):
    """A made up C dialect: nothing in the core can know its suffixes."""

    name = "quill"
    title = "Quill"
    suffixes: tuple[str, ...] = (".qc", ".qh")
    headers: tuple[str, ...] = (".qh",)
    dialect = "c"


class QuillPlus(LanguagePlugin):
    name = "quillpp"
    title = "Quill++"
    suffixes: tuple[str, ...] = (".qpp", ".qhh")
    headers: tuple[str, ...] = (".qhh",)
    dialect = "c++"


@pytest.fixture(autouse=True)
def quill_only(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    install(monkeypatch, languages=[FakeEntry("quill", Quill()), FakeEntry("quillpp", QuillPlus())])
    yield
    language.registry.cache_clear()


def test_the_c_family_is_whatever_the_plugins_say() -> None:
    assert language.c_family_suffixes() == (".qc", ".qh", ".qpp", ".qhh")
    assert language.suffixes() == language.c_family_suffixes()


def test_a_unit_stem_drops_only_an_owned_suffix() -> None:
    assert Unit("game/a.qc", "text", 0, 4, "c").stem == "game/a"
    assert Unit("game/a.c", "text", 0, 4, "c").stem == "game/a.c"


def test_a_source_string_is_one_an_installed_language_owns() -> None:
    assert classify("src/a.qc") == "source path"
    assert classify("assert: src/a.qc:12") == "assert path"
    assert classify("src/a.c") != "source path"


@pytest.mark.parametrize("dialect", ["", "zig"])
def test_a_language_with_no_known_dialect_fails_fast(monkeypatch: pytest.MonkeyPatch, dialect: str) -> None:
    class Lost(Zig):
        pass

    Lost.dialect = dialect
    install(monkeypatch, languages=[FakeEntry("zig", Lost())])
    with pytest.raises(PluginError, match="needs a dialect, one of c, c\\+\\+, asm, other"):
        language.registry()
