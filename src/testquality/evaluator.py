"""`tq evaluate`: bir test paketinin kalitesi = kapsam + mutasyon skoru + LLM değerlendirmesi."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .languages import require
from .llm import LLM
from .mutation import MutantResult, MutationReport, run_mutation
from .prompts import TEST_REVIEW_SYSTEM
from .runner import TestRun
from .schemas import TestReview
from .toolchains import toolchain_for


@dataclass
class TestQualityReport:
    __test__ = False  # pytest bunu test sınıfı sanmasın

    run: TestRun
    mutation: MutationReport | None
    review: TestReview | None

    @property
    def score(self) -> int:
        """Kapsam %30, mutasyon %40, LLM %30 (eksik bileşenlerin ağırlığı dağıtılır)."""
        parts: list[tuple[float, float]] = []
        if self.run.coverage is not None:
            parts.append((0.3, self.run.coverage))
        if self.mutation is not None and self.mutation.score is not None:
            parts.append((0.4, self.mutation.score))
        if self.review is not None:
            parts.append((0.3, float(self.review.score)))
        if not parts or not self.run.ok:
            return 0
        total = sum(w for w, _ in parts)
        return round(sum(w * v for w, v in parts) / total)


def _review_prompt(source: str, tests: str, run: TestRun, mutation: MutationReport | None) -> str:
    lines = [f"Kapsam: %{run.coverage:.1f}" if run.coverage is not None else "Kapsam: ölçülemedi"]
    if run.missing_lines:
        lines.append(f"Çalışmayan satırlar: {run.missing_lines[:80]}")
    if mutation is not None and mutation.score is not None:
        lines.append(
            f"Mutasyon skoru: %{mutation.score:.1f} "
            f"({mutation.killed}/{len(mutation.valid)} öldürüldü)"
        )
        for m in mutation.survivors[:25]:
            lines.append(f"- hayatta kalan mutant, satır {m.line}: {m.description}")
    return "\n".join(lines) + f"\n\n<source>\n{source}\n</source>\n\n<tests>\n{tests}\n</tests>"


def evaluate(
    source_file: Path,
    test_files: list[Path],
    llm: LLM | None,
    *,
    mutants: int = 30,
    workers: int = 4,
    lang: str = "tr",
    on_mutant: Callable[[MutantResult], None] | None = None,
) -> TestQualityReport:
    chain = toolchain_for(require(source_file))
    root = chain.root(source_file)
    run = chain.run([t.resolve() for t in test_files], root, target=source_file.resolve())
    mutation = None
    if run.ok and mutants > 0:
        mutation = run_mutation(
            source_file,
            test_files,
            root,
            max_mutants=mutants,
            workers=workers,
            lang=chain.lang,
            on_result=on_mutant,
        )
    review = None
    if llm is not None:
        tests_src = "\n\n".join(
            f"# --- {t.name} ---\n{t.read_text(encoding='utf-8')}" for t in test_files
        )
        review = llm.structured(
            system=TEST_REVIEW_SYSTEM.format(lang=lang),
            prompt=_review_prompt(
                source_file.read_text(encoding="utf-8"), tests_src, run, mutation
            ),
            schema=TestReview,
        )
    return TestQualityReport(run, mutation, review)
