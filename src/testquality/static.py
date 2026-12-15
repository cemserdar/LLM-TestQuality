"""Statik analiz (LLM gerektirmez).

Python: ruff bulguları + `ast` tabanlı karmaşıklık. C#, Java, JavaScript, TypeScript:
tree-sitter tabanlı fonksiyon/metot karmaşıklığı (bkz. `treesitter.py`).
"""

from __future__ import annotations

import ast
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ruff.__main__ import find_ruff_bin  # type: ignore[import-untyped]

from .languages import Lang, require

# Hızlı ve gürültüsü düşük kural seti. Satır uzunluğu, Latin dışı karakter uyarıları
# (Türkçe metinlerde yanlış alarm verir) ve sihirli sayı uyarıları kapalıdır.
RUFF_RULES = "E,F,W,B,C90,SIM,UP,PL,S,RUF"
RUFF_IGNORE = "E501,RUF001,RUF002,RUF003,PLR2004"


@dataclass
class LintFinding:
    code: str
    message: str
    line: int


@dataclass
class FunctionMetric:
    name: str
    line: int
    complexity: int
    length: int


@dataclass
class StaticReport:
    path: Path
    loc: int
    functions: list[FunctionMetric] = field(default_factory=list)
    lint: list[LintFinding] = field(default_factory=list)
    syntax_error: str | None = None
    language: str = "python"
    lint_tools: list[str] = field(default_factory=lambda: ["ruff"])

    @property
    def avg_complexity(self) -> float:
        if not self.functions:
            return 1.0
        return sum(f.complexity for f in self.functions) / len(self.functions)

    @property
    def max_complexity(self) -> int:
        return max((f.complexity for f in self.functions), default=1)

    @property
    def score(self) -> int:
        """0-100 arası statik puan: lint yoğunluğu ve karmaşıklıktan türetilir."""
        if self.syntax_error:
            return 0
        kloc = max(self.loc, 1) / 1000
        lint_penalty = min(40.0, len(self.lint) / kloc * 0.5)
        cc_penalty = min(30.0, max(0.0, self.avg_complexity - 5) * 4)
        hot_penalty = min(20.0, sum(5 for f in self.functions if f.complexity > 15))
        # Cezaların tavanları toplamı 90 olduğundan puan en az 10'dur.
        return round(100 - lint_penalty - cc_penalty - hot_penalty)


class _ComplexityVisitor(ast.NodeVisitor):
    """McCabe karmaşıklığına yakın bir sayaç."""

    _BRANCHES = (
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.IfExp,
        ast.ExceptHandler,
        ast.With,
        ast.AsyncWith,
        ast.Assert,
        ast.comprehension,
    )

    def __init__(self) -> None:
        self.value = 1

    def generic_visit(self, node: ast.AST) -> None:
        if isinstance(node, self._BRANCHES):
            self.value += 1
        elif isinstance(node, ast.BoolOp):
            self.value += len(node.values) - 1
        elif isinstance(node, ast.match_case):
            self.value += 1
        super().generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        # İç içe fonksiyonlar ayrı ölçülür.
        return None

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]


def _function_metrics(tree: ast.AST) -> list[FunctionMetric]:
    metrics: list[FunctionMetric] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            visitor = _ComplexityVisitor()
            for child in node.body:
                visitor.visit(child)
            end = node.end_lineno or node.lineno
            metrics.append(
                FunctionMetric(node.name, node.lineno, visitor.value, end - node.lineno + 1)
            )
    return sorted(metrics, key=lambda m: m.line)


def run_ruff(path: Path) -> list[LintFinding]:
    proc = subprocess.run(
        [
            find_ruff_bin(),
            "check",
            "--isolated",
            "--select",
            RUFF_RULES,
            "--ignore",
            RUFF_IGNORE,
            "--output-format",
            "json",
            "--exit-zero",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        data = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        return []
    return [
        LintFinding(item["code"] or "E999", item["message"], item["location"]["row"])
        for item in data
    ]


def analyze_file(path: Path) -> StaticReport:
    lang = require(path)
    if lang is not Lang.python:
        return _analyze_other(path, lang)
    source = path.read_text(encoding="utf-8")
    loc = sum(
        1 for line in source.splitlines() if line.strip() and not line.strip().startswith("#")
    )
    report = StaticReport(path=path, loc=loc)
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as e:
        report.syntax_error = f"{e.msg} (satır {e.lineno})"
        return report
    report.functions = _function_metrics(tree)
    report.lint = run_ruff(path)
    return report


def _analyze_other(path: Path, lang: Lang) -> StaticReport:
    from . import treesitter  # treesitter bu modülü import ettiği için geç import

    source = path.read_text(encoding="utf-8", errors="replace")
    report = StaticReport(
        path=path, loc=treesitter.count_loc(source), language=lang.value, lint_tools=["tq"]
    )
    tree = treesitter.parse(source, lang, path)
    if error := treesitter.first_error(tree):
        report.syntax_error = error
        return report
    report.functions = treesitter.function_metrics(tree)
    from .linters import builtin_findings

    report.lint = builtin_findings(tree)
    return report
