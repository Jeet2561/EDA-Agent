"""File-based storage for uploaded datasets and analysis artifacts."""

from __future__ import annotations

import json
import re
import shutil
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
import pandas as pd

from app.models import Dataset, DatasetProfile, PreviewResponse
from app.profiling import PROFILE_VERSION, build_profile

DATASET_ID = re.compile(r"^[a-f0-9]{12}$")
ANALYSIS_ID = re.compile(r"^[a-f0-9]{12}$")
# Stable id for the bundled demo. It is recreated lazily in every serverless
# invocation, so the hosted demo never depends on /tmp surviving between calls.
DEMO_ID = "d3f0d3f0d3f0"
SAFE_FILENAME = re.compile(r"^[A-Za-z0-9._-]+$")
SUPPORTED_EXTENSIONS = {".csv", ".tsv", ".xlsx", ".xls", ".json", ".parquet"}


class DatasetNotFound(FileNotFoundError):
    pass


class UploadError(ValueError):
    pass


def _clean_columns(columns: list[Any]) -> list[str]:
    names: list[str] = []
    seen: dict[str, int] = {}
    for raw in columns:
        name = str(raw).strip().replace("\n", " ").replace("\r", " ") or "column"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 0
        names.append(name)
    return names


def _read_file(path: Path, suffix: str) -> pd.DataFrame:
    if suffix in {".csv", ".tsv"}:
        separator = "\t" if suffix == ".tsv" else ","
        last_error: Exception | None = None
        for encoding in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                return pd.read_csv(
                    path,
                    sep=separator,
                    encoding=encoding,
                    low_memory=False,
                )
            except UnicodeDecodeError as exc:
                last_error = exc
            except pd.errors.ParserError as exc:
                last_error = exc
                try:
                    return pd.read_csv(
                        path,
                        sep=None,
                        engine="python",
                        encoding=encoding,
                    )
                except Exception:
                    continue
        raise UploadError(f"Could not read the CSV/TSV file: {last_error}")

    if suffix in {".xlsx", ".xls"}:
        try:
            return pd.read_excel(path)
        except Exception as exc:
            raise UploadError(f"Could not read the Excel file: {exc}") from exc

    if suffix == ".json":
        try:
            return pd.read_json(path)
        except ValueError as exc:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(payload, list):
                return pd.json_normalize(payload)
            if isinstance(payload, dict):
                list_value = next(
                    (value for value in payload.values() if isinstance(value, list)),
                    None,
                )
                if list_value is not None:
                    return pd.json_normalize(list_value)
                return pd.json_normalize(payload)
            raise UploadError("JSON must contain a list of records.") from exc

    if suffix == ".parquet":
        try:
            return pd.read_parquet(path)
        except ImportError as exc:
            raise UploadError("Parquet support requires: pip install '.[parquet]'") from exc
        except Exception as exc:
            raise UploadError(f"Could not read the Parquet file: {exc}") from exc

    raise UploadError("Use a CSV, TSV, Excel, JSON, or Parquet file.")


class DatasetStore:
    def __init__(self, root: Path, demo_source: Path | None = None) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.demo_source = Path(demo_source) if demo_source else None
        self.lock = threading.RLock()

    # -- lookups ----------------------------------------------------------

    def _dataset_dir(self, dataset_id: str) -> Path:
        if not DATASET_ID.match(dataset_id):
            raise DatasetNotFound("Invalid dataset id.")
        return self.root / dataset_id

    def _require(self, dataset_id: str) -> Path:
        if dataset_id == DEMO_ID:
            self.ensure_demo()
        directory = self._dataset_dir(dataset_id)
        if not directory.exists():
            raise DatasetNotFound("Dataset was not found.")
        return directory

    # -- bundled demo -----------------------------------------------------

    def ensure_demo(self) -> Dataset:
        """Materialise the bundled demo in this process, reusing it if present.

        Serverless platforms give each invocation its own ``/tmp``, so the demo
        is recreated on demand instead of relying on a previous request.
        """

        if self.demo_source is None or not self.demo_source.exists():
            raise DatasetNotFound("Demo dataset is missing.")

        directory = self.root / DEMO_ID
        meta = directory / "dataset.json"
        if meta.exists():
            try:
                return Dataset.model_validate_json(meta.read_text(encoding="utf-8"))
            except Exception:
                pass

        with self.lock:
            if meta.exists():
                try:
                    return Dataset.model_validate_json(meta.read_text(encoding="utf-8"))
                except Exception:
                    shutil.rmtree(directory, ignore_errors=True)

            directory.mkdir(parents=True, exist_ok=True)
            suffix = self.demo_source.suffix.lower()
            source = directory / f"source{suffix}"
            source.write_bytes(self.demo_source.read_bytes())
            return self._finish(
                DEMO_ID,
                directory,
                source,
                self.demo_source.name,
                suffix,
                source.stat().st_size,
            )

    # -- create / read / delete ------------------------------------------

    def _new_target(self, filename: str) -> tuple[str, Path, str, str]:
        safe_name = Path(filename).name
        suffix = Path(safe_name).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise UploadError("Unsupported file type. Upload CSV, TSV, Excel, JSON, or Parquet.")

        dataset_id = uuid.uuid4().hex[:12]
        directory = self.root / dataset_id
        directory.mkdir(parents=True, exist_ok=False)
        return dataset_id, directory, safe_name, suffix

    def create(self, filename: str, payload: bytes) -> Dataset:
        if not payload:
            raise UploadError("The uploaded file is empty.")

        dataset_id, directory, safe_name, suffix = self._new_target(filename)
        try:
            source = directory / f"source{suffix}"
            source.write_bytes(payload)
            return self._finish(dataset_id, directory, source, safe_name, suffix, len(payload))
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise

    def create_from_upload(self, filename: str, stream: BinaryIO) -> Dataset:
        """Save an upload stream to disk first, so large files are not kept in memory."""

        dataset_id, directory, safe_name, suffix = self._new_target(filename)
        try:
            source = directory / f"source{suffix}"
            with source.open("wb") as handle:
                shutil.copyfileobj(stream, handle, length=1024 * 1024)

            size = source.stat().st_size
            if size == 0:
                raise UploadError("The uploaded file is empty.")
            return self._finish(dataset_id, directory, source, safe_name, suffix, size)
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise

    def _finish(
        self,
        dataset_id: str,
        directory: Path,
        source: Path,
        safe_name: str,
        suffix: str,
        size_bytes: int,
    ) -> Dataset:
        df = _read_file(source, suffix)
        if df.empty:
            raise UploadError("The dataset has no rows.")

        df.columns = _clean_columns(list(df.columns))
        numeric = df.select_dtypes(include=[np.number]).columns
        if len(numeric):
            df[numeric] = df[numeric].replace([np.inf, -np.inf], np.nan)

        df.to_csv(directory / "data.csv", index=False, encoding="utf-8")

        label = Path(safe_name).stem.replace("_", " ").replace("-", " ").strip()
        dataset = Dataset(
            id=dataset_id,
            name=label.title() if label else "Untitled dataset",
            filename=safe_name,
            rows=len(df),
            columns=len(df.columns),
            size_bytes=size_bytes,
            uploaded_at=datetime.now(UTC),
        )
        profile = build_profile(df, dataset)

        (directory / "dataset.json").write_text(
            dataset.model_dump_json(indent=2),
            encoding="utf-8",
        )
        (directory / "profile.json").write_text(
            profile.model_dump_json(indent=2),
            encoding="utf-8",
        )
        return dataset

    def list(self) -> list[Dataset]:
        datasets: list[Dataset] = []
        with self.lock:
            for path in self.root.glob("*/dataset.json"):
                try:
                    datasets.append(Dataset.model_validate_json(path.read_text(encoding="utf-8")))
                except Exception:
                    continue
        return sorted(datasets, key=lambda item: item.uploaded_at, reverse=True)

    def get(self, dataset_id: str) -> Dataset:
        path = self._require(dataset_id) / "dataset.json"
        if not path.exists():
            raise DatasetNotFound("Dataset metadata is missing.")
        return Dataset.model_validate_json(path.read_text(encoding="utf-8"))

    def get_profile(self, dataset_id: str) -> DatasetProfile:
        path = self._require(dataset_id) / "profile.json"
        if not path.exists():
            raise DatasetNotFound("Dataset profile is missing.")

        profile = DatasetProfile.model_validate_json(path.read_text(encoding="utf-8"))
        if profile.profile_version >= PROFILE_VERSION:
            return profile

        # Rebuild older profiles once so existing datasets get the latest
        # checks and charts without asking the user to upload the file again.
        df = pd.read_csv(self.data_path(dataset_id), low_memory=False)
        profile = build_profile(df, profile.dataset)
        with self.lock:
            path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
        return profile

    def data_path(self, dataset_id: str) -> Path:
        path = self._require(dataset_id) / "data.csv"
        if not path.exists():
            raise DatasetNotFound("Dataset file is missing.")
        return path

    def get_dataframe(self, dataset_id: str) -> pd.DataFrame:
        df = pd.read_csv(self.data_path(dataset_id), low_memory=False)
        try:
            profile = self.get_profile(dataset_id)
        except DatasetNotFound:
            return df

        for column in profile.date_columns:
            if column in df.columns:
                try:
                    df[column] = pd.to_datetime(
                        df[column],
                        errors="coerce",
                        format="mixed",
                    )
                except (TypeError, ValueError):
                    df[column] = pd.to_datetime(df[column], errors="coerce")
        return df

    def preview(self, dataset_id: str, limit: int = 50) -> PreviewResponse:
        df = self.get_dataframe(dataset_id).head(limit)
        rows = json.loads(df.to_json(orient="records", date_format="iso"))
        return PreviewResponse(
            columns=[str(column) for column in df.columns],
            rows=rows,
        )

    def delete(self, dataset_id: str) -> None:
        directory = self._require(dataset_id)
        with self.lock:
            shutil.rmtree(directory)

    # -- analysis files ---------------------------------------------------

    def new_analysis_dir(self, dataset_id: str) -> tuple[str, Path]:
        directory = self._require(dataset_id)
        analysis_id = uuid.uuid4().hex[:12]
        path = directory / "analyses" / analysis_id
        path.mkdir(parents=True, exist_ok=False)
        return analysis_id, path

    def chart_path(self, dataset_id: str, analysis_id: str, filename: str) -> Path:
        if not ANALYSIS_ID.match(analysis_id) or not SAFE_FILENAME.match(filename):
            raise DatasetNotFound("Invalid chart path.")

        dataset_dir = self._require(dataset_id).resolve()
        path = (dataset_dir / "analyses" / analysis_id / filename).resolve()
        analyses_dir = dataset_dir / "analyses"
        if analyses_dir not in path.parents:
            raise DatasetNotFound("Invalid chart path.")
        if not path.is_file():
            raise DatasetNotFound("Chart was not found.")
        return path
