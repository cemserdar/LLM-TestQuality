from pathlib import Path

import pytest

from testquality.mutation import find_mutants, mutate, run_mutation, select_mutants


def test_find_and_apply_mutants() -> None:
    source = 'def f(a, b):\n    """doc"""\n    return a + b > 1 and not a\n'
    mutants = find_mutants(source)
    descriptions = [m.description for m in mutants]
    assert "`Add` -> `Sub`" in descriptions
    assert "`Gt` -> `GtE`" in descriptions
    assert "`And` -> `Or`" in descriptions
    assert "`not` kaldırıldı" in descriptions
    assert "`1` -> `2`" in descriptions
    for m in mutants:
        assert mutate(source, m.index) != source
    assert "a - b" in mutate(source, descriptions.index("`Add` -> `Sub`"))


def test_main_guard_not_mutated() -> None:
    assert find_mutants('if __name__ == "__main__":\n    pass\n') == []


def test_mutate_out_of_range() -> None:
    with pytest.raises(IndexError):
        mutate("x = 1\n", 5)


def test_select_mutants_is_deterministic() -> None:
    mutants = find_mutants("x = 1 + 2 + 3 + 4 + 5 + 6\n")
    assert select_mutants(mutants, 3) == select_mutants(mutants, 3)
    assert len(select_mutants(mutants, 3)) == 3


def test_strong_tests_kill_more_mutants(project: Path) -> None:
    target = project / "calc.py"
    strong = run_mutation(target, [project / "test_calc_strong.py"], project, workers=2)
    weak = run_mutation(target, [project / "test_calc_weak.py"], project, workers=2)
    assert strong.score is not None and weak.score is not None
    assert strong.score >= 80
    assert weak.score < 40
    # Kaynak dosya hiçbir zaman değiştirilmemeli.
    assert (project / "calc.py").read_text().startswith('"""Örnek modül')


def test_mutation_requires_green_baseline(project: Path) -> None:
    (project / "test_bad.py").write_text("def test_x():\n    assert False\n")
    with pytest.raises(RuntimeError):
        run_mutation(project / "calc.py", [project / "test_bad.py"], project)


def test_expression_statements_and_annotations_are_mutated() -> None:
    source = "x: int = 1 + 2\nprint(a < b)\n"
    descriptions = [m.description for m in find_mutants(source)]
    assert "`Add` -> `Sub`" in descriptions
    assert "`Lt` -> `LtE`" in descriptions
    assert "print(a <= b)" in mutate(source, descriptions.index("`Lt` -> `LtE`"))
    # Tip açıklaması (int) dokunulmadan kalır.
    assert mutate(source, descriptions.index("`Add` -> `Sub`")).startswith("x: int = 1 - 2")


def test_annotation_without_value() -> None:
    assert find_mutants("x: int\n") == []
