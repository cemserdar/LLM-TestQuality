"""Rapor çıktıları: terminal (rich), JSON ve Markdown."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from rich.console import Console
from rich.table import Table

from .analyzer import FileQuality, overall_score
from .evaluator import TestQualityReport
from .generator import GenerationResult
from .languages import Lang

SEVERITY_STYLE = {"critical": "bold red", "major": "red", "minor": "yellow", "info": "dim"}


def _color(score: float) -> str:
    return "green" if score >= 80 else "yellow" if score >= 60 else "red"


def to_jsonable(obj: Any) -> Any:
    if isinstance(obj, BaseModel):
        return obj.model_dump()
    if is_dataclass(obj) and not isinstance(obj, type):
        data = {k: to_jsonable(getattr(obj, k)) for k in asdict(obj)}
        if hasattr(obj, "score"):
            data["score"] = obj.score
        return data
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, list | tuple):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    return obj


def dump_json(obj: Any) -> str:
    return json.dumps(to_jsonable(obj), ensure_ascii=False, indent=2)


# --- analyze -----------------------------------------------------------------


def _display_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


def _display_paths(paths: list[Path]) -> list[str]:
    """Çalışma klasörüne göre; dışındaysa dosyaların ortak klasörüne göre kısa yollar."""
    shown = [_display_path(p) for p in paths]
    if len(paths) < 2 or not any(Path(s).is_absolute() for s in shown):
        return shown
    resolved = [p.resolve() for p in paths]
    base = Path(os.path.commonpath(resolved))
    return [str(p.relative_to(base)) for p in resolved]


MAX_LINT_SHOWN = 10


def _print_lint(console: Console, results: list[FileQuality], names: list[str]) -> None:
    """Her dosya için ilk lint bulguları (LLM olmadan da neyin puan düşürdüğü görünsün)."""
    for r, name in zip(results, names, strict=True):
        lint = r.static.lint
        if not lint:
            continue
        tools = ", ".join(r.static.lint_tools)
        console.print(f"\n[bold]{name}[/] [dim]({tools})[/]")
        for f in lint[:MAX_LINT_SHOWN]:
            console.print(f"  satır {f.line}: [yellow]{f.code}[/] {f.message}", highlight=False)
        if len(lint) > MAX_LINT_SHOWN:
            console.print(f"  [dim]... ve {len(lint) - MAX_LINT_SHOWN} bulgu daha[/]")


def print_analysis(console: Console, results: list[FileQuality]) -> None:
    table = Table(title="Kod kalitesi", show_footer=len(results) > 1)
    total = overall_score(results)
    names = _display_paths([r.static.path for r in results])
    table.add_column(
        "Dosya",
        overflow="fold",
        min_width=min(max(map(len, names)), 48),
        footer="[bold]Genel (satır ağırlıklı)[/]",
    )
    for col in ("Dil", "Satır", "Ort. CC", "Maks. CC", "Lint", "Statik", "LLM"):
        table.add_column(col, justify="right", no_wrap=True)
    table.add_column(
        "Puan", justify="right", no_wrap=True, footer=f"[bold {_color(total)}]{total}[/]"
    )
    for r, name in zip(results, names, strict=True):
        s = r.static
        table.add_row(
            name,
            Lang(s.language).display,
            str(s.loc),
            f"{s.avg_complexity:.1f}",
            str(s.max_complexity),
            str(len(s.lint)),
            str(s.score),
            str(r.review.score) if r.review else "-",
            f"[{_color(r.score)}]{r.score}[/]",
        )
    console.print(table)
    _print_lint(console, results, names)
    for r in results:
        if r.static.syntax_error:
            console.print(f"[red]{r.static.path}: sözdizimi hatası: {r.static.syntax_error}[/]")
        if not r.review:
            continue
        console.rule(str(r.static.path))
        console.print(r.review.summary)
        for issue in sorted(r.review.issues, key=lambda i: list(SEVERITY_STYLE).index(i.severity)):
            where = f"satır {issue.line}" if issue.line else "genel"
            style = SEVERITY_STYLE[issue.severity]
            console.print(
                f"[{style}]● {issue.severity}[/] [{issue.category}] {where}: "
                f"{issue.message}\n   → {issue.suggestion}"
            )


def analysis_markdown(results: list[FileQuality]) -> str:
    out = [
        "# Kod kalitesi raporu",
        "",
        f"**Genel puan: {overall_score(results)}/100** ({len(results)} dosya)",
        "",
        "| Dosya | Statik | LLM | Puan |",
        "|---|---:|---:|---:|",
    ]
    for r in results:
        llm = r.review.score if r.review else "-"
        out.append(
            f"| `{_display_path(r.static.path)}` | {r.static.score} | {llm} | **{r.score}** |"
        )
    for r in results:
        if not r.review:
            continue
        out += ["", f"## `{r.static.path}`", "", r.review.summary, ""]
        for i in r.review.issues:
            where = f"satır {i.line}" if i.line else "genel"
            out.append(
                f"- **{i.severity}** ({i.category}, {where}): {i.message}  \n"
                f"  Öneri: {i.suggestion}"
            )
    return "\n".join(out) + "\n"


# --- generate ----------------------------------------------------------------


def print_generation(console: Console, result: GenerationResult) -> None:
    final = result.final
    status = "[green]geçti[/]" if final.ok else "[red]başarısız[/]"
    cov = f"%{final.coverage:.1f}" if final.coverage is not None else "-"
    console.print(
        f"\n[bold]{result.test_file}[/] yazıldı. {len(result.rounds)} tur, testler {status}, "
        f"{final.passed} geçen / {final.failed} başarısız, kapsam {cov}."
    )
    if result.rounds[-1].notes:
        console.print(f"[dim]Model notu:[/] {result.rounds[-1].notes}")


# --- evaluate ----------------------------------------------------------------


def print_evaluation(console: Console, report: TestQualityReport) -> None:
    run = report.run
    table = Table(title="Test kalitesi")
    table.add_column("Ölçüm")
    table.add_column("Değer", justify="right")
    table.add_row("Testler", f"{run.passed} geçti, {run.failed} başarısız, {run.errors} hata")
    table.add_row("Satır kapsamı", f"%{run.coverage:.1f}" if run.coverage is not None else "-")
    if report.mutation and report.mutation.score is not None:
        m = report.mutation
        table.add_row(
            "Mutasyon skoru",
            f"%{m.score:.1f} ({m.killed}/{len(m.valid)}, aday {m.total_candidates}"
            + (f", {m.invalid} derlenemedi" if m.invalid else "")
            + ")",
        )
    if report.review:
        table.add_row("LLM değerlendirmesi", str(report.review.score))
    table.add_row("[bold]Genel puan[/]", f"[{_color(report.score)}]{report.score}[/]")
    console.print(table)
    if not run.ok:
        console.print(f"[red]Testler geçmedi:[/]\n{run.output[-3000:]}")
    if report.mutation and report.mutation.survivors:
        console.print("\n[bold]Hayatta kalan mutantlar[/] (testlerin fark etmediği değişiklikler):")
        for mutant in report.mutation.survivors:
            console.print(f"  satır {mutant.line}: {mutant.description}")
    if report.review:
        console.rule("LLM değerlendirmesi")
        console.print(report.review.summary)
        for s in report.review.missing_scenarios:
            console.print(f"  [yellow]+ eksik senaryo:[/] {s}")
        for w in report.review.weaknesses:
            name = f"{w.test_name}: " if w.test_name else ""
            console.print(f"  [red]- {name}{w.problem}[/]\n    → {w.suggestion}")


def evaluation_markdown(report: TestQualityReport) -> str:
    run = report.run
    out = [
        "# Test kalitesi raporu",
        "",
        f"**Genel puan: {report.score}/100**",
        "",
        f"- Testler: {run.passed} geçti, {run.failed} başarısız, {run.errors} hata",
    ]
    if run.coverage is not None:
        out.append(f"- Satır kapsamı: %{run.coverage:.1f}")
    if report.mutation and report.mutation.score is not None:
        out.append(f"- Mutasyon skoru: %{report.mutation.score:.1f}")
        out += [
            f"  - hayatta kalan (satır {m.line}): {m.description}"
            for m in report.mutation.survivors
        ]
    if report.review:
        out += ["", "## LLM değerlendirmesi", "", report.review.summary, ""]
        out += [f"- Eksik senaryo: {s}" for s in report.review.missing_scenarios]
        out += [f"- Zayıflık: {w.problem} → {w.suggestion}" for w in report.review.weaknesses]
    return "\n".join(out) + "\n"
