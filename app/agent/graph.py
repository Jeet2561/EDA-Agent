"""LangGraph workflow for the EDA agent."""

from __future__ import annotations

import logging
import operator
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from app.agent.code_runner import run_code
from app.agent.gemini import create_model
from app.agent.local import local_code, local_narrative, local_plan
from app.agent.prompts import (
    CODER_SYSTEM,
    PLANNER_SYSTEM,
    WRITER_SYSTEM,
    coder_prompt,
    planner_prompt,
    writer_prompt,
)
from app.config import Settings
from app.models import (
    AgentStep,
    Answer,
    CodeDraft,
    DatasetProfile,
    ExecutionResult,
    Narrative,
    Plan,
)
from app.store import DatasetStore

logger = logging.getLogger(__name__)


class AgentState(TypedDict, total=False):
    dataset_id: str
    analysis_id: str
    question: str
    profile: DatasetProfile
    preview: list[dict[str, Any]]
    output_dir: str
    plan: Plan
    code: str
    explanation: str
    attempts: int
    execution: ExecutionResult
    summary: str
    insights: list[str]
    caveats: list[str]
    used_model: bool
    steps: Annotated[list[AgentStep], operator.add]


class EDAAgent:
    def __init__(
        self,
        store: DatasetStore,
        settings: Settings,
        model: Any | None = None,
    ) -> None:
        self.store = store
        self.settings = settings
        self.model = model if model is not None else create_model(settings)
        self.graph = self._build_graph()

    def _build_graph(self):
        graph = StateGraph(AgentState)
        graph.add_node("plan", self._plan)
        graph.add_node("write_code", self._write_code)
        graph.add_node("execute", self._execute)
        graph.add_node("explain", self._explain)

        graph.add_edge(START, "plan")
        graph.add_edge("plan", "write_code")
        graph.add_edge("write_code", "execute")
        graph.add_conditional_edges(
            "execute",
            self._after_execute,
            {"retry": "write_code", "finish": "explain"},
        )
        graph.add_edge("explain", END)
        return graph.compile()

    # -- nodes ------------------------------------------------------------

    def _plan(self, state: AgentState) -> dict[str, Any]:
        question = state["question"]
        profile = state["profile"]

        plan: Plan | None = None
        used_model = False
        if self.model is not None:
            try:
                plan = self._structured(
                    Plan,
                    PLANNER_SYSTEM,
                    planner_prompt(question, profile),
                )
                used_model = True
            except Exception as exc:
                logger.warning("Gemini planner failed: %s", exc)

        if plan is None:
            plan = local_plan(question, profile)

        update: dict[str, Any] = {
            "plan": plan,
            "steps": [
                AgentStep(
                    node="plan",
                    message=plan.approach,
                )
            ],
        }
        if used_model:
            update["used_model"] = True
        return update

    def _write_code(self, state: AgentState) -> dict[str, Any]:
        question = state["question"]
        profile = state["profile"]
        plan = state["plan"]
        attempts = int(state.get("attempts", 0))

        previous_code = state.get("code", "")
        previous_error = ""
        if attempts and isinstance(state.get("execution"), ExecutionResult):
            previous_error = state["execution"].error or ""

        draft: CodeDraft | None = None
        used_model = False
        if self.model is not None:
            try:
                draft = self._structured(
                    CodeDraft,
                    CODER_SYSTEM,
                    coder_prompt(
                        question=question,
                        profile=profile,
                        plan=plan,
                        preview=state.get("preview", []),
                        previous_code=previous_code,
                        previous_error=previous_error,
                    ),
                )
                draft.code = self._strip_fences(draft.code)
                used_model = True
            except Exception as exc:
                logger.warning("Gemini code generation failed: %s", exc)

        if draft is None:
            draft = local_code(question, profile)

        update: dict[str, Any] = {
            "code": draft.code,
            "explanation": draft.explanation,
            "steps": [
                AgentStep(
                    node="write_code",
                    message=(
                        "Repaired the analysis code." if previous_error else draft.explanation
                    ),
                    status="retry" if previous_error else "ok",
                )
            ],
        }
        if used_model:
            update["used_model"] = True
        return update

    def _execute(self, state: AgentState) -> dict[str, Any]:
        dataset_id = state["dataset_id"]
        analysis_id = state["analysis_id"]
        profile = state["profile"]

        result = run_code(
            code=state.get("code", ""),
            dataset_path=self.store.data_path(dataset_id),
            date_columns=profile.date_columns,
            output_dir=Path(state["output_dir"]),
            chart_prefix=(f"/api/datasets/{dataset_id}/analyses/{analysis_id}/charts"),
            timeout=self.settings.analysis_timeout,
        )

        attempts = int(state.get("attempts", 0)) + 1
        if result.success:
            message = (
                f"Ran in {result.duration_ms:,} ms and produced "
                f"{len(result.tables)} tables and {len(result.charts)} charts."
            )
            status = "ok"
        else:
            message = (result.error or "Execution failed.")[-500:]
            status = "error"

        return {
            "execution": result,
            "attempts": attempts,
            "steps": [
                AgentStep(node="execute", message=message, status=status)  # type: ignore[arg-type]
            ],
        }

    def _explain(self, state: AgentState) -> dict[str, Any]:
        question = state["question"]
        profile = state["profile"]
        plan = state["plan"]
        execution = state["execution"]

        narrative: Narrative | None = None
        used_model = False
        if self.model is not None:
            try:
                narrative = self._structured(
                    Narrative,
                    WRITER_SYSTEM,
                    writer_prompt(question, profile, plan, execution),
                )
                used_model = True
            except Exception as exc:
                logger.warning("Gemini writer failed: %s", exc)

        if narrative is None:
            narrative = local_narrative(question, profile, execution)

        update: dict[str, Any] = {
            "summary": narrative.summary,
            "insights": narrative.insights,
            "caveats": narrative.caveats,
            "steps": [
                AgentStep(
                    node="explain",
                    message="Summarized the verified output.",
                )
            ],
        }
        if used_model:
            update["used_model"] = True
        return update

    # -- helpers ----------------------------------------------------------

    def _after_execute(self, state: AgentState) -> str:
        execution = state.get("execution")
        if isinstance(execution, ExecutionResult) and execution.success:
            return "finish"
        if int(state.get("attempts", 0)) <= self.settings.max_retries:
            return "retry"
        return "finish"

    def _structured(self, schema, system: str, prompt: str):
        if self.model is None:
            raise RuntimeError("Gemini is not configured.")
        runnable = self.model.with_structured_output(schema)
        result = runnable.invoke([SystemMessage(content=system), HumanMessage(content=prompt)])
        return schema.model_validate(result)

    @staticmethod
    def _strip_fences(code: str) -> str:
        text = code.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        return text

    # -- public API -------------------------------------------------------

    def ask(self, dataset_id: str, question: str) -> Answer:
        profile = self.store.get_profile(dataset_id)
        preview = self.store.preview(dataset_id, limit=3).rows
        analysis_id, output_dir = self.store.new_analysis_dir(dataset_id)

        state: AgentState = {
            "dataset_id": dataset_id,
            "analysis_id": analysis_id,
            "question": question,
            "profile": profile,
            "preview": preview,
            "output_dir": str(output_dir),
            "attempts": 0,
            "steps": [],
        }

        result = self.graph.invoke(state, config={"recursion_limit": 15})

        execution = result.get("execution")
        if not isinstance(execution, ExecutionResult):
            execution = ExecutionResult(
                success=False,
                error="The agent did not return an execution result.",
            )

        plan = result.get("plan")
        plan_steps = plan.steps if isinstance(plan, Plan) else []

        return Answer(
            id=analysis_id,
            dataset_id=dataset_id,
            question=question,
            summary=result.get("summary", "The analysis finished."),
            insights=result.get("insights", []),
            caveats=result.get("caveats", []),
            plan=plan_steps,
            code=result.get("code", ""),
            explanation=result.get("explanation", ""),
            execution=execution,
            steps=result.get("steps", []),
            mode="gemini" if result.get("used_model") else "local",
        )
