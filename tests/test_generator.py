from pathlib import Path

from testquality.generator import generate_tests
from testquality.schemas import GeneratedTests

BROKEN = "from calc import clamp\n\ndef test_clamp():\n    assert clamp(5, 0, 10) == 6\n"
PARTIAL = "from calc import clamp\n\ndef test_clamp():\n    assert clamp(5, 0, 10) == 5\n"
FULL = (Path(__file__).parent / "fixtures" / "sample_project" / "test_calc_strong.py").read_text()


def test_feedback_loop_until_green_and_covered(project: Path, fake_llm) -> None:
    llm = fake_llm(
        GeneratedTests(test_code=BROKEN, notes="ilk deneme"),
        GeneratedTests(test_code=PARTIAL, notes="düzeltildi"),
        GeneratedTests(test_code=FULL, notes="kapsam tamamlandı"),
    )
    result = generate_tests(project / "calc.py", llm, max_rounds=5, coverage_target=95)

    assert [r.run.ok for r in result.rounds] == [False, True, True]
    assert result.final.coverage == 100.0
    assert result.test_file == (project / "tests" / "test_calc_generated.py").resolve()
    assert result.test_file.read_text() == FULL.rstrip() + "\n"

    first, second, third = (c["prompt"] for c in llm.calls)
    assert "import calc" in first
    assert ("başarısız" in second and "assert 6 == 5" in second) or "6" in second
    assert "Satır kapsamı" in third and ">>" in third


def test_stops_at_max_rounds(project: Path, fake_llm) -> None:
    llm = fake_llm(*(GeneratedTests(test_code=BROKEN, notes="") for _ in range(2)))
    result = generate_tests(
        project / "calc.py", llm, max_rounds=2, out=project / "t" / "test_out.py"
    )
    assert len(result.rounds) == 2
    assert not result.final.ok
    assert (project / "t" / "test_out.py").exists()


def test_existing_tests_are_included(project: Path, fake_llm) -> None:
    out = project / "test_existing.py"
    out.write_text(PARTIAL)
    llm = fake_llm(GeneratedTests(test_code=FULL, notes=""))
    generate_tests(project / "calc.py", llm, out=out, coverage_target=0)
    assert "<existing_tests>" in llm.calls[0]["prompt"]
