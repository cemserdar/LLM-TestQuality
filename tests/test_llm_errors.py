"""ClaudeLLM: API hatalarının anlaşılır Türkçe mesajlara çevrilmesi."""

from typing import Any

import anthropic
import httpx2
import pytest

from testquality.config import Settings
from testquality.llm import AUTH_HELP, ClaudeLLM, LLMError
from testquality.schemas import GeneratedTests

REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def _status(cls: type[anthropic.APIStatusError], code: int) -> anthropic.APIStatusError:
    return cls("hata", response=httpx2.Response(code, request=REQUEST), body=None)


class _Raising:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc
        self.beta = self
        self.messages = self

    def stream(self, **kwargs: Any) -> Any:
        raise self.exc


@pytest.mark.parametrize(
    ("exc", "text"),
    [
        (_status(anthropic.AuthenticationError, 401), "ant auth login"),
        (_status(anthropic.RateLimitError, 429), "Hız sınırı"),
        (_status(anthropic.InternalServerError, 500), r"API hatası \(500\): hata"),
        (_status(anthropic.BadRequestError, 400), r"API hatası \(400\): hata"),
        (anthropic.APIConnectionError(request=REQUEST), "bağlanılamadı"),
        (
            TypeError('"Could not resolve authentication method. Expected one of api_key"'),
            "ANTHROPIC_API_KEY",
        ),
    ],
)
def test_errors_are_translated(exc: BaseException, text: str) -> None:
    llm = ClaudeLLM(Settings(), client=_Raising(exc))  # type: ignore[arg-type]
    with pytest.raises(LLMError, match=text) as info:
        llm.structured(system="s", prompt="p", schema=GeneratedTests)
    assert info.value.__cause__ is exc


def test_unrelated_type_error_is_not_swallowed() -> None:
    llm = ClaudeLLM(Settings(), client=_Raising(TypeError("başka bir şey")))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="başka"):
        llm.structured(system="s", prompt="p", schema=GeneratedTests)


def test_missing_credentials_end_to_end(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    llm = ClaudeLLM(Settings())
    with pytest.raises(LLMError) as info:
        llm.structured(system="s", prompt="p", schema=GeneratedTests)
    assert str(info.value) == AUTH_HELP


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("claude-opus-5-5", True),
        ("claude-opus-5", True),
        ("claude-sonnet-5-5", True),
        ("claude-fable-5-2", True),
        ("claude-haiku-5-5", False),
        ("claude-sonnet-5", False),
    ],
)
def test_fallback_support(model: str, expected: bool) -> None:
    assert ClaudeLLM(Settings(model=model), client=object())._supports_fallbacks() is expected  # type: ignore[arg-type]
    assert (
        ClaudeLLM(Settings(model=model, fallbacks=False), client=object())._supports_fallbacks()
        is False
    )  # type: ignore[arg-type]
