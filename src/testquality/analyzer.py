"""`tq analyze`: statik analiz + LLM kod incelemesi."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .languages import Lang, collect_sources
from .llm import LLM
from .prompts import REVIEW_SYSTEM
from .schemas import CodeReview
from .static import StaticReport, analyze_file


@dataclass
class FileQuality:
    static: StaticReport
    review: CodeReview | None

    @property
    def score(self) -> int:
        """LLM varsa %60 LLM + %40 statik; yoksa yalnızca statik puan."""
        if self.review is None:
            return self.static.score
        return round(0.6 * self.review.score + 0.4 * self.static.score)


def overall_score(results: list[FileQuality]) -> int:
    """Satır sayısına göre ağırlıklı genel puan (boş dosyalar 1 satır sayılır)."""
    if not results:
        return 0
    weights = [max(r.static.loc, 1) for r in results]
    return round(sum(w * r.score for w, r in zip(weights, results, strict=True)) / sum(weights))


def collect_files(path: Path) -> list[Path]:
    """Python, C#, Java, JavaScript ve TypeScript kaynak dosyaları (testler hariç)."""
    return collect_sources(path)


def _numbered(source: str) -> str:
    return "\n".join(f"{i:>4} | {line}" for i, line in enumerate(source.splitlines(), 1))


def build_review_prompt(static: StaticReport, source: str) -> str:
    lang = Lang(static.language)
    lint = "\n".join(f"- satır {f.line}: [{f.code}] {f.message}" for f in static.lint[:50])
    if not lint and lang is not Lang.python:
        lint = "- (bu dil için lint çalıştırılmadı; stil ve olası hataları sen değerlendir)"
    hot = "\n".join(
        f"- {f.name} (satır {f.line}): karmaşıklık {f.complexity}, {f.length} satır"
        for f in static.functions
        if f.complexity > 10
    )
    return (
        f"Dosya: {static.path.name} (dil: {lang.display})\n"
        f"Statik analiz özeti: {static.loc} satır kod, ortalama karmaşıklık "
        f"{static.avg_complexity:.1f}, en yüksek {static.max_complexity}.\n"
        f"Lint bulguları:\n{lint or '- yok'}\n"
        f"Karmaşık fonksiyonlar:\n{hot or '- yok'}\n\n"
        f"<source>\n{_numbered(source)}\n</source>"
    )


def analyze(path: Path, llm: LLM | None, lang: str = "tr") -> list[FileQuality]:
    results: list[FileQuality] = []
    for file in collect_files(path):
        static = analyze_file(file)
        review = None
        if llm is not None and not static.syntax_error:
            review = llm.structured(
                system=REVIEW_SYSTEM.format(lang=lang),
                prompt=build_review_prompt(static, file.read_text(encoding="utf-8")),
                schema=CodeReview,
            )
        results.append(FileQuality(static, review))
    return results
