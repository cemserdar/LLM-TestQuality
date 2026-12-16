"""MCP sunucusu: `tq` araçlarını VS Code (Copilot agent modu), Claude Code, Cursor vb. içinde
API anahtarı olmadan kullanılabilir kılar.

Diller: Python, C#, Java, TypeScript, JavaScript (dosya uzantısından tespit edilir).

Fikir: ölçüm işleri (lint, karmaşıklık, test + kapsam, mutasyon testi) bu sunucuda
deterministik olarak çalışır; inceleme, test yazma ve düzeltme gibi LLM işlerini editörün
zaten kullandığı model (Copilot / Claude aboneliği) yapar. Bu yüzden ANTHROPIC_API_KEY gerekmez.

Çalıştırma: `tq-mcp` (stdio). VS Code ayarı için `.vscode/mcp.json` örneğine bakın.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS
from pydantic import Field

from .analyzer import analyze, build_review_prompt
from .evaluator import TestQualityReport
from .languages import Lang, UnsupportedLanguageError, require
from .mutation import run_mutation
from .prompts import REVIEW_SYSTEM, TEST_REVIEW_SYSTEM, generate_system
from .runner import module_name
from .toolchains import Toolchain, ToolchainError, toolchain_for

OUTPUT_TAIL = 4000  # Ajan bağlamını doldurmamak için pytest çıktısının yalnızca sonu döner.

INSTRUCTIONS = """\
LLM-TestQuality: Python, C#, Java, TypeScript ve JavaScript için kod ve test kalitesi
ölçüm araçları. Ölçümü bu araçlar yapar, yorumlamayı ve test yazmayı sen yaparsın.
- Kod incelemesi: analyze_code sonucu + review_guidelines ile dosyayı incele.
- Test üretimi: generate_tests istemini izle; test dosyasını yaz, run_tests ile çalıştır,
  hatalar ve missing_lines bitene (veya hedef kapsama ulaşana) kadar düzelt.
- Test kalitesi: evaluate_tests (kapsam + mutasyon); hayatta kalan mutantları öldüren
  assertion'lar öner veya ekle."""

server = MCPServer(name="llm-testquality", instructions=INSTRUCTIONS)


def _path(raw: str, *, must_be_file: bool = False) -> Path:
    # ToolError: mesaj istemciye (ajana) iletilir; diğer istisnalar SDK tarafından gizlenir.
    path = Path(raw).expanduser().resolve()
    if not path.exists():
        raise ToolError(f"Bulunamadı: {path}")
    if must_be_file and not path.is_file():
        raise ToolError(f"Dosya bekleniyordu: {path}")
    return path


def _chain(src: Path) -> Toolchain:
    try:
        return toolchain_for(require(src))
    except UnsupportedLanguageError as e:
        raise ToolError(str(e)) from e


def _tail(text: str) -> str:
    return text if len(text) <= OUTPUT_TAIL else "…\n" + text[-OUTPUT_TAIL:]


@server.tool()
def analyze_code(path: str, include_source: bool = True, build: bool = False) -> dict[str, Any]:
    """Dosya/klasör için statik kalite ölçümü (Python, C#, Java, TS, JS): lint bulguları,
    fonksiyon başına döngüsel karmaşıklık ve 0-100 statik puan. Üretilmiş dosyalar
    (EF Migrations, *.Designer.cs, auto-generated) atlanır. build=True iken projenin kendi
    linter'ları da çalışır (C#: dotnet build + Roslyn analizörleri, Java: PMD, JS/TS: ESLint;
    daha yavaş). include_source=True iken her dosya için hazır inceleme istemi (review_prompt)
    döner; incelemeyi review_guidelines'a göre sen yap."""
    try:
        analyzed = analyze(_path(path), None, external_lint=build)
    except UnsupportedLanguageError as e:
        raise ToolError(str(e)) from e
    if not analyzed:
        raise ToolError("Analiz edilecek kaynak dosya bulunamadı (py, cs, java, ts, js).")
    results = []
    for quality in analyzed:
        static = quality.static
        file = static.path
        item: dict[str, Any] = {
            "path": str(file),
            "language": static.language,
            "lint_tools": static.lint_tools,
            "static_score": static.score,
            "loc": static.loc,
            "avg_complexity": round(static.avg_complexity, 2),
            "max_complexity": static.max_complexity,
            "complex_functions": [
                {"name": f.name, "line": f.line, "complexity": f.complexity}
                for f in static.functions
                if f.complexity > 10
            ],
            "lint": [{"line": f.line, "code": f.code, "message": f.message} for f in static.lint],
            "syntax_error": static.syntax_error,
        }
        if include_source and not static.syntax_error:
            item["review_prompt"] = build_review_prompt(static, file.read_text(encoding="utf-8"))
        results.append(item)
    return {
        "files": results,
        "overall_static_score": round(sum(r["static_score"] for r in results) / len(results)),
        "review_guidelines": REVIEW_SYSTEM.format(lang="kullanıcının dili"),
    }


@server.tool()
def run_tests(source: str, tests: list[str]) -> dict[str, Any]:
    """Test dosyalarını projenin test aracıyla (pytest, dotnet test, Maven/Gradle,
    Vitest/Jest) çalıştırır ve `source` dosyasının satır kapsamını ölçer. Döner:
    passed/failed/errors, build_failed (derleme hatası), coverage (%), missing_lines ve
    çıktının sonu. Üretilen testleri düzeltme döngüsünde kullan."""
    src = _path(source, must_be_file=True)
    test_paths = [_path(t, must_be_file=True) for t in tests]
    chain = _chain(src)
    try:
        run = chain.run(test_paths, chain.root(src), target=src)
    except ToolchainError as e:
        raise ToolError(str(e)) from e
    return {
        "ok": run.ok,
        "build_failed": run.build_failed,
        "passed": run.passed,
        "failed": run.failed,
        "errors": run.errors,
        "timed_out": run.timed_out,
        "coverage": run.coverage,
        "missing_lines": run.missing_lines,
        "output": _tail(run.output),
    }


@server.tool()
def evaluate_tests(
    source: str,
    tests: list[str],
    mutants: Annotated[int, Field(ge=0, le=500)] = 30,
    workers: Annotated[int, Field(ge=1, le=32)] = 4,
) -> dict[str, Any]:
    """Test paketinin kalitesini ölçer: satır kapsamı + mutasyon testi (kaynak kodda küçük
    değişiklikler yapıp testlerin yakalayıp yakalamadığına bakar; dosyalarınız değişmez).
    Hayatta kalan mutantlar (survivors) testlerin kaçırdığı davranışlardır. Döner: ölçüm
    puanı, ayrıntılar ve review_guidelines; nitel değerlendirmeyi sen yap."""
    src = _path(source, must_be_file=True)
    test_paths = [_path(t, must_be_file=True) for t in tests]
    chain = _chain(src)
    root = chain.root(src)
    try:
        run = chain.run(test_paths, root, target=src)
    except ToolchainError as e:
        raise ToolError(str(e)) from e
    mutation = None
    mutation_error = None
    if run.ok and mutants > 0:
        try:
            mutation = run_mutation(
                src, test_paths, root, max_mutants=mutants, workers=workers, lang=chain.lang
            )
        except (RuntimeError, ValueError) as e:
            mutation_error = str(e)
    report = TestQualityReport(run, mutation, review=None)
    return {
        "metric_score": report.score,
        "tests_ok": run.ok,
        "passed": run.passed,
        "failed": run.failed,
        "errors": run.errors,
        "coverage": run.coverage,
        "missing_lines": run.missing_lines,
        "mutation": None
        if mutation is None
        else {
            "score": mutation.score,
            "killed": mutation.killed,
            "tested": len(mutation.results),
            "invalid": mutation.invalid,
            "candidates": mutation.total_candidates,
            "survivors": [{"line": m.line, "change": m.description} for m in mutation.survivors],
        },
        "mutation_error": mutation_error,
        "output": None if run.ok else _tail(run.output),
        "review_guidelines": TEST_REVIEW_SYSTEM.format(lang="kullanıcının dili"),
    }


@server.prompt()
def generate_tests(source: str, coverage_target: float = 90.0) -> str:
    """Bir kaynak dosya için projenin test çatısında testler üret, çalıştır ve hedef kapsama
    kadar iyileştir (pytest, xUnit/NUnit/MSTest, JUnit, Vitest/Jest)."""
    try:
        src = _path(source, must_be_file=True)
        chain = _chain(src)
        root = chain.root(src)
        if chain.lang is Lang.python:
            module = module_name(src, root)
            out = root / "tests" / f"test_{src.stem}.py"
            context = ""
        else:
            module = src.name
            out = chain.default_test_path(src, root)
            context = chain.context(src, root, out) + "\n"
    except (ToolError, ToolchainError) as e:
        raise MCPError(INVALID_PARAMS, str(e)) from e
    return (
        f"{generate_system(chain.lang)}\n\n{context}"
        f"Görev: `{module}` modülü ({src}) için testleri {out} dosyasına yaz. "
        f"Ardından `run_tests` aracını source={src} ve tests=[{out}] ile çalıştır. "
        f"Başarısız test, hata veya missing_lines kaldıkça dosyayı düzeltip tekrar çalıştır; "
        f"tüm testler geçip kapsam %{coverage_target:g} veya üzerine çıkınca dur (en fazla 5 tur). "
        "Son olarak `evaluate_tests` ile mutasyon skorunu ölç ve hayatta kalan mutantları "
        "öldürecek testler ekle."
    )


@server.prompt()
def review_code(path: str) -> str:
    """Bir dosya veya klasör için kod incelemesi yap."""
    return (
        f"`analyze_code` aracını path={path} ile çalıştır. Her dosya için review_prompt'u "
        "review_guidelines'a göre incele: özet, 0-100 puan, güçlü yanlar ve satır numaralı "
        "bulgular (önem derecesi, kategori, somut düzeltme). Nihai puan = 0.6 × senin puanın "
        "+ 0.4 × static_score."
    )


def main() -> None:
    server.run()


if __name__ == "__main__":  # pragma: no cover
    main()
