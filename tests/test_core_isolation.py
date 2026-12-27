"""The core names no concrete plugin, and it imports and runs with none of them."""

from __future__ import annotations

import importlib
import pkgutil
import re
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1] / "src" / "cakeunbake"
CONCRETE = ("cakeunbake_n64", "cakeunbake_ps2", "cakeunbake_c", "cakeunbake_cpp", "cakeunbake_asm")
NAMED = re.compile(r"\b(?:" + "|".join(CONCRETE) + r")\b|cakeunbake\.plugins\b")


def test_the_core_names_no_concrete_plugin() -> None:
    sources = sorted(CORE.rglob("*.py"))
    assert sources
    found = [
        f"{path.relative_to(CORE)}: {match.group(0)}"
        for path in sources
        for match in NAMED.finditer(path.read_text(encoding="utf-8"))
    ]
    assert found == []


def test_the_old_plugin_folder_and_language_map_are_gone() -> None:
    assert not (CORE / "plugins").exists()
    assert not (CORE / "dig" / "language.py").exists()


def test_every_core_module_imports_with_no_concrete_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in CONCRETE:
        monkeypatch.setitem(sys.modules, name, None)
    for name in [one for one in sys.modules if one.partition(".")[0] == "cakeunbake"]:
        monkeypatch.delitem(sys.modules, name)
    core = importlib.import_module("cakeunbake")
    found = [
        one.name for one in pkgutil.walk_packages(core.__path__, "cakeunbake.") if one.name != "cakeunbake.__main__"
    ]
    assert len(found) > 20
    for name in found:
        assert importlib.import_module(name).__name__ == name
