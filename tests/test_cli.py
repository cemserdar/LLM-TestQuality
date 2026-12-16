import json
from pathlib import Path

from typer.testing import CliRunner

from testquality.cli import app

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0 and "2.0.0" in result.output


def test_analyze_json(project: Path) -> None:
    result = runner.invoke(app, ["analyze", str(project / "calc.py"), "--no-llm", "-f", "json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["overall_score"] == 100
    assert data["files"][0]["score"] == 100


def test_analyze_min_score_fails(project: Path) -> None:
    result = runner.invoke(
        app, ["analyze", str(project / "ugly.py"), "--no-llm", "--min-score", "90"]
    )
    assert result.exit_code == 1


def test_evaluate_markdown_file(project: Path, tmp_path: Path) -> None:
    out = tmp_path / "rapor.md"
    result = runner.invoke(
        app,
        [
            "evaluate",
            str(project / "calc.py"),
            "-t",
            str(project / "test_calc_strong.py"),
            "--no-llm",
            "--mutants",
            "5",
            "-f",
            "markdown",
            "-o",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Mutasyon skoru" in out.read_text()


def test_analyze_mixed_language_folder(tmp_path: Path) -> None:
    (tmp_path / "Calc.cs").write_text("class Calc { int F(int x) { return x > 0 ? x : -x; } }")
    (tmp_path / "util.ts").write_text("export const f = (a: number) => a + 1;\n")
    (tmp_path / "Main.java").write_text("class Main { void run() {} }")
    result = runner.invoke(app, ["analyze", str(tmp_path), "--no-llm", "-f", "json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert sorted(d["static"]["language"] for d in data["files"]) == [
        "csharp",
        "java",
        "typescript",
    ]


def test_analyze_unsupported_file(tmp_path: Path) -> None:
    f = tmp_path / "main.go"
    f.write_text("package main")
    result = runner.invoke(app, ["analyze", str(f), "--no-llm"])
    assert result.exit_code == 2 and "Desteklenmeyen" in result.output


def test_analyze_empty_folder(tmp_path: Path) -> None:
    result = runner.invoke(app, ["analyze", str(tmp_path), "--no-llm"])
    assert result.exit_code == 1 and "bulunamadı" in result.output


def test_generate_without_csharp_test_project(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "App.sln").write_text("")
    src = tmp_path / "Calc.cs"
    src.write_text("class Calc {}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    result = runner.invoke(app, ["generate", str(src)])
    assert result.exit_code == 2 and "dotnet new xunit" in result.output


def test_evaluate_unsupported_file(tmp_path: Path) -> None:
    f = tmp_path / "main.go"
    f.write_text("package main")
    result = runner.invoke(app, ["evaluate", str(f), "-t", str(f), "--no-llm"])
    assert result.exit_code == 2 and "Desteklenmeyen" in result.output


def test_analyze_no_build_skips_external_linters(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "Calc.cs").write_text("class Calc {}")
    calls: list[object] = []
    monkeypatch.setattr(
        "testquality.analyzer.external_findings", lambda files: calls.append(files) or ({}, [])
    )
    assert runner.invoke(app, ["analyze", str(tmp_path), "--no-llm", "--no-build"]).exit_code == 0
    assert calls == []
    assert runner.invoke(app, ["analyze", str(tmp_path), "--no-llm"]).exit_code == 0
    assert len(calls) == 1
