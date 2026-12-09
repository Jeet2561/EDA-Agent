"""Small local fallback used when Gemini is not configured.

It is intentionally simple: a few common EDA questions are mapped to pandas
code. Gemini still handles free-form questions when it is available.
"""

from __future__ import annotations

from app.models import (
    CodeDraft,
    DatasetProfile,
    ExecutionResult,
    Narrative,
    Plan,
)


def _focus(question: str) -> str:
    text = question.lower()
    checks = [
        ("missing", ("missing", "null", "nan", "incomplete")),
        ("duplicates", ("duplicate", "duplicated")),
        ("correlation", ("correlation", "correlate", "relationship", "associated")),
        ("outliers", ("outlier", "extreme", "anomaly")),
        ("trend", ("trend", "over time", "monthly", "growth")),
        ("distribution", ("distribution", "histogram", "spread", "skew")),
        ("group", ("compare", "group", "segment", "category", "breakdown")),
    ]
    for name, words in checks:
        if any(word in text for word in words):
            return name
    return "overview"


def local_plan(question: str, profile: DatasetProfile) -> Plan:
    focus = _focus(question)
    labels = {
        "missing": "missing values",
        "duplicates": "duplicate rows",
        "correlation": "relationships between numeric columns",
        "outliers": "extreme values",
        "trend": "change over time",
        "distribution": "numeric distributions",
        "group": "differences between groups",
        "overview": "the overall dataset",
    }
    return Plan(
        approach=f"Use pandas and matplotlib to inspect {labels[focus]}.",
        steps=[
            "Check the dataset size, missing values, and duplicate rows.",
            f"Run the analysis needed to inspect {labels[focus]}.",
            "Save the supporting table and chart.",
            "Summarize the findings and data-quality caveats.",
        ],
    )


def _summary_code() -> list[str]:
    return [
        "rows = len(df)",
        "dupes = int(df.duplicated().sum())",
        'result_tables["Dataset summary"] = pd.DataFrame({',
        '    "Metric": ["Rows", "Columns", "Duplicate rows"],',
        '    "Value": [rows, len(df.columns), dupes],',
        "})",
        ('print(f"Rows: {rows:,}; columns: {len(df.columns)}; duplicate rows: {dupes:,}.")'),
    ]


def _missing_code() -> list[str]:
    return [
        "missing = df.isna().sum().sort_values(ascending=False)",
        "missing = missing[missing > 0]",
        "if missing.empty:",
        '    print("No missing values were found.")',
        "else:",
        '    missing_table = missing.rename_axis("column").reset_index(name="missing")',
        (
            '    missing_table["missing_pct"] = '
            '(missing_table["missing"] / max(rows, 1) * 100).round(2)'
        ),
        '    result_tables["Missing values"] = missing_table',
        "    top = missing.head(12).sort_values()",
        "    fig, ax = plt.subplots(figsize=(7, 4))",
        (
            "    ax.barh([str(name) for name in top.index], "
            'top.values / max(rows, 1) * 100, color="#fb7185")'
        ),
        '    ax.set_xlabel("Percent missing")',
        '    ax.set_title("Missing values by column")',
        "    fig.tight_layout()",
        ('    fig.savefig(OUTPUT_DIR / "missing_values.png", bbox_inches="tight", dpi=130)'),
        "    plt.close(fig)",
        (
            '    print(f"Most incomplete column: {missing.index[0]} '
            '({missing.iloc[0] / max(rows, 1) * 100:.1f}% missing).")'
        ),
    ]


def _duplicate_code() -> list[str]:
    return [
        "dupes = int(df.duplicated().sum())",
        "if dupes == 0:",
        '    print("No duplicate rows were found.")',
        "else:",
        '    result_tables["Duplicate rows"] = df[df.duplicated(keep=False)].head(50)',
        ('    print(f"{dupes:,} duplicate rows found ({dupes / max(len(df), 1) * 100:.1f}%).")'),
    ]


def _numeric_summary_code() -> list[str]:
    return [
        "if numeric.empty:",
        '    print("No numeric columns were found.")',
        "else:",
        '    result_tables["Summary statistics"] = numeric.describe().T.reset_index(names="column")',
        '    print("Numeric columns: " + ", ".join(numeric.columns[:6].astype(str)) + ".")',
    ]


def _correlation_code() -> list[str]:
    return [
        "if len(numeric.columns) < 2:",
        '    print("At least two numeric columns are needed for correlations.")',
        "else:",
        "    corr = numeric.corr(numeric_only=True)",
        '    result_tables["Correlation matrix"] = corr.round(2).reset_index(names="column")',
        "    fig, ax = plt.subplots(figsize=(6, 5))",
        '    image = ax.imshow(corr.values, cmap="RdBu_r", vmin=-1, vmax=1)',
        "    ax.set_xticks(range(len(corr.columns)))",
        ('    ax.set_xticklabels([str(name) for name in corr.columns], rotation=45, ha="right")'),
        "    ax.set_yticks(range(len(corr.columns)))",
        "    ax.set_yticklabels([str(name) for name in corr.columns])",
        '    fig.colorbar(image, ax=ax, shrink=0.8, label="Pearson r")',
        '    ax.set_title("Correlation matrix")',
        "    fig.tight_layout()",
        ('    fig.savefig(OUTPUT_DIR / "correlation.png", bbox_inches="tight", dpi=130)'),
        "    plt.close(fig)",
        "    pairs = corr.where(np.triu(np.ones(corr.shape), k=1).astype(bool)).stack()",
        "    if not pairs.empty:",
        "        pairs = pairs.reindex(pairs.abs().sort_values(ascending=False).index)",
        "        left, right = pairs.index[0]",
        ('        print(f"Strongest relationship: {left} and {right} (r={pairs.iloc[0]:.2f}).")'),
    ]


def _distribution_code() -> list[str]:
    return [
        "if numeric.empty:",
        '    print("No numeric columns were found.")',
        "else:",
        "    for index, column in enumerate(numeric.columns[:3], start=1):",
        "        values = numeric[column].dropna()",
        "        if values.empty:",
        "            continue",
        "        fig, ax = plt.subplots(figsize=(6, 3.5))",
        '        ax.hist(values, bins=20, color="#4c9aff", edgecolor="#0b121b")',
        '        ax.set_title(f"Distribution of {column}")',
        "        ax.set_xlabel(str(column))",
        '        ax.set_ylabel("Frequency")',
        "        fig.tight_layout()",
        (
            '        fig.savefig(OUTPUT_DIR / f"distribution_{index}.png", '
            'bbox_inches="tight", dpi=130)'
        ),
        "        plt.close(fig)",
        (
            '        result_tables[f"Distribution - {column}"] = '
            'values.describe().rename("value").reset_index()'
        ),
        (
            '        print(f"{column}: mean={values.mean():.2f}, '
            'median={values.median():.2f}, max={values.max():.2f}.")'
        ),
    ]


def _outlier_code() -> list[str]:
    return [
        "if numeric.empty:",
        '    print("No numeric columns were found.")',
        "else:",
        "    rows_out = []",
        "    for column in numeric.columns:",
        "        values = numeric[column].dropna()",
        "        if values.empty:",
        "            continue",
        "        q1, q3 = values.quantile([0.25, 0.75])",
        "        iqr = q3 - q1",
        "        low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr",
        "        count = int(((values < low) | (values > high)).sum())",
        (
            '        rows_out.append({"column": column, "outliers": count, '
            '"percent": round(count / len(values) * 100, 2)})'
        ),
        '    table = pd.DataFrame(rows_out).sort_values("percent", ascending=False)',
        '    result_tables["Outlier summary"] = table',
        "    top = table.iloc[0]",
        (
            "    print(f\"Most outliers: {top['column']} "
            "({top['outliers']:,} values, {top['percent']:.1f}%).\")"
        ),
        "    chart_columns = [str(c) for c in numeric.columns[:6]]",
        "    fig, ax = plt.subplots(figsize=(7, 4))",
        ("    ax.boxplot([numeric[c].dropna() for c in chart_columns], tick_labels=chart_columns)"),
        '    ax.tick_params(axis="x", rotation=25)',
        '    ax.set_title("Numeric outliers")',
        "    fig.tight_layout()",
        ('    fig.savefig(OUTPUT_DIR / "outliers.png", bbox_inches="tight", dpi=130)'),
        "    plt.close(fig)",
    ]


def _group_code() -> list[str]:
    return [
        "groups = []",
        "for column in df.columns:",
        "    if column in identifiers or pd.api.types.is_datetime64_any_dtype(df[column]):",
        "        continue",
        "    count = df[column].nunique(dropna=True)",
        "    if 2 <= count <= 20:",
        "        groups.append(column)",
        "numeric_names = list(numeric.columns)",
        "if not groups or not numeric_names:",
        '    print("A categorical column and a numeric column are needed.")',
        "else:",
        "    group, value = groups[0], numeric_names[0]",
        (
            "    table = (df.groupby(group, dropna=False)[value]"
            '.agg(["count", "mean", "median"]).reset_index())'
        ),
        '    table = table.sort_values("mean", ascending=False)',
        '    table[group] = table[group].fillna("(missing)").astype(str)',
        '    result_tables[f"{value} by {group}"] = table',
        '    top = table.head(10).sort_values("mean")',
        "    fig, ax = plt.subplots(figsize=(7, 4))",
        '    ax.barh(top[group], top["mean"], color="#2dd4bf")',
        '    ax.set_xlabel(f"Average {value}")',
        '    ax.set_title(f"{value} by {group}")',
        "    fig.tight_layout()",
        ('    fig.savefig(OUTPUT_DIR / "group_comparison.png", bbox_inches="tight", dpi=130)'),
        "    plt.close(fig)",
        (
            '    print(f"Highest average {value}: {table.iloc[0][group]} '
            "({table.iloc[0]['mean']:.2f}).\")"
        ),
    ]


def _trend_code() -> list[str]:
    return [
        "dates = [c for c in df.columns if pd.api.types.is_datetime64_any_dtype(df[c])]",
        "numeric_names = list(numeric.columns)",
        "if not dates or not numeric_names:",
        '    print("A date column and a numeric column are needed.")',
        "else:",
        "    date_col, value_col = dates[0], numeric_names[0]",
        (
            '    frame = pd.DataFrame({"date": pd.to_datetime(df[date_col], errors="coerce"), '
            '"value": pd.to_numeric(df[value_col], errors="coerce")}).dropna()'
        ),
        "    if frame.empty:",
        '        print("No valid dates were found.")',
        "    else:",
        '        frame["month"] = frame["date"].dt.to_period("M").dt.to_timestamp()',
        (
            '        trend = frame.groupby("month", as_index=False)["value"]'
            '.mean().sort_values("month")'
        ),
        '        result_tables["Monthly trend"] = trend',
        "        fig, ax = plt.subplots(figsize=(8, 4))",
        '        ax.plot(trend["month"], trend["value"], marker="o", color="#fbbf24")',
        '        ax.set_title(f"Average {value_col} over time")',
        "        ax.set_xlabel(str(date_col))",
        '        ax.set_ylabel(f"Average {value_col}")',
        "        fig.autofmt_xdate()",
        "        fig.tight_layout()",
        ('        fig.savefig(OUTPUT_DIR / "trend.png", bbox_inches="tight", dpi=130)'),
        "        plt.close(fig)",
        (
            "        print(f\"Monthly values range from {trend['value'].min():.2f} "
            "to {trend['value'].max():.2f}.\")"
        ),
    ]


def local_code(question: str, profile: DatasetProfile) -> CodeDraft:
    focus = _focus(question)
    identifiers = list(profile.identifier_columns)
    lines = _summary_code()
    lines += [
        f"identifiers = {identifiers!r}",
        (
            'numeric = df.select_dtypes(include="number").drop('
            'columns=[name for name in identifiers if name in df.columns], errors="ignore")'
        ),
    ]

    if focus == "missing":
        lines += _missing_code()
    elif focus == "duplicates":
        lines += _duplicate_code()
    elif focus == "correlation":
        lines += _correlation_code()
    elif focus == "outliers":
        lines += _outlier_code()
    elif focus == "distribution":
        lines += _distribution_code()
    elif focus == "trend":
        lines += _trend_code()
    elif focus == "group":
        lines += _group_code()
    else:
        lines += _missing_code()
        lines += _numeric_summary_code()
        lines += _correlation_code()
        lines += _distribution_code()

    return CodeDraft(
        explanation=f"Run a local {focus} analysis with pandas and matplotlib.",
        code="\n".join(lines),
    )


def _sentence(text: str) -> str:
    cleaned = " ".join(str(text).split())
    if cleaned and cleaned[-1] not in ".!?":
        cleaned += "."
    return cleaned


def local_narrative(
    question: str,
    profile: DatasetProfile,
    execution: ExecutionResult,
) -> Narrative:
    if not execution.success:
        return Narrative(
            summary="The analysis could not be completed.",
            insights=[
                f"The dataset has {profile.dataset.rows:,} rows and "
                f"{profile.dataset.columns} columns.",
                "The technical error from the failed run is shown below.",
            ],
            caveats=["The generated code failed, so no new findings were produced."],
        )

    lines = [line.strip() for line in execution.stdout.splitlines() if line.strip()]
    # The first local line is always the row/column/duplicate summary, which the
    # lead sentence already covers. Keep it out of the narrative to avoid
    # repeating the same numbers twice.
    facts = [line for line in lines if not line.lower().startswith("rows:")]

    lead = (
        f"Here is what I found in your {profile.dataset.rows:,}-row dataset "
        f"with {profile.dataset.columns} columns."
    )
    if facts:
        summary = " ".join([lead] + [_sentence(line) for line in facts[:2]])
    else:
        summary = (
            f"The analysis finished for a {profile.dataset.rows:,}-row dataset "
            f"with {profile.dataset.columns} columns, but it did not print a "
            "written finding."
        )

    insights = [_sentence(line) for line in facts[2:7]]
    if not insights:
        insights = [
            f"Missing values make up {profile.missing_pct:.1f}% of all cells.",
            f"Duplicate rows make up {profile.duplicate_pct:.1f}% of the data.",
        ]

    caveats = [issue.detail for issue in profile.quality_issues[:2]]
    if profile.correlations:
        caveats.append("Correlation does not imply causation.")
    if not execution.charts:
        caveats.append("No chart was produced for this run.")

    return Narrative(
        summary=summary,
        insights=insights,
        caveats=caveats,
    )
