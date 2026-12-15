"""`tq generate`: test üret -> çalıştır -> hatayı/kapsanmayan satırları geri besle döngüsü."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .languages import require
from .llm import LLM
from .prompts import generate_system
from .runner import TestRun
from .schemas import GeneratedTests
from .toolchains import toolchain_for

MAX_OUTPUT_CHARS = 6000


@dataclass
class Round:
    number: int
    run: TestRun
    notes: str


@dataclass
class GenerationResult:
    test_file: Path
    rounds: list[Round] = field(default_factory=list)

    @property
    def final(self) -> TestRun:
        return self.rounds[-1].run


def default_test_path(source: Path, root: Path) -> Path:
    """Dile göre varsayılan test dosyası yolu (Python: `tests/test_<ad>_generated.py`)."""
    return toolchain_for(require(source)).default_test_path(source, root)


def _with_lines(source: str, mark: set[int] | None = None) -> str:
    mark = mark or set()
    return "\n".join(
        f"{'>>' if i in mark else '  '}{i:>4} | {line}"
        for i, line in enumerate(source.splitlines(), 1)
    )


def _initial_prompt(source: str, context: str, existing: str | None) -> str:
    parts = [context, f"<source>\n{_with_lines(source)}\n</source>"]
    if existing:
        parts.append(
            "Projede bu modül için zaten şu testler var; tekrar etme, eksikleri tamamla:\n"
            f"<existing_tests>\n{existing}\n</existing_tests>"
        )
    return "\n\n".join(parts)


def _feedback_prompt(source: str, context: str, code: str, run: TestRun, target: float) -> str:
    missing = set(run.missing_lines)
    status = []
    if not run.ok:
        out = run.output[-MAX_OUTPUT_CHARS:]
        status.append(
            (
                "Test projesi derlenemedi / testler çalıştırılamadı"
                if run.build_failed
                else "Testler başarısız oldu"
            )
            + f". Test çıktısı (son kısım):\n<output>\n{out}\n</output>"
        )
    if run.coverage is not None and run.coverage < target:
        status.append(
            f"Satır kapsamı %{run.coverage:.1f}; hedef %{target:.0f}. Kaynakta `>>` ile "
            "işaretli satırlar hiç çalışmadı."
        )
    return (
        f"{context}\n<source>\n{_with_lines(source, missing)}\n</source>\n\n"
        f"Önceki test dosyan:\n<tests>\n{code}\n</tests>\n\n"
        + "\n\n".join(status)
        + "\n\nTest dosyasının düzeltilmiş TAM halini döndür. Başarısızlık kaynak koddaki "
        "bir hatadan geliyorsa testi mevcut davranışa göre yaz ve notlarda belirt."
    )


def generate_tests(
    source_file: Path,
    llm: LLM,
    *,
    out: Path | None = None,
    max_rounds: int = 3,
    coverage_target: float = 90.0,
    on_round: Callable[[Round], None] | None = None,
) -> GenerationResult:
    source_file = source_file.resolve()
    chain = toolchain_for(require(source_file))
    root = chain.root(source_file)
    test_file = (out or chain.default_test_path(source_file, root)).resolve()
    context = chain.context(source_file, root, test_file)
    system = generate_system(chain.lang)
    test_file.parent.mkdir(parents=True, exist_ok=True)
    source = source_file.read_text(encoding="utf-8")
    existing = test_file.read_text(encoding="utf-8") if test_file.exists() else None

    result = GenerationResult(test_file)
    prompt = _initial_prompt(source, context, existing)
    for number in range(1, max_rounds + 1):
        generated = llm.structured(system=system, prompt=prompt, schema=GeneratedTests)
        test_file.write_text(generated.test_code.rstrip() + "\n", encoding="utf-8")
        run = chain.run([test_file], root, target=source_file)
        rnd = Round(number, run, generated.notes)
        result.rounds.append(rnd)
        if on_round:
            on_round(rnd)
        if run.ok and (run.coverage is None or run.coverage >= coverage_target):
            break
        prompt = _feedback_prompt(source, context, generated.test_code, run, coverage_target)
    return result
