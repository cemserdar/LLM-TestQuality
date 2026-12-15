"""static.py için ayrıntılı ve sınır değer testleri."""

import subprocess
import textwrap
from pathlib import Path

import pytest

from testquality import static
from testquality.static import (
    FunctionMetric,
    LintFinding,
    StaticReport,
    _function_metrics,
    analyze_file,
    run_ruff,
)


def _report(loc: int = 1000, lint: int = 0, ccs: tuple[int, ...] = ()) -> StaticReport:
    return StaticReport(
        path=Path("x.py"),
        loc=loc,
        functions=[FunctionMetric(f"f{i}", i, cc, 1) for i, cc in enumerate(ccs)],
        lint=[LintFinding("F401", "m", 1) for _ in range(lint)],
    )


def _metrics(code: str) -> dict[str, FunctionMetric]:
    import ast

    return {m.name: m for m in _function_metrics(ast.parse(textwrap.dedent(code)))}


class TestAggregates:
    def test_empty_defaults(self) -> None:
        r = _report()
        assert r.avg_complexity == 1.0
        assert r.max_complexity == 1
        assert r.score == 100

    def test_avg_and_max(self) -> None:
        r = _report(ccs=(2, 4, 9))
        assert r.avg_complexity == 5.0
        assert r.max_complexity == 9


class TestScore:
    @pytest.mark.parametrize(
        ("lint", "loc", "expected"),
        [
            (0, 1000, 100),
            (3, 1000, 98),  # 1.5 ceza, 98.5 -> 98 (çifte yuvarlama)
            (20, 1000, 90),  # 20 bulgu / 1 kloc * 0.5 = 10 ceza
            (10, 500, 90),  # yoğunluk satır sayısına göre ölçeklenir
            (79, 1000, 60),  # 39.5 -> yuvarlama
            (80, 1000, 60),  # tavan 40
            (1000, 1000, 60),
            (1, 0, 60),  # loc=0 -> 1 satır sayılır, tavana takılır
        ],
    )
    def test_lint_penalty(self, lint: int, loc: int, expected: int) -> None:
        assert _report(loc=loc, lint=lint).score == expected

    @pytest.mark.parametrize(
        ("ccs", "expected"),
        [
            ((5,), 100),  # 5 ve altı ceza yok
            ((6,), 96),  # (6-5)*4
            ((5, 6), 98),  # ortalama 5.5 -> 2
            ((12,), 72),  # 28 ceza
            ((13,), 70),  # 32 -> tavan 30
            ((15,), 70),  # 15 "sıcak" sayılmaz
            ((16,), 65),  # 16 sıcak: +5
        ],
    )
    def test_complexity_penalty(self, ccs: tuple[int, ...], expected: int) -> None:
        assert _report(ccs=ccs).score == expected

    def test_hot_penalty_is_capped(self) -> None:
        # ortalama 20 -> 30 ceza, 5 sıcak fonksiyon -> 25 ama tavan 20
        assert _report(ccs=(20,) * 5).score == 50

    def test_score_never_negative(self) -> None:
        assert _report(loc=10, lint=500, ccs=(40,) * 10).score == 10

    def test_syntax_error_zero(self) -> None:
        r = _report()
        r.syntax_error = "x"
        assert r.score == 0


class TestComplexity:
    def test_branch_kinds(self) -> None:
        m = _metrics(
            """
            def plain():
                return 1

            def branches(x):
                if x:
                    pass
                for _ in x:
                    pass
                while x:
                    break
                y = 1 if x else 2
                try:
                    pass
                except ValueError:
                    pass
                with open(x):
                    pass
                assert x
                return [i for i in x]

            def boolops(a, b, c):
                return a and b and c or a

            def matching(x):
                match x:
                    case 1:
                        return 1
                    case _:
                        return 2

            async def asyncy(x):
                async for _ in x:
                    pass
                async with x:
                    pass
            """
        )
        assert m["plain"].complexity == 1
        # if, for, while, ifexp, except, with, assert, comprehension = 8
        assert m["branches"].complexity == 9
        # (a and b and c) -> +2, (... or a) -> +1
        assert m["boolops"].complexity == 4
        assert m["matching"].complexity == 3
        assert m["asyncy"].complexity == 3

    def test_nested_function_measured_separately(self) -> None:
        m = _metrics(
            """
            def outer(x):
                def inner(y):
                    if y:
                        return 1
                    return 2
                return inner(x)
            """
        )
        assert m["outer"].complexity == 1
        assert m["inner"].complexity == 2

    def test_lines_and_length(self) -> None:
        m = _metrics("\n\ndef a():\n    x = 1\n    return x\n\ndef b(): return 1\n")
        assert (m["a"].line, m["a"].length) == (3, 3)
        assert (m["b"].line, m["b"].length) == (7, 1)
        assert [
            f.name
            for f in _function_metrics(__import__("ast").parse("def z(): pass\ndef y(): pass"))
        ] == ["z", "y"]


class TestAnalyzeFile:
    def test_loc_ignores_blank_and_comment_lines(self, tmp_path: Path) -> None:
        f = tmp_path / "m.py"
        f.write_text("# yorum\n\nx = 1\n   # girintili yorum\ny = 2  # satır sonu\nz = 3\n\n")
        assert analyze_file(f).loc == 3

    def test_lint_findings_have_line_and_message(self, project: Path) -> None:
        report = analyze_file(project / "ugly.py")
        f401 = next(f for f in report.lint if f.code == "F401")
        assert f401.line == 1
        assert "os" in f401.message

    def test_ruff_bad_json(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], 0, stdout="not json", stderr="")

        monkeypatch.setattr(static.subprocess, "run", fake_run)
        assert run_ruff(tmp_path / "x.py") == []

    def test_ruff_null_code_and_empty_output(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        outputs = iter(['[{"code": null, "message": "syntax", "location": {"row": 3}}]', ""])

        def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], 0, stdout=next(outputs), stderr="")

        monkeypatch.setattr(static.subprocess, "run", fake_run)
        assert run_ruff(tmp_path / "x.py") == [LintFinding("E999", "syntax", 3)]
        assert run_ruff(tmp_path / "x.py") == []

    def test_syntax_error_message(self, tmp_path: Path) -> None:
        f = tmp_path / "bad.py"
        f.write_text("x = 1\ndef broken(:\n")
        report = analyze_file(f)
        assert report.syntax_error is not None and "satır 2" in report.syntax_error
        assert report.functions == [] and report.lint == []
