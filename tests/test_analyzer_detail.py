"""analyzer.py ve config.py: istem içeriği, eşikler ve varsayılanlar."""

from pathlib import Path

import pytest

from testquality.analyzer import FileQuality, _numbered, build_review_prompt, overall_score
from testquality.config import DEFAULT_MODEL, Settings
from testquality.static import FunctionMetric, LintFinding, StaticReport


def _static(**kwargs) -> StaticReport:
    return StaticReport(Path("pkg/mod.py"), kwargs.pop("loc", 10), **kwargs)


def test_numbered_starts_at_one() -> None:
    assert _numbered("a\nb") == "   1 | a\n   2 | b"


def test_prompt_lists_at_most_50_lint_findings() -> None:
    lint = [LintFinding(f"X{i:03d}", "m", i) for i in range(51)]
    prompt = build_review_prompt(_static(lint=lint), "x = 1")
    assert "[X049]" in prompt and "[X050]" not in prompt
    assert "Dosya: mod.py" in prompt
    assert "   1 | x = 1" in prompt


def test_only_functions_above_10_are_hot() -> None:
    funcs = [FunctionMetric("on", 1, 10, 3), FunctionMetric("onbir", 5, 11, 7)]
    prompt = build_review_prompt(_static(functions=funcs), "")
    assert "- onbir (satır 5): karmaşıklık 11, 7 satır" in prompt
    assert "- on (" not in prompt
    assert "Lint bulguları (ruff):\n- yok" in prompt


def test_empty_sections_say_none() -> None:
    prompt = build_review_prompt(_static(lint=[LintFinding("F1", "m", 2)]), "")
    assert "- satır 2: [F1] m" in prompt
    assert "Karmaşık fonksiyonlar:\n- yok" in prompt
    assert "ortalama karmaşıklık 1.0, en yüksek 1" in prompt


def test_empty_file_weight_is_one() -> None:
    empty = FileQuality(_static(loc=0), None)  # puan 100, ağırlık 1
    three = FileQuality(_static(loc=3, lint=[LintFinding("X", "m", 1)]), None)  # 60, ağırlık 3
    assert (empty.score, three.score) == (100, 60)
    assert overall_score([empty, three]) == 70


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("TQ_MODEL", "TQ_EFFORT", "TQ_FALLBACKS", "TQ_MAX_TOKENS"):
        monkeypatch.delenv(var, raising=False)
    s = Settings.from_env()
    assert s == Settings()
    assert (s.model, s.effort, s.max_tokens, s.fallbacks) == (DEFAULT_MODEL, "high", 64000, True)
    monkeypatch.setenv("TQ_MAX_TOKENS", "1234")
    monkeypatch.setenv("TQ_FALLBACKS", "false")
    s = Settings.from_env(model=None)
    with pytest.raises(AttributeError):
        s.model = "x"  # type: ignore[misc]
    assert (s.max_tokens, s.fallbacks, s.model) == (1234, False, DEFAULT_MODEL)
