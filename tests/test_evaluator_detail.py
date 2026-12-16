"""evaluator.py: puan ağırlıkları ve LLM istem içeriği."""

from pathlib import Path

import pytest

from testquality import evaluator
from testquality.evaluator import TestQualityReport, _review_prompt, evaluate
from testquality.languages import Lang
from testquality.mutation import Mutant, MutantResult, MutationReport
from testquality.runner import TestRun
from testquality.schemas import TestReview


def _mut(killed: int, total: int) -> MutationReport:
    results = [MutantResult(Mutant(i, i + 1, f"d{i}"), killed=i < killed) for i in range(total)]
    return MutationReport(results, total, 0.1)


def _review(score: int) -> TestReview:
    return TestReview(summary="s", score=score, missing_scenarios=[], weaknesses=[])


OK = TestRun(5, 0, 0, "", coverage=80.0)


@pytest.mark.parametrize(
    ("run", "mutation", "review", "expected"),
    [
        (OK, _mut(5, 10), _review(70), 65),  # .3*80 + .4*50 + .3*70 = 65
        (OK, None, None, 80),  # yalnızca kapsam
        (OK, _mut(5, 10), None, 63),  # (24 + 20) / 0.7 = 62.86
        (OK, None, _review(40), 60),  # (24 + 12) / 0.6
        (OK, _mut(0, 0), None, 80),  # mutant yok -> skor None, hesaba katılmaz
        (TestRun(5, 0, 0, "", coverage=None), None, _review(90), 90),
        (TestRun(5, 0, 0, "", coverage=None), None, None, 0),  # hiç bileşen yok
        (TestRun(5, 1, 0, "", coverage=100.0), _mut(10, 10), _review(100), 0),
    ],
)
def test_score(run, mutation, review, expected) -> None:
    assert TestQualityReport(run, mutation, review).score == expected


def test_review_prompt_contents() -> None:
    run = TestRun(1, 0, 0, "", coverage=75.0, missing_lines=list(range(1, 101)))
    p = _review_prompt("SRC", "TESTS", run, _mut(2, 30))
    assert "Kapsam: %75.0" in p
    assert f"Çalışmayan satırlar: {list(range(1, 81))}" in p
    assert "Mutasyon skoru: %6.7 (2/30 öldürüldü)" in p
    survivors = [line for line in p.splitlines() if "hayatta kalan" in line]
    assert len(survivors) == 25
    assert survivors[0] == "- hayatta kalan mutant, satır 3: d2"
    assert p.endswith("<source>\nSRC\n</source>\n\n<tests>\nTESTS\n</tests>")


def test_review_prompt_without_measurements() -> None:
    p = _review_prompt("S", "T", TestRun(0, 1, 0, ""), None)
    assert p.startswith("Kapsam: ölçülemedi\n")
    assert "Çalışmayan" not in p and "Mutasyon" not in p
    assert "Mutasyon" not in _review_prompt("S", "T", OK, _mut(0, 0))


def test_mutation_skipped_when_disabled_or_red(project: Path, monkeypatch) -> None:
    called: list[int] = []
    monkeypatch.setattr(evaluator, "run_mutation", lambda *a, **k: called.append(1))
    evaluate(project / "calc.py", [project / "test_calc_strong.py"], None, mutants=0)
    (project / "test_red.py").write_text("def test_x():\n    assert False\n")
    report = evaluate(project / "calc.py", [project / "test_red.py"], None, mutants=5)
    assert called == []
    assert report.mutation is None and report.score == 0


def test_options_are_forwarded(project: Path, monkeypatch) -> None:
    seen: dict[str, object] = {}

    def fake(*args, **kwargs):
        seen.update(kwargs)
        return _mut(1, 1)

    monkeypatch.setattr(evaluator, "run_mutation", fake)
    cb = lambda r: None  # noqa: E731
    evaluate(
        project / "calc.py",
        [project / "test_calc_strong.py"],
        None,
        mutants=7,
        workers=3,
        on_mutant=cb,
    )
    assert seen == {"max_mutants": 7, "workers": 3, "lang": Lang.python, "on_result": cb}


def test_llm_receives_all_test_files(project: Path, fake_llm) -> None:
    llm = fake_llm(_review(50))
    evaluate(
        project / "calc.py",
        [project / "test_calc_strong.py", project / "test_calc_weak.py"],
        llm,
        mutants=0,
        lang="en",
    )
    call = llm.calls[0]
    assert "# --- test_calc_strong.py ---" in call["prompt"]
    assert "# --- test_calc_weak.py ---" in call["prompt"]
    assert "(en)" in call["system"]
