"""Pydantic models used by the API, the profiler, and the agent."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def utc_now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# Dataset and profile
# ---------------------------------------------------------------------------


class Dataset(BaseModel):
    id: str
    name: str
    filename: str
    rows: int
    columns: int
    size_bytes: int
    uploaded_at: datetime = Field(default_factory=utc_now)


class ValueCount(BaseModel):
    value: str
    count: int
    pct: float


class ColumnProfile(BaseModel):
    name: str
    dtype: str
    kind: Literal["number", "category", "date", "text", "boolean"]
    missing: int
    missing_pct: float
    unique: int
    examples: list[str] = Field(default_factory=list)
    top_values: list[ValueCount] = Field(default_factory=list)
    mean: float | None = None
    median: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    outliers: int = 0


class QualityIssue(BaseModel):
    level: Literal["high", "medium", "low"]
    title: str
    detail: str


class Correlation(BaseModel):
    left: str
    right: str
    value: float


class Chart(BaseModel):
    id: str
    title: str
    figure: dict[str, Any]


class DatasetProfile(BaseModel):
    dataset: Dataset
    profile_version: int = 0
    generated_at: datetime = Field(default_factory=utc_now)
    columns: list[ColumnProfile]
    quality_issues: list[QualityIssue] = Field(default_factory=list)
    correlations: list[Correlation] = Field(default_factory=list)
    quality_score: float
    missing_pct: float = 0.0
    duplicate_rows: int = 0
    duplicate_pct: float = 0.0
    numeric_columns: list[str] = Field(default_factory=list)
    categorical_columns: list[str] = Field(default_factory=list)
    date_columns: list[str] = Field(default_factory=list)
    identifier_columns: list[str] = Field(default_factory=list)
    target_candidates: list[str] = Field(default_factory=list)
    charts: list[Chart] = Field(default_factory=list)


class PreviewResponse(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=500)

    @field_validator("question")
    @classmethod
    def clean_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Please enter a question.")
        return value


class Plan(BaseModel):
    """Structured output from the planning node."""

    approach: str
    steps: list[str] = Field(min_length=2, max_length=6)


class CodeDraft(BaseModel):
    """Structured output from the code-writing node."""

    explanation: str
    code: str


class Narrative(BaseModel):
    """Structured output from the explanation node."""

    summary: str
    insights: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)


class ResultTable(BaseModel):
    name: str
    columns: list[str]
    rows: list[dict[str, Any]]


class ExecutionResult(BaseModel):
    success: bool
    stdout: str = ""
    error: str | None = None
    tables: list[ResultTable] = Field(default_factory=list)
    charts: list[str] = Field(default_factory=list)
    duration_ms: int = 0


class AgentStep(BaseModel):
    node: str
    message: str
    status: Literal["ok", "retry", "error"] = "ok"


class Answer(BaseModel):
    id: str
    dataset_id: str
    question: str
    summary: str
    insights: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    plan: list[str] = Field(default_factory=list)
    code: str = ""
    explanation: str = ""
    execution: ExecutionResult
    steps: list[AgentStep] = Field(default_factory=list)
    mode: Literal["gemini", "local"] = "local"
    created_at: datetime = Field(default_factory=utc_now)


class ReportResponse(BaseModel):
    markdown: str


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    gemini: bool
