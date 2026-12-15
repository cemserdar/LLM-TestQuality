from pathlib import Path

from testquality.runner import _parse_summary, find_project_root, module_name, run_pytest


def test_module_name(tmp_path: Path) -> None:
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    assert module_name(tmp_path / "src" / "pkg" / "mod.py", tmp_path) == "pkg.mod"
    assert module_name(tmp_path / "src" / "pkg" / "__init__.py", tmp_path) == "pkg"
    assert module_name(tmp_path / "tool.py", tmp_path) == "tool"


def test_find_project_root(project: Path) -> None:
    assert find_project_root(project / "calc.py") == project.resolve()


def test_parse_summary() -> None:
    assert _parse_summary("...\n3 failed, 7 passed, 1 error in 0.1s") == (7, 3, 1)
    assert _parse_summary("no tests ran in 0.01s") == (0, 0, 0)


def test_run_with_coverage(project: Path) -> None:
    run = run_pytest([project / "test_calc_strong.py"], project, target=project / "calc.py")
    assert run.ok, run.output
    assert run.passed == 12
    assert run.coverage == 100.0
    assert run.missing_lines == []


def test_failing_run(project: Path) -> None:
    (project / "test_bad.py").write_text("def test_x():\n    assert 1 == 2\n")
    run = run_pytest([project / "test_bad.py"], project)
    assert not run.ok
    assert run.failed == 1


def test_import_error_is_not_ok(project: Path) -> None:
    (project / "test_imp.py").write_text("import does_not_exist\n")
    run = run_pytest([project / "test_imp.py"], project)
    assert not run.ok
