from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import CodeDraft, Narrative, Plan

CSV_DATA = """customer_id,age,monthly_spend,churned
C1,24,120.5,0
C2,31,250.0,0
C3,39,410.2,1
C4,45,95.0,0
C5,29,180.0,1
C6,38,820.0,1
"""


class FakeRunnable:
    def __init__(self, schema: type) -> None:
        self.schema = schema

    def invoke(self, messages: Any) -> Any:
        if self.schema is Plan:
            return Plan(
                approach="Compare churn groups and check the main numeric fields.",
                steps=[
                    "Check the dataset shape.",
                    "Compare spend and age by churn status.",
                    "Save a chart and summarize the result.",
                ],
            )
        if self.schema is CodeDraft:
            return CodeDraft(
                explanation="Compare churned and retained customers.",
                code=(
                    "print(f'Rows: {len(df)}')\n"
                    "result_tables['Churn summary'] = "
                    "df.groupby('churned')[['age', 'monthly_spend']].mean().reset_index()\n"
                    "fig, ax = plt.subplots(figsize=(5, 3))\n"
                    "ax.hist(df['monthly_spend'].dropna(), bins=6)\n"
                    "ax.set_title('Monthly spend')\n"
                    "fig.tight_layout()\n"
                    "fig.savefig(OUTPUT_DIR / 'spend.png', bbox_inches='tight', dpi=100)\n"
                    "plt.close(fig)\n"
                    "print('Compared the two churn groups.')\n"
                ),
            )
        if self.schema is Narrative:
            return Narrative(
                summary="Churned customers have a different spend profile.",
                insights=["The table compares age and spend by churn status."],
                caveats=["This is a small sample."],
            )
        raise AssertionError(f"Unexpected schema: {self.schema}")


class FakeGemini:
    def with_structured_output(self, schema: type) -> FakeRunnable:
        return FakeRunnable(schema)


def test_agent_uses_the_structured_model_and_still_executes(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        gemini_api_key=None,
        analysis_timeout=30,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        upload = client.post(
            "/api/datasets",
            files={"file": ("customers.csv", CSV_DATA.encode(), "text/csv")},
        )
        assert upload.status_code == 201, upload.text
        dataset_id = upload.json()["id"]

        # The app has no real key in tests, so inject a deterministic model.
        client.app.state.agent.model = FakeGemini()

        response = client.post(
            f"/api/datasets/{dataset_id}/ask",
            json={"question": "What is associated with churn?"},
        )

        assert response.status_code == 200, response.text
        answer = response.json()
        assert answer["mode"] == "gemini"
        assert answer["execution"]["success"] is True, answer["execution"]["error"]
        assert answer["summary"] == "Churned customers have a different spend profile."
        assert answer["execution"]["charts"]
