from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

CSV_DATA = """customer_id,age,country,monthly_spend,signup_date,churned
C1,24,US,120.5,2024-01-01,0
C2,31,UK,250.0,2024-01-15,0
C3,,DE,410.2,2024-02-01,1
C4,45,US,95.0,2024-02-10,0
C5,29,UK,,2024-03-01,1
C6,38,DE,820.0,2024-03-15,1
"""


@pytest.fixture()
def client(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        gemini_api_key=None,
        analysis_timeout=30,
    )
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def upload(client: TestClient) -> dict:
    response = client.post(
        "/api/datasets",
        files={"file": ("customers.csv", CSV_DATA.encode(), "text/csv")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_health_and_frontend(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "gemini": False}

    index = client.get("/")
    assert index.status_code == 200
    assert "EDA Agent" in index.text


def test_upload_profile_preview_and_delete(client: TestClient) -> None:
    dataset = upload(client)
    assert dataset["rows"] == 6
    assert dataset["columns"] == 6

    profile = client.get(f"/api/datasets/{dataset['id']}/profile").json()
    assert profile["dataset"]["id"] == dataset["id"]
    assert profile["numeric_columns"] == ["age", "monthly_spend", "churned"]
    assert profile["duplicate_rows"] == 0
    assert profile["charts"]

    preview = client.get(f"/api/datasets/{dataset['id']}/preview?limit=3")
    assert preview.status_code == 200
    assert len(preview.json()["rows"]) == 3

    assert client.delete(f"/api/datasets/{dataset['id']}").status_code == 204
    assert client.get(f"/api/datasets/{dataset['id']}").status_code == 404


def test_ask_runs_code_and_returns_charts(client: TestClient) -> None:
    dataset = upload(client)
    response = client.post(
        f"/api/datasets/{dataset['id']}/ask",
        json={"question": "Give me a complete EDA overview."},
    )

    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["mode"] == "local"
    assert answer["execution"]["success"] is True, answer["execution"]["error"]
    assert answer["summary"]
    assert answer["plan"]
    assert "df" in answer["code"]
    assert answer["execution"]["charts"]

    chart = client.get(answer["execution"]["charts"][0])
    assert chart.status_code == 200
    assert chart.headers["content-type"].startswith("image/")


CSV_MISSING_GROUP = """country,age,monthly_spend
US,24,120.5
,31,250.0
DE,45,410.2
US,29,95.0
DE,,820.0
"""


def test_group_and_outlier_questions_handle_real_data(client: TestClient) -> None:
    response = client.post(
        "/api/datasets",
        files={"file": ("grouped.csv", CSV_MISSING_GROUP.encode(), "text/csv")},
    )
    assert response.status_code == 201, response.text
    dataset_id = response.json()["id"]

    group = client.post(
        f"/api/datasets/{dataset_id}/ask",
        json={"question": "Compare the main metric across groups."},
    )
    assert group.status_code == 200, group.text
    group_answer = group.json()
    assert group_answer["execution"]["success"] is True, group_answer["execution"]["error"]
    assert group_answer["execution"]["tables"]
    assert group_answer["execution"]["charts"]

    outliers = client.post(
        f"/api/datasets/{dataset_id}/ask",
        json={"question": "Where are the outliers?"},
    )
    assert outliers.status_code == 200, outliers.text
    outlier_answer = outliers.json()
    assert outlier_answer["execution"]["success"] is True, outlier_answer["execution"]["error"]
    assert outlier_answer["execution"]["charts"]


def test_report_and_demo_dataset(client: TestClient) -> None:
    demo = client.post("/api/datasets/demo")
    assert demo.status_code == 201, demo.text
    dataset_id = demo.json()["id"]

    report = client.post(f"/api/datasets/{dataset_id}/report")
    assert report.status_code == 200, report.text
    markdown = report.json()["markdown"]
    assert "# EDA report" in markdown
    assert "## Columns" in markdown


def test_rejects_unsupported_upload(client: TestClient) -> None:
    response = client.post(
        "/api/datasets",
        files={"file": ("notes.txt", b"not tabular", "text/plain")},
    )
    assert response.status_code == 400
    assert "Unsupported" in response.json()["detail"]
