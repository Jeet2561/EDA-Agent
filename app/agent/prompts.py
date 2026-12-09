"""Prompts used by the LangGraph agent."""

from __future__ import annotations

import json
from typing import Any

from app.models import DatasetProfile, ExecutionResult, Plan

PLANNER_SYSTEM = """You are planning an exploratory data analysis.
Use the dataset profile to choose a short, practical analysis that answers the
question. Prefer evidence from the data over speculation. Do not invent column
names or values. Return the requested structure."""

CODER_SYSTEM = """You write short pandas/matplotlib code for an EDA question.

The code runs in a prepared namespace with these variables:
- df: the pandas DataFrame
- pd, np, plt, sns
- OUTPUT_DIR: a pathlib.Path where charts can be saved
- result_tables: a dict used to return DataFrames to the UI

Rules:
1. Do not import anything.
2. Do not read or write files. Save charts only under OUTPUT_DIR.
3. Do not call plt.show(). Save each chart with
   fig.savefig(OUTPUT_DIR / "name.png", bbox_inches="tight", dpi=130)
   and then plt.close(fig).
4. Put useful tables in result_tables. Keep each table below 100 rows.
5. Handle missing data and empty results with if-statements.
6. Print 2-6 short findings. Do not print raw datasets.
7. Use the exact column names from the profile.
8. Treat identifier columns as labels: do not chart, correlate, or aggregate them.
9. Return Python only, with no Markdown fences.
10. Print findings as complete sentences that answer the question."""

WRITER_SYSTEM = """You are a friendly senior data analyst writing to a non-technical user.
Answer the user's question directly in natural language, using only the
evidence in the execution output and the dataset profile.

Rules:
1. Start with a direct answer to the question in one or two sentences.
2. Explain what the numbers, tables and charts show in plain language.
3. Cite concrete values, column names and comparisons from the evidence.
4. If the evidence is partial, say what it shows and what it cannot show.
5. Do not invent numbers, columns or relationships.
6. If the code failed, explain the failure plainly and suggest a better question.
7. Keep the summary to two to five sentences. Put supporting observations in
   insights and limitations in caveats.
Return the requested structure."""


def profile_context(
    profile: DatasetProfile,
    preview: list[dict[str, Any]] | None = None,
) -> str:
    columns = []
    for column in profile.columns:
        item = {
            "name": column.name,
            "kind": column.kind,
            "missing_pct": column.missing_pct,
            "unique": column.unique,
            "examples": column.examples,
        }
        if column.kind == "number":
            item["mean"] = column.mean
            item["median"] = column.median
            item["min"] = column.minimum
            item["max"] = column.maximum
            item["outliers"] = column.outliers
        if column.top_values:
            item["top_values"] = [
                {"value": value.value, "count": value.count} for value in column.top_values[:4]
            ]
        columns.append(item)

    payload = {
        "dataset": {
            "rows": profile.dataset.rows,
            "columns": profile.dataset.columns,
            "quality_score": profile.quality_score,
            "missing_pct": profile.missing_pct,
            "duplicate_pct": profile.duplicate_pct,
        },
        "types": {
            "numeric": profile.numeric_columns,
            "categorical": profile.categorical_columns,
            "date": profile.date_columns,
            "identifiers": profile.identifier_columns,
        },
        "target_candidates": profile.target_candidates,
        "columns": columns,
        "correlations": [
            {"left": pair.left, "right": pair.right, "r": pair.value}
            for pair in profile.correlations
        ],
        "quality_issues": [
            {"level": issue.level, "title": issue.title, "detail": issue.detail}
            for issue in profile.quality_issues[:8]
        ],
        "preview": (preview or [])[:3],
    }
    return json.dumps(payload, ensure_ascii=False, default=str, indent=2)[:10_000]


def planner_prompt(question: str, profile: DatasetProfile) -> str:
    return f"QUESTION:\n{question}\n\nDATASET PROFILE:\n{profile_context(profile)}"


def coder_prompt(
    question: str,
    profile: DatasetProfile,
    plan: Plan,
    preview: list[dict[str, Any]],
    previous_code: str = "",
    previous_error: str = "",
) -> str:
    parts = [
        f"QUESTION:\n{question}",
        "PLAN:\n" + "\n".join(f"{i}. {step}" for i, step in enumerate(plan.steps, 1)),
        f"DATASET PROFILE:\n{profile_context(profile, preview)}",
    ]
    if previous_error:
        parts.append(
            "The previous attempt failed. Fix it instead of repeating the same code.\n"
            f"PREVIOUS CODE:\n{previous_code[-4_000:]}\n\n"
            f"ERROR:\n{previous_error[-3_000:]}"
        )
    return "\n\n".join(parts)


def _compact_execution(execution: ExecutionResult) -> str:
    tables = [
        {
            "name": table.name,
            "columns": table.columns,
            "sample": table.rows[:5],
            "rows": len(table.rows),
        }
        for table in execution.tables
    ]
    return json.dumps(
        {
            "success": execution.success,
            "stdout": execution.stdout[:6_000],
            "error": execution.error,
            "tables": tables,
            "chart_count": len(execution.charts),
        },
        ensure_ascii=False,
        default=str,
        indent=2,
    )


def writer_prompt(
    question: str,
    profile: DatasetProfile,
    plan: Plan,
    execution: ExecutionResult,
) -> str:
    return (
        "Write a direct, natural-language answer to the question using only the "
        "evidence below. Do not repeat the question; explain what the evidence means.\n\n"
        f"QUESTION:\n{question}\n\n"
        f"PLAN:\n" + "\n".join(f"- {step}" for step in plan.steps) + "\n\n"
        f"EXECUTION RESULT:\n{_compact_execution(execution)}\n\n"
        f"DATASET PROFILE:\n{profile_context(profile)}"
    )
