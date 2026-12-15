from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

FIXTURE = Path(__file__).parent / "fixtures" / "sample_project"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    dest = tmp_path / "sample_project"
    shutil.copytree(FIXTURE, dest)
    return dest


class FakeLLM:
    """Önceden hazırlanmış yanıtları sırayla döndüren sahte LLM."""

    def __init__(self, *responses: BaseModel | Callable[[str], BaseModel]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def structured(self, *, system: str, prompt: str, schema: type[Any]) -> Any:
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        item = self.responses.pop(0)
        result = item(prompt) if callable(item) and not isinstance(item, BaseModel) else item
        assert isinstance(result, schema)
        return result


@pytest.fixture
def fake_llm() -> type[FakeLLM]:
    return FakeLLM
