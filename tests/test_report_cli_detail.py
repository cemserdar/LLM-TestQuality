"""report.py ve cli.py: eşikler, varsayılanlar ve çıktı kanalları."""

from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from testquality import cli
from testquality.analyzer import analyze
from testquality.cli import app
from testquality.evaluator import TestQualityReport
from testquality.generator import GenerationResult, Round
from testquality.mutation import MutationReport
from testquality.report import (
    _color,
    _display_path,
    dump_json,
    evaluation_markdown,
    print_analysis,
    print_evaluation,
    to_jsonable,
)
from testquality.runner import TestRun
from testquality.schemas import TestReview

runner = CliRunner()


@pytest.mark.parametrize(
    ("score", "color"),
    [(100, "green"), (80, "green"), (79.9, "yellow"), (60, "yellow"), (59.9, "red"), (0, "red")],
)
def test_color_thresholds(score: float, color: str) -> None:
    assert _color(score) == color


def test_json_helpers() -> None:
    review = TestReview(summary="ü", score=1, missing_scenarios=[], weaknesses=[])
    assert to_jsonable(review) == review.model_dump()
    text = dump_json({"a": "ğüş", "b": [1]})
    assert "ğüş" in text
    assert text.startswith('{\n  "a"')


def test_display_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x").mkdir()
    assert _display_path(tmp_path / "x" / "a.py") == "x/a.py"
    outside = Path("/") / "baska" / "b.py"
    assert _display_path(outside) == str(outside)


def test_footer_only_for_multiple_files(project: Path) -> None:
    def render(path: Path) -> str:
        console = Console(record=True, width=200, color_system=None)
        print_analysis(console, analyze(path, None))
        return console.export_text()

    assert "Genel" not in render(project / "calc.py")
    assert "Genel" in render(project)


def _report(run: TestRun, mutation: MutationReport | None = None) -> TestQualityReport:
    return TestQualityReport(run, mutation, None)


def test_empty_mutation_report_is_hidden() -> None:
    report = _report(TestRun(1, 0, 0, "", coverage=50.0), MutationReport([], 0, 0.0))
    console = Console(record=True, width=200, color_system=None)
    print_evaluation(console, report)
    assert "Mutasyon" not in console.export_text()
    assert "Mutasyon" not in evaluation_markdown(report)


def test_failed_output_is_truncated() -> None:
    run = TestRun(0, 1, 0, "A" * 5000 + "SON")
    console = Console(record=True, width=10000, color_system=None)
    print_evaluation(console, _report(run))
    tail = console.export_text().split("Testler geçmedi:\n")[1]
    assert tail.strip().endswith("SON")
    assert tail.count("A") == 2997


class TestCliDefaults:
    def test_no_args_shows_help(self) -> None:
        result = runner.invoke(app, [])
        assert "analyze" in result.output and "evaluate" in result.output

    def test_generate_defaults_and_round_output(self, project: Path, monkeypatch) -> None:
        seen: dict[str, object] = {}

        def fake_generate(source, llm, **kwargs):
            seen.update(kwargs)
            rnd = Round(1, TestRun(1, 0, 0, ""), "")
            kwargs["on_round"](rnd)
            return GenerationResult(project / "t.py", [rnd])

        monkeypatch.setattr(cli, "generate_tests", fake_generate)
        monkeypatch.setattr(cli, "_llm", lambda m, e: object())
        result = runner.invoke(app, ["generate", str(project / "calc.py")])
        assert result.exit_code == 0
        assert (seen["max_rounds"], seen["coverage_target"], seen["out"]) == (3, 90.0, None)
        assert "kapsam -" in result.stderr
        assert "Tur 1" not in result.stdout

    def test_evaluate_defaults(self, project: Path, monkeypatch) -> None:
        seen: dict[str, object] = {}

        def fake_evaluate(source, tests, llm, **kwargs):
            seen.update(kwargs)
            seen["llm"] = llm
            return _report(TestRun(1, 0, 0, "", coverage=100.0))

        monkeypatch.setattr(cli, "evaluate", fake_evaluate)
        result = runner.invoke(
            app,
            [
                "evaluate",
                str(project / "calc.py"),
                "-t",
                str(project / "test_calc_strong.py"),
                "--no-llm",
            ],
        )
        assert result.exit_code == 0
        assert (seen["mutants"], seen["workers"], seen["lang"], seen["llm"]) == (30, 4, "tr", None)

    def test_min_score_is_inclusive(self, project: Path) -> None:
        ok = runner.invoke(
            app, ["analyze", str(project / "calc.py"), "--no-llm", "--min-score", "100"]
        )
        assert ok.exit_code == 0
        ev = runner.invoke(
            app,
            [
                "evaluate",
                str(project / "calc.py"),
                "-t",
                str(project / "test_calc_strong.py"),
                "--no-llm",
                "--mutants",
                "0",
                "--min-score",
                "100",
            ],
        )
        assert ev.exit_code == 0, ev.output
        ev = runner.invoke(
            app,
            [
                "evaluate",
                str(project / "calc.py"),
                "-t",
                str(project / "test_calc_weak.py"),
                "--no-llm",
                "--mutants",
                "0",
                "--min-score",
                "81",
            ],
        )
        assert ev.exit_code == 1

    def test_text_format_with_output_writes_markdown(self, project: Path, tmp_path: Path) -> None:
        out = tmp_path / "r.md"
        result = runner.invoke(
            app, ["analyze", str(project / "calc.py"), "--no-llm", "-o", str(out)]
        )
        assert result.exit_code == 0
        assert out.read_text().startswith("# Kod kalitesi raporu")
        assert "Rapor yazıldı" in result.stderr
        assert "Rapor yazıldı" not in result.stdout

    def test_stdout_is_not_parsed_as_markup(self, project: Path, monkeypatch, fake_llm) -> None:
        from testquality.schemas import CodeReview

        review = CodeReview(summary="[bold]ham metin[/bold]", score=90, strengths=[], issues=[])
        monkeypatch.setattr(cli, "_llm", lambda m, e: fake_llm(review))
        result = runner.invoke(app, ["analyze", str(project / "calc.py"), "-f", "markdown"])
        assert "[bold]ham metin[/bold]" in result.stdout


@pytest.mark.parametrize(
    ("tests", "threshold", "code"),
    [
        ("test_calc_strong.py", 80, 0),
        ("test_calc_strong.py", 100, 1),  # eşdeğer mutantlar yüzünden %85.7
        ("test_calc_weak.py", 1, 1),
        ("test_calc_weak.py", 0, 0),
    ],
)
def test_min_mutation_gate(project: Path, tests: str, threshold: float, code: int) -> None:
    result = runner.invoke(
        app,
        [
            "evaluate",
            str(project / "calc.py"),
            "-t",
            str(project / tests),
            "--no-llm",
            "--mutants",
            "100",
            "--min-mutation",
            str(threshold),
        ],
    )
    assert result.exit_code == code, result.output


def test_min_mutation_without_mutation_run_fails(project: Path) -> None:
    result = runner.invoke(
        app,
        [
            "evaluate",
            str(project / "calc.py"),
            "-t",
            str(project / "test_calc_strong.py"),
            "--no-llm",
            "--mutants",
            "0",
            "--min-mutation",
            "50",
        ],
    )
    assert result.exit_code == 1
    assert "%0.0 < %50.0" in result.stderr
