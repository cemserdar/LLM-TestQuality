"""Desteklenen diller: dosya uzantısından dil tespiti ve dile özgü küçük yardımcılar."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path


class Lang(StrEnum):
    python = "python"
    csharp = "csharp"
    java = "java"
    javascript = "javascript"
    typescript = "typescript"

    @property
    def display(self) -> str:
        return _DISPLAY[self]


_DISPLAY = {
    Lang.python: "Python",
    Lang.csharp: "C#",
    Lang.java: "Java",
    Lang.javascript: "JavaScript",
    Lang.typescript: "TypeScript",
}

EXTENSIONS: dict[str, Lang] = {
    ".py": Lang.python,
    ".cs": Lang.csharp,
    ".java": Lang.java,
    ".js": Lang.javascript,
    ".mjs": Lang.javascript,
    ".cjs": Lang.javascript,
    ".jsx": Lang.javascript,
    ".ts": Lang.typescript,
    ".mts": Lang.typescript,
    ".cts": Lang.typescript,
    ".tsx": Lang.typescript,
}

# Analizde atlanan klasörler (bağımlılıklar, derleme çıktıları, sanal ortamlar).
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "build",
    "dist",
    ".tox",
    "bin",
    "obj",
    "target",
    ".gradle",
    "coverage",
    "TestResults",
    ".next",
}


class UnsupportedLanguageError(ValueError):
    pass


def detect(path: Path) -> Lang | None:
    if path.name.endswith(".d.ts"):
        return None
    return EXTENSIONS.get(path.suffix.lower())


def require(path: Path) -> Lang:
    lang = detect(path)
    if lang is None:
        supported = ", ".join(sorted(EXTENSIONS))
        raise UnsupportedLanguageError(
            f"Desteklenmeyen dosya türü: {path.name} (desteklenenler: {supported})"
        )
    return lang


def is_test_file(path: Path) -> bool:
    name = path.name
    stem = name.split(".", 1)[0]
    lang = detect(path)
    if lang is Lang.python:
        return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
    if lang is Lang.csharp:
        return stem.endswith(("Tests", "Test")) or any(
            p.endswith((".Tests", ".Test", ".UnitTests")) for p in path.parts[:-1]
        )
    if lang is Lang.java:
        return stem.endswith(("Test", "Tests", "IT")) or "test" in path.parts[:-1]
    if lang in (Lang.javascript, Lang.typescript):
        return ".test." in name or ".spec." in name or "__tests__" in path.parts
    return False


def collect_sources(path: Path) -> list[Path]:
    """Bir dosya ya da klasördeki desteklenen (test olmayan) kaynak dosyaları."""
    if path.is_file():
        return [path]
    return sorted(
        p
        for p in path.rglob("*")
        if p.is_file()
        and detect(p) is not None
        and not any(part in SKIP_DIRS for part in p.relative_to(path).parts)
        and not is_test_file(p.relative_to(path))
    )
