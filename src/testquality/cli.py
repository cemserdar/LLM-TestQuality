"""Komut satırı arayüzü: `tq analyze | generate | evaluate`."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from . import __version__
from .analyzer import analyze, overall_score
from .config import Settings
from .evaluator import evaluate
from .generator import Round, generate_tests
from .languages import UnsupportedLanguageError
from .llm import LLM, ClaudeLLM, LLMError
from .mutation import MutantResult
from .report import (
    analysis_markdown,
    dump_json,
    evaluation_markdown,
    print_analysis,
    print_evaluation,
    print_generation,
)
from .toolchains import ToolchainError

app = typer.Typer(
    help="LLM destekli kod kalitesi ve test kalitesi aracı. "
    "Diller: Python, C#, Java, JavaScript, TypeScript.",
    no_args_is_help=True,
)
console = Console()
err = Console(stderr=True)


class Format(StrEnum):
    text = "text"
    json = "json"
    markdown = "markdown"


ModelOpt = Annotated[str | None, typer.Option("--model", "-m", help="Claude model kimliği.")]
EffortOpt = Annotated[str | None, typer.Option("--effort", help="low|medium|high|xhigh|max")]
FormatOpt = Annotated[Format, typer.Option("--format", "-f", help="Çıktı biçimi.")]
OutputOpt = Annotated[Path | None, typer.Option("--output", "-o", help="Raporu dosyaya yaz.")]
LangOpt = Annotated[str, typer.Option("--lang", help="LLM yanıt dili.")]


def _llm(model: str | None, effort: str | None) -> LLM:
    return ClaudeLLM(Settings.from_env(model=model, effort=effort))


def _emit(text: str, output: Path | None) -> None:
    if output:
        output.write_text(text, encoding="utf-8")
        err.print(f"Rapor yazıldı: {output}")
    else:
        console.print(text, markup=False, highlight=False, soft_wrap=True)


def _version(value: bool) -> None:
    if value:
        console.print(f"llm-testquality {__version__}")
        raise typer.Exit


@app.callback()
def main(
    version: Annotated[bool, typer.Option("--version", callback=_version, is_eager=True)] = False,
) -> None:
    """LLM-TestQuality."""


@app.command("analyze")
def analyze_cmd(
    path: Annotated[Path, typer.Argument(exists=True, help="Kaynak dosya veya klasör.")],
    no_llm: Annotated[bool, typer.Option("--no-llm", help="Sadece statik analiz.")] = False,
    min_score: Annotated[int, typer.Option(help="Bu puanın altında çıkış kodu 1.")] = 0,
    model: ModelOpt = None,
    effort: EffortOpt = None,
    fmt: FormatOpt = Format.text,
    output: OutputOpt = None,
    lang: LangOpt = "tr",
    no_build: Annotated[
        bool,
        typer.Option(
            "--no-build",
            help="Projenin kendi linter'larını (dotnet build + Roslyn, PMD, ESLint) çalıştırma.",
        ),
    ] = False,
) -> None:
    """Kod kalitesini ölç: lint + karmaşıklık + Claude kod incelemesi."""
    try:
        with err.status("Analiz ediliyor (lint, karmaşıklık, inceleme)..."):
            results = analyze(
                path, None if no_llm else _llm(model, effort), lang=lang, external_lint=not no_build
            )
    except (LLMError, UnsupportedLanguageError) as e:
        err.print(f"[red]{e}[/]")
        raise typer.Exit(2) from e
    if not results:
        err.print("Analiz edilecek kaynak dosya bulunamadı (py, cs, java, js, ts).")
        raise typer.Exit(1)
    if fmt is Format.text and not output:
        print_analysis(console, results)
    else:
        payload = {"overall_score": overall_score(results), "files": results}
        _emit(dump_json(payload) if fmt is Format.json else analysis_markdown(results), output)
    if min(r.score for r in results) < min_score:
        raise typer.Exit(1)


@app.command("generate")
def generate_cmd(
    source: Annotated[
        Path,
        typer.Argument(
            exists=True, dir_okay=False, help="Kaynak dosya (.py, .cs, .java, .js, .ts)."
        ),
    ],
    out: Annotated[Path | None, typer.Option("--out", help="Test dosyası yolu.")] = None,
    rounds: Annotated[int, typer.Option(min=1, max=10, help="En fazla düzeltme turu.")] = 3,
    coverage: Annotated[float, typer.Option(help="Hedef satır kapsamı (%).")] = 90.0,
    model: ModelOpt = None,
    effort: EffortOpt = None,
) -> None:
    """Birim testi üret, çalıştır ve hata/kapsam geri bildirimiyle iyileştir."""

    def on_round(r: Round) -> None:
        cov = f"%{r.run.coverage:.1f}" if r.run.coverage is not None else "-"
        mark = "[green]✓[/]" if r.run.ok else "[red]✗[/]"
        err.print(
            f"Tur {r.number}: {mark} {r.run.passed} geçti, {r.run.failed} başarısız, "
            f"{r.run.errors} hata, kapsam {cov}"
        )

    try:
        result = generate_tests(
            source,
            _llm(model, effort),
            out=out,
            max_rounds=rounds,
            coverage_target=coverage,
            on_round=on_round,
        )
    except (LLMError, ToolchainError, UnsupportedLanguageError) as e:
        err.print(f"[red]{e}[/]")
        raise typer.Exit(2) from e
    print_generation(console, result)
    if not result.final.ok:
        raise typer.Exit(1)


@app.command("evaluate")
def evaluate_cmd(
    source: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="Test edilen modül.")],
    tests: Annotated[
        list[Path], typer.Option("--tests", "-t", exists=True, help="Test dosyaları.")
    ],
    mutants: Annotated[int, typer.Option(help="En fazla mutant sayısı (0 = kapalı).")] = 30,
    workers: Annotated[int, typer.Option(min=1, help="Paralel mutasyon işçisi.")] = 4,
    no_llm: Annotated[bool, typer.Option("--no-llm", help="LLM değerlendirmesini atla.")] = False,
    min_score: Annotated[int, typer.Option(help="Bu puanın altında çıkış kodu 1.")] = 0,
    min_mutation: Annotated[
        float, typer.Option(help="Mutasyon skoru (%) bunun altındaysa çıkış kodu 1.")
    ] = 0.0,
    model: ModelOpt = None,
    effort: EffortOpt = None,
    fmt: FormatOpt = Format.text,
    output: OutputOpt = None,
    lang: LangOpt = "tr",
) -> None:
    """Test kalitesini ölç: kapsam + mutasyon skoru + Claude değerlendirmesi."""
    with err.status("Testler çalıştırılıyor...") as status:
        done = 0

        def on_mutant(_: MutantResult) -> None:
            nonlocal done
            done += 1
            status.update(f"Mutasyon testi: {done}/{mutants}")

        try:
            report = evaluate(
                source,
                tests,
                None if no_llm else _llm(model, effort),
                mutants=mutants,
                workers=workers,
                lang=lang,
                on_mutant=on_mutant,
            )
        except (LLMError, RuntimeError, UnsupportedLanguageError) as e:
            err.print(f"[red]{e}[/]")
            raise typer.Exit(2) from e
    if fmt is Format.text and not output:
        print_evaluation(console, report)
    else:
        _emit(dump_json(report) if fmt is Format.json else evaluation_markdown(report), output)
    if report.score < min_score:
        raise typer.Exit(1)
    mutation_score = report.mutation.score if report.mutation else None
    if min_mutation > 0 and (mutation_score is None or mutation_score < min_mutation):
        err.print(f"[red]Mutasyon skoru %{mutation_score or 0:.1f} < %{min_mutation:.1f}[/]")
        raise typer.Exit(1)


if __name__ == "__main__":  # pragma: no cover
    app()
