"""Claude API sarmalayıcısı.

Tüm LLM çağrıları tek bir noktadan geçer: yapılandırılmış çıktı (Pydantic şeması),
adaptive thinking (Opus 5.5'te her zaman açık), effort ayarı ve reddetme durumunda
sunucu tarafı yedek model (server-side fallbacks).
"""

from __future__ import annotations

from typing import Any, Protocol, TypeVar

import anthropic
from pydantic import BaseModel

from .config import Settings

T = TypeVar("T", bound=BaseModel)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Sunucu tarafı yedeği destekleyen modeller.
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5")


AUTH_HELP = (
    "Claude API kimlik bilgisi bulunamadı veya geçersiz. `ant auth login` çalıştırın "
    "ya da ANTHROPIC_API_KEY ortam değişkenini ayarlayın. "
    "LLM olmadan çalışmak için analyze/evaluate komutlarında --no-llm kullanabilirsiniz."
)


class LLMError(RuntimeError):
    """LLM çağrısı kullanılabilir bir yanıt döndürmediğinde fırlatılır."""


class LLM(Protocol):
    def structured(self, *, system: str, prompt: str, schema: type[T]) -> T: ...


class ClaudeLLM:
    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None) -> None:
        self.settings = settings
        # Kimlik bilgisi: ANTHROPIC_API_KEY veya `ant auth login` profili.
        self.client = client or anthropic.Anthropic()

    def _supports_fallbacks(self) -> bool:
        return self.settings.fallbacks and self.settings.model.startswith(_FALLBACK_MODELS)

    def structured(self, *, system: str, prompt: str, schema: type[T]) -> T:
        kwargs: dict[str, Any] = {
            "model": self.settings.model,
            "max_tokens": self.settings.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "output_config": {"effort": self.settings.effort},
            "output_format": schema,
        }
        if self._supports_fallbacks():
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        try:
            # Uzun düşünme + uzun test dosyaları için akış (streaming) kullanılır;
            # böylece HTTP zaman aşımına takılmadan büyük max_tokens verilebilir.
            with self.client.beta.messages.stream(**kwargs) as stream:
                response = stream.get_final_message()
        except anthropic.AuthenticationError as e:
            raise LLMError(AUTH_HELP) from e
        except TypeError as e:
            # SDK, hiç kimlik bilgisi bulamazsa istek anında TypeError fırlatır.
            if "authentication" in str(e).lower():
                raise LLMError(AUTH_HELP) from e
            raise
        except anthropic.RateLimitError as e:
            raise LLMError("Hız sınırına takıldı, biraz sonra tekrar deneyin.") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"API hatası ({e.status_code}): {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("Claude API'ye bağlanılamadı.") from e

        if response.stop_reason == "refusal":
            category = response.stop_details.category if response.stop_details else None
            raise LLMError(f"Model isteği reddetti (kategori: {category}).")
        if response.stop_reason == "max_tokens":
            raise LLMError("Yanıt max_tokens sınırında kesildi; TQ_MAX_TOKENS'ı artırın.")
        parsed: T | None = response.parsed_output
        if parsed is None:
            raise LLMError("Model geçerli bir yapılandırılmış çıktı döndürmedi.")
        return parsed
