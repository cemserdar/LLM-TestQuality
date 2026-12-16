"""Hafif, bağımlılıksız mutasyon testi.

Kaynak koda küçük davranış değişiklikleri (mutant) eklenir ve testler tekrar çalıştırılır.
Testler başarısız olursa mutant "öldürülmüş" sayılır; geçerse testler o değişikliği
fark edemiyor demektir. Mutasyon skoru = öldürülen / geçerli mutant sayısı.

Python mutantları `ast` ile, C#/Java/JS/TS mutantları tree-sitter ile üretilir (`treesitter.py`).
Derlenen dillerde derlenemeyen mutantlar "geçersiz" sayılır ve skora katılmaz.
"""

from __future__ import annotations

import ast
import queue
import random
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .languages import SKIP_DIRS, Lang
from .runner import TestRun, run_pytest

IGNORE = shutil.ignore_patterns(
    *SKIP_DIRS, ".mypy_cache", ".ruff_cache", ".pytest_cache", "*.pyc", ".idea", ".vs"
)

_BINOP_SWAP: dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
    ast.FloorDiv: ast.Mult,
    ast.Mod: ast.Mult,
    ast.Pow: ast.Mult,
}
_CMP_SWAP: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
}


@dataclass(frozen=True)
class Mutant:
    index: int
    line: int
    description: str


@dataclass
class MutantResult:
    mutant: Mutant
    killed: bool
    timed_out: bool = False
    invalid: bool = False  # derlenemedi; skora katılmaz


@dataclass
class MutationReport:
    results: list[MutantResult]
    total_candidates: int
    baseline_seconds: float

    @property
    def valid(self) -> list[MutantResult]:
        return [r for r in self.results if not r.invalid]

    @property
    def killed(self) -> int:
        return sum(r.killed for r in self.valid)

    @property
    def invalid(self) -> int:
        return len(self.results) - len(self.valid)

    @property
    def score(self) -> float | None:
        valid = self.valid
        return 100 * self.killed / len(valid) if valid else None

    @property
    def survivors(self) -> list[Mutant]:
        return [r.mutant for r in self.valid if not r.killed]


def _mentions_dunder_name(node: ast.Compare) -> bool:
    return any(isinstance(n, ast.Name) and n.id == "__name__" for n in ast.walk(node))


class _Mutator(ast.NodeTransformer):
    """`target` sıradaki aday noktayı değiştirir; `target=-1` sadece adayları listeler."""

    def __init__(self, target: int = -1) -> None:
        self.target = target
        self.count = 0
        self.found: list[Mutant] = []
        self.applied = False

    def _site(self, node: ast.AST, description: str) -> bool:
        index = self.count
        self.count += 1
        self.found.append(Mutant(index, getattr(node, "lineno", 0), description))
        if index == self.target:
            self.applied = True
            return True
        return False

    # Docstring'ler ve tip açıklamaları değiştirilmez.
    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        if node.value is not None:
            node.value = self.visit(node.value)
        return node

    def visit_arg(self, node: ast.arg) -> ast.AST:
        return node

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        self.generic_visit(node)
        new = _BINOP_SWAP.get(type(node.op))
        if new and self._site(node, f"`{type(node.op).__name__}` -> `{new.__name__}`"):
            node.op = new()
        return node

    def visit_AugAssign(self, node: ast.AugAssign) -> ast.AST:
        self.generic_visit(node)
        new = _BINOP_SWAP.get(type(node.op))
        if new and self._site(node, f"`{type(node.op).__name__}=` -> `{new.__name__}=`"):
            node.op = new()
        return node

    def visit_Compare(self, node: ast.Compare) -> ast.AST:
        self.generic_visit(node)
        if _mentions_dunder_name(node):
            return node
        for i, op in enumerate(node.ops):
            new = _CMP_SWAP.get(type(op))
            if new and self._site(node, f"`{type(op).__name__}` -> `{new.__name__}`"):
                node.ops[i] = new()
        return node

    def visit_BoolOp(self, node: ast.BoolOp) -> ast.AST:
        self.generic_visit(node)
        new = ast.Or if isinstance(node.op, ast.And) else ast.And
        if self._site(node, f"`{type(node.op).__name__}` -> `{new.__name__}`"):
            node.op = new()
        return node

    def visit_UnaryOp(self, node: ast.UnaryOp) -> ast.AST:
        self.generic_visit(node)
        if isinstance(node.op, ast.Not) and self._site(node, "`not` kaldırıldı"):
            return node.operand
        return node

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        value = node.value
        if isinstance(value, bool):
            if self._site(node, f"`{value}` -> `{not value}`"):
                return ast.copy_location(ast.Constant(not value), node)
        elif isinstance(value, int) and self._site(node, f"`{value}` -> `{value + 1}`"):
            return ast.copy_location(ast.Constant(value + 1), node)
        return node

    def visit_Return(self, node: ast.Return) -> ast.AST:
        self.generic_visit(node)
        is_none = isinstance(node.value, ast.Constant) and node.value.value is None
        if (
            node.value is not None
            and not is_none
            and self._site(node, "`return x` -> `return None`")
        ):
            node.value = ast.copy_location(ast.Constant(None), node.value)
        return node

    def visit_Expr(self, node: ast.Expr) -> ast.AST:
        # Docstring / tek başına string ifadeleri atla.
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            return node
        self.generic_visit(node)
        return node


def find_mutants(source: str) -> list[Mutant]:
    mutator = _Mutator()
    mutator.visit(ast.parse(source))
    return mutator.found


def mutate(source: str, index: int) -> str:
    mutator = _Mutator(index)
    tree = ast.fix_missing_locations(mutator.visit(ast.parse(source)))
    if not mutator.applied:
        raise IndexError(index)
    return ast.unparse(tree)


def select_mutants(mutants: list[Mutant], limit: int, seed: int = 0) -> list[Mutant]:
    if len(mutants) <= limit:
        return mutants
    return sorted(random.Random(seed).sample(mutants, limit), key=lambda m: m.index)


@contextmanager
def _workspaces(
    root: Path, count: int, prepare: Callable[[Path], None] | None = None
) -> Iterator[queue.Queue[Path]]:
    with tempfile.TemporaryDirectory(prefix="tq-mut-") as tmp:
        pool: queue.Queue[Path] = queue.Queue()
        for i in range(count):
            dest = Path(tmp) / f"w{i}"
            shutil.copytree(root, dest, ignore=IGNORE, symlinks=True)
            if prepare:
                prepare(dest)
            pool.put(dest)
        yield pool


def run_mutation(
    target: Path,
    tests: list[Path],
    root: Path,
    *,
    max_mutants: int = 30,
    workers: int = 4,
    seed: int = 0,
    lang: Lang = Lang.python,
    on_result: Callable[[MutantResult], None] | None = None,
) -> MutationReport:
    target, root = target.resolve(), root.resolve()
    source = target.read_text(encoding="utf-8")
    find, apply, run_tests, prepare, slack = _strategy(lang, target, root)
    candidates = find(source)
    chosen = select_mutants(candidates, max_mutants, seed)

    start = time.monotonic()
    baseline = run_tests([t.resolve() for t in tests], root, None)
    baseline_seconds = time.monotonic() - start
    if not baseline.ok:
        raise RuntimeError(
            "Mutasyon testi için önce mevcut testlerin geçmesi gerekir.\n" + baseline.output[-2000:]
        )
    timeout = baseline_seconds * 3 + slack
    rel_target = target.relative_to(root)
    # Proje içindeki testler kopyadan, dışındakiler yerinde çalıştırılır; her iki durumda da
    # PYTHONPATH çalışma kopyasını gösterdiği için mutasyonlu modül import edilir.
    rel_tests = [t.resolve() for t in tests]
    rel_tests = [t.relative_to(root) if t.is_relative_to(root) else t for t in rel_tests]

    with _workspaces(root, max(1, min(workers, len(chosen))), prepare) as pool:

        def check(mutant: Mutant) -> MutantResult:
            ws = pool.get()
            try:
                (ws / rel_target).write_text(apply(source, mutant.index), encoding="utf-8")
                run = run_tests([ws / t for t in rel_tests], ws, timeout)
                result = MutantResult(
                    mutant,
                    killed=not run.ok and not run.build_failed,
                    timed_out=run.timed_out,
                    invalid=run.build_failed,
                )
            finally:
                (ws / rel_target).write_text(source, encoding="utf-8")
                pool.put(ws)
            if on_result:
                on_result(result)
            return result

        with ThreadPoolExecutor(max_workers=pool.qsize()) as executor:
            results = list(executor.map(check, chosen))

    return MutationReport(results, len(candidates), baseline_seconds)


RunTests = Callable[[list[Path], Path, float | None], TestRun]


def _strategy(
    lang: Lang, target: Path, root: Path
) -> tuple[
    Callable[[str], list[Mutant]],
    Callable[[str, int], str],
    RunTests,
    Callable[[Path], None] | None,
    float,
]:
    """Dile göre: mutant bulma, uygulama, test çalıştırma, çalışma kopyası hazırlığı, ek süre."""
    if lang is Lang.python:

        def run_py(tests: list[Path], ws: Path, timeout: float | None) -> TestRun:
            if timeout is None:  # temel çalıştırma: varsayılan süre sınırı
                return run_pytest(tests, ws)
            return run_pytest(tests, ws, timeout=timeout, extra_args=["-x"])

        return find_mutants, mutate, run_py, None, 10

    from . import treesitter
    from .toolchains import toolchain_for

    chain = toolchain_for(lang)

    def run_other(tests: list[Path], ws: Path, timeout: float | None) -> TestRun:
        return chain.run(tests, ws, timeout=timeout or 900)

    return (
        lambda src: treesitter.find_mutants(src, lang, target),
        lambda src, i: treesitter.mutate(src, i, lang, target),
        run_other,
        lambda ws: chain.prepare_workspace(ws, root),
        60,
    )
