"""LLM'den yapılandırılmış (structured output) olarak alınan şemalar ve raporlar."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import BaseModel, Field

Severity = Literal["info", "minor", "major", "critical"]
Category = Literal[
    "bug", "security", "performance", "readability", "maintainability", "design", "testability"
]


class ReviewIssue(BaseModel):
    line: int | None = Field(description="1 tabanlı satır numarası; dosya geneli için null")
    severity: Severity
    category: Category
    message: str
    suggestion: str


class CodeReview(BaseModel):
    summary: str
    score: int = Field(description="0-100 arası genel kalite puanı")
    strengths: list[str]
    issues: list[ReviewIssue]


class GeneratedTests(BaseModel):
    test_code: str = Field(
        description="Olduğu gibi kaydedilip çalıştırılabilecek tam bir test dosyası"
    )
    notes: str = Field(
        description="Kısa açıklama: neleri test ettin, neleri bilerek dışarıda bıraktın"
    )


class TestWeakness(BaseModel):
    __test__: ClassVar[bool] = False  # pytest bunu test sınıfı sanmasın

    test_name: str | None
    problem: str
    suggestion: str


class TestReview(BaseModel):
    __test__: ClassVar[bool] = False  # pytest bunu test sınıfı sanmasın

    summary: str
    score: int = Field(description="0-100 arası test kalitesi puanı")
    missing_scenarios: list[str]
    weaknesses: list[TestWeakness]
