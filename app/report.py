"""Build a downloadable Markdown EDA report."""

from __future__ import annotations

from datetime import UTC, datetime

from app.models import Answer, DatasetProfile


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def _table(headers: list[str], rows: list[list[object]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_cell(value) for value in row) + " |")
    return "\n".join(lines)


def build_report(profile: DatasetProfile, answer: Answer) -> str:
    dataset = profile.dataset
    generated = datetime.now(UTC).strftime("%d %b %Y, %H:%M UTC")

    lines = [
        f"# EDA report: {dataset.name}",
        "",
        f"Generated on {generated}.",
        "",
        "## Summary",
        "",
        answer.summary,
        "",
        "## Dataset",
        "",
        _table(
            ["Metric", "Value"],
            [
                ["Rows", f"{dataset.rows:,}"],
                ["Columns", dataset.columns],
                ["Quality score", f"{profile.quality_score:.1f}/100"],
                ["Missing cells", f"{profile.missing_pct:.2f}%"],
                ["Duplicate rows", f"{profile.duplicate_rows:,}"],
                ["Numeric columns", len(profile.numeric_columns)],
                ["Categorical columns", len(profile.categorical_columns)],
                ["Date columns", len(profile.date_columns)],
            ],
        ),
        "",
        "## Insights",
        "",
    ]

    if answer.insights:
        lines.extend(f"- {item}" for item in answer.insights)
    else:
        lines.append("No additional insights were returned.")

    lines.extend(["", "## Data quality", ""])
    if profile.quality_issues:
        lines.append(
            _table(
                ["Level", "Issue", "Detail"],
                [[issue.level, issue.title, issue.detail] for issue in profile.quality_issues],
            )
        )
    else:
        lines.append("No material quality issues were found.")

    lines.extend(
        [
            "",
            "## Columns",
            "",
            _table(
                ["Column", "Type", "Missing", "Unique", "Example"],
                [
                    [
                        column.name,
                        column.kind,
                        f"{column.missing_pct:.1f}%",
                        f"{column.unique:,}",
                        column.examples[0] if column.examples else "",
                    ]
                    for column in profile.columns
                ],
            ),
        ]
    )

    numeric = [column for column in profile.columns if column.kind == "number"]
    if numeric:
        lines.extend(
            [
                "",
                "## Numeric summary",
                "",
                _table(
                    ["Column", "Mean", "Median", "Min", "Max", "Outliers"],
                    [
                        [
                            column.name,
                            column.mean,
                            column.median,
                            column.minimum,
                            column.maximum,
                            column.outliers,
                        ]
                        for column in numeric
                    ],
                ),
            ]
        )

    if profile.correlations:
        lines.extend(
            [
                "",
                "## Correlations",
                "",
                _table(
                    ["Column A", "Column B", "Pearson r"],
                    [[pair.left, pair.right, f"{pair.value:.3f}"] for pair in profile.correlations],
                ),
                "",
                "*Correlation describes association, not causation.*",
            ]
        )

    lines.extend(["", "## Analysis", ""])
    if answer.plan:
        lines.extend(f"{index}. {step}" for index, step in enumerate(answer.plan, start=1))
    lines.extend(
        [
            "",
            f"Execution: {'successful' if answer.execution.success else 'failed'} "
            f"in {answer.execution.duration_ms:,} ms.",
        ]
    )

    if answer.caveats:
        lines.extend(["", "## Caveats", ""])
        lines.extend(f"- {item}" for item in answer.caveats)

    if answer.execution.charts:
        lines.extend(["", "## Charts", ""])
        lines.extend(f"- `{url.rsplit('/', 1)[-1]}`" for url in answer.execution.charts)

    lines.extend(
        [
            "",
            "---",
            "",
            "*Check important findings before using them for decisions.*",
            "",
        ]
    )
    return "\n".join(lines)
