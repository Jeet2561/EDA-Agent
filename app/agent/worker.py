"""Child process that executes one pandas analysis.

The parent sends JSON on stdin and receives one JSON object on stdout.
Python warnings and prints from user code must not corrupt that protocol,
so user stdout is captured separately.
"""

from __future__ import annotations

import builtins
import contextlib
import io
import json
import math
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any

os.environ.setdefault("MPLBACKEND", "Agg")
if os.getenv("VERCEL"):
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")

import matplotlib  # noqa: E402

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from cycler import cycler  # noqa: E402

try:
    import seaborn as sns  # noqa: E402
except Exception:
    sns = None

# Match the dark web interface so generated PNG charts do not look pasted in.
plt.rcParams.update(
    {
        "figure.facecolor": "#0f1621",
        "savefig.facecolor": "#0f1621",
        "savefig.edgecolor": "#0f1621",
        "axes.facecolor": "#0b121b",
        "axes.edgecolor": "#2b3d54",
        "axes.labelcolor": "#c3d0e0",
        "axes.titlecolor": "#e8eef7",
        "axes.titleweight": "600",
        "axes.titlesize": 12,
        "axes.labelsize": 10,
        "text.color": "#c3d0e0",
        "xtick.color": "#8a9bb0",
        "ytick.color": "#8a9bb0",
        "xtick.labelsize": 9,
        "ytick.labelsize": 9,
        "grid.color": "#1e2b3c",
        "grid.linewidth": 0.8,
        "grid.alpha": 0.7,
        "axes.grid": True,
        "axes.axisbelow": True,
        "legend.facecolor": "#121c29",
        "legend.edgecolor": "#2b3d54",
        "legend.labelcolor": "#c3d0e0",
        "font.family": "sans-serif",
        "font.sans-serif": ["Segoe UI", "Inter", "DejaVu Sans", "Arial"],
        "axes.prop_cycle": cycler(
            color=["#4c9aff", "#2dd4bf", "#fbbf24", "#fb7185", "#a78bfa", "#34d399"]
        ),
    }
)

from app.agent.code_runner import (  # noqa: E402
    BLOCKED_CALLS,
    CodeError,
    validate_code,
)

MAX_TABLES = 8
MAX_ROWS = 100
MAX_COLUMNS = 30


def _jsonable(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if value is pd.NaT:
        return None
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _as_table(name: str, value: Any) -> dict[str, Any] | None:
    if isinstance(value, pd.Series):
        frame = value.reset_index()
    elif isinstance(value, pd.DataFrame):
        frame = value
    elif isinstance(value, dict):
        frame = pd.DataFrame([{"key": key, "value": item} for key, item in value.items()])
    elif isinstance(value, (list, tuple)):
        frame = pd.DataFrame(value)
    else:
        return None

    if len(frame.columns) == 0:
        return None

    frame = frame.iloc[:MAX_ROWS, :MAX_COLUMNS]
    return {
        "name": str(name)[:100],
        "columns": [str(column) for column in frame.columns],
        "rows": [
            {str(column): _jsonable(row[column]) for column in frame.columns}
            for _, row in frame.iterrows()
        ],
    }


def _collect_tables(values: Any) -> list[dict[str, Any]]:
    if not isinstance(values, dict):
        return []

    tables: list[dict[str, Any]] = []
    for name, value in list(values.items())[:MAX_TABLES]:
        try:
            table = _as_table(str(name), value)
        except Exception:
            continue
        if table is not None:
            tables.append(table)
    return tables


def _safe_builtins() -> dict[str, Any]:
    safe = dict(vars(builtins))
    for name in BLOCKED_CALLS:
        safe.pop(name, None)

    def no_import(*args: Any, **kwargs: Any) -> Any:
        raise ImportError("Imports are disabled in analysis code.")

    safe["__import__"] = no_import
    return safe


def _execute(payload: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    code = str(payload.get("code", ""))
    dataset_path = Path(payload["dataset_path"])
    output_dir = Path(payload["output_dir"])
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        validate_code(code)
    except CodeError as exc:
        return {
            "success": False,
            "stdout": "",
            "error": str(exc),
            "tables": [],
            "chart_files": [],
            "duration_ms": 0,
        }

    df = pd.read_csv(dataset_path, low_memory=False)
    for column in payload.get("date_columns", []):
        if column in df.columns:
            try:
                df[column] = pd.to_datetime(
                    df[column],
                    errors="coerce",
                    format="mixed",
                )
            except (TypeError, ValueError):
                df[column] = pd.to_datetime(df[column], errors="coerce")

    namespace: dict[str, Any] = {
        "__builtins__": _safe_builtins(),
        "df": df,
        "pd": pd,
        "np": np,
        "plt": plt,
        "sns": sns,
        "OUTPUT_DIR": output_dir,
        "result_tables": {},
    }

    stdout = io.StringIO()
    error: str | None = None
    success = True

    try:
        with contextlib.redirect_stdout(stdout):
            exec(compile(code, "<analysis>", "exec"), namespace, namespace)
    except Exception:
        success = False
        error = traceback.format_exc(limit=6)[-4_000:]

    chart_files = sorted(
        path.name
        for path in output_dir.iterdir()
        if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    )

    return {
        "success": success,
        "stdout": stdout.getvalue()[-15_000:],
        "error": error,
        "tables": _collect_tables(namespace.get("result_tables")),
        "chart_files": chart_files,
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        response = _execute(payload)
    except Exception:
        response = {
            "success": False,
            "stdout": "",
            "error": traceback.format_exc(limit=6)[-4_000:],
            "tables": [],
            "chart_files": [],
            "duration_ms": 0,
        }

    sys.__stdout__.write(json.dumps(response, ensure_ascii=False))
    sys.__stdout__.flush()


if __name__ == "__main__":
    main()
