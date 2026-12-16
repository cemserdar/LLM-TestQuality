"""MCP sunucusu: `tq` araçlarını VS Code (Copilot agent modu), Claude Code, Cursor vb. içinde
API anahtarı olmadan kullanılabilir kılar.

Fikir: ölçüm işleri (ruff, karmaşıklık, pytest + coverage, mutasyon testi) bu sunucuda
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

from .analyzer import build_review_prompt, collect_python_files
from .evaluator import TestQualityReport
from .mutation import run_mutation
from .prompts import GENERATE_SYSTEM, REVIEW_SYSTEM, TEST_REVIEW_SYSTEM
from .runner import find_project_root, module_name, run_pytest
from .static import analyze_file

OUTPUT_TAIL = 4000  # Ajan bağlamını doldurmamak için pytest çıktısının yalnızca sonu döner.

INSTRUCTIONS = """\
LLM-TestQuality: Python kod ve test kalitesi ölçüm araçları. Ölçümü bu araçlar yapar,
yorumlamayı ve test yazmayı sen yaparsın.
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


def _tail(text: str) -> str:
    return text if len(text) <= OUTPUT_TAIL else "…\n" + text[-OUTPUT_TAIL:]


@server.tool()
def analyze_code(path: str, include_source: bool = True) -> dict[str, Any]:
    """Python dosyası/klasörü için statik kalite ölçümü: ruff bulguları, fonksiyon başına
    döngüsel karmaşıklık ve 0-100 statik puan. include_source=True iken her dosya için
    satır numaralı kaynak + bulguları içeren hazır inceleme istemi (review_prompt) döner;
    incelemeyi review_guidelines'a göre sen yap."""
    files = collect_python_files(_path(path))
    if not files:
        raise ToolError("Analiz edilecek Python dosyası bulunamadı.")
    results = []
    for file in files:
        static = analyze_file(file)
        item: dict[str, Any] = {
            "path": str(file),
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
    """Test dosyalarını pytest ile ayrı süreçte çalıştırır ve `source` modülünün satır
    kapsamını ölçer. Döner: passed/failed/errors, coverage (%), missing_lines ve pytest
    çıktısının sonu. Üretilen testleri düzeltme döngüsünde kullan."""
    src = _path(source, must_be_file=True)
    test_paths = [_path(t, must_be_file=True) for t in tests]
    run = run_pytest(test_paths, find_project_root(src), target=src)
    return {
        "ok": run.ok,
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
    root = find_project_root(src)
    run = run_pytest(test_paths, root, target=src)
    mutation = None
    mutation_error = None
    if run.ok and mutants > 0:
        try:
            mutation = run_mutation(src, test_paths, root, max_mutants=mutants, workers=workers)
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
            "candidates": mutation.total_candidates,
            "survivors": [{"line": m.line, "change": m.description} for m in mutation.survivors],
        },
        "mutation_error": mutation_error,
        "output": None if run.ok else _tail(run.output),
        "review_guidelines": TEST_REVIEW_SYSTEM.format(lang="kullanıcının dili"),
    }


@server.prompt()
def generate_tests(source: str, coverage_target: float = 90.0) -> str:
    """Bir Python modülü için pytest testleri üret, çalıştır ve hedef kapsama kadar iyileştir."""
    try:
        src = _path(source, must_be_file=True)
    except ToolError as e:
        raise MCPError(INVALID_PARAMS, str(e)) from e
    root = find_project_root(src)
    module = module_name(src, root)
    out = root / "tests" / f"test_{src.stem}.py"
    return (
        f"{GENERATE_SYSTEM}\n\n"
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
