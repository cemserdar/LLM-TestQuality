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
