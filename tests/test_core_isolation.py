"""The core names no concrete plugin, and it imports and runs with none of them."""

from __future__ import annotations

import importlib.util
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


MODULES = [one.name for one in pkgutil.walk_packages([str(CORE)], "cakeunbake.") if one.name != "cakeunbake.__main__"]


def test_the_walk_finds_the_core() -> None:
    assert len(MODULES) > 20


@pytest.mark.parametrize("name", MODULES)
def test_a_core_module_imports_with_no_concrete_plugin(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for concrete in CONCRETE:
        monkeypatch.setitem(sys.modules, concrete, None)
    spec = importlib.util.find_spec(name)
    assert spec is not None
    assert spec.loader is not None
    # The body of the module runs again, with every plugin out of reach. Its imports have a case of their own.
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    assert module.__name__ == name
