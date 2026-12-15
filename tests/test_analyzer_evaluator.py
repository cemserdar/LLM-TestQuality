from pathlib import Path

from testquality.analyzer import analyze, collect_python_files
from testquality.evaluator import evaluate
from testquality.report import analysis_markdown, dump_json, evaluation_markdown
from testquality.schemas import CodeReview, ReviewIssue, TestReview, TestWeakness


def _review(score: int) -> CodeReview:
    issue = ReviewIssue(
        line=12,
        severity="major",
        category="security",
        message="eval kullanımı",
        suggestion="ast.literal_eval kullan",
    )
    return CodeReview(summary="özet", score=score, strengths=["kısa"], issues=[issue])


def test_collect_skips_tests(project: Path) -> None:
    names = [p.name for p in collect_python_files(project)]
    assert names == ["calc.py", "ugly.py"]


def test_analyze_combines_scores(project: Path, fake_llm) -> None:
    llm = fake_llm(_review(50))
    [result] = analyze(project / "ugly.py", llm)
    assert result.score == round(0.6 * 50 + 0.4 * result.static.score)
    prompt = llm.calls[0]["prompt"]
    assert "S307" in prompt and "  12 | " in prompt
    assert "eval kullanımı" in analysis_markdown([result])
    assert '"score"' in dump_json([result])


def test_analyze_without_llm(project: Path) -> None:
    results = analyze(project, None)
    assert {r.static.path.name for r in results} == {"calc.py", "ugly.py"}
    assert all(r.review is None for r in results)


def test_evaluate_full(project: Path, fake_llm) -> None:
    review = TestReview(
        summary="iyi",
        score=80,
        missing_scenarios=["negatif sayılar"],
        weaknesses=[TestWeakness(test_name=None, problem="p", suggestion="s")],
    )
    llm = fake_llm(review)
    report = evaluate(
        project / "calc.py", [project / "test_calc_strong.py"], llm, mutants=10, workers=2
    )
    assert report.run.coverage == 100.0
    assert report.mutation is not None and report.mutation.score is not None
    assert "Mutasyon skoru" in llm.calls[0]["prompt"]
    assert 70 <= report.score <= 100
    assert "Genel puan" in evaluation_markdown(report)


def test_evaluate_weak_tests_score_low(project: Path) -> None:
    report = evaluate(
        project / "calc.py", [project / "test_calc_weak.py"], None, mutants=10, workers=2
    )
    # Kapsam yüksek olsa bile assertion olmadığı için mutantlar hayatta kalır.
    assert report.run.coverage is not None and report.run.coverage >= 80
    assert report.mutation is not None and report.mutation.score == 0
    assert report.score < 50
