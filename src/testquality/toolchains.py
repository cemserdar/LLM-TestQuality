"""Dile özgü test araç zincirleri: proje kökü, test dosyası yeri, test çalıştırma ve kapsam.

| Dil                     | Test çalıştırıcı                 | Kapsam                      |
|-------------------------|----------------------------------|-----------------------------|
| Python                  | pytest                           | pytest-cov                  |
| C#                      | dotnet test (xUnit/NUnit/MSTest) | coverlet (Cobertura)        |
| Java                    | Maven (Surefire) / Gradle        | JaCoCo                      |
| JavaScript / TypeScript | Vitest / Jest                    | v8 / istanbul (Cobertura)   |
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from pathlib import Path

from .languages import SKIP_DIRS, Lang
from .runner import TestRun, find_project_root, module_name, run_pytest

JACOCO = "org.jacoco:jacoco-maven-plugin:0.8.13"


class ToolchainError(RuntimeError):
    """Hedef projede gerekli test altyapısı bulunamadığında fırlatılır."""


# --- ortak yardımcılar ---------------------------------------------------------


def _nearest(start: Path, match: Callable[[Path], bool]) -> Path | None:
    current = start.resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if match(candidate):
            return candidate
    return None


def _has(*patterns: str) -> Callable[[Path], bool]:
    return lambda d: any(next(d.glob(p), None) is not None for p in patterns)


def _exec(
    cmd: Sequence[str], cwd: Path, timeout: float, env: dict[str, str] | None = None
) -> tuple[int, str, bool]:
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=cwd,
            env={**os.environ, **(env or {})},
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        return -1, out, True
    except FileNotFoundError as e:
        raise ToolchainError(f"Komut bulunamadı: {cmd[0]} (kurulu ve PATH'te mi?)") from e
    return proc.returncode, proc.stdout + proc.stderr, False


def _percent(hits: dict[int, int]) -> tuple[float | None, list[int]]:
    if not hits:
        return None, []
    missing = sorted(n for n, h in hits.items() if h == 0)
    return 100 * (len(hits) - len(missing)) / len(hits), missing


def cobertura_lines(reports: Sequence[Path], target: Path, root: Path) -> dict[int, int]:
    """Cobertura XML raporlarından hedef dosyanın satır -> çalışma sayısı tablosu."""
    wanted = target.resolve()
    hits: dict[int, int] = {}
    for report in reports:
        tree = ET.parse(report)
        sources = [Path(s.text.strip()) for s in tree.iter("source") if s.text and s.text.strip()]
        for cls in tree.iter("class"):
            name = cls.get("filename") or ""
            candidates = (
                [Path(name)]
                if Path(name).is_absolute()
                else [
                    *(src / name for src in sources),
                    root / name,
                ]
            )
            if not any(_same(c, wanted) for c in candidates):
                continue
            for line in cls.iter("line"):
                nr, count = int(line.get("number", "0")), int(line.get("hits", "0"))
                hits[nr] = max(hits.get(nr, 0), count)
    return hits


def _same(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b
    except OSError:
        return False


def jacoco_lines(report: Path, target: Path) -> dict[int, int]:
    hits: dict[int, int] = {}
    suffix = target.resolve().as_posix()
    for package in ET.parse(report).iter("package"):
        pkg = package.get("name", "")
        for source in package.iter("sourcefile"):
            rel = f"{pkg}/{source.get('name')}" if pkg else str(source.get("name"))
            if not suffix.endswith("/" + rel):
                continue
            for line in source.iter("line"):
                hits[int(line.get("nr", "0"))] = int(line.get("ci", "0"))
    return hits


def junit_counts(reports: Sequence[Path]) -> tuple[int, int, int]:
    passed = failed = errors = 0
    for report in reports:
        root = ET.parse(report).getroot()
        suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
        for s in suites:
            tests, fail = int(s.get("tests", 0)), int(s.get("failures", 0))
            err, skip = int(s.get("errors", 0)), int(s.get("skipped", 0))
            passed += tests - fail - err - skip
            failed += fail
            errors += err
    return passed, failed, errors


def _class_names(tests: Sequence[Path]) -> list[str]:
    names: list[str] = []
    for t in tests:
        found = re.findall(r"\bclass\s+(\w+)", t.read_text(encoding="utf-8", errors="replace"))
        names.extend(found or [t.stem])
    return list(dict.fromkeys(names))


# --- araç zincirleri -----------------------------------------------------------


class Toolchain:
    lang: Lang
    # Mutasyon çalışma kopyalarına alınmayan klasörler.
    ignore: tuple[str, ...] = tuple(SKIP_DIRS)

    def root(self, source: Path) -> Path:
        raise NotImplementedError

    def framework(self, root: Path) -> str:
        raise NotImplementedError

    def default_test_path(self, source: Path, root: Path) -> Path:
        raise NotImplementedError

    def context(self, source: Path, root: Path, test_file: Path) -> str:
        """Model için: kaynak nasıl import edilir, test dosyası/sınıfı nasıl adlandırılmalı."""
        raise NotImplementedError

    def run(
        self, tests: list[Path], root: Path, target: Path | None = None, timeout: float = 900
    ) -> TestRun:
        raise NotImplementedError

    def prepare_workspace(self, workspace: Path, root: Path) -> None:
        """Mutasyon çalışma kopyası oluşturulduktan sonra (ör. node_modules bağlantısı)."""


class PythonToolchain(Toolchain):
    lang = Lang.python

    def root(self, source: Path) -> Path:
        return find_project_root(source)

    def framework(self, root: Path) -> str:
        return "pytest"

    def default_test_path(self, source: Path, root: Path) -> Path:
        return root / "tests" / f"test_{source.stem}_generated.py"

    def context(self, source: Path, root: Path, test_file: Path) -> str:
        module = module_name(source, root)
        return (
            f"Test edilecek modül `{module}` "
            f"(import: `import {module}` veya `from {module} import ...`)."
        )

    def run(
        self, tests: list[Path], root: Path, target: Path | None = None, timeout: float = 300
    ) -> TestRun:
        return run_pytest(tests, root, target=target, timeout=timeout)


class DotnetToolchain(Toolchain):
    lang = Lang.csharp
    _TEST_MARKERS = ("Microsoft.NET.Test.Sdk", "xunit", "NUnit", "MSTest")

    def root(self, source: Path) -> Path:
        return (
            _nearest(source, _has("*.sln", "*.slnx"))
            or _nearest(source, lambda d: (d / ".git").exists())
            or _nearest(source, _has("*.csproj"))
            or source.resolve().parent
        )

    def test_projects(self, root: Path) -> list[Path]:
        found = []
        for csproj in sorted(root.rglob("*.csproj")):
            if any(p in SKIP_DIRS for p in csproj.relative_to(root).parts):
                continue
            text = csproj.read_text(encoding="utf-8", errors="replace")
            if any(m.lower() in text.lower() for m in self._TEST_MARKERS):
                found.append(csproj)
        return found

    def test_project_for(self, source: Path, root: Path) -> Path:
        projects = self.test_projects(root)
        if not projects:
            raise ToolchainError(
                "C# test projesi bulunamadı. Örnek kurulum:\n"
                "  dotnet new xunit -o MyApp.Tests\n"
                "  dotnet add MyApp.Tests reference MyApp/MyApp.csproj\n"
                "  dotnet sln add MyApp.Tests"
            )
        own = _nearest(source, _has("*.csproj"))
        own_name = next(own.glob("*.csproj")).stem if own else ""
        for p in projects:
            if own_name and f"{own_name}.csproj" in p.read_text(encoding="utf-8", errors="replace"):
                return p
        return next((p for p in projects if own_name and p.stem.startswith(own_name)), projects[0])

    def framework(self, root: Path) -> str:
        text = " ".join(p.read_text(errors="replace").lower() for p in self.test_projects(root))
        if "nunit" in text:
            return "NUnit"
        if "mstest" in text:
            return "MSTest"
        return "xUnit"

    def default_test_path(self, source: Path, root: Path) -> Path:
        return self.test_project_for(source, root).parent / f"{source.stem}GeneratedTests.cs"

    def context(self, source: Path, root: Path, test_file: Path) -> str:
        text = source.read_text(encoding="utf-8", errors="replace")
        ns = re.search(r"^\s*namespace\s+([\w.]+)", text, re.M)
        project = _nearest(test_file, _has("*.csproj"))
        proj_name = next(project.glob("*.csproj")).name if project else "?"
        return (
            f"Kaynak dosya `{source.name}`"
            + (f", namespace `{ns.group(1)}`" if ns else "")
            + f". Test dosyası `{test_file.name}` test projesi `{proj_name}` içine yazılacak; "
            f"test sınıfının adı `{test_file.stem}` olsun. Test çatısı: {self.framework(root)}."
        )

    def run(
        self, tests: list[Path], root: Path, target: Path | None = None, timeout: float = 900
    ) -> TestRun:
        projects = {_nearest(t, _has("*.csproj")) for t in tests}
        where: Path = root
        if len(projects) == 1 and (only := projects.pop()) is not None:
            where = next(only.glob("*.csproj"))
        classes = _class_names(tests)
        with tempfile.TemporaryDirectory(prefix="tq-dotnet-") as tmp:
            cmd = [
                "dotnet",
                "test",
                str(where),
                "--nologo",
                "--logger",
                "trx;LogFileName=tq.trx",
                "--results-directory",
                tmp,
            ]
            if classes:
                cmd += ["--filter", "|".join(f"FullyQualifiedName~{c}" for c in classes)]
            if target is not None:
                cmd += ["--collect", "XPlat Code Coverage"]
            env = {"DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"}
            _, output, timed_out = _exec(cmd, root, timeout, env)
            if timed_out:
                return TestRun(0, 0, 0, output, timed_out=True)
            trx = Path(tmp) / "tq.trx"
            if not trx.exists():
                return TestRun(0, 0, 1, output, build_failed=True)
            ns = {"t": "http://microsoft.com/schemas/VisualStudio/TeamTest/2010"}
            counters = ET.parse(trx).find(".//t:Counters", ns)
            c = counters.attrib if counters is not None else {}

            def get(key: str) -> int:
                return int(c.get(key, 0))

            run = TestRun(get("passed"), get("failed"), get("error") + get("timeout"), output)
            if target is not None:
                reports = list(Path(tmp).rglob("coverage.cobertura.xml"))
                run.coverage, run.missing_lines = _percent(cobertura_lines(reports, target, root))
        return run


class JavaToolchain(Toolchain):
    lang = Lang.java
    _BUILD = ("pom.xml", "build.gradle", "build.gradle.kts")

    def root(self, source: Path) -> Path:
        return _nearest(source, _has(*self._BUILD)) or source.resolve().parent

    def _build_text(self, root: Path) -> str:
        return " ".join(
            (root / f).read_text(errors="replace") for f in self._BUILD if (root / f).exists()
        )

    def framework(self, root: Path) -> str:
        text = self._build_text(root)
        if "junit-jupiter" in text or "useJUnitPlatform" in text or "junit" not in text:
            return "JUnit 5"
        return "JUnit 4"

    def default_test_path(self, source: Path, root: Path) -> Path:
        name = f"{source.stem}GeneratedTest.java"
        parts = source.resolve().relative_to(root.resolve()).parts
        if parts[:3] == ("src", "main", "java"):
            return root.joinpath("src", "test", "java", *parts[3:-1], name)
        return root / "src" / "test" / "java" / name

    def context(self, source: Path, root: Path, test_file: Path) -> str:
        text = source.read_text(encoding="utf-8", errors="replace")
        pkg = re.search(r"^\s*package\s+([\w.]+)\s*;", text, re.M)
        return (
            f"Kaynak dosya `{source.name}`"
            + (f", paket `{pkg.group(1)}` (test aynı pakette olsun)" if pkg else "")
            + f". Test sınıfının adı `{test_file.stem}` olmalı (dosya adıyla aynı). "
            f"Test çatısı: {self.framework(root)}."
        )

    def _wrapper(self, root: Path, name: str) -> str:
        script = root / name
        return str(script) if script.exists() else name.removesuffix("w")

    def run(
        self, tests: list[Path], root: Path, target: Path | None = None, timeout: float = 900
    ) -> TestRun:
        classes = [t.stem for t in tests]
        if (root / "pom.xml").exists():
            return self._maven(classes, root, target, timeout)
        return self._gradle(classes, root, target, timeout)

    def _maven(
        self, classes: list[str], root: Path, target: Path | None, timeout: float
    ) -> TestRun:
        reports_dir = root / "target" / "surefire-reports"
        jacoco_xml = root / "target" / "site" / "jacoco" / "jacoco.xml"
        shutil.rmtree(reports_dir, ignore_errors=True)
        jacoco_xml.unlink(missing_ok=True)
        cmd = [
            self._wrapper(root, "mvnw"),
            "-B",
            "-ntp",
            "-Dmaven.test.failure.ignore=true",
            "-Dsurefire.failIfNoSpecifiedTests=false",
            f"-Dtest={','.join(classes)}",
        ]
        cmd += [f"{JACOCO}:prepare-agent", "test", f"{JACOCO}:report"] if target else ["test"]
        _, output, timed_out = _exec(cmd, root, timeout)
        return self._collect(
            output, timed_out, list(reports_dir.glob("TEST-*.xml")), jacoco_xml, target
        )

    def _gradle(
        self, classes: list[str], root: Path, target: Path | None, timeout: float
    ) -> TestRun:
        reports_dir = root / "build" / "test-results" / "test"
        jacoco_xml = root / "build" / "reports" / "jacoco" / "test" / "jacocoTestReport.xml"
        shutil.rmtree(reports_dir, ignore_errors=True)
        jacoco_xml.unlink(missing_ok=True)
        cmd = [self._wrapper(root, "gradlew"), "test", "--continue", "--console=plain"]
        for c in classes:
            cmd += ["--tests", c]
        if target is not None and "jacoco" in self._build_text(root):
            cmd.append("jacocoTestReport")
        _, output, timed_out = _exec(cmd, root, timeout)
        return self._collect(
            output, timed_out, list(reports_dir.glob("TEST-*.xml")), jacoco_xml, target
        )

    def _collect(
        self,
        output: str,
        timed_out: bool,
        reports: list[Path],
        jacoco_xml: Path,
        target: Path | None,
    ) -> TestRun:
        if timed_out:
            return TestRun(0, 0, 0, output, timed_out=True)
        if not reports:
            return TestRun(0, 0, 1, output, build_failed=True)
        run = TestRun(*junit_counts(reports), output)
        if target is not None and jacoco_xml.exists():
            run.coverage, run.missing_lines = _percent(jacoco_lines(jacoco_xml, target))
        return run


class NodeToolchain(Toolchain):
    ignore = tuple(SKIP_DIRS)

    def __init__(self, lang: Lang) -> None:
        self.lang = lang

    def root(self, source: Path) -> Path:
        return _nearest(source, lambda d: (d / "package.json").exists()) or source.resolve().parent

    def _package(self, root: Path) -> dict[str, object]:
        try:
            data = json.loads((root / "package.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def framework(self, root: Path) -> str:
        pkg = self._package(root)
        deps: dict[str, object] = {
            **(pkg.get("dependencies") or {}),  # type: ignore[dict-item]
            **(pkg.get("devDependencies") or {}),  # type: ignore[dict-item]
        }
        if "vitest" in deps:
            return "Vitest"
        if "jest" in deps:
            return "Jest"
        raise ToolchainError(
            "package.json içinde vitest veya jest bulunamadı. "
            "Örnek: npm i -D vitest @vitest/coverage-v8"
        )

    def default_test_path(self, source: Path, root: Path) -> Path:
        return source.with_name(f"{source.stem}.generated.test{source.suffix}")

    def context(self, source: Path, root: Path, test_file: Path) -> str:
        rel = os.path.relpath(source.with_suffix(""), test_file.parent).replace(os.sep, "/")
        rel = rel if rel.startswith(".") else f"./{rel}"
        module = "ESM" if self._package(root).get("type") == "module" else "CommonJS/ESM"
        fw = self.framework(root)
        imports = (
            "`import { describe, it, expect } from 'vitest'`"
            if fw == "Vitest"
            else "Jest globalleri"
        )
        return (
            f"Kaynak `{source.name}`; test dosyasından import yolu `{rel}` "
            f"(modül sistemi: {module}). Test çatısı: {fw} ({imports})."
        )

    def _bin(self, root: Path, name: str) -> list[str]:
        local = root / "node_modules" / ".bin" / name
        return [str(local)] if local.exists() else ["npx", "--no-install", name]

    def run(
        self, tests: list[Path], root: Path, target: Path | None = None, timeout: float = 600
    ) -> TestRun:
        fw = self.framework(root)
        with tempfile.TemporaryDirectory(prefix="tq-node-") as tmp:
            result = Path(tmp) / "result.json"
            cov_dir = Path(tmp) / "coverage"
            files = [str(t.resolve()) for t in tests]
            rel_target = target.resolve().relative_to(root.resolve()).as_posix() if target else None
            if fw == "Vitest":
                cmd = [
                    *self._bin(root, "vitest"),
                    "run",
                    *files,
                    "--reporter=json",
                    f"--outputFile={result}",
                ]
                has_v8 = (root / "node_modules" / "@vitest" / "coverage-v8").exists()
                if rel_target and has_v8:
                    cmd += [
                        "--coverage.enabled=true",
                        "--coverage.provider=v8",
                        "--coverage.reporter=cobertura",
                        f"--coverage.reportsDirectory={cov_dir}",
                        f"--coverage.include={rel_target}",
                    ]
            else:
                cmd = [
                    *self._bin(root, "jest"),
                    "--ci",
                    "--json",
                    f"--outputFile={result}",
                    "--runTestsByPath",
                    *files,
                ]
                if rel_target:
                    cmd += [
                        "--coverage",
                        "--coverageReporters=cobertura",
                        f"--coverageDirectory={cov_dir}",
                        f"--collectCoverageFrom={rel_target}",
                    ]
            _, output, timed_out = _exec(cmd, root, timeout, {"CI": "1", "NO_COLOR": "1"})
            if timed_out:
                return TestRun(0, 0, 0, output, timed_out=True)
            if not result.exists():
                return TestRun(0, 0, 1, output, build_failed=True)
            data = json.loads(result.read_text(encoding="utf-8"))
            errors = sum(
                1
                for r in data.get("testResults", [])
                if r.get("status") == "failed" and not r.get("assertionResults")
            )
            run = TestRun(
                int(data.get("numPassedTests", 0)),
                int(data.get("numFailedTests", 0)),
                max(errors, int(data.get("numRuntimeErrorTestSuites", 0))),
                output,
            )
            if target is not None:
                reports = list(cov_dir.rglob("cobertura-coverage.xml"))
                if reports:
                    run.coverage, run.missing_lines = _percent(
                        cobertura_lines(reports, target, root)
                    )
        return run

    def prepare_workspace(self, workspace: Path, root: Path) -> None:
        modules = root / "node_modules"
        if modules.is_dir() and not (workspace / "node_modules").exists():
            (workspace / "node_modules").symlink_to(modules, target_is_directory=True)


def toolchain_for(lang: Lang) -> Toolchain:
    if lang is Lang.python:
        return PythonToolchain()
    if lang is Lang.csharp:
        return DotnetToolchain()
    if lang is Lang.java:
        return JavaToolchain()
    return NodeToolchain(lang)
