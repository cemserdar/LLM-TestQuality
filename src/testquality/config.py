"""Çalışma ayarları. Ortam değişkenleriyle değiştirilebilir."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

Effort = Literal["low", "medium", "high", "xhigh", "max"]

DEFAULT_MODEL = "claude-opus-5-5"


@dataclass(frozen=True)
class Settings:
    model: str = DEFAULT_MODEL
    effort: Effort = "high"
    max_tokens: int = 64000
    # Opus 5.5 / Sonnet 5.5 / Fable 5.x için sunucu tarafı reddetme yedeği.
    fallbacks: bool = True

    @classmethod
    def from_env(cls, **overrides: object) -> Settings:
        values: dict[str, object] = {
            "model": os.environ.get("TQ_MODEL", DEFAULT_MODEL),
            "effort": os.environ.get("TQ_EFFORT", "high"),
            "max_tokens": int(os.environ.get("TQ_MAX_TOKENS", "64000")),
            "fallbacks": os.environ.get("TQ_FALLBACKS", "1") not in {"0", "false", "no"},
        }
        values.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**values)  # type: ignore[arg-type]
