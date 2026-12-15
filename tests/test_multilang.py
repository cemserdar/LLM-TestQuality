"""Çok dilli akışın birim testleri: mutasyon stratejisi, analiz istemi, üretim döngüsü ve raporlar.
Gerçek derleyici gerektirmez (sahte araç zinciri)."""

from __future__ import annotations

from pathlib import Path

import pytest
from rich.console import Console

from testquality import toolchains
from testquality.analyzer import analyze, build_review_prompt, merge_lint
from testquality.evaluator import evaluate
from testquality.generator import default_test_path, generate_tests
from testquality.languages import Lang
from testquality.mutation import Mutant, MutantResult, MutationReport, run_mutation
from testquality.prompts import GENERATE_SYSTEM, generate_system
from testquality.report import (
    _display_paths,
    dump_json,
    evaluation_markdown,
    print_analysis,
    print_evaluation,
)
from testquality.runner import TestRun
from testquality.schemas import CodeReview, GeneratedTests
from testquality.static import LintFinding, analyze_file

SOURCE = "export const f = (a: number): boolean => a > 1 && flag;\n"


class FakeChain(toolchains.Toolchain):
    """Hedef dosyanın içeriğine bakarak sonuç döndüren sahte TypeScript araç zinciri."""

    lang = Lang.typescript

    def __init__(self) -> None:
        self.prepared: list[Path] = []
        self.runs: list[tuple[list[Path], Path, Path | None]] = []

    def root(self, source: Path) -> Path:
        return source.parent

    def framework(self, root: Path) -> str:
        return "Vitest"

    def default_test_path(self, source: Path, root: Path) -> Path:
        return root / "f.generated.test.ts"

    def context(self, source: Path, root: Path, test_file: Path) -> str:
        return "BAĞLAM: import './f'"

    def run(
        self, tests: list[Path], root: Path, target: Path | None = None, timeout: float = 900
    ) -> TestRun:
        self.runs.append((tests, root, target))
        code = (root / "f.ts").read_text()
        test_code = "".join(t.read_text() for t in tests if t.exists())
        if "DERLENMEZ" in test_code or "a >= 1" in code:
            return TestRun(0, 0, 1, "TS2304: derleme hatası", build_failed=True)
        if "||" in code or "BOZUK" in test_code:
            return TestRun(0, 1, 0, "AssertionError: expected true")
        missing = [] if "TAM" in test_code else [1]
        return TestRun(
            2, 0, 0, "ok", coverage=100.0 if not missing else 50.0, missing_lines=missing
        )

    def prepare_workspace(self, workspace: Path, root: Path) -> None:
        self.prepared.append(workspace)


@pytest.fixture
def ts_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, FakeChain]:
    chain = FakeChain()
    monkeypatch.setattr(toolchains, "toolchain_for", lambda lang: chain)
    monkeypatch.setattr("testquality.generator.toolchain_for", lambda lang: chain)
    monkeypatch.setattr("testquality.evaluator.toolchain_for", lambda lang: chain)
    (tmp_path / "f.ts").write_text(SOURCE)
    (tmp_path / "f.test.ts").write_text("test")
    return tmp_path, chain


def test_mutation_with_toolchain_skips_invalid(ts_project: tuple[Path, FakeChain]) -> None:
    root, chain = ts_project
    seen: list[MutantResult] = []
    report = run_mutation(
        root / "f.ts",
        [root / "f.test.ts"],
        root,
        lang=Lang.typescript,
        workers=2,
        on_result=seen.append,
    )
    by_desc = {r.mutant.description: r for r in report.results}
    assert set(by_desc) == {"`&&` -> `||`", "`>` -> `>=`", "`1` -> `2`"}
    assert by_desc["`&&` -> `||`"].killed
    assert by_desc["`>` -> `>=`"].invalid and not by_desc["`>` -> `>=`"].killed
    assert not by_desc["`1` -> `2`"].killed and not by_desc["`1` -> `2`"].invalid
    assert report.invalid == 1 and report.killed == 1 and report.score == 50.0
    assert [m.description for m in report.survivors] == ["`1` -> `2`"]
    assert len(seen) == 3 and len(chain.prepared) == 2
    assert (root / "f.ts").read_text() == SOURCE  # kaynak hiç değişmez
    _baseline_tests, baseline_root, baseline_target = chain.runs[0]
    assert baseline_root == root.resolve() and baseline_target is None


def test_mutation_requires_green_baseline(ts_project: tuple[Path, FakeChain]) -> None:
    root, _ = ts_project
    (root / "f.test.ts").write_text("BOZUK")
    with pytest.raises(RuntimeError, match="önce mevcut testlerin geçmesi"):
        run_mutation(root / "f.ts", [root / "f.test.ts"], root, lang=Lang.typescript)


def test_mutation_report_all_invalid() -> None:
    m = Mutant(0, 1, "x")
    report = MutationReport([MutantResult(m, killed=False, invalid=True)], 1, 0.1)
    assert report.score is None and report.valid == [] and report.invalid == 1


def test_generate_loop_for_other_language(ts_project: tuple[Path, FakeChain], fake_llm) -> None:
    root, chain = ts_project
    llm = fake_llm(
        GeneratedTests(test_code="DERLENMEZ", notes="1"),
        GeneratedTests(test_code="kısmi", notes="2"),
        GeneratedTests(test_code="TAM", notes="3"),
    )
    rounds: list[int] = []
    result = generate_tests(
        root / "f.ts", llm, max_rounds=5, on_round=lambda r: rounds.append(r.number)
    )
    assert rounds == [1, 2, 3]
    assert result.test_file == (root / "f.generated.test.ts").resolve()
    assert result.final.ok and result.final.coverage == 100.0
    first, second, third = llm.calls
    assert first["system"] == generate_system(Lang.typescript)
    assert "BAĞLAM: import './f'" in first["prompt"] and "<source>" in first["prompt"]
    assert "derlenemedi" in second["prompt"] and "TS2304" in second["prompt"]
    assert "Satır kapsamı %50.0" in third["prompt"] and ">>" in third["prompt"]
    assert chain.runs[0][2] == (root / "f.ts").resolve()


def test_generate_feedback_for_failing_tests(ts_project: tuple[Path, FakeChain], fake_llm) -> None:
    root, _ = ts_project
    llm = fake_llm(
        GeneratedTests(test_code="BOZUK", notes=""), GeneratedTests(test_code="TAM", notes="")
    )
    generate_tests(root / "f.ts", llm, out=root / "x.test.ts")
    assert "Testler başarısız oldu" in llm.calls[1]["prompt"]


def test_evaluate_other_language(ts_project: tuple[Path, FakeChain]) -> None:
    root, _ = ts_project
    report = evaluate(root / "f.ts", [root / "f.test.ts"], None, mutants=10, workers=1)
    assert report.mutation is not None and report.mutation.invalid == 1
    assert "Mutasyon skoru: %50.0" in evaluation_markdown(report)
    console = Console(record=True, width=120)
    print_evaluation(console, report)
    assert "1 derlenemedi" in console.export_text()


def test_default_test_path_dispatches_by_language(project: Path) -> None:
    assert default_test_path(project / "calc.py", project) == (
        project / "tests" / "test_calc_generated.py"
    )


def test_generate_system_prompts() -> None:
    assert generate_system(Lang.python) == GENERATE_SYSTEM and "pytest" in GENERATE_SYSTEM
    assert "xUnit" in generate_system(Lang.csharp) and "[Theory]" in generate_system(Lang.csharp)
    assert "JUnit" in generate_system(Lang.java)
    assert "Vitest" in generate_system(Lang.javascript)
    assert "`any`" in generate_system(Lang.typescript)
    assert all("test_code" in generate_system(lang) for lang in Lang)


CS_SOURCE = """namespace App;
public class Calc
{
    public int Abs(int x) { if (x < 0) { return -x; } return x; }
}
"""


def test_analyze_csharp_file(tmp_path: Path, fake_llm) -> None:
    file = tmp_path / "Calc.cs"
    file.write_text(CS_SOURCE)
    (tmp_path / "CalcTests.cs").write_text("class CalcTests {}")
    llm = fake_llm(CodeReview(summary="iyi", score=80, strengths=[], issues=[]))
    [result] = analyze(tmp_path, llm)
    assert result.static.language == "csharp"
    assert result.static.loc == 5 and result.static.max_complexity == 2
    prompt = llm.calls[0]["prompt"]
    assert "dil: C#" in prompt and "Lint bulguları (tq):" in prompt and "   4 | " in prompt
    assert '"language": "csharp"' in dump_json([result])
    console = Console(record=True, width=200)
    print_analysis(console, [result])
    assert "C#" in console.export_text()


def test_analyze_syntax_error_in_java(tmp_path: Path, fake_llm) -> None:
    file = tmp_path / "Broken.java"
    file.write_text("class Broken { void f( { }\n")
    report = analyze_file(file)
    assert report.syntax_error is not None and report.score == 0 and report.functions == []
    llm = fake_llm()
    [result] = analyze(file, llm)
    assert result.review is None and llm.calls == []


def test_review_prompt_python_keeps_ruff_findings(project: Path) -> None:
    static = analyze_file(project / "ugly.py")
    prompt = build_review_prompt(static, (project / "ugly.py").read_text())
    assert "dil: Python" in prompt and "Lint bulguları (ruff):" in prompt


def test_merge_lint_drops_duplicate_empty_catch() -> None:
    builtin = [
        LintFinding("TQ003", "Boş catch bloğu", 6),
        LintFinding("TQ003", "Boş catch bloğu", 9),
        LintFinding("TQ006", "TODO yorumu", 6),
    ]
    external = [
        LintFinding("PMD:EmptyCatchBlock", "Avoid empty CATCH blocks", 6),
        LintFinding("CA1822", "static olabilir", 2),
    ]
    merged = merge_lint(builtin, external)
    assert [(f.code, f.line) for f in merged] == [
        ("CA1822", 2),
        ("PMD:EmptyCatchBlock", 6),
        ("TQ006", 6),
        ("TQ003", 9),
    ]
    assert merge_lint([], []) == []


def test_analyze_merges_external_lint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cs = tmp_path / "Calc.cs"
    cs.write_text("class Calc { void F() { try { G(); } catch (Exception) { } } }\n")
    broken = tmp_path / "Broken.cs"
    broken.write_text("class Broken { void F( }\n")
    py = tmp_path / "mod.py"
    py.write_text("x = 1\n")
    seen: list[list[Path]] = []

    def fake(files: list[Path]) -> tuple[dict[Path, list[LintFinding]], list[str]]:
        seen.append(files)
        return (
            {
                cs.resolve(): [LintFinding("CA1822", "static", 1)],
                broken.resolve(): [LintFinding("CS1001", "x", 1)],
                py.resolve(): [LintFinding("X", "y", 1)],
            },
            ["Roslyn analizörleri"],
        )

    monkeypatch.setattr("testquality.analyzer.external_findings", fake)
    results = {r.static.path.name: r.static for r in analyze(tmp_path, None)}
    assert seen == [sorted([broken, cs, py])]
    assert [(f.code, f.line) for f in results["Calc.cs"].lint] == [("CA1822", 1), ("TQ003", 1)]
    assert results["Calc.cs"].lint_tools == ["tq", "Roslyn analizörleri"]
    assert results["Broken.cs"].lint == [] and results["Broken.cs"].lint_tools == ["tq"]
    assert all(f.code != "X" for f in results["mod.py"].lint)
    assert results["mod.py"].lint_tools == ["ruff"]

    seen.clear()
    analyze(tmp_path, None, external_lint=False)
    assert seen == []


def test_display_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    inside = [tmp_path / "a" / "X.cs", tmp_path / "b" / "Y.cs"]
    assert _display_paths(inside) == ["a/X.cs", "b/Y.cs"]
    outside = tmp_path.parent / f"{tmp_path.name}-dış"
    files = [outside / "MedTrack.Api" / "Program.cs", outside / "MedTrack.Core" / "Patient.cs"]
    assert _display_paths(files) == ["MedTrack.Api/Program.cs", "MedTrack.Core/Patient.cs"]
    assert _display_paths(files[:1]) == [str(files[0])]
    assert _display_paths([]) == []


def test_print_analysis_lists_lint_and_full_names(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    long_name = tmp_path / "MedTrack.Infrastructure" / "Repositories" / "PatientRepository.cs"
    long_name.parent.mkdir(parents=True)
    body = " ".join(f"// TODO {i}\n" for i in range(12))
    long_name.write_text(f"{body}class PatientRepository {{ }}\n")
    results = analyze(long_name.parent, None, external_lint=False)
    console = Console(record=True, width=100)
    print_analysis(console, results)
    text = console.export_text()
    assert "MedTrack.Infrastructure/Repositories/PatientRepository.cs" in text.replace("\n", "")
    assert "…" not in text
    assert "(tq)" in text and "satır 1: TQ006 TODO yorumu" in text
    assert "... ve 2 bulgu daha" in text
    assert text.count("TQ006") == 10
