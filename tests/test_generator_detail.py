"""generator.py: istem içerikleri, durma koşulları ve sınır değerleri."""

from pathlib import Path

from testquality import toolchains
from testquality.generator import (
    MAX_OUTPUT_CHARS,
    _feedback_prompt,
    _initial_prompt,
    _with_lines,
    default_test_path,
    generate_tests,
)
from testquality.runner import TestRun
from testquality.schemas import GeneratedTests

PASS = "from calc import clamp\n\ndef test_clamp():\n    assert clamp(5, 0, 10) == 5\n"
FAIL = "def test_x():\n    assert False\n"


def test_with_lines_numbering_and_marks() -> None:
    assert _with_lines("a\nb\nc", {2}) == "     1 | a\n>>   2 | b\n     3 | c"
    assert _with_lines("a") == "     1 | a"
    assert _with_lines("") == ""


def test_initial_prompt() -> None:
    p = _initial_prompt("x = 1", "BAĞLAM: import pkg.mod", None)
    assert p.startswith("BAĞLAM: import pkg.mod\n\n")
    assert "<source>\n     1 | x = 1\n</source>" in p
    assert "existing_tests" not in p
    assert "<existing_tests>\nOLD\n</existing_tests>" in _initial_prompt("x", "m", "OLD")
    assert "existing_tests" not in _initial_prompt("x", "m", "")


class TestFeedbackPrompt:
    def test_failure_only(self) -> None:
        run = TestRun(0, 1, 0, "E" * (MAX_OUTPUT_CHARS + 100) + "SON", coverage=None)
        p = _feedback_prompt("x = 1", "m", "CODE", run, 90)
        assert "başarısız" in p
        assert "<tests>\nCODE\n</tests>" in p
        assert "Satır kapsamı" not in p
        out = p.split("<output>\n")[1].split("\n</output>")[0]
        assert len(out) == MAX_OUTPUT_CHARS and out.endswith("SON")

    def test_coverage_only_marks_missing_lines(self) -> None:
        run = TestRun(2, 0, 0, "ok", coverage=50.0, missing_lines=[2])
        p = _feedback_prompt("a\nb", "m", "CODE", run, 90)
        assert "başarısız" not in p
        assert "%50.0; hedef %90" in p
        assert ">>   2 | b" in p and "     1 | a" in p

    def test_coverage_at_target_is_enough(self) -> None:
        run = TestRun(2, 0, 0, "ok", coverage=90.0)
        assert "Satır kapsamı" not in _feedback_prompt("a", "m", "C", run, 90)


def test_default_test_path(tmp_path: Path) -> None:
    assert default_test_path(tmp_path / "x" / "mod.py", tmp_path) == (
        tmp_path / "tests" / "test_mod_generated.py"
    )


def test_stops_when_coverage_exactly_hits_target(project: Path, fake_llm, monkeypatch) -> None:
    monkeypatch.setattr(
        toolchains, "run_pytest", lambda *a, **k: TestRun(1, 0, 0, "", coverage=90.0)
    )
    llm = fake_llm(GeneratedTests(test_code=PASS, notes="n"))
    calls: list[int] = []
    result = generate_tests(
        project / "calc.py", llm, coverage_target=90.0, on_round=lambda r: calls.append(r.number)
    )
    assert calls == [1]
    assert result.rounds[0].notes == "n"


def test_continues_below_target(project: Path, fake_llm, monkeypatch) -> None:
    monkeypatch.setattr(
        toolchains, "run_pytest", lambda *a, **k: TestRun(1, 0, 0, "", coverage=89.9)
    )
    llm = fake_llm(*(GeneratedTests(test_code=PASS, notes="") for _ in range(2)))
    assert len(generate_tests(project / "calc.py", llm, max_rounds=2).rounds) == 2


def test_default_three_rounds(project: Path, fake_llm) -> None:
    llm = fake_llm(*(GeneratedTests(test_code=FAIL, notes="") for _ in range(3)))
    result = generate_tests(project / "calc.py", llm)
    assert [r.number for r in result.rounds] == [1, 2, 3]
    assert not llm.responses


def test_green_without_coverage_info_stops(project: Path, fake_llm, monkeypatch) -> None:
    monkeypatch.setattr(
        toolchains, "run_pytest", lambda *a, **k: TestRun(1, 0, 0, "", coverage=None)
    )
    llm = fake_llm(GeneratedTests(test_code=PASS, notes=""))
    assert len(generate_tests(project / "calc.py", llm).rounds) == 1


def test_creates_nested_output_dirs(project: Path, fake_llm) -> None:
    out = project / "a" / "b" / "c" / "test_x.py"
    llm = fake_llm(GeneratedTests(test_code=PASS + "\n\n\n", notes=""))
    generate_tests(project / "calc.py", llm, out=out, coverage_target=0)
    assert out.read_text() == PASS
