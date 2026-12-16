"""linters.py: yerleşik kurallar, harici araç çıktılarının ayrıştırılması ve gruplama."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from testquality import linters
from testquality.languages import Lang
from testquality.static import LintFinding
from testquality.toolchains import ToolchainError
from testquality.treesitter import parse


def write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def codes(source: str, lang: Lang) -> list[tuple[str, int]]:
    return [(f.code, f.line) for f in linters.builtin_findings(parse(source, lang))]


# --- yerleşik kurallar -------------------------------------------------------------


def _long_body(n: int) -> str:
    return "\n".join(f"        x += {i};" for i in range(n))


def test_long_function_boundary() -> None:
    ok = f"class A {{\n    void F() {{\n{_long_body(58)}\n    }}\n}}"  # 60 satır
    long = f"class A {{\n    void F() {{\n{_long_body(59)}\n    }}\n}}"  # 61 satır
    assert codes(ok, Lang.csharp) == []
    [finding] = linters.builtin_findings(parse(long, Lang.csharp))
    assert (finding.code, finding.line) == ("TQ001", 2)
    assert finding.message == "`F` çok uzun (61 satır > 60)"


def test_parameter_count_boundary() -> None:
    five = "class A { void f(int a, int b, int c, int d, int e) {} }"
    six = "class A { void f(int a, int b, int c, int d, int e, int g) {} }"
    assert codes(five, Lang.java) == []
    [finding] = linters.builtin_findings(parse(six, Lang.java))
    assert finding.code == "TQ002" and "(6 > 5)" in finding.message and "`f`" in finding.message
    ts = "export const g = (a: number, b = 2, ...rest: number[]) => a;"
    assert codes(ts, Lang.typescript) == []
    js = "function h(a, b, c, d, e, /* not */ f) { return a; }"
    assert codes(js, Lang.javascript) == [("TQ002", 1)]


def test_lambda_without_parameter_list() -> None:
    assert codes("class A { System.Func<int,int> f = x => x; }", Lang.csharp) == []
    js = parse("const f = x => x;", Lang.javascript).root_node
    arrow = js.children[0].children[1].child_by_field_name("value")
    assert arrow is not None and linters._parameters(arrow) == 1
    cs = parse("class A { int P { get { return 1; } } }", Lang.csharp).root_node
    getter = next(n for n in _walk(cs) if n.type == "accessor_declaration")
    assert linters._parameters(getter) == 0


def _walk(node):  # type: ignore[no-untyped-def]
    yield node
    for c in node.children:
        yield from _walk(c)


def test_empty_catch() -> None:
    cs = "class A { void F() { try { G(); } catch (Exception) { } } }"
    assert codes(cs, Lang.csharp) == [("TQ003", 1)]
    commented = "class A { void F() { try { G(); } catch (Exception) { /* bilerek */ } } }"
    assert codes(commented, Lang.csharp) == []
    java = "class A { void f() {\n try { g(); }\n catch (Exception e) {}\n } }"
    assert codes(java, Lang.java) == [("TQ003", 3)]
    ts = "function f() { try { g(); } catch { } }"
    assert codes(ts, Lang.typescript) == [("TQ003", 1)]
    handled = "function f() { try { g(); } catch (e) { log(e); } }"
    assert codes(handled, Lang.javascript) == []


def _nested(levels: int) -> str:
    opening = "".join("if (a) { " for _ in range(levels))
    return f"function f(a) {{ {opening}g(); {'} ' * levels}}}"


def test_nesting_boundary_and_else_if() -> None:
    assert codes(_nested(4), Lang.javascript) == []
    [finding] = linters.builtin_findings(parse(_nested(5), Lang.javascript))
    assert finding.code == "TQ004" and "derinlik 5 (> 4)" in finding.message
    chain = "function f(a) { " + " else ".join(f"if (a == {i}) {{ g(); }}" for i in range(8)) + " }"
    assert all(c != "TQ004" for c, _ in codes(chain, Lang.javascript))
    cs_chain = (
        "class A { void F(int a) { "
        + " else ".join(f"if (a == {i}) {{ G(); }}" for i in range(8))
        + " } }"
    )
    assert all(c != "TQ004" for c, _ in codes(cs_chain, Lang.csharp))
    loops = (
        "class A { void f() { for (;;) { while (b) { do { try { switch (x) { case 1: "
        "if (y) {} } } catch (Exception e) { z(); } } while (c); } } } }"
    )
    assert ("TQ004", 1) in codes(loops, Lang.java)


def test_nested_function_is_measured_separately() -> None:
    inner = _nested(3).replace("function f(a)", "function inner(a)")
    source = f"function outer(a) {{ if (a) {{ if (a) {{ {inner} }} }} }}"
    assert codes(source, Lang.javascript) == []


def test_complexity_boundary() -> None:
    def func(branches: int) -> str:
        body = " ".join(f"if (a == {i}) g();" for i in range(branches))
        return f"function f(a) {{ {body} }}"

    assert codes(func(9), Lang.javascript) == []  # CC 10
    [finding] = linters.builtin_findings(parse(func(10), Lang.javascript))
    assert finding.code == "TQ005" and "karmaşıklığı 11 (> 10)" in finding.message


def test_todo_comments() -> None:
    source = "// TODO: düzelt\n/* FIXME x */\n// HACK\n// XXX\n// todo küçük harf\n// TODOS değil\n"
    assert codes(source, Lang.typescript) == [
        ("TQ006", 1),
        ("TQ006", 2),
        ("TQ006", 3),
        ("TQ006", 4),
    ]
    [first] = linters.builtin_findings(parse("// FIXME: a\nclass A {}\n", Lang.java))
    assert first.message == "FIXME yorumu"
    assert codes("/* TODO */ class A { /* HACK */ }", Lang.java) == [("TQ006", 1), ("TQ006", 1)]
    assert codes("// TODO\nclass A {}", Lang.csharp) == [("TQ006", 1)]
    java_params = "class A { void f(int a, /* x */ int b, int c, int d, int e) {} }"
    assert codes(java_params, Lang.java) == []


def test_findings_sorted_by_line_then_code() -> None:
    source = "function f(a, b, c, d, e, g) { // TODO\n try { x(); } catch (e) {} }"
    assert codes(source, Lang.javascript) == [("TQ002", 1), ("TQ006", 1), ("TQ003", 2)]


# --- MSBuild / Roslyn ----------------------------------------------------------------

MSBUILD = """\
/repo/App/Bad.cs(5,17): warning CS0169: The field 'Bad._x' is never used [/repo/App/App.csproj]
/repo/App/Bad.cs(6,19): warning CA1822: Member 'Name' can be static (https://x.y/ca1822) [/repo/App/App.csproj]
/repo/App/Bad.cs(6,19): warning CA1822: Member 'Name' can be static (https://x.y/ca1822) [/repo/App/App.csproj]
Rel/Other.cs(2,1,2,9): error CS1002: ; expected [/repo/App/App.csproj]
  /repo/App/Ok.cs(1,1): warning IDE0005: Using directive is unnecessary.
Build started...
/repo/App/x.cs: warning without position
"""


def test_parse_msbuild() -> None:
    found = linters.parse_msbuild(MSBUILD, Path("/repo/App"))
    bad = found[Path("/repo/App/Bad.cs").resolve()]
    assert [(f.code, f.line) for f in bad] == [("CS0169", 5), ("CA1822", 6)]
    assert bad[1].message == "Member 'Name' can be static"
    other = found[Path("/repo/App/Rel/Other.cs").resolve()]
    assert [(f.code, f.message, f.line) for f in other] == [("CS1002", "; expected", 2)]
    ok = found[Path("/repo/App/Ok.cs").resolve()]
    assert ok[0].message == "Using directive is unnecessary."
    assert len(found) == 3


def test_roslyn_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    csproj = write(tmp_path / "App" / "App.csproj")
    seen: dict[str, object] = {}

    def fake(cmd, cwd, timeout, env=None):  # type: ignore[no-untyped-def]
        seen.update(cmd=cmd, cwd=cwd, timeout=timeout, env=env)
        return 0, f"{tmp_path}/App/A.cs(3,1): warning CA1000: msg [{csproj}]\n", False

    monkeypatch.setattr(linters, "_exec", fake)
    found = linters.roslyn(csproj, timeout=12)
    assert found == {(tmp_path / "App" / "A.cs").resolve(): [LintFinding("CA1000", "msg", 3)]}
    cmd = seen["cmd"]
    assert isinstance(cmd, list) and cmd[:3] == ["dotnet", "build", str(csproj)]
    assert "-p:AnalysisLevel=latest-recommended" in cmd and "--no-incremental" in cmd
    assert "-p:TreatWarningsAsErrors=false" in cmd
    assert seen["cwd"] == csproj.parent and seen["timeout"] == 12
    assert seen["env"] == {"DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"}


# --- PMD ------------------------------------------------------------------------------

PMD_XML = """<?xml version="1.0"?>
<pmd xmlns="http://pmd.sourceforge.net/report/2.0.0" version="7.7.0">
<file name="{a}">
<violation beginline="4" rule="UnusedPrivateField" priority="3">
Avoid unused private fields
   such as 'x'.
</violation>
<violation beginline="9" rule="EmptyCatchBlock" priority="3">Avoid empty catch blocks</violation>
</file>
<error filename="{a}" msg="parse"/>
</pmd>"""


def test_parse_pmd(tmp_path: Path) -> None:
    a = tmp_path / "A.java"
    report = write(tmp_path / "pmd.xml", PMD_XML.format(a=a))
    relative = write(tmp_path / "rel.xml", PMD_XML.format(a="src/A.java"))
    assert list(linters.parse_pmd(relative, tmp_path)) == [(tmp_path / "src/A.java").resolve()]
    assert list(linters.parse_pmd(report, tmp_path / "x")) == [a.resolve()]
    assert linters.parse_pmd(report) == {
        a.resolve(): [
            LintFinding("PMD:UnusedPrivateField", "Avoid unused private fields such as 'x'.", 4),
            LintFinding("PMD:EmptyCatchBlock", "Avoid empty catch blocks", 9),
        ]
    }


def test_pmd_runs_maven_and_reads_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    stale = write(tmp_path / "target" / "pmd.xml", "eski")
    calls: list[list[str]] = []

    def fake(cmd, cwd, timeout, env=None):  # type: ignore[no-untyped-def]
        calls.append(cmd)
        assert not stale.exists() or stale.read_text() != "eski"  # eski rapor silindi
        write(tmp_path / "target" / "pmd.xml", PMD_XML.format(a=tmp_path / "A.java"))
        return 0, "", False

    monkeypatch.setattr(linters, "_exec", fake)
    found = linters.pmd(tmp_path)
    assert calls[0] == ["mvn", "-B", "-ntp", f"{linters.PMD}:pmd", "-Dformat=xml"]
    assert len(found[(tmp_path / "A.java").resolve()]) == 2

    write(tmp_path / "mvnw")
    out = "a\nb\n[ERROR] c\n[ERROR] derleme hatası\n"
    monkeypatch.setattr(linters, "_exec", lambda cmd, *a, **k: calls.append(cmd) or (1, out, False))
    with pytest.raises(
        ToolchainError, match=r"çıkış kodu 1\): b \[ERROR\] c \[ERROR\] derleme hatası$"
    ):
        linters.pmd(tmp_path)  # rapor üretilmedi (ör. derleme hatası)
    assert calls[1][0] == str(tmp_path / "mvnw")


# --- ESLint ---------------------------------------------------------------------------


def test_parse_eslint(tmp_path: Path) -> None:
    data = [
        {
            "filePath": str(tmp_path / "a.ts"),
            "messages": [
                {"ruleId": "no-var", "message": "Unexpected var", "line": 4},
                {"ruleId": None, "message": "Parsing error", "line": 1},
                {},
            ],
        }
    ]
    output = "uyarı satırı\n" + json.dumps(data)
    assert linters.parse_eslint(output) == {
        (tmp_path / "a.ts").resolve(): [
            LintFinding("ESLint:no-var", "Unexpected var", 4),
            LintFinding("ESLint:parse", "Parsing error", 1),
            LintFinding("ESLint:parse", "", 0),
        ]
    }
    assert linters.parse_eslint("Oops! Something went wrong") == {}
    assert linters.parse_eslint("[bozuk") == {}
    assert linters.parse_eslint('{"x": [1]}') == {}


def test_eslint_requires_local_binary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    files = [tmp_path / "a.ts"]
    assert linters.eslint(tmp_path, files) == {}
    binary = write(tmp_path / "node_modules" / ".bin" / "eslint")
    seen: list[list[str]] = []
    payload = json.dumps([{"filePath": str(files[0]), "messages": []}])
    monkeypatch.setattr(
        linters, "_exec", lambda cmd, *a, **k: seen.append(cmd) or (1, payload, False)
    )
    assert linters.eslint(tmp_path, files) == {files[0].resolve(): []}
    assert seen == [[str(binary), "-f", "json", str(files[0])]]


# --- gruplama -------------------------------------------------------------------------


def test_external_findings_groups_projects(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app = write(tmp_path / "App" / "App.csproj")
    a = write(tmp_path / "App" / "A.cs")
    b = write(tmp_path / "App" / "Sub" / "B.cs")
    loose = write(tmp_path / "Loose.cs")
    java_root = tmp_path / "j"
    write(java_root / "pom.xml")
    j = write(java_root / "src" / "J.java")
    gradle_java = write(tmp_path / "g" / "build.gradle")
    g = write(gradle_java.parent / "G.java")
    web = tmp_path / "web"
    write(web / "package.json", "{}")
    write(web / "node_modules" / ".bin" / "eslint")
    t = write(web / "src" / "t.ts")
    js = write(web / "src" / "u.js")
    other = tmp_path / "other"
    write(other / "package.json", "{}")
    o = write(other / "o.ts")
    py = write(tmp_path / "x.py")

    calls: list[tuple[str, object]] = []

    def fake_roslyn(csproj: Path) -> dict[Path, list[LintFinding]]:
        calls.append(("roslyn", csproj))
        return {a.resolve(): [LintFinding("CA1", "m", 1)]}

    def fake_pmd(root: Path) -> dict[Path, list[LintFinding]]:
        calls.append(("pmd", root))
        return {j.resolve(): [LintFinding("PMD:X", "m", 2)]}

    def fake_eslint(root: Path, files: list[Path]) -> dict[Path, list[LintFinding]]:
        calls.append(("eslint", (root, sorted(files))))
        return {
            t.resolve(): [LintFinding("ESLint:a", "m", 3)],
            a.resolve(): [LintFinding("E", "m", 9)],
        }

    monkeypatch.setattr(linters, "roslyn", fake_roslyn)
    monkeypatch.setattr(linters, "pmd", fake_pmd)
    monkeypatch.setattr(linters, "eslint", fake_eslint)
    found, used = linters.external_findings([a, b, loose, j, g, t, js, o, py])
    assert calls == [
        ("roslyn", app),
        ("pmd", java_root.resolve()),
        ("eslint", (web.resolve(), sorted([t.resolve(), js.resolve()]))),
    ]
    assert used == ["Roslyn analizörleri", "PMD", "ESLint"]
    assert found[a.resolve()] == [LintFinding("CA1", "m", 1), LintFinding("E", "m", 9)]
    assert found[j.resolve()] == [LintFinding("PMD:X", "m", 2)]


def test_external_findings_same_tool_listed_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = [write(tmp_path / p / "A.cs") for p in ("one", "two")]
    for p in ("one", "two"):
        write(tmp_path / p / f"{p}.csproj")
    monkeypatch.setattr(linters, "roslyn", lambda csproj: {})
    found, used = linters.external_findings(files)
    assert found == {} and used == ["Roslyn analizörleri"]


def test_external_findings_tool_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    write(tmp_path / "App.csproj")
    file = write(tmp_path / "A.cs")

    def missing(csproj: Path) -> dict[Path, list[LintFinding]]:
        raise ToolchainError("Komut bulunamadı: dotnet")

    monkeypatch.setattr(linters, "roslyn", missing)
    write(tmp_path / "j" / "pom.xml")
    java = write(tmp_path / "j" / "A.java")
    monkeypatch.setattr(linters, "pmd", lambda root: {java.resolve(): [LintFinding("P", "m", 1)]})
    found, used = linters.external_findings([file, java])
    # Bir aracın yokluğu diğerlerini durdurmaz.
    assert found == {java.resolve(): [LintFinding("P", "m", 1)]}
    assert used == ["Roslyn analizörleri atlandı: Komut bulunamadı: dotnet", "PMD"]


def test_external_findings_nothing_to_do(tmp_path: Path) -> None:
    assert linters.external_findings([write(tmp_path / "a.py")]) == ({}, [])
