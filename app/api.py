"""HTTP routes for datasets, analysis, reports, and charts."""

from __future__ import annotations

import logging
import mimetypes
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from app.agent.graph import EDAAgent
from app.config import Settings
from app.models import (
    Answer,
    AskRequest,
    Dataset,
    DatasetProfile,
    HealthResponse,
    PreviewResponse,
    ReportResponse,
)
from app.report import build_report
from app.store import DatasetNotFound, DatasetStore, UploadError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")
PROJECT_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_REPORT_QUESTION = (
    "Give me a complete EDA overview, including data quality, distributions, "
    "relationships, and outliers."
)


def get_store(request: Request) -> DatasetStore:
    return request.app.state.store


def get_agent(request: Request) -> EDAAgent:
    return request.app.state.agent


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


@router.get("/health", response_model=HealthResponse, tags=["system"])
def health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    return HealthResponse(gemini=settings.gemini_enabled)


@router.get("/datasets", response_model=list[Dataset], tags=["datasets"])
def list_datasets(store: DatasetStore = Depends(get_store)) -> list[Dataset]:
    return store.list()


@router.post(
    "/datasets",
    response_model=Dataset,
    status_code=201,
    tags=["datasets"],
)
async def upload_dataset(
    file: UploadFile = File(...),
    store: DatasetStore = Depends(get_store),
) -> Dataset:
    try:
        return await run_in_threadpool(
            store.create_from_upload,
            file.filename or "dataset.csv",
            file.file,
        )
    except UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/datasets/demo",
    response_model=Dataset,
    status_code=201,
    tags=["datasets"],
)
def load_demo(store: DatasetStore = Depends(get_store)) -> Dataset:
    try:
        return store.ensure_demo()
    except DatasetNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _question(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Please enter a question.")
    return cleaned[:500]


@router.post("/stateless/profile", tags=["analysis"])
async def stateless_profile(
    file: UploadFile = File(...),
    store: DatasetStore = Depends(get_store),
) -> dict:
    """Upload, profile and preview in one request.

    Vercel gives each invocation its own ``/tmp``, so a follow-up request may
    never see a previously uploaded file. This endpoint keeps the whole flow
    inside one invocation for hosted deployments.
    """

    try:
        dataset = await run_in_threadpool(
            store.create,
            file.filename or "dataset.csv",
            await file.read(),
        )
        profile = await run_in_threadpool(store.get_profile, dataset.id)
        preview = await run_in_threadpool(store.preview, dataset.id, 50)
    except UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"dataset": dataset, "profile": profile, "preview": preview}


@router.post("/stateless/ask", response_model=Answer, tags=["analysis"])
async def stateless_ask(
    file: UploadFile = File(...),
    question: str = Form(...),
    store: DatasetStore = Depends(get_store),
    agent: EDAAgent = Depends(get_agent),
) -> Answer:
    try:
        dataset = await run_in_threadpool(
            store.create,
            file.filename or "dataset.csv",
            await file.read(),
        )
        return await run_in_threadpool(agent.ask, dataset.id, _question(question))
    except UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stateless/report", response_model=ReportResponse, tags=["analysis"])
async def stateless_report(
    file: UploadFile = File(...),
    store: DatasetStore = Depends(get_store),
    agent: EDAAgent = Depends(get_agent),
) -> ReportResponse:
    try:
        dataset = await run_in_threadpool(
            store.create,
            file.filename or "dataset.csv",
            await file.read(),
        )
        profile = await run_in_threadpool(store.get_profile, dataset.id)
        answer = await run_in_threadpool(agent.ask, dataset.id, DEFAULT_REPORT_QUESTION)
        return ReportResponse(markdown=build_report(profile, answer))
    except UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/datasets/{dataset_id}", response_model=Dataset, tags=["datasets"])
def get_dataset(
    dataset_id: str,
    store: DatasetStore = Depends(get_store),
) -> Dataset:
    try:
        return store.get(dataset_id)
    except DatasetNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/datasets/{dataset_id}/profile",
    response_model=DatasetProfile,
    tags=["datasets"],
)
def get_profile(
    dataset_id: str,
    store: DatasetStore = Depends(get_store),
) -> DatasetProfile:
    try:
        return store.get_profile(dataset_id)
    except DatasetNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/datasets/{dataset_id}/preview",
    response_model=PreviewResponse,
    tags=["datasets"],
)
def preview_dataset(
    dataset_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    store: DatasetStore = Depends(get_store),
) -> PreviewResponse:
    try:
        return store.preview(dataset_id, limit=limit)
    except DatasetNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/datasets/{dataset_id}", status_code=204, tags=["datasets"])
def delete_dataset(
    dataset_id: str,
    store: DatasetStore = Depends(get_store),
) -> None:
    try:
        store.delete(dataset_id)
    except DatasetNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/datasets/{dataset_id}/ask",
    response_model=Answer,
    tags=["analysis"],
)
async def ask_question(
    dataset_id: str,
    payload: AskRequest,
    agent: EDAAgent = Depends(get_agent),
) -> Answer:
    try:
        return await run_in_threadpool(agent.ask, dataset_id, payload.question)
    except DatasetNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Analysis failed")
        raise HTTPException(
            status_code=500,
            detail=f"Analysis failed: {exc}",
        ) from exc


@router.post(
    "/datasets/{dataset_id}/report",
    response_model=ReportResponse,
    tags=["analysis"],
)
async def create_report(
    dataset_id: str,
    store: DatasetStore = Depends(get_store),
    agent: EDAAgent = Depends(get_agent),
) -> ReportResponse:
    try:
        profile = store.get_profile(dataset_id)
        answer = await run_in_threadpool(
            agent.ask,
            dataset_id,
            DEFAULT_REPORT_QUESTION,
        )
        return ReportResponse(markdown=build_report(profile, answer))
    except DatasetNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Report generation failed")
        raise HTTPException(
            status_code=500,
            detail=f"Report generation failed: {exc}",
        ) from exc


@router.get(
    "/datasets/{dataset_id}/analyses/{analysis_id}/charts/{filename}",
    tags=["analysis"],
)
def get_chart(
    dataset_id: str,
    analysis_id: str,
    filename: str,
    store: DatasetStore = Depends(get_store),
) -> FileResponse:
    try:
        path = store.chart_path(dataset_id, analysis_id, filename)
    except DatasetNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(
        path,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=3600"},
    )
