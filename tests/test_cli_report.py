"""CLI komutları uçtan uca (sahte LLM ile) ve rapor çıktıları; FinanceAI denemesindeki
hataların regresyon testleri de buradadır."""

import json
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from testquality import cli
from testquality.analyzer import FileQuality, analyze, overall_score
from testquality.cli import app
from testquality.evaluator import evaluate
from testquality.llm import AUTH_HELP, LLMError
from testquality.report import print_analysis, print_evaluation, print_generation, to_jsonable
from testquality.schemas import (
    CodeReview,
    GeneratedTests,
    ReviewIssue,
    TestReview,
    TestWeakness,
)
from testquality.static import StaticReport

runner = CliRunner()
STRONG = (Path(__file__).parent / "fixtures" / "sample_project" / "test_calc_strong.py").read_text()


def _review() -> CodeReview:
    return CodeReview(
        summary="İNCELEME-ÖZETİ",
        score=40,
        strengths=[],
        issues=[
            ReviewIssue(
                line=None, severity="info", category="design", message="I-MSG", suggestion="I-SUG"
            ),
            ReviewIssue(
                line=3, severity="critical", category="bug", message="C-MSG", suggestion="C-SUG"
            ),
        ],
    )


def _record() -> Console:
    return Console(record=True, width=200, color_system=None)


@pytest.fixture
def use_llm(monkeypatch: pytest.MonkeyPatch, fake_llm):
    def install(*responses):
        llm = fake_llm(*responses)
        monkeypatch.setattr(cli, "_llm", lambda model, effort: llm)
        return llm

    return install


class TestAnalyzeOutput:
    def test_overall_score_is_loc_weighted(self) -> None:
        def fq(loc: int, score_lint: int) -> FileQuality:
            from testquality.static import LintFinding

            r = StaticReport(Path("a.py"), loc, lint=[LintFinding("X", "m", 1)] * score_lint)
            return FileQuality(r, None)

        a, b = fq(1000, 0), fq(3000, 240)  # puanlar 100 ve 60
        assert (a.score, b.score) == (100, 60)
        assert overall_score([a, b]) == 70
        assert overall_score([]) == 0
        assert overall_score([fq(0, 0)]) == 100

    def test_table_shows_full_paths_and_overall_row(self, project: Path, monkeypatch) -> None:
        deep = project / "cok_uzun_klasor_adi" / "daha_da_uzun_alt_klasor"
        deep.mkdir(parents=True)
        (deep / "cok_uzun_bir_modul_adi_ornegi.py").write_text("x = 1\n")
        monkeypatch.chdir(project)
        console = _record()
        print_analysis(console, analyze(Path("."), None))
        text = console.export_text()
        assert "cok_uzun_bir_modul_adi_ornegi.py" in text.replace("\n", "").replace(
            "│", ""
        ).replace(" ", "")
        assert "Genel (satır ağırlıklı)" in text
        assert "…" not in text

    def test_review_details_are_printed_by_severity(self, project: Path, fake_llm) -> None:
        console = _record()
        print_analysis(console, analyze(project / "ugly.py", fake_llm(_review())))
        text = console.export_text()
        assert "İNCELEME-ÖZETİ" in text
        assert text.index("C-MSG") < text.index("I-MSG")
        assert "satır 3" in text and "genel" in text and "→ C-SUG" in text

    def test_syntax_error_is_reported(self, tmp_path: Path) -> None:
        (tmp_path / "bad.py").write_text("def (:\n")
        console = _record()
        print_analysis(console, analyze(tmp_path, None))
        assert "sözdizimi hatası" in console.export_text()

    def test_cli_text_and_markdown(self, project: Path, use_llm, tmp_path: Path) -> None:
        use_llm(_review())
        result = runner.invoke(app, ["analyze", str(project / "ugly.py")])
        assert result.exit_code == 0, result.output
        assert "C-MSG" in result.stdout
        use_llm(_review())
        out = tmp_path / "r.md"
        result = runner.invoke(
            app, ["analyze", str(project / "ugly.py"), "-f", "markdown", "-o", str(out)]
        )
        md = out.read_text()
        assert "**critical** (bug, satır 3): C-MSG" in md and "(design, genel)" in md
        assert "Genel puan:" in md

    def test_cli_empty_dir(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["analyze", str(tmp_path), "--no-llm"])
        assert result.exit_code == 1

    def test_cli_llm_error_exit_2(self, project: Path, monkeypatch) -> None:
        class Broken:
            def structured(self, **kwargs):
                raise LLMError(AUTH_HELP)

        monkeypatch.setattr(cli, "_llm", lambda m, e: Broken())
        result = runner.invoke(app, ["analyze", str(project / "calc.py")])
        assert result.exit_code == 2
        assert "Traceback" not in result.output


class TestGenerateCli:
    def test_success(self, project: Path, use_llm) -> None:
        use_llm(GeneratedTests(test_code=STRONG, notes="MODEL-NOTU"))
        result = runner.invoke(app, ["generate", str(project / "calc.py")])
        assert result.exit_code == 0, result.output
        assert "MODEL-NOTU" in result.stdout
        assert "12 geçen / 0 başarısız" in result.stdout
        assert "Tur 1" in result.output

    def test_failure_exit_1(self, project: Path, use_llm) -> None:
        use_llm(GeneratedTests(test_code="def test_x():\n    assert False\n", notes=""))
        result = runner.invoke(app, ["generate", str(project / "calc.py"), "--rounds", "1"])
        assert result.exit_code == 1
        assert "başarısız" in result.stdout

    def test_missing_api_key_is_friendly(self, project: Path, monkeypatch, tmp_path: Path) -> None:
        """Regresyon: API anahtarı yokken TypeError traceback yerine Türkçe mesaj."""
        for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        result = runner.invoke(app, ["generate", str(project / "calc.py")])
        assert result.exit_code == 2
        assert "ant auth login" in result.output
        assert not isinstance(result.exception, TypeError)

    def test_print_generation_without_coverage(self, project: Path, fake_llm) -> None:
        from testquality.generator import GenerationResult, Round
        from testquality.runner import TestRun

        result = GenerationResult(project / "t.py", [Round(1, TestRun(1, 0, 0, ""), "")])
        console = _record()
        print_generation(console, result)
        assert "kapsam -" in console.export_text()


class TestEvaluate:
    def test_text_output_with_review(self, project: Path, use_llm) -> None:
        use_llm(
            TestReview(
                summary="DEĞERLENDİRME",
                score=50,
                missing_scenarios=["EKSİK"],
                weaknesses=[
                    TestWeakness(test_name="test_smoke", problem="ZAYIF", suggestion="ÖNERİ"),
                    TestWeakness(test_name=None, problem="GENEL", suggestion="X"),
                ],
            )
        )
        result = runner.invoke(
            app,
            [
                "evaluate",
                str(project / "calc.py"),
                "-t",
                str(project / "test_calc_weak.py"),
                "--mutants",
                "4",
            ],
        )
        assert result.exit_code == 0, result.output
        out = result.stdout
        for text in (
            "DEĞERLENDİRME",
            "eksik senaryo: EKSİK",
            "test_smoke: ZAYIF",
            "→ ÖNERİ",
            "Hayatta kalan",
        ):
            assert text in out

    def test_red_tests_and_min_score(self, project: Path) -> None:
        (project / "test_red.py").write_text("def test_x():\n    assert False\n")
        result = runner.invoke(
            app,
            [
                "evaluate",
                str(project / "calc.py"),
                "-t",
                str(project / "test_red.py"),
                "--no-llm",
                "--min-score",
                "1",
            ],
        )
        assert result.exit_code == 1
        assert "Testler geçmedi" in result.stdout

    def test_json_output(self, project: Path) -> None:
        result = runner.invoke(
            app,
            [
                "evaluate",
                str(project / "calc.py"),
                "-t",
                str(project / "test_calc_strong.py"),
                "--no-llm",
                "--mutants",
                "3",
                "-f",
                "json",
            ],
        )
        data = json.loads(result.stdout)
        assert data["score"] == 100
        assert data["mutation"]["score"] == 100.0
        assert len(data["mutation"]["results"]) == 3

    def test_tests_outside_project(self, project: Path, tmp_path: Path) -> None:
        """Regresyon: proje dışındaki test dosyası ValueError ile çöküyordu."""
        outside = tmp_path / "disarida"
        outside.mkdir()
        (outside / "test_calc_strong.py").write_text(STRONG)
        report = evaluate(
            project / "calc.py", [outside / "test_calc_strong.py"], None, mutants=6, workers=2
        )
        assert report.run.ok
        assert report.mutation is not None and report.mutation.score == 100.0

    def test_no_coverage_file_left_behind(self, project: Path) -> None:
        """Regresyon: analiz edilen projede `.coverage` dosyası kalıyordu."""
        evaluate(project / "calc.py", [project / "test_calc_strong.py"], None, mutants=2)
        leftovers = [p.name for p in project.rglob(".coverage*")]
        assert leftovers == []

    def test_print_evaluation_minimal(self) -> None:
        from testquality.evaluator import TestQualityReport
        from testquality.runner import TestRun

        console = _record()
        print_evaluation(console, TestQualityReport(TestRun(1, 0, 0, ""), None, None))
        text = console.export_text()
        assert "Satır kapsamı" in text and "Mutasyon" not in text


def test_to_jsonable_handles_nested_types() -> None:
    assert to_jsonable({"p": Path("a/b"), "t": (1, 2)}) == {"p": "a/b", "t": [1, 2]}


def test_evaluate_llm_error_exit_2(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def structured(self, **kwargs):
            raise LLMError("API hatası (500): x")

    monkeypatch.setattr(cli, "_llm", lambda m, e: Broken())
    result = runner.invoke(
        app,
        [
            "evaluate",
            str(project / "calc.py"),
            "-t",
            str(project / "test_calc_strong.py"),
            "--mutants",
            "0",
        ],
    )
    assert result.exit_code == 2
    assert "API hatası" in result.output


def test_evaluation_markdown_with_survivors_and_review(project: Path, fake_llm) -> None:
    from testquality.report import evaluation_markdown

    review = TestReview(
        summary="ÖZET",
        score=10,
        missing_scenarios=["S1"],
        weaknesses=[TestWeakness(test_name=None, problem="P1", suggestion="Ö1")],
    )
    report = evaluate(
        project / "calc.py", [project / "test_calc_weak.py"], fake_llm(review), mutants=3
    )
    md = evaluation_markdown(report)
    assert "- hayatta kalan (satır" in md
    assert "## LLM değerlendirmesi" in md and "- Eksik senaryo: S1" in md
    assert "- Zayıflık: P1 → Ö1" in md
    assert "Satır kapsamı: %80.0" in md
