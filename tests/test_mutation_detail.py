"""mutation.py: her operatörün tam çıktısı, rapor hesapları ve çalıştırıcı ayrıntıları
(alt süreçler sahte run_pytest ile değiştirilerek hızlı ve deterministik test edilir)."""

import inspect
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from testquality import mutation
from testquality.mutation import (
    Mutant,
    MutantResult,
    MutationReport,
    find_mutants,
    mutate,
    run_mutation,
    select_mutants,
)
from testquality.runner import TestRun


def _all(source: str) -> dict[str, str]:
    return {m.description: mutate(source, m.index) for m in find_mutants(source)}


class TestOperators:
    def test_not_is_removed_other_unary_kept(self) -> None:
        assert _all("y = not a\nz = -b\n") == {"`not` kaldırıldı": "y = a\nz = -b"}

    def test_bool_and_int_constants(self) -> None:
        out = _all("a = True\nb = False\nc = 5\n")
        assert out["`True` -> `False`"] == "a = False\nb = False\nc = 5"
        assert out["`False` -> `True`"] == "a = True\nb = True\nc = 5"
        assert out["`5` -> `6`"] == "a = True\nb = False\nc = 6"
        assert len(out) == 3

    def test_floats_and_strings_untouched(self) -> None:
        assert find_mutants('x = 1.5\ny = "s"\n') == []

    def test_return_rules(self) -> None:
        source = (
            "def f(x):\n    if x:\n        return\n    if x:\n        return None\n    return x\n"
        )
        returns = [m for m in find_mutants(source) if "return" in m.description]
        assert len(returns) == 1 and returns[0].line == 6
        assert mutate(source, returns[0].index).endswith("return None")

    def test_augassign_unknown_operator_skipped(self) -> None:
        assert [m.description for m in find_mutants("x |= y\nx -= y\n")] == ["`Sub=` -> `Add=`"]
        assert mutate("x -= y\n", 0) == "x += y"

    def test_main_guard_kept_while_other_code_mutates(self) -> None:
        source = 'if __name__ == "__main__":\n    x = a < b\n'
        out = _all(source)
        assert list(out) == ["`Lt` -> `LtE`"]
        assert out["`Lt` -> `LtE`"] == "if __name__ == '__main__':\n    x = a <= b"

    def test_module_docstring_kept(self) -> None:
        source = '"""Modül belgesi 1 < 2."""\nx = 1\n'
        out = _all(source)
        assert list(out) == ["`1` -> `2`"]
        assert out["`1` -> `2`"].startswith('"""Modül belgesi 1 < 2."""')

    def test_line_numbers(self) -> None:
        mutants = find_mutants("a = 1\n\nb = 2\n")
        assert [(m.index, m.line) for m in mutants] == [(0, 1), (1, 3)]

    def test_compare_chain_each_operator(self) -> None:
        out = _all("r = a < b == c\n")
        assert out["`Lt` -> `LtE`"] == "r = a <= b == c"
        assert out["`Eq` -> `NotEq`"] == "r = a < b != c"


class TestReport:
    def _report(self, kills: list[bool]) -> MutationReport:
        results = [MutantResult(Mutant(i, i, f"m{i}"), k) for i, k in enumerate(kills)]
        return MutationReport(results, len(kills) + 5, 1.0)

    def test_score_killed_survivors(self) -> None:
        r = self._report([True, False, True])
        assert r.killed == 2
        assert r.score == pytest.approx(200 / 3)
        assert r.survivors == [Mutant(1, 1, "m1")]

    def test_empty(self) -> None:
        r = self._report([])
        assert (r.killed, r.score, r.survivors) == (0, None, [])

    def test_dataclass_defaults(self) -> None:
        assert MutantResult(Mutant(0, 0, ""), True).timed_out is False
        with pytest.raises(FrozenInstanceError):
            Mutant(0, 0, "").line = 3  # type: ignore[misc]
        assert len({Mutant(0, 1, "a"), Mutant(0, 1, "a")}) == 1


def test_public_defaults() -> None:
    params = inspect.signature(run_mutation).parameters
    assert (params["max_mutants"].default, params["workers"].default, params["seed"].default) == (
        30,
        4,
        0,
    )
    mutants = [Mutant(i, i, "") for i in range(50)]
    assert select_mutants(mutants, 5) == select_mutants(mutants, 5, 0)
    assert select_mutants(mutants, 5) != select_mutants(mutants, 5, 1)


class TestRunMutationWithFakes:
    @pytest.fixture
    def env(self, project: Path, monkeypatch: pytest.MonkeyPatch):
        calls: list[dict] = []
        copies: list[Path] = []
        real_copytree = mutation.shutil.copytree

        def fake_copytree(src, dest, **kwargs):
            copies.append(Path(dest))
            return real_copytree(src, dest, **kwargs)

        clock = iter([100.0, 102.0])
        monkeypatch.setattr(mutation.time, "monotonic", lambda: next(clock))
        monkeypatch.setattr(mutation.shutil, "copytree", fake_copytree)
        state = {"calls": calls, "copies": copies, "project": project}

        def fake_run(tests, root, **kwargs):
            entry = {"tests": tests, "root": root, **kwargs}
            if kwargs.get("timeout") is not None:
                target = Path(root) / "calc.py"
                entry["source"] = target.read_text()
            calls.append(entry)
            behaviour = state.get("behaviour", lambda e: TestRun(1, 0, 0, ""))
            return behaviour(entry) if kwargs.get("timeout") is not None else TestRun(1, 0, 0, "")

        monkeypatch.setattr(mutation, "run_pytest", fake_run)
        return state

    def test_timeout_and_args(self, env) -> None:
        project = env["project"]
        report = run_mutation(
            project / "calc.py",
            [project / "test_calc_strong.py"],
            project,
            max_mutants=3,
            workers=1,
        )
        assert report.baseline_seconds == 2.0
        mutant_calls = env["calls"][1:]
        assert len(mutant_calls) == 3
        assert all(c["timeout"] == 16.0 for c in mutant_calls)  # 2 * 3 + 10
        assert all(c["extra_args"] == ["-x"] for c in mutant_calls)
        # Her mutant çalışma kopyasında, testler de kopyadan çalışır.
        ws = Path(mutant_calls[0]["root"])
        assert mutant_calls[0]["tests"] == [ws / "test_calc_strong.py"]
        assert all(c["source"] != (project / "calc.py").read_text() for c in mutant_calls)
        assert report.total_candidates == len(find_mutants((project / "calc.py").read_text()))

    def test_killed_and_timed_out_flags(self, env) -> None:
        project = env["project"]
        outcomes = iter(
            [TestRun(1, 0, 0, ""), TestRun(0, 1, 0, ""), TestRun(0, 0, 0, "", timed_out=True)]
        )
        env["behaviour"] = lambda e: next(outcomes)
        seen: list[MutantResult] = []
        report = run_mutation(
            project / "calc.py",
            [project / "test_calc_strong.py"],
            project,
            max_mutants=3,
            workers=1,
            on_result=seen.append,
        )
        assert [(r.killed, r.timed_out) for r in report.results] == [
            (False, False),
            (True, False),
            (True, True),
        ]
        assert seen == report.results

    def test_workspace_count(self, env) -> None:
        project = env["project"]
        run_mutation(
            project / "calc.py",
            [project / "test_calc_strong.py"],
            project,
            max_mutants=2,
            workers=8,
        )
        assert len(env["copies"]) == 2  # mutant sayısından fazla kopya açılmaz

    def test_at_least_one_workspace(self, env, tmp_path: Path) -> None:
        project = env["project"]
        (project / "empty.py").write_text("x = 'a'\n")
        report = run_mutation(project / "empty.py", [project / "test_calc_strong.py"], project)
        assert report.results == [] and len(env["copies"]) == 1

    def test_source_restored_after_failure(self, env) -> None:
        project = env["project"]
        original = (project / "calc.py").read_text()

        def boom(entry):
            raise KeyboardInterrupt

        env["behaviour"] = boom
        with pytest.raises(KeyboardInterrupt):
            run_mutation(
                project / "calc.py",
                [project / "test_calc_strong.py"],
                project,
                max_mutants=1,
                workers=1,
            )
        assert (project / "calc.py").read_text() == original

    def test_baseline_error_message(self, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            mutation, "run_pytest", lambda *a, **k: TestRun(0, 1, 0, "X" * 3000 + "SON")
        )
        with pytest.raises(RuntimeError) as info:
            run_mutation(project / "calc.py", [project / "test_calc_strong.py"], project)
        message = str(info.value)
        assert message.endswith("SON")
        assert message.count("X") == 1997
