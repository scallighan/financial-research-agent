from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import uuid4

import httpx
from opentelemetry import trace

from .config import Settings
from .models import Activity, Plan, PlanStep, ResearchRequest, Run, StepResult, WorkIQAuthorization, now
from .responses import (
    ActivityCallback,
    HostedResponse,
    ResearchError,
    TextCallback,
    WorkIQConsentRequired,
    update_activity,
)
from .roles import STEP_ROLES
from .store import Conflict, Store
from .telemetry import record_payload, record_usage

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)
type RunCallback = Callable[[Run], Awaitable[None]]


class Gateway(Protocol):
    async def respond(
        self,
        role: str,
        payload: dict,
        token: str,
        *,
        on_activity: ActivityCallback | None = None,
        on_text: TextCallback | None = None,
    ) -> str: ...


class FoundryGateway:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings = settings
        self.client = client

    async def authorize_workiq(self, role: str, token: str) -> WorkIQAuthorization:
        if role not in ("knowledge", "forecaster"):
            raise ValueError("Only workplace agents can authorize Work IQ.")
        observer = HostedResponse(
            Activity(kind="agent", name=getattr(self.settings, f"agent_{role}"), role=role),
            None,
        )
        try:
            text = await self._respond(
                observer.agent.name,
                {"operation": "workiq_authorization"},
                token,
                observer,
                store=True,
            )
        except WorkIQConsentRequired as error:
            return error.authorization
        try:
            if json.loads(text) != {"status": "ready"}:
                raise ValueError("Unexpected authorization response.")
        except ValueError as error:
            raise ResearchError("Work IQ connection verification returned an invalid response.") from error
        return WorkIQAuthorization(role=role, status="ready")

    async def respond(
        self,
        role: str,
        payload: dict,
        token: str,
        *,
        on_activity: ActivityCallback | None = None,
        on_text: TextCallback | None = None,
    ) -> str:
        activity = Activity(kind="agent", name=getattr(self.settings, f"agent_{role}"), role=role)
        started = time.monotonic()
        observer = HostedResponse(activity, on_activity, on_text)
        observer.capture(activity, "input", payload)
        await observer.emit(activity)
        attributes = {
            "research.agent.role": role,
            "research.operation": str(payload["operation"]),
            "research.run.id": str(payload.get("run_id", "")),
            "research.step.id": str(payload.get("step", {}).get("id", "")),
        }
        with tracer.start_as_current_span("research.agent.invoke", attributes=attributes):
            record_payload(
                "research.prompt",
                json.dumps(payload),
                attributes,
                enabled=self.settings.enable_sensitive_data,
            )
            try:
                text = await self._respond(activity.name, payload, token, observer)
                record_payload(
                    "research.response", text, attributes, enabled=self.settings.enable_sensitive_data
                )
                activity.status = "completed"
                return text
            except BaseException:
                activity.status = "failed"
                raise
            finally:
                activity.duration_ms = max(0, int((time.monotonic() - started) * 1000))
                await observer.emit(activity)

    async def _respond(
        self,
        agent: str,
        payload: dict,
        token: str,
        observer: HostedResponse,
        *,
        store: bool = False,
    ) -> str:
        url = f"{self.settings.foundry_project_endpoint.rstrip('/')}/agents/{agent}/endpoint/protocols/openai"
        try:
            async with asyncio.timeout(180):
                async with self.client.stream(
                    "POST",
                    f"{url}/responses",
                    params={"api-version": "v1"},
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "input": json.dumps(payload),
                        "stream": True,
                        "store": store,
                        "max_output_tokens": 8192,
                    },
                    timeout=180,
                ) as response:
                    if response.status_code >= 400:
                        raise ResearchError(
                            f"Foundry returned HTTP {response.status_code}. "
                            "Check agent access, tool consent, and logs."
                        )
                    return await observer.read(response)
        except (httpx.TimeoutException, TimeoutError) as error:
            raise ResearchError(
                "Foundry timed out. The step was not completed; retry is available."
            ) from error
        except httpx.RequestError as error:
            raise ResearchError("Foundry could not be reached. The step was not completed.") from error


class DemoGateway:
    async def authorize_workiq(self, role: str, token: str) -> WorkIQAuthorization:
        return WorkIQAuthorization(role=role, status="ready")

    async def respond(
        self,
        role: str,
        payload: dict,
        token: str,
        *,
        on_activity: ActivityCallback | None = None,
        on_text: TextCallback | None = None,
    ) -> str:
        activity = Activity(kind="agent", name=f"demo-financial-{role}", role=role, demo=True)
        observer = HostedResponse(activity, on_activity, on_text)
        observer.capture(activity, "input", payload)
        if on_activity:
            await on_activity(activity)
        text = await self._respond(payload)
        if on_text:
            for start in range(0, len(text), 100):
                await on_text(text[start : start + 100])
                await asyncio.sleep(0.01)
        observer.capture(activity, "output", text)
        activity.status = "completed"
        if on_activity:
            await on_activity(activity)
        return text

    async def _respond(self, payload: dict) -> str:
        if payload["operation"] == "plan":
            steps = [
                {
                    "id": "public",
                    "title": "Public company evidence",
                    "kind": "company",
                    "instruction": "Research the objective using public sources.",
                    "depends_on": [],
                },
                {
                    "id": "fundamentals",
                    "title": "Filings, liquidity, dilution, and trading-data gaps",
                    "kind": "fundamentals",
                    "instruction": "Compare cited fundamentals and technical-data availability.",
                    "depends_on": [],
                },
            ]
            if payload["request"]["include_workplace"]:
                steps.append(
                    {
                        "id": "workplace",
                        "title": "Relevant files and email",
                        "kind": "knowledge",
                        "instruction": "Search OneDrive/SharePoint and email for relevant context.",
                        "depends_on": [],
                    },
                )
            steps.append(
                {
                    "id": "forecast",
                    "title": "Evidence-based scenarios and catalysts",
                    "kind": "forecast",
                    "instruction": "Build conditional scenarios from cited evidence, not price predictions.",
                    "depends_on": [s["id"] for s in steps],
                }
            )
            steps.append(
                {
                    "id": "report",
                    "title": "Research report",
                    "kind": "report",
                    "instruction": "Synthesize evidence and limitations.",
                    "depends_on": [s["id"] for s in steps],
                },
            )
            return json.dumps({"title": "DEMO - financial research workflow", "steps": steps})
        await asyncio.sleep(0.05)
        return (
            f"# DEMO - {payload.get('step', {}).get('title', 'Research report')}\n\n"
            "Synthetic workflow demonstration only. No Web IQ, Work IQ, or financial data was queried.\n\n"
            "## Sources\n\nNone. Sign in to a configured Azure deployment for real research."
        )


class ResearchService:
    def __init__(self, store: Store, gateway: Gateway):
        self.store = store
        self.gateway = gateway

    async def save_activity_payloads(self, owner: str, run_id: str, item: Activity) -> None:
        for field, text in item.payloads.items():
            reference = getattr(item, f"{field}_ref")
            await self.store.save_payload(owner, run_id, item.id, reference, text)
        item.payloads = {}

    async def create(self, owner: str, request: ResearchRequest, token: str) -> Run:
        run_id = str(uuid4())
        activity: list[Activity] = []

        async def record(item: Activity) -> None:
            update_activity(activity, item)

        text = await self.gateway.respond(
            "planner",
            {
                "operation": "plan",
                "run_id": run_id,
                "request": request.model_dump(),
                "schema": Plan.model_json_schema(),
            },
            token,
            on_activity=record,
        )
        try:
            plan = Plan.model_validate_json(text)
            run = Run(id=run_id, owner=owner, request=request, plan=plan, planning_activity=activity)
            run.check_workplace()
        except ValueError as error:
            raise ResearchError(
                "Planner returned an invalid or unauthorized plan. Narrow the objective."
            ) from error
        run.results = {step.id: StepResult() for step in plan.steps}
        for item in activity:
            await self.save_activity_payloads(owner, run_id, item)
        await self.store.save(run, create=True)
        record_usage("research.plan.created", run.id, run.status)
        return run

    async def approve(self, run: Run, revision: int, plan: Plan) -> Run:
        if run.revision != revision:
            raise Conflict("The plan changed. Refresh before approving.")
        if run.status == "running":
            if run.lease_until and run.lease_until > now():
                raise Conflict("A research step is still running.")
        elif run.status not in ("awaiting_approval", "failed", "approved"):
            raise Conflict("This research run cannot be approved.")
        changed = run.plan != plan
        run.plan = plan
        run.check_workplace()
        run.results = {
            step.id: (
                run.results[step.id]
                if not changed and step.id in run.results and run.results[step.id].status == "completed"
                else StepResult()
            )
            for step in plan.steps
        }
        run.status, run.error, run.lease_until = "approved", None, None
        await self.store.save(run)
        record_usage("research.plan.approved", run.id, run.status)
        return run

    async def advance(self, run: Run, token: str, *, on_update: RunCallback | None = None) -> Run:
        if run.status != "approved":
            raise Conflict("Approve the plan before execution, or refresh the running step.")
        run.check_workplace()
        ready = [
            step
            for step in run.plan.steps
            if run.results[step.id].status != "completed"
            and all(run.results[d].status == "completed" for d in step.depends_on)
        ][:3]
        if not ready:
            raise Conflict("Step dependencies have not completed.")
        run.status = "running"
        for step in ready:
            run.results[step.id] = StepResult(status="running")
        run.lease_until = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
        lock = asyncio.Lock()
        last_text_save = 0.0

        async def save() -> None:
            write = asyncio.create_task(self.store.save(run))
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError:
                await write
                raise
            if on_update:
                await on_update(run.model_copy(deep=True))

        await save()

        async def perform(step: PlanStep) -> None:
            nonlocal last_text_save
            result = run.results[step.id]
            record_usage("research.step.started", run.id, run.status, step_id=step.id, step_kind=step.kind)

            async def record(item: Activity) -> None:
                await self.save_activity_payloads(run.owner, run.id, item)
                async with lock:
                    update_activity(result.activity, item)
                    await save()

            async def text_delta(delta: str) -> None:
                nonlocal last_text_save
                async with lock:
                    result.text += delta
                    if time.monotonic() - last_text_save >= 0.5:
                        await save()
                        last_text_save = time.monotonic()

            payload = {
                "operation": "report" if step.kind == "report" else "research",
                "run_id": run.id,
                "request": run.request.model_dump(),
                "step": step.model_dump(),
                "artifacts": {d: run.results[d].text for d in step.depends_on},
            }
            try:
                text = await self.gateway.respond(
                    STEP_ROLES[step.kind],
                    payload,
                    token,
                    on_activity=record,
                    on_text=text_delta,
                )
                async with lock:
                    result.status, result.text = "completed", text
                    await save()
            except ResearchError as error:
                async with lock:
                    result.status, result.error = "failed", str(error)
                    await save()
            except Conflict:
                raise
            except Exception:
                logger.exception("Unexpected research execution failure for run %s, step %s", run.id, step.id)
                async with lock:
                    result.status = "failed"
                    result.error = "Execution failed unexpectedly. Check server logs and retry."
                    await save()
            record_usage(
                f"research.step.{result.status}",
                run.id,
                run.status,
                step_id=step.id,
                step_kind=step.kind,
            )

        try:
            async with asyncio.TaskGroup() as group:
                for step in ready:
                    group.create_task(perform(step))
        except asyncio.CancelledError:
            run.status = "failed"
            run.error = "Execution was interrupted. Reapprove to resume completed work."
            for step in ready:
                if run.results[step.id].status == "running":
                    run.results[step.id].status = "failed"
                    run.results[step.id].error = run.error
                    record_usage(
                        "research.step.failed",
                        run.id,
                        run.status,
                        step_id=step.id,
                        step_kind=step.kind,
                    )
            run.lease_until = None
            await save()
            raise
        failed = [run.results[step.id].error for step in ready if run.results[step.id].status == "failed"]
        run.status = (
            "failed"
            if failed
            else "completed"
            if all(result.status == "completed" for result in run.results.values())
            else "approved"
        )
        run.error = "; ".join(error for error in failed if error) or None
        run.lease_until = None
        await save()
        if run.status == "completed":
            record_usage("research.run.completed", run.id, run.status)
        return run
