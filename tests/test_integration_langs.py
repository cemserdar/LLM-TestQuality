"""Gerçek araç zincirleriyle uçtan uca testler: dotnet (xUnit + coverlet), Maven (JUnit 5 + JaCoCo)
ve Vitest (v8 coverage). Araç kurulu değilse ilgili testler atlanır. LLM yanıtları sahtedir."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from testquality.evaluator import evaluate
from testquality.generator import generate_tests
from testquality.mutation import IGNORE
from testquality.schemas import GeneratedTests

FIXTURES = Path(__file__).parent / "fixtures"
pytestmark = pytest.mark.integration


def _copy(name: str, tmp_path: Path) -> Path:
    dest = tmp_path / name
    shutil.copytree(FIXTURES / name, dest, ignore=IGNORE)
    return dest


@pytest.fixture(scope="session")
def ts_node_modules() -> Path:
    if shutil.which("npm") is None:
        pytest.skip("npm kurulu değil")
    root = FIXTURES / "ts_project"
    if not (root / "node_modules" / "vitest").is_dir():
        subprocess.run(
            ["npm", "ci", "--no-audit", "--no-fund"], cwd=root, check=True, capture_output=True
        )
    return root / "node_modules"


CASES = {
    "csharp": dict(
        tool="dotnet",
        source="Calc/Calculator.cs",
        weak="Calc.Tests/CalculatorWeakTests.cs",
        strong="Calc.Tests/CalculatorStrongTests.cs",
        generated="Calc.Tests/CalculatorGeneratedTests.cs",
        broken="namespace Calc.Tests;\npublic class CalculatorGeneratedTests { int x = ; }\n",
    ),
    "java": dict(
        tool="mvn",
        source="src/main/java/com/example/Calc.java",
        weak="src/test/java/com/example/CalcWeakTest.java",
        strong="src/test/java/com/example/CalcStrongTest.java",
        generated="src/test/java/com/example/CalcGeneratedTest.java",
        broken="package com.example;\nclass CalcGeneratedTest { int x = ; }\n",
    ),
    "ts": dict(
        tool="npx",
        source="src/calc.ts",
        weak="src/calc.weak.test.ts",
        strong="src/calc.strong.test.ts",
        generated="src/calc.generated.test.ts",
        broken="import { it } from 'vitest';\nit('x', () => { const = 1; });\n",
    ),
}
PROJECT = {"csharp": "csharp_project", "java": "java_project", "ts": "ts_project"}


@pytest.fixture(params=list(CASES))
def case(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Path, dict[str, str]]:
    spec = CASES[request.param]
    if shutil.which(spec["tool"]) is None:
        pytest.skip(f"{spec['tool']} kurulu değil")
    root = _copy(PROJECT[request.param], tmp_path)
    if request.param == "ts":
        (root / "node_modules").symlink_to(
            request.getfixturevalue("ts_node_modules"), target_is_directory=True
        )
    return root, spec


def test_weak_tests_score_low(case: tuple[Path, dict[str, str]]) -> None:
    root, spec = case
    report = evaluate(root / spec["source"], [root / spec["weak"]], None, mutants=6, workers=2)
    assert report.run.ok and report.run.passed == 1
    assert report.run.coverage is not None and 60 <= report.run.coverage < 100
    assert report.run.missing_lines
    assert report.mutation is not None and report.mutation.score == 0
    assert report.score < 50


def test_strong_tests_score_high(case: tuple[Path, dict[str, str]]) -> None:
    root, spec = case
    report = evaluate(root / spec["source"], [root / spec["strong"]], None, mutants=40, workers=3)
    assert report.run.ok and report.run.coverage == 100.0 and report.run.missing_lines == []
    assert report.mutation is not None and report.mutation.score is not None
    # Hayatta kalanlar yalnızca eşdeğer mutantlar (`value < low` -> `<=` aynı sonucu verir).
    assert report.mutation.score >= 75
    assert {m.description for m in report.mutation.survivors} <= {"`<` -> `<=`", "`>` -> `>=`"}
    assert report.score >= 80


def test_generate_recovers_from_compile_error(case: tuple[Path, dict[str, str]], fake_llm) -> None:
    root, spec = case
    generated = root / spec["generated"]
    good = (root / spec["strong"]).read_text()
    good = re.sub(r"\b(CalculatorStrongTests|CalcStrongTest)\b", generated.stem, good)
    llm = fake_llm(
        GeneratedTests(test_code=spec["broken"], notes="hatalı"),
        GeneratedTests(test_code=good, notes="düzeltildi"),
    )
    result = generate_tests(root / spec["source"], llm, max_rounds=3, coverage_target=95)
    assert result.test_file == generated.resolve()
    first, second = (r.run for r in result.rounds)
    assert not first.ok and (first.build_failed or first.errors)
    assert second.ok and second.coverage == 100.0
    prompt = llm.calls[1]["prompt"]
    assert "<output>" in prompt and "<tests>" in prompt


BAD_CSHARP = """namespace Calc;

public class Bad
{
    private int _unused;

    public string Name(string s)
    {
        try { return s.ToUpper(); } catch (Exception) { }
        return s;
    }
}
"""

BAD_JAVA = """package com.example;

public class Bad {
    private int unused;

    public void f(String s) {
        try { Integer.parseInt(s); } catch (Exception e) { }
    }
}
"""


@pytest.mark.parametrize(
    ("project", "tool", "bad", "generated", "expected"),
    [
        (
            "csharp_project",
            "dotnet",
            "Calc/Bad.cs",
            "Calc/Migrations/20240101_Init.cs",
            {"CS0169", "CA1822", "CA1304"},
        ),
        (
            "java_project",
            "mvn",
            "src/main/java/com/example/Bad.java",
            "src/main/java/com/example/generated/Api.java",
            {"PMD:UnusedPrivateField", "PMD:EmptyCatchBlock"},
        ),
    ],
)
def test_analyze_runs_project_linters(
    tmp_path: Path, project: str, tool: str, bad: str, generated: str, expected: set[str]
) -> None:
    from testquality.analyzer import analyze

    if shutil.which(tool) is None:
        pytest.skip(f"{tool} kurulu değil")
    root = _copy(project, tmp_path)
    (root / bad).write_text(BAD_CSHARP if bad.endswith(".cs") else BAD_JAVA)
    (root / generated).parent.mkdir(parents=True, exist_ok=True)
    (root / generated).write_text("// <auto-generated />\nclass Init {}\n")
    results = {r.static.path.name: r.static for r in analyze(root, None)}
    assert Path(generated).name not in results
    lint = results[Path(bad).name]
    codes = {f.code for f in lint.lint}
    assert expected <= codes, (codes, lint.lint_tools)
    assert "TQ003" in codes or any("catch" in f.message.lower() for f in lint.lint)
    assert len(lint.lint_tools) == 2 and lint.lint_tools[0] == "tq"
    assert lint.score < 100
