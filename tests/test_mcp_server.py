"""MCP sunucusu: araçlar bir MCP istemcisi üzerinden uçtan uca çağrılır."""

import json
from pathlib import Path
from typing import Any

import anyio
from mcp import Client

from testquality.mcp_server import server


def _call(tool: str, args: dict[str, Any]) -> Any:
    async def go() -> Any:
        async with Client(server) as client:
            result = await client.call_tool(tool, args)
            assert not result.is_error, result.content
            return result.structured_content or json.loads(result.content[0].text)

    return anyio.run(go)


def test_lists_tools_and_prompts() -> None:
    async def go() -> tuple[set[str], set[str]]:
        async with Client(server) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            prompts = {p.name for p in (await client.list_prompts()).prompts}
            return tools, prompts

    tools, prompts = anyio.run(go)
    assert tools == {"analyze_code", "run_tests", "evaluate_tests"}
    assert prompts == {"generate_tests", "review_code"}


def test_analyze_code(project: Path) -> None:
    data = _call("analyze_code", {"path": str(project)})
    names = [Path(f["path"]).name for f in data["files"]]
    assert names == ["calc.py", "ugly.py"]
    ugly = data["files"][1]
    assert any(f["code"] == "S307" for f in ugly["lint"])
    assert "  12 | " in ugly["review_prompt"]
    assert 0 <= data["overall_static_score"] <= 100


def test_run_tests(project: Path) -> None:
    data = _call(
        "run_tests",
        {"source": str(project / "calc.py"), "tests": [str(project / "test_calc_weak.py")]},
    )
    assert data["ok"] and data["passed"] > 0
    assert data["coverage"] is not None and data["missing_lines"]


def test_evaluate_tests(project: Path) -> None:
    data = _call(
        "evaluate_tests",
        {
            "source": str(project / "calc.py"),
            "tests": [str(project / "test_calc_strong.py")],
            "mutants": 5,
            "workers": 2,
        },
    )
    assert data["tests_ok"]
    assert data["mutation"]["tested"] == 5
    assert data["metric_score"] > 0


def test_missing_path_is_tool_error(tmp_path: Path) -> None:
    async def go() -> bool:
        async with Client(server) as client:
            result = await client.call_tool("analyze_code", {"path": str(tmp_path / "nope")})
            return result.is_error

    assert anyio.run(go)


def test_generate_prompt(project: Path) -> None:
    async def go() -> str:
        async with Client(server) as client:
            res = await client.get_prompt("generate_tests", {"source": str(project / "calc.py")})
            return res.messages[0].content.text

    text = anyio.run(go)
    assert "run_tests" in text and "test_calc.py" in text
