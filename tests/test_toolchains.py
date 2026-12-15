"""Araç zincirlerinin birim testleri: dotnet/mvn/npx çağrıları sahte `_exec` ile taklit edilir;
uçtan uca çalıştırmalar `test_integration_langs.py` içinde."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from testquality import toolchains as tc
from testquality.languages import Lang
from testquality.runner import TestRun


def write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


Fake = Callable[[list[str], Path], tuple[int, str, bool]]


@pytest.fixture
def fake_exec(monkeypatch: pytest.MonkeyPatch) -> Callable[[Fake], list[list[str]]]:
    def install(handler: Fake) -> list[list[str]]:
        calls: list[list[str]] = []

        def exec_(cmd, cwd, timeout, env=None):  # type: ignore[no-untyped-def]
            calls.append(list(cmd))
            return handler(list(cmd), cwd)

        monkeypatch.setattr(tc, "_exec", exec_)
        return calls

    return install


def _arg(cmd: list[str], flag: str) -> str:
    return cmd[cmd.index(flag) + 1]


def _opt(cmd: list[str], prefix: str) -> str:
    return next(c.split("=", 1)[1] for c in cmd if c.startswith(prefix))


# --- rapor ayrıştırıcıları -----------------------------------------------------------


def cobertura(filename: str, lines: dict[int, int], source: str | None = None) -> str:
    rows = "".join(f'<line number="{n}" hits="{h}"/>' for n, h in lines.items())
    sources = f"<sources><source>{source}</source></sources>" if source else ""
    return (
        f"<coverage>{sources}<packages><package><classes>"
        f'<class filename="{filename}"><methods><method><lines>{rows}</lines></method></methods>'
        f"<lines>{rows}</lines></class>"
        '<class filename="Other.cs"><lines><line number="1" hits="0"/></lines></class>'
        "</classes></package></packages></coverage>"
    )


def test_cobertura_relative_to_source_and_merged(tmp_path: Path) -> None:
    target = write(tmp_path / "src" / "Calc.cs")
    a = write(tmp_path / "a.xml", cobertura("Calc.cs", {1: 0, 2: 3}, str(tmp_path / "src")))
    b = write(tmp_path / "b.xml", cobertura("src/Calc.cs", {1: 2, 3: 0}))
    hits = tc.cobertura_lines([a, b], target, tmp_path)
    assert hits == {1: 2, 2: 3, 3: 0}
    assert tc._percent(hits) == (pytest.approx(200 / 3), [3])


def test_cobertura_absolute_filename(tmp_path: Path) -> None:
    target = write(tmp_path / "x.ts")
    report = write(tmp_path / "c.xml", cobertura(str(target), {4: 1}))
    assert tc.cobertura_lines([report], target, tmp_path / "elsewhere") == {4: 1}


def test_percent_empty() -> None:
    assert tc._percent({}) == (None, [])
    assert tc._percent({1: 1, 2: 0, 3: 0}) == (pytest.approx(100 / 3), [2, 3])


def test_same_handles_os_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def boom(self: Path, strict: bool = False) -> Path:
        raise OSError("loop")

    monkeypatch.setattr(Path, "resolve", boom)
    assert tc._same(tmp_path, tmp_path) is False


JACOCO_XML = """<report name="r">
  <package name="com/example">
    <sourcefile name="Calc.java">
      <line nr="5" mi="0" ci="3"/><line nr="6" mi="2" ci="0"/>
    </sourcefile>
    <sourcefile name="Other.java"><line nr="1" mi="1" ci="0"/></sourcefile>
  </package>
  <package name="">
    <sourcefile name="Root.java"><line nr="2" mi="0" ci="1"/></sourcefile>
  </package>
</report>"""


def test_jacoco_lines(tmp_path: Path) -> None:
    report = write(tmp_path / "jacoco.xml", JACOCO_XML)
    calc = tmp_path / "src/main/java/com/example/Calc.java"
    assert tc.jacoco_lines(report, calc) == {5: 3, 6: 0}
    assert tc.jacoco_lines(report, tmp_path / "src/main/java/Root.java") == {2: 1}
    assert tc.jacoco_lines(report, tmp_path / "src/main/java/org/example/Calc.java") == {}


def test_junit_counts(tmp_path: Path) -> None:
    single = write(tmp_path / "a.xml", '<testsuite tests="5" failures="1" errors="1" skipped="1"/>')
    multi = write(
        tmp_path / "b.xml",
        '<testsuites><testsuite tests="2" failures="0" errors="0"/>'
        '<testsuite tests="3" failures="2"/></testsuites>',
    )
    assert tc.junit_counts([single, multi]) == (2 + 2 + 1, 1 + 2, 1)


def test_class_names(tmp_path: Path) -> None:
    a = write(tmp_path / "ATests.cs", "public class ATests {}\nclass Helper {}\n")
    b = write(tmp_path / "BTests.cs", "// sınıf yok\n")
    c = write(tmp_path / "Dup.cs", "class ATests {}\n")
    assert tc._class_names([a, b, c]) == ["ATests", "Helper", "BTests"]


def test_exec_runs_and_reports(tmp_path: Path) -> None:
    code, out, timed_out = tc._exec(
        [sys.executable, "-c", "import os,sys; print(os.environ['TQ_X']); sys.exit(3)"],
        tmp_path,
        30,
        {"TQ_X": "merhaba"},
    )
    assert (code, out.strip(), timed_out) == (3, "merhaba", False)


def test_exec_timeout(tmp_path: Path) -> None:
    code, _, timed_out = tc._exec(
        [sys.executable, "-c", "import time; print('x', flush=True); time.sleep(5)"], tmp_path, 0.5
    )
    assert code == -1 and timed_out


def test_exec_timeout_with_bytes_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def raise_timeout(*a: object, **k: object) -> None:
        raise subprocess.TimeoutExpired("x", 1, output=b"partial")

    monkeypatch.setattr(subprocess, "run", raise_timeout)
    assert tc._exec(["x"], tmp_path, 1) == (-1, "partial", True)


def test_exec_missing_command(tmp_path: Path) -> None:
    with pytest.raises(tc.ToolchainError, match="tq-olmayan-komut"):
        tc._exec(["tq-olmayan-komut"], tmp_path, 5)


def test_toolchain_for() -> None:
    assert isinstance(tc.toolchain_for(Lang.python), tc.PythonToolchain)
    assert isinstance(tc.toolchain_for(Lang.csharp), tc.DotnetToolchain)
    assert isinstance(tc.toolchain_for(Lang.java), tc.JavaToolchain)
    node = tc.toolchain_for(Lang.typescript)
    assert isinstance(node, tc.NodeToolchain) and node.lang is Lang.typescript
    assert tc.toolchain_for(Lang.javascript).lang is Lang.javascript


def test_base_toolchain_is_abstract(tmp_path: Path) -> None:
    base = tc.Toolchain()
    for call in (
        lambda: base.root(tmp_path),
        lambda: base.framework(tmp_path),
        lambda: base.default_test_path(tmp_path, tmp_path),
        lambda: base.context(tmp_path, tmp_path, tmp_path),
        lambda: base.run([], tmp_path),
    ):
        with pytest.raises(NotImplementedError):
            call()
    assert base.prepare_workspace(tmp_path, tmp_path) is None


# --- Python ----------------------------------------------------------------------


def test_python_toolchain(project: Path) -> None:
    chain = tc.PythonToolchain()
    root = chain.root(project / "calc.py")
    assert root == project.resolve()
    assert chain.framework(root) == "pytest"
    test_file = chain.default_test_path(project / "calc.py", root)
    assert test_file == root / "tests" / "test_calc_generated.py"
    assert "`import calc`" in chain.context(project / "calc.py", root, test_file)
    run = chain.run([project / "test_calc_strong.py"], root, target=project / "calc.py")
    assert run.ok and run.coverage == 100.0


# --- C# ----------------------------------------------------------------------------

TEST_CSPROJ = '<Project><ItemGroup><PackageReference Include="{pkg}" />{ref}</ItemGroup></Project>'


@pytest.fixture
def dotnet_repo(tmp_path: Path) -> Path:
    write(tmp_path / "App.sln")
    write(tmp_path / "src/App/App.csproj", "<Project />")
    write(tmp_path / "src/App/Calc.cs", "namespace App.Math;\npublic class Calc {}\n")
    write(tmp_path / "src/Lib/Lib.csproj", "<Project />")
    write(tmp_path / "src/Lib/Util.cs", "public class Util {}\n")
    ref = '<ProjectReference Include="..\\..\\src\\App\\App.csproj" />'
    write(
        tmp_path / "tests/Other.Tests/Other.Tests.csproj", TEST_CSPROJ.format(pkg="xunit", ref="")
    )
    write(tmp_path / "tests/App.Tests/App.Tests.csproj", TEST_CSPROJ.format(pkg="xunit", ref=ref))
    write(
        tmp_path / "tests/App.Tests/bin/Debug/Copy.csproj", TEST_CSPROJ.format(pkg="xunit", ref="")
    )
    return tmp_path


def test_dotnet_root_prefers_solution(
    dotnet_repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    chain = tc.DotnetToolchain()
    assert chain.root(dotnet_repo / "src/App/Calc.cs") == dotnet_repo.resolve()
    lone = tmp_path_factory.mktemp("lone")
    write(lone / "P/P.csproj")
    assert chain.root(write(lone / "P/A.cs")) == (lone / "P").resolve()
    git = tmp_path_factory.mktemp("git")
    (git / ".git").mkdir()
    assert chain.root(write(git / "P/A.cs")) == git.resolve()


def test_dotnet_root_without_markers(tmp_path: Path) -> None:
    # tmp_path'in üst klasörlerinde .git/.sln yoksa dosyanın klasörüne düşer.
    file = write(tmp_path / "A.cs")
    root = tc.DotnetToolchain().root(file)
    assert root in {tmp_path.resolve(), *tmp_path.resolve().parents}


def test_dotnet_test_project_selection(dotnet_repo: Path) -> None:
    chain = tc.DotnetToolchain()
    projects = chain.test_projects(dotnet_repo)
    assert [p.parent.name for p in projects] == ["App.Tests", "Other.Tests"]
    # Kaynak projeye referans veren test projesi seçilir.
    chosen = chain.test_project_for(dotnet_repo / "src/App/Calc.cs", dotnet_repo)
    assert chosen.parent.name == "App.Tests"
    # Referans yoksa: isim önekiyle, o da yoksa ilk proje.
    write(dotnet_repo / "tests/Lib.Tests/Lib.Tests.csproj", TEST_CSPROJ.format(pkg="NUnit", ref=""))
    assert chain.test_project_for(dotnet_repo / "src/Lib/Util.cs", dotnet_repo).parent.name == (
        "Lib.Tests"
    )
    loose = write(dotnet_repo / "loose/Loose.cs")
    assert chain.test_project_for(loose, dotnet_repo).parent.name == "App.Tests"
    test_file = chain.default_test_path(dotnet_repo / "src/App/Calc.cs", dotnet_repo)
    assert test_file == projects[0].parent / "CalcGeneratedTests.cs"


def test_dotnet_without_test_project(tmp_path: Path) -> None:
    write(tmp_path / "App.sln")
    src = write(tmp_path / "App/Calc.cs")
    with pytest.raises(tc.ToolchainError, match="dotnet new xunit"):
        tc.DotnetToolchain().default_test_path(src, tmp_path)


@pytest.mark.parametrize(
    ("pkg", "expected"),
    [
        ("xunit", "xUnit"),
        ("NUnit", "NUnit"),
        ("MSTest.TestFramework", "MSTest"),
        ("Microsoft.NET.Test.Sdk", "xUnit"),
    ],
)
def test_dotnet_framework(tmp_path: Path, pkg: str, expected: str) -> None:
    write(tmp_path / "T/T.csproj", TEST_CSPROJ.format(pkg=pkg, ref=""))
    assert tc.DotnetToolchain().framework(tmp_path) == expected


def test_dotnet_context(dotnet_repo: Path) -> None:
    chain = tc.DotnetToolchain()
    test_file = dotnet_repo / "tests/App.Tests/CalcGeneratedTests.cs"
    text = chain.context(dotnet_repo / "src/App/Calc.cs", dotnet_repo, test_file)
    assert "namespace `App.Math`" in text
    assert "`App.Tests.csproj`" in text and "`CalcGeneratedTests`" in text and "xUnit" in text
    bare = chain.context(dotnet_repo / "src/Lib/Util.cs", dotnet_repo, Path("/x/UtilTests.cs"))
    assert "namespace" not in bare and "`?`" in bare


def _dotnet_handler(trx: str | None, coverage: str | None = None, timed_out: bool = False) -> Fake:
    def handler(cmd: list[str], cwd: Path) -> tuple[int, str, bool]:
        results = Path(_arg(cmd, "--results-directory"))
        if trx is not None:
            write(results / "tq.trx", trx)
        if coverage is not None:
            write(results / "guid" / "coverage.cobertura.xml", coverage)
        return (0 if trx else 1), "dotnet çıktısı", timed_out

    return handler


TRX = (
    '<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><ResultSummary>'
    '<Counters total="7" passed="4" failed="2" error="1" timeout="1" /></ResultSummary></TestRun>'
)


def test_dotnet_run_parses_trx_and_coverage(dotnet_repo: Path, fake_exec) -> None:  # type: ignore[no-untyped-def]
    target = dotnet_repo / "src/App/Calc.cs"
    test = write(dotnet_repo / "tests/App.Tests/CalcTests.cs", "public class CalcTests {}")
    calls = fake_exec(_dotnet_handler(TRX, cobertura(str(target), {1: 1, 2: 0})))
    run = tc.DotnetToolchain().run([test], dotnet_repo, target=target)
    assert (run.passed, run.failed, run.errors) == (4, 2, 2)
    assert run.coverage == 50.0 and run.missing_lines == [2]
    cmd = calls[0]
    assert cmd[:3] == ["dotnet", "test", str(dotnet_repo / "tests/App.Tests/App.Tests.csproj")]
    assert _arg(cmd, "--filter") == "FullyQualifiedName~CalcTests"
    assert "XPlat Code Coverage" in cmd


def test_dotnet_run_multiple_projects_uses_root(dotnet_repo: Path, fake_exec) -> None:  # type: ignore[no-untyped-def]
    a = write(dotnet_repo / "tests/App.Tests/ATests.cs", "class ATests {}")
    b = write(dotnet_repo / "tests/Other.Tests/BTests.cs", "class BTests {}")
    calls = fake_exec(_dotnet_handler('<TestRun xmlns="x" />'))
    run = tc.DotnetToolchain().run([a, b], dotnet_repo)
    assert (run.passed, run.failed, run.errors, run.coverage) == (0, 0, 0, None)
    assert calls[0][2] == str(dotnet_repo)
    assert _arg(calls[0], "--filter") == "FullyQualifiedName~ATests|FullyQualifiedName~BTests"
    assert "--collect" not in calls[0]


def test_dotnet_run_without_classes_has_no_filter(dotnet_repo: Path, fake_exec) -> None:  # type: ignore[no-untyped-def]
    calls = fake_exec(_dotnet_handler(TRX))
    tc.DotnetToolchain().run([], dotnet_repo)
    assert "--filter" not in calls[0] and calls[0][2] == str(dotnet_repo)


def test_dotnet_build_failure_and_timeout(dotnet_repo: Path, fake_exec) -> None:  # type: ignore[no-untyped-def]
    test = write(dotnet_repo / "tests/App.Tests/CalcTests.cs", "class CalcTests {}")
    fake_exec(_dotnet_handler(None))
    run = tc.DotnetToolchain().run([test], dotnet_repo)
    assert run.build_failed and not run.ok and run.output == "dotnet çıktısı"
    assert (run.passed, run.failed, run.errors) == (0, 0, 1)
    fake_exec(_dotnet_handler(None, timed_out=True))
    run = tc.DotnetToolchain().run([test], dotnet_repo)
    assert run.timed_out and not run.build_failed


# --- Java ----------------------------------------------------------------------------


@pytest.fixture
def maven(tmp_path: Path) -> Path:
    write(tmp_path / "pom.xml", "<project><artifactId>junit-jupiter</artifactId></project>")
    write(tmp_path / "src/main/java/com/example/Calc.java", "package com.example;\nclass Calc {}\n")
    return tmp_path


def test_java_paths_and_context(maven: Path) -> None:
    chain = tc.JavaToolchain()
    src = maven / "src/main/java/com/example/Calc.java"
    assert chain.root(src) == maven.resolve()
    test_file = chain.default_test_path(src, maven)
    assert test_file == maven / "src/test/java/com/example/CalcGeneratedTest.java"
    loose = write(maven / "Loose.java")
    assert chain.default_test_path(loose, maven) == maven / "src/test/java/LooseGeneratedTest.java"
    text = chain.context(src, maven, test_file)
    assert "paket `com.example`" in text and "`CalcGeneratedTest`" in text and "JUnit 5" in text
    assert "paket" not in chain.context(loose, maven, test_file)


def test_java_root_fallback(tmp_path: Path) -> None:
    file = write(tmp_path / "A.java")
    assert tc.JavaToolchain().root(file) in {tmp_path.resolve(), *tmp_path.resolve().parents}


@pytest.mark.parametrize(
    ("build", "text", "expected"),
    [
        ("pom.xml", "<artifactId>junit-jupiter</artifactId>", "JUnit 5"),
        ("pom.xml", "<artifactId>junit</artifactId>", "JUnit 4"),
        (
            "build.gradle",
            "test { useJUnitPlatform() }\ntestImplementation 'junit:junit'",
            "JUnit 5",
        ),
        ("build.gradle.kts", "dependencies {}", "JUnit 5"),
    ],
)
def test_java_framework(tmp_path: Path, build: str, text: str, expected: str) -> None:
    write(tmp_path / build, text)
    assert tc.JavaToolchain().framework(tmp_path) == expected


def _java_handler(
    reports: Path, xml: str | None, jacoco: tuple[Path, str] | None = None, timed_out: bool = False
) -> Fake:
    def handler(cmd: list[str], cwd: Path) -> tuple[int, str, bool]:
        if xml is not None:
            write(reports / "TEST-com.example.CalcTest.xml", xml)
        if jacoco is not None:
            write(*jacoco)
        return 0, "build çıktısı", timed_out

    return handler


def test_maven_run(maven: Path, fake_exec) -> None:  # type: ignore[no-untyped-def]
    reports = maven / "target/surefire-reports"
    write(reports / "TEST-stale.xml", '<testsuite tests="99"/>')  # eski rapor silinmeli
    jacoco = maven / "target/site/jacoco/jacoco.xml"
    src = maven / "src/main/java/com/example/Calc.java"
    test = write(maven / "src/test/java/com/example/CalcTest.java")
    calls = fake_exec(
        _java_handler(reports, '<testsuite tests="3" failures="1"/>', (jacoco, JACOCO_XML))
    )
    run = tc.JavaToolchain().run([test], maven, target=src)
    assert (run.passed, run.failed, run.errors) == (2, 1, 0)
    assert run.coverage == 50.0 and run.missing_lines == [6]
    cmd = calls[0]
    assert cmd[0] == "mvn" and "-Dtest=CalcTest" in cmd
    assert cmd[-3:] == [f"{tc.JACOCO}:prepare-agent", "test", f"{tc.JACOCO}:report"]

    write(maven / "mvnw")
    calls = fake_exec(_java_handler(reports, '<testsuite tests="1"/>'))
    run = tc.JavaToolchain().run([test], maven)
    assert calls[0][0] == str(maven / "mvnw") and calls[0][-1] == "test"
    assert run.ok and run.coverage is None and not jacoco.exists()


def test_maven_build_failure_and_timeout(maven: Path, fake_exec) -> None:  # type: ignore[no-untyped-def]
    reports = maven / "target/surefire-reports"
    test = maven / "src/test/java/com/example/CalcTest.java"
    fake_exec(_java_handler(reports, None))
    run = tc.JavaToolchain().run([test], maven)
    assert run.build_failed and (run.passed, run.failed, run.errors) == (0, 0, 1)
    fake_exec(_java_handler(reports, None, timed_out=True))
    assert tc.JavaToolchain().run([test], maven).timed_out


def test_gradle_run(tmp_path: Path, fake_exec) -> None:  # type: ignore[no-untyped-def]
    write(tmp_path / "build.gradle", "plugins { id 'jacoco' }")
    src = write(tmp_path / "src/main/java/com/example/Calc.java")
    tests = [Path("ATest.java"), Path("BTest.java")]
    reports = tmp_path / "build/test-results/test"
    jacoco = tmp_path / "build/reports/jacoco/test/jacocoTestReport.xml"
    calls = fake_exec(_java_handler(reports, '<testsuite tests="2"/>', (jacoco, JACOCO_XML)))
    run = tc.JavaToolchain().run(tests, tmp_path, target=src)
    assert calls[0] == [
        "gradle",
        "test",
        "--continue",
        "--console=plain",
        "--tests",
        "ATest",
        "--tests",
        "BTest",
        "jacocoTestReport",
    ]
    assert run.ok and run.coverage == 50.0

    write(tmp_path / "build.gradle", "plugins { id 'java' }")
    write(tmp_path / "gradlew")
    calls = fake_exec(_java_handler(reports, '<testsuite tests="2"/>'))
    run = tc.JavaToolchain().run(tests, tmp_path, target=src)
    assert calls[0][0] == str(tmp_path / "gradlew") and "jacocoTestReport" not in calls[0]
    assert run.coverage is None


# --- JavaScript / TypeScript -----------------------------------------------------------


def node_project(root: Path, deps: dict[str, str], module: bool = True) -> Path:
    pkg: dict[str, object] = {"devDependencies": deps}
    if module:
        pkg["type"] = "module"
    write(root / "package.json", json.dumps(pkg))
    return write(root / "src/calc.ts", "export const x = 1;\n")


def test_node_framework_detection(tmp_path: Path) -> None:
    chain = tc.NodeToolchain(Lang.typescript)
    node_project(tmp_path, {"vitest": "3"})
    assert chain.framework(tmp_path) == "Vitest"
    write(tmp_path / "package.json", json.dumps({"dependencies": {"jest": "30"}}))
    assert chain.framework(tmp_path) == "Jest"
    write(tmp_path / "package.json", "{bozuk")
    with pytest.raises(tc.ToolchainError, match="vitest veya jest"):
        chain.framework(tmp_path)
    write(tmp_path / "package.json", "[]")
    assert chain._package(tmp_path) == {}


def test_node_paths_and_context(tmp_path: Path) -> None:
    chain = tc.NodeToolchain(Lang.typescript)
    src = node_project(tmp_path, {"vitest": "3"})
    assert chain.root(src) == tmp_path.resolve()
    test_file = chain.default_test_path(src, tmp_path)
    assert test_file == tmp_path / "src/calc.generated.test.ts"
    text = chain.context(src, tmp_path, test_file)
    assert "`./calc`" in text and "ESM" in text and "from 'vitest'" in text
    node_project(tmp_path, {"jest": "30"}, module=False)
    text = chain.context(src, tmp_path, tmp_path / "tests" / "calc.test.ts")
    assert "`../src/calc`" in text and "CommonJS/ESM" in text and "Jest globalleri" in text


def test_node_root_fallback(tmp_path: Path) -> None:
    file = write(tmp_path / "a.js")
    root = tc.NodeToolchain(Lang.javascript).root(file)
    assert root in {tmp_path.resolve(), *tmp_path.resolve().parents}


def _node_handler(
    result: dict[str, object] | None, coverage: str | None = None, timed_out: bool = False
) -> Fake:
    def handler(cmd: list[str], cwd: Path) -> tuple[int, str, bool]:
        out = _opt(cmd, "--outputFile=")
        if result is not None:
            write(Path(out), json.dumps(result))
        if coverage is not None:
            cov_dir = next(
                (
                    c.split("=", 1)[1]
                    for c in cmd
                    if c.startswith(("--coverage.reportsDirectory=", "--coverageDirectory="))
                ),
                None,
            )
            if cov_dir:
                write(Path(cov_dir) / "cobertura-coverage.xml", coverage)
        return 0, "node çıktısı", timed_out

    return handler


RESULT = {
    "numPassedTests": 3,
    "numFailedTests": 1,
    "numRuntimeErrorTestSuites": 0,
    "testResults": [
        {"status": "failed", "assertionResults": []},
        {"status": "failed", "assertionResults": [{"status": "failed"}]},
        {"status": "failed", "assertionResults": [{"status": "failed"}]},
        {"status": "passed", "assertionResults": []},
    ],
}


def test_vitest_run(tmp_path: Path, fake_exec) -> None:  # type: ignore[no-untyped-def]
    src = node_project(tmp_path, {"vitest": "3"})
    test = tmp_path / "src/calc.test.ts"
    calls = fake_exec(_node_handler(RESULT, cobertura("src/calc.ts", {1: 1})))
    # @vitest/coverage-v8 kurulu değil: kapsamsız çalışır.
    run = tc.NodeToolchain(Lang.typescript).run([test], tmp_path, target=src)
    assert calls[0][:4] == ["npx", "--no-install", "vitest", "run"]
    assert not any("coverage" in c for c in calls[0])
    assert (run.passed, run.failed, run.errors, run.coverage) == (3, 1, 1, None)

    write(tmp_path / "node_modules/@vitest/coverage-v8/package.json")
    write(tmp_path / "node_modules/.bin/vitest")
    calls = fake_exec(_node_handler(RESULT, cobertura("src/calc.ts", {1: 1, 2: 0})))
    run = tc.NodeToolchain(Lang.typescript).run([test], tmp_path, target=src)
    assert calls[0][0] == str(tmp_path / "node_modules/.bin/vitest")
    assert "--coverage.include=src/calc.ts" in calls[0]
    assert run.coverage == 50.0 and run.missing_lines == [2]


def test_jest_run(tmp_path: Path, fake_exec) -> None:  # type: ignore[no-untyped-def]
    src = node_project(tmp_path, {"jest": "30"})
    test = tmp_path / "src/calc.test.js"
    result = {**RESULT, "numRuntimeErrorTestSuites": 2}
    calls = fake_exec(_node_handler(result, cobertura("src/calc.ts", {1: 1})))
    run = tc.NodeToolchain(Lang.javascript).run([test], tmp_path, target=src)
    assert calls[0][:3] == ["npx", "--no-install", "jest"]
    assert "--collectCoverageFrom=src/calc.ts" in calls[0] and "--runTestsByPath" in calls[0]
    assert (run.errors, run.coverage) == (2, 100.0)

    calls = fake_exec(_node_handler(result))
    run = tc.NodeToolchain(Lang.javascript).run([test], tmp_path)
    assert "--coverage" not in calls[0] and run.coverage is None


def test_node_missing_report_and_timeout(tmp_path: Path, fake_exec) -> None:  # type: ignore[no-untyped-def]
    node_project(tmp_path, {"vitest": "3"})
    fake_exec(_node_handler(None))
    run = tc.NodeToolchain(Lang.typescript).run([Path("a.test.ts")], tmp_path)
    assert run.build_failed and (run.passed, run.failed, run.errors) == (0, 0, 1)
    fake_exec(_node_handler(None, timed_out=True))
    assert tc.NodeToolchain(Lang.typescript).run([Path("a.test.ts")], tmp_path).timed_out


def test_node_prepare_workspace_links_node_modules(tmp_path: Path) -> None:
    root, ws = tmp_path / "root", tmp_path / "ws"
    (root / "node_modules" / "vitest").mkdir(parents=True)
    ws.mkdir()
    chain = tc.NodeToolchain(Lang.typescript)
    chain.prepare_workspace(ws, root)
    assert (ws / "node_modules").is_symlink() and (ws / "node_modules" / "vitest").is_dir()
    chain.prepare_workspace(ws, root)  # ikinci çağrı sorun çıkarmaz
    empty = tmp_path / "empty"
    empty.mkdir()
    chain.prepare_workspace(empty, tmp_path / "yok")
    assert not (empty / "node_modules").exists()


def test_testrun_build_failed_is_not_ok() -> None:
    assert not TestRun(1, 0, 0, "", build_failed=False).build_failed
    assert TestRun(1, 0, 0, "").ok
