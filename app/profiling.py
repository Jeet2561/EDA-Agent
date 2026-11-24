"""Dataset profiling and overview charts.

The profile is deterministic: the same file always produces the same numbers.
It is generated once when a dataset is uploaded and reused by the UI, the
agent prompts, and the report.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from app.models import (
    Chart,
    ColumnProfile,
    Correlation,
    Dataset,
    DatasetProfile,
    QualityIssue,
    ValueCount,
)

DATE_PATTERN = re.compile(
    r"^\s*\d{4}[-/.]\d{1,2}[-/.]\d{1,2}([ T].*)?$|"
    r"^\s*\d{1,2}[-/.]\d{1,2}[-/.]\d{4}([ T].*)?$"
)
DATE_HINTS = ("date", "time", "created", "updated", "month", "year", "day")
ID_NAMES = {"id", "index", "row", "row id", "row number", "unnamed 0"}
PROFILE_VERSION = 3


def _round(value: Any, digits: int = 3) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, digits)


def _text(value: Any, limit: int = 80) -> str:
    if pd.isna(value):
        return "NaN"
    text = str(value).replace("\n", " ").replace("\r", " ").strip()
    return text[:limit] + ("..." if len(text) > limit else "")


def _looks_like_date(series: pd.Series) -> bool:
    if pd.api.types.is_datetime64_any_dtype(series):
        return True
    if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
        return False

    sample = series.dropna().astype(str).head(60)
    if sample.empty:
        return False

    name_hint = any(hint in str(series.name).lower() for hint in DATE_HINTS)
    pattern_hit = sample.str.match(DATE_PATTERN).mean() >= 0.8
    if not name_hint and not pattern_hit:
        return False

    try:
        parsed = pd.to_datetime(sample, errors="coerce", format="mixed")
    except (TypeError, ValueError):
        parsed = pd.to_datetime(sample, errors="coerce")
    return parsed.notna().mean() >= 0.8


def _column_kind(series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series):
        return "boolean"
    if pd.api.types.is_numeric_dtype(series):
        return "number"
    if _looks_like_date(series):
        return "date"

    non_null = int(series.notna().sum())
    unique = int(series.nunique(dropna=True))
    ratio = unique / non_null if non_null else 0.0

    if unique <= 20:
        return "category"
    if ratio <= 0.1 and unique <= 100:
        return "category"
    return "text"


def _is_id_like(series: pd.Series) -> bool:
    """Identifiers are numeric sometimes, but they are not measurements."""

    name = str(series.name).strip().lower().replace("_", " ").replace("-", " ")
    if name in ID_NAMES or name.endswith(" id") or name.startswith("id "):
        return True

    non_null = int(series.notna().sum())
    unique = int(series.nunique(dropna=True))
    if non_null and unique == non_null and unique > 50:
        return pd.api.types.is_integer_dtype(series)
    return False


def _top_values(series: pd.Series, non_null: int) -> list[ValueCount]:
    counts = series.astype(str).value_counts(dropna=True).head(5)
    return [
        ValueCount(
            value=_text(value),
            count=int(count),
            pct=round(int(count) / non_null * 100, 2) if non_null else 0.0,
        )
        for value, count in counts.items()
    ]


def _examples(series: pd.Series) -> list[str]:
    values: list[str] = []
    seen: set[str] = set()
    for value in series.dropna().head(80):
        text = _text(value)
        if text not in seen:
            seen.add(text)
            values.append(text)
        if len(values) == 3:
            break
    return values


def _column_profile(series: pd.Series, rows: int) -> ColumnProfile:
    kind = _column_kind(series)
    non_null = int(series.notna().sum())
    missing = rows - non_null
    unique = int(series.nunique(dropna=True))

    column = ColumnProfile(
        name=str(series.name),
        dtype=str(series.dtype),
        kind=kind,  # type: ignore[arg-type]
        missing=missing,
        missing_pct=round(missing / rows * 100, 2) if rows else 0.0,
        unique=unique,
        examples=_examples(series),
    )

    if kind == "number":
        values = pd.to_numeric(series, errors="coerce").dropna()
        if not values.empty:
            column.mean = _round(values.mean())
            column.median = _round(values.median())
            column.minimum = _round(values.min())
            column.maximum = _round(values.max())

            # Outlier counts are only meaningful for measured values, not IDs
            # or small 0/1 flags.
            if not _is_id_like(series) and values.nunique() > 10:
                q1, q3 = values.quantile([0.25, 0.75])
                iqr = q3 - q1
                lower = q1 - 1.5 * iqr
                upper = q3 + 1.5 * iqr
                column.outliers = int(((values < lower) | (values > upper)).sum())

    if kind in {"category", "text", "boolean"}:
        column.top_values = _top_values(series, non_null)

    return column


def _correlations(df: pd.DataFrame, numeric_columns: list[str]) -> list[Correlation]:
    if len(numeric_columns) < 2:
        return []

    corr = df[numeric_columns].corr(numeric_only=True)
    pairs: list[Correlation] = []
    for index, left in enumerate(numeric_columns):
        for right in numeric_columns[index + 1 :]:
            value = corr.loc[left, right]
            if pd.isna(value) or abs(float(value)) < 0.3:
                continue
            pairs.append(
                Correlation(
                    left=left,
                    right=right,
                    value=round(float(value), 3),
                )
            )

    pairs.sort(key=lambda pair: abs(pair.value), reverse=True)
    return pairs[:8]


def _quality_issues(
    df: pd.DataFrame,
    columns: list[ColumnProfile],
    duplicate_rows: int,
) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    rows = len(df)

    if duplicate_rows:
        pct = duplicate_rows / max(rows, 1) * 100
        noun = "row is" if duplicate_rows == 1 else "rows are"
        issues.append(
            QualityIssue(
                level="high" if pct >= 5 else "medium",
                title="Duplicate rows",
                detail=f"{duplicate_rows:,} {noun} exact duplicates ({pct:.1f}%).",
            )
        )

    for column in columns:
        if column.missing_pct >= 40:
            level = "high"
        elif column.missing_pct >= 15:
            level = "medium"
        elif column.missing_pct > 0:
            level = "low"
        else:
            level = ""

        if level:
            issues.append(
                QualityIssue(
                    level=level,  # type: ignore[arg-type]
                    title=f"Missing values in {column.name}",
                    detail=f"{column.missing_pct:.1f}% of values are missing.",
                )
            )

        if rows > 1 and column.unique <= 1:
            issues.append(
                QualityIssue(
                    level="medium",
                    title=f"Constant column: {column.name}",
                    detail="This column has only one distinct value.",
                )
            )

        if column.kind == "number" and column.outliers:
            pct = column.outliers / max(rows, 1) * 100
            if pct >= 3:
                noun = "value falls" if column.outliers == 1 else "values fall"
                issues.append(
                    QualityIssue(
                        level="medium",
                        title=f"Outliers in {column.name}",
                        detail=(
                            f"{column.outliers:,} {noun} outside the 1.5 x IQR range ({pct:.1f}%)."
                        ),
                    )
                )

    return issues


def _quality_score(
    missing_pct: float,
    duplicate_pct: float,
    issues: list[QualityIssue],
) -> float:
    score = 100.0
    score -= min(missing_pct * 1.5, 25)
    score -= min(duplicate_pct * 2, 20)
    score -= sum(3 for issue in issues if issue.level == "high")
    score -= sum(1.5 for issue in issues if issue.level == "medium")
    score -= sum(0.5 for issue in issues if issue.level == "low")
    return round(max(0.0, min(100.0, score)), 1)


def _figure_dict(figure: go.Figure) -> dict[str, Any]:
    return json.loads(figure.to_json())


def _missing_chart(df: pd.DataFrame) -> Chart | None:
    missing = df.isna().sum()
    missing = missing[missing > 0].sort_values(ascending=False).head(15)
    if missing.empty:
        return None

    pct = (missing / len(df) * 100).round(1)
    figure = go.Figure(
        go.Bar(
            x=pct.values,
            y=[str(name) for name in pct.index],
            orientation="h",
            marker=dict(color="#fb7185", line=dict(width=0)),
            text=[f"{value:.1f}%" for value in pct.values],
            textposition="outside",
            textfont=dict(color="#c3d0e0", size=10),
            hovertemplate="%{y}: %{x:.1f}%<extra></extra>",
        )
    )
    figure.update_layout(
        title="Missing values",
        xaxis_title="Percent missing",
        yaxis_title="",
        height=max(300, 30 * len(pct) + 110),
        margin=dict(l=20, r=50, t=50, b=30),
        template="plotly_dark",
        yaxis=dict(autorange="reversed"),
    )
    return Chart(id="missing", title="Missing values", figure=_figure_dict(figure))


def _correlation_chart(df: pd.DataFrame, numeric_columns: list[str]) -> Chart | None:
    if len(numeric_columns) < 2:
        return None

    corr = df[numeric_columns].corr(numeric_only=True)
    labels = [str(column) for column in corr.columns]
    figure = go.Figure(
        go.Heatmap(
            z=corr.to_numpy(),
            x=labels,
            y=labels,
            zmin=-1,
            zmax=1,
            colorscale="RdBu_r",
            text=np.round(corr.to_numpy(), 2),
            texttemplate="%{text}",
            textfont=dict(size=10),
            hovertemplate="%{x} / %{y}: %{z:.2f}<extra></extra>",
            colorbar=dict(
                title="r",
                thickness=10,
                outlinewidth=0,
                tickfont=dict(color="#8a9bb0", size=10),
            ),
        )
    )
    size = max(400, 65 * len(labels) + 140)
    figure.update_layout(
        title="Correlation matrix",
        height=size,
        width=size,
        template="plotly_dark",
        margin=dict(l=60, r=20, t=50, b=60),
    )
    return Chart(
        id="correlation",
        title="Correlations",
        figure=_figure_dict(figure),
    )


def _distribution_chart(df: pd.DataFrame, numeric_columns: list[str]) -> Chart | None:
    columns = [column for column in numeric_columns if df[column].nunique(dropna=True) > 1][:4]
    if not columns:
        return None

    rows = math.ceil(len(columns) / 2)
    figure = make_subplots(
        rows=rows,
        cols=2,
        subplot_titles=columns,
        vertical_spacing=0.16,
    )
    for index, column in enumerate(columns):
        row, col = divmod(index, 2)
        figure.add_trace(
            go.Histogram(
                x=df[column].dropna(),
                nbinsx=28,
                marker=dict(color="#4c9aff", line=dict(width=0)),
                opacity=0.9,
                hovertemplate="%{x}: %{y}<extra></extra>",
            ),
            row=row + 1,
            col=col + 1,
        )

    figure.update_layout(
        title="Numeric distributions",
        showlegend=False,
        height=280 * rows + 100,
        template="plotly_dark",
        margin=dict(l=40, r=20, t=70, b=40),
    )
    return Chart(
        id="distributions",
        title="Distributions",
        figure=_figure_dict(figure),
    )


def _category_chart(df: pd.DataFrame, categorical_columns: list[str]) -> Chart | None:
    columns = [
        column for column in categorical_columns if 2 <= df[column].nunique(dropna=True) <= 15
    ][:3]
    if not columns:
        return None

    figure = make_subplots(
        rows=len(columns),
        cols=1,
        subplot_titles=columns,
        vertical_spacing=0.14,
    )
    for index, column in enumerate(columns, start=1):
        counts = df[column].astype(str).value_counts().head(8)
        figure.add_trace(
            go.Bar(
                x=counts.values,
                y=[str(value) for value in counts.index],
                orientation="h",
                marker=dict(color="#2dd4bf", line=dict(width=0)),
                showlegend=False,
                hovertemplate="%{y}: %{x}<extra></extra>",
            ),
            row=index,
            col=1,
        )

    figure.update_layout(
        title="Common categories",
        height=max(300, 220 * len(columns) + 100),
        template="plotly_dark",
        margin=dict(l=40, r=20, t=70, b=40),
    )
    return Chart(
        id="categories",
        title="Categories",
        figure=_figure_dict(figure),
    )


def _trend_chart(
    df: pd.DataFrame,
    date_columns: list[str],
    numeric_columns: list[str],
) -> Chart | None:
    if not date_columns or not numeric_columns:
        return None

    date_column = date_columns[0]
    value_column = numeric_columns[0]
    try:
        dates = pd.to_datetime(df[date_column], errors="coerce", format="mixed")
    except (TypeError, ValueError):
        dates = pd.to_datetime(df[date_column], errors="coerce")

    frame = pd.DataFrame(
        {
            "date": dates.dt.to_period("M").dt.to_timestamp(),
            "value": pd.to_numeric(df[value_column], errors="coerce"),
        }
    ).dropna()
    if len(frame) < 2:
        return None

    trend = frame.groupby("date", as_index=False)["value"].mean()
    figure = go.Figure(
        go.Scatter(
            x=trend["date"],
            y=trend["value"],
            mode="lines+markers",
            line=dict(color="#fbbf24", width=2.4),
            marker=dict(size=5, color="#fbbf24"),
            fill="tozeroy",
            fillcolor="rgba(251, 191, 36, 0.09)",
            hovertemplate="%{x|%b %Y}: %{y:.2f}<extra></extra>",
        )
    )
    figure.update_layout(
        title=f"Monthly average of {value_column}",
        xaxis_title=date_column,
        yaxis_title=value_column,
        height=350,
        template="plotly_dark",
        margin=dict(l=50, r=20, t=50, b=40),
    )
    return Chart(id="trend", title="Time trend", figure=_figure_dict(figure))


def build_profile(df: pd.DataFrame, dataset: Dataset) -> DatasetProfile:
    rows = len(df)
    columns = [_column_profile(df[column], rows) for column in df.columns]

    numeric_columns = [column.name for column in columns if column.kind == "number"]
    categorical_columns = [column.name for column in columns if column.kind == "category"]
    date_columns = [column.name for column in columns if column.kind == "date"]

    # IDs are kept in the schema, but left out of charts, correlations, and
    # outlier checks because they are labels rather than measurements.
    identifier_columns = [name for name in df.columns if _is_id_like(df[name])]
    id_columns = {
        column.name
        for column in columns
        if column.kind == "number" and column.name in identifier_columns
    }
    measure_columns = [name for name in numeric_columns if name not in id_columns]

    duplicate_rows = int(df.duplicated().sum())
    missing_cells = int(df.isna().sum().sum())
    total_cells = max(rows * max(len(df.columns), 1), 1)

    target_candidates = [
        column.name
        for column in columns
        if column.kind in {"category", "boolean", "number"}
        and column.name not in id_columns
        and 2 <= column.unique <= 10
        and column.missing_pct < 30
    ][:4]

    issues = _quality_issues(df, columns, duplicate_rows)
    missing_pct = round(missing_cells / total_cells * 100, 2)
    duplicate_pct = round(duplicate_rows / max(rows, 1) * 100, 2)

    profile = DatasetProfile(
        dataset=dataset,
        profile_version=PROFILE_VERSION,
        columns=columns,
        quality_issues=issues,
        correlations=_correlations(df, measure_columns),
        quality_score=_quality_score(missing_pct, duplicate_pct, issues),
        missing_pct=missing_pct,
        duplicate_rows=duplicate_rows,
        duplicate_pct=duplicate_pct,
        numeric_columns=numeric_columns,
        categorical_columns=categorical_columns,
        date_columns=date_columns,
        identifier_columns=identifier_columns,
        target_candidates=target_candidates,
    )

    charts = [
        _missing_chart(df),
        _distribution_chart(df, measure_columns),
        _correlation_chart(df, measure_columns),
        _category_chart(df, categorical_columns),
        _trend_chart(df, date_columns, measure_columns),
    ]
    profile.charts = [chart for chart in charts if chart is not None]
    return profile
