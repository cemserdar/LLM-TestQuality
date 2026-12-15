"""Hypothesis ile özellik tabanlı (property-based) testler: binlerce rastgele girdide
değişmezlerin korunduğunu doğrular."""

import ast
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from testquality.evaluator import TestQualityReport
from testquality.mutation import (
    Mutant,
    MutantResult,
    MutationReport,
    find_mutants,
    mutate,
    select_mutants,
)
from testquality.runner import TestRun, _parse_summary, module_name
from testquality.static import FunctionMetric, LintFinding, StaticReport

NAMES = st.sampled_from(["a", "b", "c", "x"])
LEAF = NAMES | st.integers(-5, 50).map(str) | st.sampled_from(["True", "False", "None"])


def _binary(children):
    ops = st.sampled_from(
        ["+", "-", "*", "/", "//", "%", "<", "<=", ">", ">=", "==", "!=", "and", "or", "in", "is"]
    )
    return st.tuples(children, ops, children).map(
        lambda t: f"({t[0]} {t[1]} {t[2]})"
    ) | children.map(lambda c: f"(not {c})")


EXPR = st.recursive(LEAF, _binary, max_leaves=8)


@st.composite
def programs(draw) -> str:
    body = draw(st.lists(EXPR, min_size=1, max_size=4))
    lines = ["def f(a, b, c, x):", '    """docstring kalmalı"""']
    lines += [f"    v{i} = {e}" for i, e in enumerate(body)]
    lines.append(f"    return {draw(EXPR)}")
    return "\n".join(lines) + "\n"


@settings(max_examples=150, deadline=None)
@given(programs())
def test_every_mutant_is_valid_and_different(source: str) -> None:
    mutants = find_mutants(source)
    assert [m.index for m in mutants] == list(range(len(mutants)))
    original = ast.dump(ast.parse(source))
    for m in mutants:
        mutated = mutate(source, m.index)
        tree = ast.parse(mutated)  # her mutant geçerli Python olmalı
        assert ast.dump(tree) != original
        assert ast.get_docstring(tree.body[0]) == "docstring kalmalı"  # type: ignore[arg-type]
    assert find_mutants(source) == mutants  # deterministik


@given(
    st.lists(st.integers(0, 1000), max_size=60, unique=True), st.integers(1, 40), st.integers(0, 5)
)
def test_select_mutants_is_sorted_bounded_subset(indexes: list[int], limit: int, seed: int) -> None:
    mutants = [Mutant(i, i, "") for i in indexes]
    chosen = select_mutants(mutants, limit, seed)
    assert len(chosen) == min(limit, len(mutants))
    assert set(chosen) <= set(mutants)
    if len(mutants) > limit:
        assert [m.index for m in chosen] == sorted(m.index for m in chosen)
    assert chosen == select_mutants(mutants, limit, seed)


@given(st.integers(0, 50), st.integers(0, 50), st.integers(0, 50))
def test_parse_summary_roundtrip(passed: int, failed: int, errors: int) -> None:
    parts = [f"{failed} failed"] if failed else []
    parts += [f"{passed} passed"] if passed else []
    parts += [f"{errors} error{'s' if errors != 1 else ''}"] if errors else []
    line = ", ".join(parts) or "no tests ran"
    assert _parse_summary(f"....\n{line} in 0.12s\n") == (passed, failed, errors)


@given(
    st.lists(st.from_regex(r"[a-z_][a-z0-9_]{0,8}", fullmatch=True), min_size=1, max_size=4),
    st.booleans(),
)
def test_module_name_matches_path(parts: list[str], use_src: bool) -> None:
    root = Path("/proje")
    prefix = ["src"] if use_src else []
    if not use_src and parts[0] == "src":
        return
    file = root.joinpath(*prefix, *parts).with_suffix(".py")
    assert module_name(file, root) == ".".join(parts)


@given(
    st.integers(0, 100_000),
    st.integers(0, 500),
    st.lists(st.integers(1, 80), max_size=30),
    st.booleans(),
)
def test_static_score_bounds_and_monotonic(
    loc: int, lint: int, ccs: list[int], broken: bool
) -> None:
    def build(n_lint: int) -> StaticReport:
        return StaticReport(
            Path("x.py"),
            loc,
            [FunctionMetric("f", 1, cc, 1) for cc in ccs],
            [LintFinding("X", "m", 1)] * n_lint,
            "hata" if broken else None,
        )

    score = build(lint).score
    assert (score == 0) if broken else (10 <= score <= 100)
    assert build(lint + 1).score <= score  # daha fazla bulgu puanı artıramaz


@given(
    st.none() | st.floats(0, 100),
    st.integers(0, 20),
    st.integers(0, 20),
    st.booleans(),
)
def test_test_quality_score_bounds(
    coverage: float | None, killed: int, extra: int, green: bool
) -> None:
    results = [MutantResult(Mutant(i, i, ""), killed=i < killed) for i in range(killed + extra)]
    report = TestQualityReport(
        TestRun(1, 0 if green else 1, 0, "", coverage=coverage),
        MutationReport(results, len(results), 0.0),
        None,
    )
    assert 0 <= report.score <= 100
    if not green:
        assert report.score == 0
