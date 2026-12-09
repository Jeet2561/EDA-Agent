"""Validate and run generated pandas code in a separate Python process."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

from app.models import ExecutionResult, ResultTable

PROJECT_ROOT = Path(__file__).resolve().parents[2]

BLOCKED_CALLS = {
    "__import__",
    "breakpoint",
    "compile",
    "delattr",
    "eval",
    "exec",
    "exit",
    "getattr",
    "globals",
    "help",
    "input",
    "locals",
    "open",
    "quit",
    "setattr",
    "vars",
}

BLOCKED_ATTRIBUTES = {
    "chmod",
    "mkdir",
    "open",
    "popen",
    "read_bytes",
    "read_csv",
    "read_excel",
    "read_feather",
    "read_html",
    "read_json",
    "read_parquet",
    "read_pickle",
    "read_sql",
    "read_table",
    "remove",
    "rmdir",
    "rmtree",
    "system",
    "to_csv",
    "to_excel",
    "to_feather",
    "to_html",
    "to_json",
    "to_parquet",
    "to_pickle",
    "to_sql",
    "touch",
    "unlink",
    "write_bytes",
    "write_text",
}


class CodeError(ValueError):
    pass


def validate_code(code: str) -> None:
    """Reject code that tries to import modules or touch files directly."""

    if not code.strip():
        raise CodeError("The generated code is empty.")
    if len(code) > 25_000:
        raise CodeError("The generated code is too long.")

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise CodeError(f"Syntax error: {exc}") from exc

    if sum(1 for _ in ast.walk(tree)) > 6_000:
        raise CodeError("The generated code is too complex.")

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise CodeError("Imports are not allowed in generated code.")
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            raise CodeError("Global and nonlocal statements are not allowed.")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("__") or node.attr in BLOCKED_ATTRIBUTES:
                raise CodeError(f"Attribute '{node.attr}' is not allowed.")
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in BLOCKED_CALLS:
                raise CodeError(f"Call to '{func.id}' is not allowed.")
            if isinstance(func, ast.Attribute) and func.attr in BLOCKED_CALLS:
                raise CodeError(f"Call to '{func.attr}' is not allowed.")


def _chart_urls(output_dir: Path, prefix: str) -> list[str]:
    if not output_dir.exists():
        return []
    files = sorted(
        path.name
        for path in output_dir.iterdir()
        if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    )
    return [f"{prefix}/{quote(name)}" for name in files]


def run_code(
    *,
    code: str,
    dataset_path: Path,
    date_columns: list[str],
    output_dir: Path,
    chart_prefix: str,
    timeout: int,
) -> ExecutionResult:
    """Run code in a child process and return structured output."""

    try:
        validate_code(code)
    except CodeError as exc:
        return ExecutionResult(success=False, error=str(exc))

    output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "code": code,
        "dataset_path": str(dataset_path),
        "date_columns": date_columns,
        "output_dir": str(output_dir),
    }

    env = os.environ.copy()
    env["MPLBACKEND"] = "Agg"
    env["PYTHONIOENCODING"] = "utf-8"
    # Serverless runtimes can inject dependency locations at runtime instead of
    # through PYTHONPATH. Forward the parent's import path so the child process
    # sees exactly the same packages (pandas, matplotlib, seaborn, ...).
    search_path = [str(PROJECT_ROOT)]
    search_path.extend(path for path in sys.path if path)
    existing_path = env.get("PYTHONPATH")
    if existing_path:
        search_path.append(existing_path)
    env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(search_path))

    started = time.perf_counter()
    try:
        result = subprocess.run(
            [sys.executable, "-m", "app.agent.worker"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=PROJECT_ROOT,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        elapsed = int((time.perf_counter() - started) * 1000)
        return ExecutionResult(
            success=False,
            error=f"The analysis took longer than {timeout} seconds.",
            charts=_chart_urls(output_dir, chart_prefix),
            duration_ms=elapsed,
        )
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        return ExecutionResult(
            success=False,
            error=f"Could not start the analysis process: {exc}",
            duration_ms=elapsed,
        )

    elapsed = int((time.perf_counter() - started) * 1000)
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    response: dict | None = None
    if lines:
        try:
            response = json.loads(lines[-1])
        except json.JSONDecodeError:
            response = None

    if response is None:
        error = (result.stderr or "The analysis process returned no result.").strip()
        return ExecutionResult(
            success=False,
            error=error[-4_000:],
            charts=_chart_urls(output_dir, chart_prefix),
            duration_ms=elapsed,
        )

    tables: list[ResultTable] = []
    for table in response.get("tables", []):
        try:
            tables.append(ResultTable.model_validate(table))
        except Exception:
            continue

    charts = [f"{chart_prefix}/{quote(str(name))}" for name in response.get("chart_files", [])]
    return ExecutionResult(
        success=bool(response.get("success")),
        stdout=str(response.get("stdout", ""))[-15_000:],
        error=response.get("error"),
        tables=tables,
        charts=charts,
        duration_ms=int(response.get("duration_ms", elapsed)),
    )
