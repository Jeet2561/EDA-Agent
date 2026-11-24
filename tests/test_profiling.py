from __future__ import annotations

import numpy as np
import pandas as pd

from app.models import Dataset
from app.profiling import build_profile


def _dataset(rows: int, columns: int) -> Dataset:
    return Dataset(
        id="a1b2c3d4e5f6",
        name="Test data",
        filename="test.csv",
        rows=rows,
        columns=columns,
        size_bytes=100,
    )


def test_profile_finds_types_missing_values_and_correlations() -> None:
    frame = pd.DataFrame(
        {
            "age": [21, 35, np.nan, 44, 29],
            "income": [30_000, 52_000, 41_000, 88_000, 47_000],
            "city": ["Paris", "Paris", "Berlin", None, "Berlin"],
            "signup_date": [
                "2024-01-01",
                "2024-02-01",
                "2024-03-01",
                "2024-04-01",
                "2024-05-01",
            ],
            "churned": [0, 0, 1, 0, 1],
        }
    )

    profile = build_profile(frame, _dataset(len(frame), len(frame.columns)))

    assert profile.dataset.rows == 5
    assert profile.numeric_columns == ["age", "income", "churned"]
    assert "city" in profile.categorical_columns
    assert "signup_date" in profile.date_columns
    assert profile.missing_pct > 0
    assert profile.quality_score <= 100
    assert profile.correlations
    assert profile.correlations[0].value > 0.9
    assert profile.charts
    assert "churned" in profile.target_candidates

    age = next(column for column in profile.columns if column.name == "age")
    assert age.kind == "number"
    assert age.missing == 1
    assert age.missing_pct == 20.0
    assert age.mean is not None


def test_profile_reports_duplicates_and_constant_columns() -> None:
    frame = pd.DataFrame(
        {
            "constant": [1, 1, 1, 1],
            "value": [10, 20, 20, 40],
            "label": ["a", "b", "b", "a"],
        }
    )
    frame = pd.concat([frame, frame.iloc[[1]]], ignore_index=True)

    profile = build_profile(frame, _dataset(len(frame), len(frame.columns)))

    assert profile.duplicate_rows == 2
    titles = {issue.title for issue in profile.quality_issues}
    assert "Duplicate rows" in titles
    assert any("Constant column" in title for title in titles)
