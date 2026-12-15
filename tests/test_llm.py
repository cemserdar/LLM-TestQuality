from types import SimpleNamespace
from typing import Any

import pytest

from testquality.config import Settings
from testquality.llm import FALLBACK_BETA, ClaudeLLM, LLMError
from testquality.schemas import GeneratedTests


class _Stream:
    def __init__(self, message: Any) -> None:
        self.message = message

    def __enter__(self) -> "_Stream":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get_final_message(self) -> Any:
        return self.message


class _Client:
    def __init__(self, message: Any) -> None:
        self.kwargs: dict[str, Any] = {}
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))
        self.message = message

    def _stream(self, **kwargs: Any) -> _Stream:
        self.kwargs = kwargs
        return _Stream(self.message)


def _message(stop_reason: str = "end_turn", parsed: Any = None, category: str | None = None):
    details = SimpleNamespace(category=category) if category else None
    return SimpleNamespace(stop_reason=stop_reason, parsed_output=parsed, stop_details=details)


def test_request_shape() -> None:
    parsed = GeneratedTests(test_code="x", notes="")
    client = _Client(_message(parsed=parsed))
    llm = ClaudeLLM(Settings(), client=client)  # type: ignore[arg-type]
    assert llm.structured(system="s", prompt="p", schema=GeneratedTests) is parsed
    kw = client.kwargs
    assert kw["model"] == "claude-opus-5-5"
    assert kw["output_config"] == {"effort": "high"}
    assert kw["output_format"] is GeneratedTests
    assert kw["betas"] == [FALLBACK_BETA] and kw["fallbacks"] == "default"
    assert "thinking" not in kw and "temperature" not in kw


def test_no_fallbacks_for_other_models() -> None:
    client = _Client(_message(parsed=GeneratedTests(test_code="x", notes="")))
    ClaudeLLM(Settings(model="claude-haiku-5-5"), client=client).structured(  # type: ignore[arg-type]
        system="s", prompt="p", schema=GeneratedTests
    )
    assert "fallbacks" not in client.kwargs


@pytest.mark.parametrize(
    ("message", "text"),
    [
        (_message("refusal", category="cyber"), "reddetti"),
        (_message("max_tokens"), "max_tokens"),
        (_message(), "geçerli"),
    ],
)
def test_errors(message: Any, text: str) -> None:
    llm = ClaudeLLM(Settings(), client=_Client(message))  # type: ignore[arg-type]
    with pytest.raises(LLMError, match=text):
        llm.structured(system="s", prompt="p", schema=GeneratedTests)


def test_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TQ_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("TQ_FALLBACKS", "0")
    s = Settings.from_env(effort="low")
    assert (s.model, s.effort, s.fallbacks) == ("claude-sonnet-5-5", "low", False)
