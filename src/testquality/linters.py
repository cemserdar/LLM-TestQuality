"""C#, Java, JavaScript ve TypeScript için lint.

İki katman:
- Yerleşik kurallar (her zaman, araç gerektirmez): tree-sitter ağacı üzerinde uzun fonksiyon,
  çok parametre, boş catch, derin iç içelik, yüksek karmaşıklık ve TODO yorumları.
- Projenin kendi araçları (varsa): C# için Roslyn analizörleri (`dotnet build`,
  AnalysisLevel=latest-recommended), Java için PMD (Maven), JS/TS için ESLint.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path

from tree_sitter import Node, Tree

from .languages import Lang, detect
from .static import LintFinding
from .toolchains import ToolchainError, _exec, _has, _nearest
from .treesitter import _complexity, _is_function, _name

MAX_FUNCTION_LINES = 60
MAX_PARAMETERS = 5
MAX_NESTING = 4
MAX_COMPLEXITY = 10
PMD = "org.apache.maven.plugins:maven-pmd-plugin:3.26.0"
EXTERNAL_TIMEOUT = 900

_NESTING = {
    "if_statement",
    "for_statement",
    "for_in_statement",
    "foreach_statement",
    "enhanced_for_statement",
    "while_statement",
    "do_statement",
    "try_statement",
    "switch_statement",
    "switch_expression",
}
_TODO = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")


# --- yerleşik kurallar ---------------------------------------------------------


def _parameters(func: Node) -> int:
    params = func.child_by_field_name("parameters")
    if params is None:  # `x => x` (tek parametre) veya C# get/set erişimcisi
        return 1 if func.child_by_field_name("parameter") is not None else 0
    return sum(1 for c in params.named_children if not c.type.endswith("comment"))


def _is_else_if(node: Node) -> bool:
    parent = node.parent
    return (
        node.type == "if_statement"
        and parent is not None
        and (parent.type in ("else_clause", "if_statement"))
    )


def _max_nesting(func: Node) -> int:
    deepest = 0
    stack = [(c, 0) for c in func.children]
    while stack:
        node, depth = stack.pop()
        if _is_function(node):
            continue
        if node.type in _NESTING and not _is_else_if(node):
            depth += 1
            deepest = max(deepest, depth)
        stack.extend((c, depth) for c in node.children)
    return deepest


def _empty_block(node: Node) -> bool:
    return node.type in ("block", "statement_block") and not node.named_children


def builtin_findings(tree: Tree) -> list[LintFinding]:
    """Dilden bağımsız kurallar. Kodlar `TQ` önekiyle başlar."""
    findings: list[LintFinding] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        stack.extend(node.children)
        line = node.start_point[0] + 1
        if node.type.endswith("comment"):
            text = (node.text or b"").decode(errors="replace")
            if match := _TODO.search(text):
                findings.append(LintFinding("TQ006", f"{match.group(1)} yorumu", line))
            continue
        if node.type == "catch_clause" and any(_empty_block(c) for c in node.children):
            findings.append(LintFinding("TQ003", "Boş catch bloğu: hata sessizce yutuluyor", line))
            continue
        if not _is_function(node):
            continue
        name = _name(node)
        length = node.end_point[0] - node.start_point[0] + 1
        if length > MAX_FUNCTION_LINES:
            findings.append(
                LintFinding(
                    "TQ001", f"`{name}` çok uzun ({length} satır > {MAX_FUNCTION_LINES})", line
                )
            )
        if (count := _parameters(node)) > MAX_PARAMETERS:
            findings.append(
                LintFinding(
                    "TQ002",
                    f"`{name}` çok fazla parametre alıyor ({count} > {MAX_PARAMETERS})",
                    line,
                )
            )
        if (depth := _max_nesting(node)) > MAX_NESTING:
            findings.append(
                LintFinding(
                    "TQ004", f"`{name}` içinde iç içe derinlik {depth} (> {MAX_NESTING})", line
                )
            )
        if (cc := _complexity(node)) > MAX_COMPLEXITY:
            findings.append(
                LintFinding(
                    "TQ005", f"`{name}` döngüsel karmaşıklığı {cc} (> {MAX_COMPLEXITY})", line
                )
            )
    return sorted(findings, key=lambda f: (f.line, f.code))


# --- harici araçlar --------------------------------------------------------------

_MSBUILD = re.compile(
    r"^(?P<file>.+?)\((?P<line>\d+),\d+(?:,\d+,\d+)?\): (?:warning|error) (?P<code>[A-Z]+\d+): "
    r"(?P<msg>.*?)(?: \(https?://[^)]*\))?(?: \[[^\]]*\])?\s*$"
)


def parse_msbuild(output: str, cwd: Path) -> dict[Path, list[LintFinding]]:
    found: dict[Path, set[tuple[str, str, int]]] = defaultdict(set)
    for raw in output.splitlines():
        match = _MSBUILD.match(raw.strip())
        if not match:
            continue
        file = Path(match["file"])
        file = file if file.is_absolute() else cwd / file
        found[file.resolve()].add((match["code"], match["msg"], int(match["line"])))
    return {
        f: [LintFinding(*item) for item in sorted(items, key=lambda i: (i[2], i[0]))]
        for f, items in found.items()
    }


def roslyn(csproj: Path, timeout: float = EXTERNAL_TIMEOUT) -> dict[Path, list[LintFinding]]:
    cmd = [
        "dotnet",
        "build",
        str(csproj),
        "--no-incremental",
        "-nologo",
        "-v:q",
        "-clp:NoSummary",
        "-p:AnalysisLevel=latest-recommended",
        "-p:EnforceCodeStyleInBuild=true",
        "-p:TreatWarningsAsErrors=false",
    ]
    env = {"DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"}
    _, output, _ = _exec(cmd, csproj.parent, timeout, env)
    return parse_msbuild(output, csproj.parent)


def parse_pmd(report: Path, root: Path | None = None) -> dict[Path, list[LintFinding]]:
    """PMD XML raporu. Göreli dosya adları `root`a (proje köküne) göre çözülür."""
    found: dict[Path, list[LintFinding]] = defaultdict(list)
    for file in ET.parse(report).getroot():
        if not file.tag.endswith("file"):
            continue
        path = Path(file.get("name", ""))
        path = (path if path.is_absolute() or root is None else root / path).resolve()
        for v in file:
            message = " ".join((v.text or "").split())
            found[path].append(
                LintFinding(f"PMD:{v.get('rule')}", message, int(v.get("beginline", "0")))
            )
    return dict(found)


def pmd(root: Path, timeout: float = EXTERNAL_TIMEOUT) -> dict[Path, list[LintFinding]]:
    report = root / "target" / "pmd.xml"
    report.unlink(missing_ok=True)
    wrapper = root / "mvnw"
    mvn = str(wrapper) if wrapper.exists() else "mvn"
    code, output, _ = _exec([mvn, "-B", "-ntp", f"{PMD}:pmd", "-Dformat=xml"], root, timeout)
    if not report.exists():
        tail = " ".join(line.strip() for line in output.strip().splitlines()[-3:])
        raise ToolchainError(f"PMD raporu üretilmedi (çıkış kodu {code}): {tail[-300:]}")
    return parse_pmd(report, root)


def parse_eslint(output: str) -> dict[Path, list[LintFinding]]:
    try:
        data = json.loads(output[output.index("[") :])
    except ValueError:
        return {}
    found: dict[Path, list[LintFinding]] = {}
    for item in data if isinstance(data, list) else []:
        found[Path(item["filePath"]).resolve()] = [
            LintFinding(
                f"ESLint:{m.get('ruleId') or 'parse'}", m.get("message", ""), m.get("line", 0)
            )
            for m in item.get("messages", [])
        ]
    return found


def eslint(
    root: Path, files: list[Path], timeout: float = EXTERNAL_TIMEOUT
) -> dict[Path, list[LintFinding]]:
    binary = root / "node_modules" / ".bin" / "eslint"
    if not binary.exists():
        return {}
    _, output, _ = _exec([str(binary), "-f", "json", *map(str, files)], root, timeout)
    return parse_eslint(output)


def _group(files: Iterable[Path], marker: str) -> dict[Path, list[Path]]:
    groups: dict[Path, list[Path]] = defaultdict(list)
    for f in files:
        home = _nearest(f, _has(marker))
        if home is not None:
            groups[home].append(f)
    return groups


def external_findings(files: list[Path]) -> tuple[dict[Path, list[LintFinding]], list[str]]:
    """Projelerin kendi linter'larını çalıştırır. Dönüş: (dosya -> bulgular, kullanılan araçlar)."""
    by_lang: dict[Lang, list[Path]] = defaultdict(list)
    for f in files:
        lang = detect(f)
        if lang is not None and lang is not Lang.python:
            by_lang[lang].append(f.resolve())
    results: dict[Path, list[LintFinding]] = defaultdict(list)
    used: list[str] = []

    def merge(found: dict[Path, list[LintFinding]], tool: str) -> None:
        if tool not in used:
            used.append(tool)
        for path, items in found.items():
            results[path].extend(items)

    jobs: list[tuple[str, Callable[[], dict[Path, list[LintFinding]]]]] = []
    for project in _group(by_lang[Lang.csharp], "*.csproj"):
        csproj = next(project.glob("*.csproj"))
        jobs.append(("Roslyn analizörleri", partial(roslyn, csproj)))
    for root in _group(by_lang[Lang.java], "pom.xml"):
        jobs.append(("PMD", partial(pmd, root)))
    node_files = by_lang[Lang.javascript] + by_lang[Lang.typescript]
    for root, group in _group(node_files, "package.json").items():
        if (root / "node_modules" / ".bin" / "eslint").exists():
            jobs.append(("ESLint", partial(eslint, root, group)))
    for tool, job in jobs:
        try:
            merge(job(), tool)
        except ToolchainError as e:
            used.append(f"{tool} atlandı: {e}")
    return dict(results), used
