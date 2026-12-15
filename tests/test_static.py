from pathlib import Path

from testquality.static import analyze_file


def test_clean_file_scores_high(project: Path) -> None:
    report = analyze_file(project / "calc.py")
    assert report.syntax_error is None
    assert [f.name for f in report.functions] == ["clamp", "is_even", "total"]
    assert report.functions[0].complexity == 4
    assert report.lint == []
    assert report.score == 100


def test_ugly_file_is_penalised(project: Path) -> None:
    report = analyze_file(project / "ugly.py")
    codes = {f.code for f in report.lint}
    assert "F401" in codes  # kullanılmayan import
    assert "S307" in codes  # eval
    assert report.max_complexity >= 9
    assert report.score < 70


def test_syntax_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("def broken(:\n")
    report = analyze_file(bad)
    assert report.syntax_error
    assert report.score == 0
