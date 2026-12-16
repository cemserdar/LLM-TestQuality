"""MCP sunucusu: araçlar gerçek bir MCP istemcisi üzerinden uçtan uca çağrılır."""

import json
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS

from testquality import mcp_server
from testquality.languages import Lang
from testquality.mcp_server import OUTPUT_TAIL, _tail, server
from testquality.runner import TestRun
from testquality.toolchains import ToolchainError


async def _raw_call(tool: str, args: dict[str, Any]) -> Any:
    async with Client(server) as client:
        return await client.call_tool(tool, args)


def _call(tool: str, args: dict[str, Any]) -> Any:
    result = anyio.run(_raw_call, tool, args)
    assert not result.is_error, result.content
    return result.structured_content or json.loads(result.content[0].text)


def _error(tool: str, args: dict[str, Any]) -> str:
    result = anyio.run(_raw_call, tool, args)
    assert result.is_error
    return result.content[0].text


def _prompt(name: str, args: dict[str, str]) -> str:
    async def go() -> str:
        async with Client(server) as client:
            res = await client.get_prompt(name, args)
            return res.messages[0].content.text

    return anyio.run(go)


def _branchy(name: str, ifs: int) -> str:
    body = "".join(f"    if x == {i}:\n        return {i}\n" for i in range(ifs))
    return f"def {name}(x):\n{body}    return -1\n"


# --- keşif -------------------------------------------------------------------


def test_lists_tools_and_prompts() -> None:
    async def go() -> tuple[dict[str, Any], set[str]]:
        async with Client(server) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            prompts = {p.name for p in (await client.list_prompts()).prompts}
            return tools, prompts

    tools, prompts = anyio.run(go)
    assert set(tools) == {"analyze_code", "run_tests", "evaluate_tests"}
    assert prompts == {"generate_tests", "review_code"}
    props = tools["evaluate_tests"].input_schema["properties"]
    assert props["mutants"]["default"] == 30
    assert props["workers"]["default"] == 4
    assert props["workers"]["minimum"] == 1
    assert props["mutants"]["minimum"] == 0


# --- yardımcılar -------------------------------------------------------------


def test_tail_keeps_short_output() -> None:
    text = "x" * OUTPUT_TAIL
    assert _tail(text) == text


def test_tail_cuts_long_output_to_last_part() -> None:
    text = "a" + "b" * OUTPUT_TAIL
    assert OUTPUT_TAIL == 4000
    assert _tail(text) == "…\n" + "b" * OUTPUT_TAIL


# --- analyze_code ------------------------------------------------------------


def test_analyze_code_project(project: Path) -> None:
    data = _call("analyze_code", {"path": str(project)})
    names = [Path(f["path"]).name for f in data["files"]]
    assert names == ["calc.py", "ugly.py"]
    ugly = data["files"][1]
    assert any(f["code"] == "S307" and f["line"] == 12 for f in ugly["lint"])
    assert "  12 | " in ugly["review_prompt"]
    assert ugly["syntax_error"] is None
    expected = round(sum(f["static_score"] for f in data["files"]) / 2)
    assert data["overall_static_score"] == expected
    assert "Puan: 90+" in data["review_guidelines"]


def test_analyze_code_metrics(tmp_path: Path) -> None:
    src = tmp_path / "mod.py"
    src.write_text(_branchy("ten", 9) + "\n\n" + _branchy("eleven", 10))
    [item] = _call("analyze_code", {"path": str(src)})["files"]
    assert item["avg_complexity"] == 10.5
    assert item["max_complexity"] == 11
    # Eşik: karmaşıklığı 10'dan büyük olanlar listelenir, 10 olan listelenmez.
    assert [f["name"] for f in item["complex_functions"]] == ["eleven"]
    assert item["complex_functions"][0] == {"name": "eleven", "line": 23, "complexity": 11}


def test_analyze_code_rounds_avg_complexity(tmp_path: Path) -> None:
    src = tmp_path / "mod.py"
    src.write_text("def a():\n    pass\n\n\ndef b():\n    pass\n\n\n" + _branchy("c", 1))
    [item] = _call("analyze_code", {"path": str(src)})["files"]
    assert item["avg_complexity"] == 1.33


def test_analyze_code_without_source(project: Path) -> None:
    data = _call("analyze_code", {"path": str(project / "calc.py"), "include_source": False})
    assert "review_prompt" not in data["files"][0]


def test_analyze_code_syntax_error_has_no_prompt(tmp_path: Path) -> None:
    src = tmp_path / "broken.py"
    src.write_text("def f(:\n")
    [item] = _call("analyze_code", {"path": str(src)})["files"]
    assert item["syntax_error"]
    assert item["static_score"] == 0
    assert "review_prompt" not in item


def test_analyze_code_errors(tmp_path: Path) -> None:
    assert "Bulunamadı" in _error("analyze_code", {"path": str(tmp_path / "nope")})
    assert "kaynak dosya bulunamadı" in _error("analyze_code", {"path": str(tmp_path)})


# --- run_tests ---------------------------------------------------------------


def test_run_tests(project: Path) -> None:
    data = _call(
        "run_tests",
        {"source": str(project / "calc.py"), "tests": [str(project / "test_calc_weak.py")]},
    )
    assert data["ok"] and data["passed"] == 1
    assert data["failed"] == data["errors"] == 0
    assert data["timed_out"] is False
    assert 0 < data["coverage"] < 100 and data["missing_lines"]
    assert "1 passed" in data["output"]


def test_run_tests_reports_failures(project: Path) -> None:
    bad = project / "test_bad.py"
    bad.write_text("from calc import total\n\n\ndef test_total():\n    assert total([1]) == 2\n")
    data = _call("run_tests", {"source": str(project / "calc.py"), "tests": [str(bad)]})
    assert not data["ok"] and data["failed"] == 1
    assert "assert" in data["output"]


@pytest.mark.parametrize("which", ["source", "tests"])
def test_run_tests_requires_files(project: Path, which: str) -> None:
    args: dict[str, Any] = {
        "source": str(project / "calc.py"),
        "tests": [str(project / "test_calc_weak.py")],
    }
    args[which] = str(project) if which == "source" else [str(project)]
    assert "Dosya bekleniyordu" in _error("run_tests", args)


# --- evaluate_tests ----------------------------------------------------------


def _eval_args(project: Path, test: str = "test_calc_strong.py", **extra: Any) -> dict[str, Any]:
    return {"source": str(project / "calc.py"), "tests": [str(project / test)], **extra}


def test_evaluate_tests(project: Path) -> None:
    data = _call("evaluate_tests", _eval_args(project, mutants=5, workers=2))
    assert data["tests_ok"] and data["failed"] == data["errors"] == 0
    mutation = data["mutation"]
    assert mutation["tested"] == 5
    assert mutation["candidates"] >= 5
    assert mutation["killed"] + len(mutation["survivors"]) == 5
    assert mutation["score"] == 100 * mutation["killed"] / 5
    assert data["mutation_error"] is None
    assert data["output"] is None
    expected = round((0.3 * data["coverage"] + 0.4 * mutation["score"]) / 0.7)
    assert data["metric_score"] == expected
    assert "mutasyon" in data["review_guidelines"]


def test_evaluate_weak_suite_has_survivors(project: Path) -> None:
    data = _call("evaluate_tests", _eval_args(project, "test_calc_weak.py", mutants=5))
    survivors = data["mutation"]["survivors"]
    assert survivors and {"line", "change"} <= survivors[0].keys()


def test_evaluate_single_mutant(project: Path) -> None:
    data = _call("evaluate_tests", _eval_args(project, mutants=1))
    assert data["mutation"]["tested"] == 1


def test_evaluate_without_mutation(project: Path) -> None:
    data = _call("evaluate_tests", _eval_args(project, mutants=0))
    assert data["mutation"] is None
    assert data["metric_score"] == round(data["coverage"])


def test_evaluate_failing_tests_skip_mutation(project: Path) -> None:
    bad = project / "test_bad.py"
    bad.write_text("def test_fail():\n    assert False\n")
    data = _call("evaluate_tests", _eval_args(project, "test_bad.py"))
    assert not data["tests_ok"] and data["mutation"] is None
    assert data["metric_score"] == 0
    assert "test_fail" in data["output"]


def test_evaluate_reports_mutation_error(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: Any, **__: Any) -> None:
        raise RuntimeError("mutasyon patladı")

    monkeypatch.setattr(mcp_server, "run_mutation", boom)
    data = _call("evaluate_tests", _eval_args(project))
    assert data["mutation"] is None
    assert data["mutation_error"] == "mutasyon patladı"


def test_evaluate_rejects_bad_workers(project: Path) -> None:
    _error("evaluate_tests", _eval_args(project, workers=0))
    _error("evaluate_tests", _eval_args(project, mutants=-1))


@pytest.mark.parametrize("which", ["source", "tests"])
def test_evaluate_requires_files(project: Path, which: str) -> None:
    args = _eval_args(project)
    args[which] = str(project) if which == "source" else [str(project)]
    assert "Dosya bekleniyordu" in _error("evaluate_tests", args)


# --- istemler ve giriş noktası -----------------------------------------------


def test_generate_prompt(project: Path) -> None:
    text = _prompt("generate_tests", {"source": str(project / "calc.py")})
    assert "`calc` modülü" in text
    assert str(project / "tests" / "test_calc.py") in text
    assert "run_tests" in text and "evaluate_tests" in text and "%90 " in text


def test_generate_prompt_custom_target(project: Path) -> None:
    text = _prompt(
        "generate_tests", {"source": str(project / "calc.py"), "coverage_target": "97.5"}
    )
    assert "%97.5 " in text


def test_generate_prompt_requires_file(project: Path) -> None:
    async def go() -> MCPError:
        async with Client(server) as client:
            with pytest.raises(MCPError) as info:
                await client.get_prompt("generate_tests", {"source": str(project)})
            return info.value

    error = anyio.run(go)
    assert error.code == INVALID_PARAMS
    assert "Dosya bekleniyordu" in error.message


def test_review_prompt() -> None:
    text = _prompt("review_code", {"path": "src/app"})
    assert "path=src/app" in text and "analyze_code" in text and "0.6" in text


def test_main_runs_stdio_server(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(server, "run", lambda *a, **k: calls.append((a, k)))
    mcp_server.main()
    assert calls == [((), {})]


# --- çok dilli -----------------------------------------------------------------------


def test_analyze_code_csharp_with_builtin_lint(tmp_path: Path) -> None:
    (tmp_path / "Calc.cs").write_text(
        "class Calc { void F() { try { G(); } catch (System.Exception) { } } }\n"
    )
    (tmp_path / "Migrations").mkdir()
    (tmp_path / "Migrations" / "Init.cs").write_text("class Init {}")
    [item] = _call("analyze_code", {"path": str(tmp_path)})["files"]
    assert item["language"] == "csharp" and item["lint_tools"] == ["tq"]
    assert [f["code"] for f in item["lint"]] == ["TQ003"]
    assert "dil: C#" in item["review_prompt"]


def test_analyze_code_build_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a.ts").write_text("export const a = 1;\n")
    seen: list[bool] = []
    real = mcp_server.analyze

    def spy(path, llm, lang="tr", *, external_lint=True):  # type: ignore[no-untyped-def]
        seen.append(external_lint)
        return real(path, llm, external_lint=False)

    monkeypatch.setattr(mcp_server, "analyze", spy)
    _call("analyze_code", {"path": str(tmp_path)})
    _call("analyze_code", {"path": str(tmp_path), "build": True})
    assert seen == [False, True]


def test_unsupported_language_errors(tmp_path: Path) -> None:
    go = tmp_path / "main.go"
    go.write_text("package main")
    assert "Desteklenmeyen" in _error("analyze_code", {"path": str(go)})
    assert "Desteklenmeyen" in _error("run_tests", {"source": str(go), "tests": [str(go)]})
    assert "Desteklenmeyen" in _error("evaluate_tests", {"source": str(go), "tests": [str(go)]})


class _FakeChain:
    lang = Lang.typescript

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def root(self, src: Path) -> Path:
        return src.parent

    def run(self, tests, root, target=None, timeout=900):  # type: ignore[no-untyped-def]
        if self.fail:
            raise ToolchainError("Komut bulunamadı: npx")
        return TestRun(0, 0, 1, "TS2304", build_failed=True)


def test_run_tests_other_language(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "a.ts"
    src.write_text("export const a = 1;\n")
    monkeypatch.setattr(mcp_server, "toolchain_for", lambda lang: _FakeChain())
    data = _call("run_tests", {"source": str(src), "tests": [str(src)]})
    assert data["build_failed"] is True and data["ok"] is False and data["output"] == "TS2304"
    monkeypatch.setattr(mcp_server, "toolchain_for", lambda lang: _FakeChain(fail=True))
    assert "npx" in _error("run_tests", {"source": str(src), "tests": [str(src)]})
    assert "npx" in _error("evaluate_tests", {"source": str(src), "tests": [str(src)]})


def test_evaluate_tests_passes_language_and_reports_invalid(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from testquality.mutation import Mutant, MutantResult, MutationReport

    seen: dict[str, Any] = {}

    def fake(*args: Any, **kwargs: Any) -> MutationReport:
        seen.update(kwargs)
        m = Mutant(0, 1, "x")
        return MutationReport(
            [MutantResult(m, killed=True), MutantResult(Mutant(1, 2, "y"), False, invalid=True)],
            2,
            0.1,
        )

    monkeypatch.setattr(mcp_server, "run_mutation", fake)
    data = _call(
        "evaluate_tests",
        {"source": str(project / "calc.py"), "tests": [str(project / "test_calc_strong.py")]},
    )
    assert seen["lang"] is Lang.python
    assert data["mutation"]["invalid"] == 1 and data["mutation"]["score"] == 100.0


def test_generate_prompt_other_language(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text('{"type": "module", "devDependencies": {"vitest": "3"}}')
    src = tmp_path / "src" / "cart.ts"
    src.parent.mkdir()
    src.write_text("export const total = (a: number[]) => a.length;\n")
    text = _prompt("generate_tests", {"source": str(src)})
    assert "TypeScript için birim testleri" in text
    assert "`./cart`" in text and "Vitest" in text
    assert str(tmp_path / "src" / "cart.generated.test.ts") in text
    assert "`cart.ts` modülü" in text


def test_generate_prompt_errors_are_invalid_params(tmp_path: Path) -> None:
    (tmp_path / "App.sln").write_text("")
    cs = tmp_path / "Calc.cs"
    cs.write_text("class Calc {}")
    go = tmp_path / "main.go"
    go.write_text("package main")

    async def go_call(source: Path) -> MCPError:
        async with Client(server) as client:
            with pytest.raises(MCPError) as info:
                await client.get_prompt("generate_tests", {"source": str(source)})
            return info.value

    no_test_project = anyio.run(go_call, cs)
    assert no_test_project.code == INVALID_PARAMS and "dotnet new xunit" in no_test_project.message
    assert "Desteklenmeyen" in anyio.run(go_call, go).message
