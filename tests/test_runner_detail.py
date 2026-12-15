"""runner.py için sınır durumları: zaman aşımı, çıkış kodları, PYTHONPATH, coverage eşleşmesi."""

import json
import os
from pathlib import Path

import pytest

from testquality.runner import (
    TestRun,
    _coverage_for,
    _parse_summary,
    _python_path,
    find_project_root,
    run_pytest,
)


class TestOk:
    def test_defaults_and_ok(self) -> None:
        assert TestRun(1, 0, 0, "").ok
        assert TestRun(1, 0, 0, "").timed_out is False

    @pytest.mark.parametrize(
        "run",
        [
            TestRun(0, 0, 0, ""),
            TestRun(3, 1, 0, ""),
            TestRun(3, 0, 1, ""),
            TestRun(3, 0, 0, "", timed_out=True),
        ],
    )
    def test_not_ok(self, run: TestRun) -> None:
        assert not run.ok


class TestParseSummary:
    def test_only_last_three_lines_are_read(self) -> None:
        out = "test_x 9 failed oldu\nsatır\nsatır\n2 passed in 0.1s"
        assert _parse_summary(out) == (2, 0, 0)

    def test_plural_errors(self) -> None:
        assert _parse_summary("= 2 errors in 1s =") == (0, 0, 2)
        assert _parse_summary("1 passed, 1 error in 1s") == (1, 0, 1)

    def test_trailing_blank_lines(self) -> None:
        assert _parse_summary("4 passed in 1s\n\n\n\n") == (4, 0, 0)


class TestPaths:
    def test_root_fallback_without_markers(self, tmp_path: Path) -> None:
        f = tmp_path / "a" / "b.py"
        f.parent.mkdir()
        f.write_text("")
        root = find_project_root(f)
        assert root in {f.parent.resolve(), *f.parent.resolve().parents}
        if not any((p / ".git").exists() for p in tmp_path.resolve().parents):
            assert root == f.parent.resolve()

    def test_root_from_directory(self, project: Path) -> None:
        (project / "pkg").mkdir()
        assert find_project_root(project / "pkg") == project.resolve()

    def test_python_path_without_src(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PYTHONPATH", raising=False)
        assert _python_path(tmp_path) == str(tmp_path)

    def test_python_path_with_src_and_existing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "src").mkdir()
        monkeypatch.setenv("PYTHONPATH", "/var/x")
        assert _python_path(tmp_path).split(os.pathsep) == [
            str(tmp_path / "src"),
            str(tmp_path),
            "/var/x",
        ]


class TestRunPytest:
    def test_timeout(self, project: Path) -> None:
        (project / "test_slow.py").write_text(
            "import time\n\ndef test_slow():\n    print('başladı', flush=True)\n"
            "    time.sleep(30)\n"
        )
        run = run_pytest([project / "test_slow.py"], project, timeout=3, extra_args=["-s"])
        assert run.timed_out
        assert (run.passed, run.failed, run.errors) == (0, 0, 0)
        assert isinstance(run.output, str)
        assert not run.ok

    def test_timeout_without_output(self, project: Path) -> None:
        (project / "test_slow.py").write_text(
            "import time\n\ndef test_slow():\n    time.sleep(30)\n"
        )
        run = run_pytest([project / "test_slow.py"], project, timeout=2)
        assert run.timed_out
        assert isinstance(run.output, str)

    def test_failing_run_counts(self, project: Path) -> None:
        (project / "test_mix.py").write_text(
            "def test_a():\n    assert True\n\ndef test_b():\n    assert False\n"
        )
        run = run_pytest([project / "test_mix.py"], project)
        assert (run.passed, run.failed, run.errors) == (1, 1, 0)
        assert "assert False" in run.output

    def test_usage_error_is_one_error(self, project: Path) -> None:
        run = run_pytest(
            [project / "test_calc_strong.py"], project, extra_args=["--olmayan-secenek"]
        )
        assert run.errors == 1
        assert run.passed == 0
        assert "olmayan-secenek" in run.output

    def test_no_tests_collected(self, project: Path) -> None:
        (project / "test_empty.py").write_text("x = 1\n")
        run = run_pytest([project / "test_empty.py"], project)
        assert (run.passed, run.failed, run.errors) == (0, 0, 0)
        assert not run.ok

    def test_without_target_has_no_coverage(self, project: Path) -> None:
        run = run_pytest([project / "test_calc_strong.py"], project)
        assert run.ok
        assert run.coverage is None and run.missing_lines == []

    def test_partial_coverage_missing_lines(self, project: Path) -> None:
        run = run_pytest([project / "test_calc_weak.py"], project, target=project / "calc.py")
        assert run.coverage == 80.0
        assert run.missing_lines == [6, 8, 10]

    def test_pythonpath_is_passed_to_tests(self, project: Path) -> None:
        (project / "src" / "pkgx").mkdir(parents=True)
        (project / "src" / "pkgx" / "__init__.py").write_text("VALUE = 42\n")
        (project / "test_src.py").write_text(
            "from pkgx import VALUE\n\ndef test_v():\n    assert VALUE == 42\n"
        )
        assert run_pytest([project / "test_src.py"], project).ok


class TestCoverageFor:
    def _write(self, tmp_path: Path, files: dict[str, object]) -> Path:
        p = tmp_path / "cov.json"
        p.write_text(json.dumps({"files": files}))
        return p

    def test_picks_matching_file(self, tmp_path: Path) -> None:
        (tmp_path / "a.py").write_text("")
        (tmp_path / "b.py").write_text("")
        cov = self._write(
            tmp_path,
            {
                "a.py": {"summary": {"percent_covered": 10.0}, "missing_lines": [1]},
                "b.py": {"summary": {"percent_covered": 75.5}, "missing_lines": [3, 4]},
            },
        )
        assert _coverage_for(cov, tmp_path / "b.py", tmp_path) == (75.5, [3, 4])
        assert _coverage_for(cov, tmp_path / "a.py", tmp_path) == (10.0, [1])

    def test_not_measured_means_zero(self, tmp_path: Path) -> None:
        cov = self._write(tmp_path, {})
        assert _coverage_for(cov, tmp_path / "x.py", tmp_path) == (0.0, [])
        cov.write_text("{}")
        assert _coverage_for(cov, tmp_path / "x.py", tmp_path) == (0.0, [])


def test_relative_root_path(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regresyon: göreli kök dizinde --rootdir yanlış çözülüyor, kapsam ölçülemiyordu."""
    monkeypatch.chdir(project.parent)
    rel = Path(project.name)
    run = run_pytest([rel / "test_calc_strong.py"], rel, target=rel / "calc.py")
    assert run.ok and run.coverage == 100.0
