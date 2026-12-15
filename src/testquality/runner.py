"""Python projelerinde pytest + coverage çalıştırma yardımcıları."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg", ".git")


@dataclass
class TestRun:
    __test__ = False  # pytest bunu test sınıfı sanmasın

    passed: int
    failed: int
    errors: int
    output: str
    coverage: float | None = None
    missing_lines: list[int] = field(default_factory=list)
    timed_out: bool = False
    # Testler hiç çalışamadı (derleme hatası vb.). Mutasyon testinde bu mutantlar geçersiz sayılır.
    build_failed: bool = False

    @property
    def ok(self) -> bool:
        return not self.timed_out and self.failed == 0 and self.errors == 0 and self.passed > 0


def find_project_root(path: Path) -> Path:
    current = path.resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if any((candidate / m).exists() for m in PROJECT_MARKERS):
            return candidate
    return path.resolve().parent


def module_name(file: Path, root: Path) -> str:
    """`src/pkg/mod.py` -> `pkg.mod`, `pkg/__init__.py` -> `pkg`."""
    rel = file.resolve().relative_to(root.resolve()).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[0] == "src":
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _python_path(root: Path) -> str:
    paths = [str(root)]
    if (root / "src").is_dir():
        paths.insert(0, str(root / "src"))
    if existing := os.environ.get("PYTHONPATH"):
        paths.append(existing)
    return os.pathsep.join(paths)


_SUMMARY = re.compile(r"(\d+) (passed|failed|error|errors)")


def _parse_summary(output: str) -> tuple[int, int, int]:
    counts = {"passed": 0, "failed": 0, "error": 0}
    tail = "\n".join(output.strip().splitlines()[-3:])
    for number, kind in _SUMMARY.findall(tail):
        counts["error" if kind.startswith("error") else kind] += int(number)
    return counts["passed"], counts["failed"], counts["error"]


def run_pytest(
    tests: list[Path],
    root: Path,
    target: Path | None = None,
    timeout: float = 300,
    extra_args: list[str] | None = None,
) -> TestRun:
    """Testleri ayrı bir süreçte çalıştırır; `target` verilirse onun satır kapsamını ölçer."""
    root = root.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        # Coverage veri dosyası analiz edilen projede `.coverage` artığı bırakmasın.
        env = {
            **os.environ,
            "PYTHONPATH": _python_path(root),
            "PYTHONDONTWRITEBYTECODE": "1",
            "COVERAGE_FILE": str(Path(tmp) / ".coverage"),
        }
        cov_json = Path(tmp) / "coverage.json"
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--no-header",
            "-o",
            "addopts=",
            *[str(t.resolve()) for t in tests],
        ]
        if target is not None:
            cmd += [
                f"--cov={target.resolve().parent}",
                f"--cov-report=json:{cov_json}",
                "--cov-report=",
                f"--rootdir={root}",
            ]
        cmd += extra_args or []
        try:
            proc = subprocess.run(
                cmd, cwd=root, env=env, capture_output=True, text=True, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired as e:
            out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            return TestRun(0, 0, 0, out, timed_out=True)

        output = proc.stdout + proc.stderr
        passed, failed, errors = _parse_summary(proc.stdout)
        if proc.returncode not in (0, 1, 5) and not (failed or errors):
            errors = 1  # toplama hatası, import hatası vb.
        run = TestRun(passed, failed, errors, output)
        if target is not None and cov_json.exists():
            run.coverage, run.missing_lines = _coverage_for(cov_json, target, root)
        return run


def _coverage_for(cov_json: Path, target: Path, root: Path) -> tuple[float | None, list[int]]:
    data = json.loads(cov_json.read_text())
    wanted = target.resolve()
    for name, info in data.get("files", {}).items():
        if (root / name).resolve() == wanted:
            return float(info["summary"]["percent_covered"]), list(info["missing_lines"])
    return 0.0, []
