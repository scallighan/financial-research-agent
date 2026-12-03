import asyncio
import json
import logging
import sqlite3
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from financial_research.api import create_app
from financial_research.config import Settings
from financial_research.models import Plan, ResearchRequest, WorkIQAuthorization
from financial_research.research import (
    DemoGateway,
    FoundryGateway,
    ResearchError,
    ResearchService,
)
from financial_research.responses import WorkIQConsentRequired
from financial_research.store import Conflict, SQLiteStore


@pytest.fixture
def service(tmp_path):
    return ResearchService(SQLiteStore(str(tmp_path / "runs.db")), DemoGateway())


async def new_run(service, workplace=False):
    return await service.create(
        "owner",
        ResearchRequest(objective="Research earnings and risks", include_workplace=workplace),
        "",
    )


def test_workiq_authorization_requires_opt_in_and_does_not_create_research(tmp_path):
    with TestClient(create_app(Settings(demo_mode=True, sqlite_path=str(tmp_path / "auth.db")))) as client:
        assert client.post("/api/workiq/authorization", json={"include_workplace": False}).status_code == 422
        response = client.post("/api/workiq/authorization", json={"include_workplace": True})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == [
            {"role": "knowledge", "status": "ready", "consent_link": None},
            {"role": "forecaster", "status": "ready", "consent_link": None},
        ]
        assert client.get("/api/runs").json() == []


def test_workiq_authorization_requires_sign_in_outside_demo():
    settings = Settings(demo_mode=True).model_copy(update={"demo_mode": False})
    client = TestClient(create_app(settings))
    response = client.post("/api/workiq/authorization", json={"include_workplace": True})
    assert response.status_code == 401


def test_xray_payload_endpoint_is_lazy_owner_scoped_and_handles_legacy_history(tmp_path):
    app = create_app(Settings(demo_mode=True, sqlite_path=str(tmp_path / "xray.db")))
    with TestClient(app) as client:
        run = client.post("/api/runs", json={"objective": "Research GME earnings and risks"}).json()
        call = run["planning_activity"][0]
        url = f"/api/runs/{run['id']}/activities/{call['id']}/payload"
        assert "payloads" not in call
        assert call["input_ref"] and call["output_ref"]
        response = client.get(url)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert json.loads(response.json()["input"])["operation"] == "plan"
        assert json.loads(response.json()["output"])["title"] == run["plan"]["title"]
        assert client.get(url.replace(call["id"], "unknown-call")).status_code == 404
        assert client.get(url.replace(run["id"], "unknown-run")).status_code == 404
        with sqlite3.connect(app.state.service.store.path) as db:
            db.execute("DELETE FROM xray_payloads WHERE reference=?", (call["output_ref"],))
        missing = client.get(url)
        assert missing.status_code == 502
        assert "unavailable" in missing.json()["detail"]

        async def make_legacy():
            saved = await app.state.service.store.get("demo", run["id"])
            saved.planning_activity[0].input_ref = None
            saved.planning_activity[0].output_ref = None
            await app.state.service.store.save(saved)

        assert client.portal is not None
        client.portal.call(make_legacy)
        legacy = client.get(url)
        assert legacy.status_code == 200
        assert legacy.json()["input"] == call["input"]
        with sqlite3.connect(app.state.service.store.path) as db:
            db.execute("UPDATE runs SET owner='someone-else' WHERE id=?", (run["id"],))
        assert client.get(url).status_code == 404


def test_xray_payload_endpoint_requires_sign_in():
    settings = Settings(demo_mode=True).model_copy(update={"demo_mode": False})
    client = TestClient(create_app(settings))
    assert client.get("/api/runs/run/activities/call/payload").status_code == 401


async def test_requires_approval_and_persists_results(service):
    run = await new_run(service)
    with pytest.raises(Conflict, match="Approve"):
        await service.advance(run, "")
    await service.approve(run, run.revision, run.plan)
    await service.advance(run, "")
    loaded = await service.store.get("owner", run.id)
    assert loaded is not None
    assert loaded.results["public"].status == "completed"
    while loaded.status == "approved":
        await service.advance(loaded, "")
    assert loaded.status == "completed"
    assert "DEMO" in loaded.results["report"].text
    assert await service.store.get("another-owner", run.id) is None
    assert await service.store.list("another-owner") == []


async def test_approval_is_revision_checked_and_edits_invalidate_results(service):
    run = await new_run(service)
    with pytest.raises(Conflict):
        await service.approve(run, run.revision - 1, run.plan)
    await service.approve(run, run.revision, run.plan)
    await service.advance(run, "")
    edited = run.plan.model_copy(deep=True)
    edited.steps[0].instruction = "Use the latest annual filing."
    await service.approve(run, run.revision, edited)
    assert all(result.status == "pending" for result in run.results.values())


async def test_parallel_claim_is_rejected(service):
    run = await new_run(service)
    await service.approve(run, run.revision, run.plan)
    other = await service.store.get("owner", run.id)
    assert other is not None
    results = await asyncio.gather(
        service.advance(run, ""),
        service.advance(other, ""),
        return_exceptions=True,
    )
    assert sum(isinstance(result, Conflict) for result in results) == 1


async def test_ready_steps_run_concurrently_with_a_three_step_limit_and_dependency_barrier(service):
    run = await new_run(service, workplace=True)
    plan = run.plan.model_dump()
    extra = {"id": "extra", "title": "Extra evidence", "kind": "company", "instruction": "Research"}
    plan["steps"].insert(3, extra)
    plan["steps"][-2]["depends_on"].append("extra")
    plan["steps"][-1]["depends_on"].append("extra")
    await service.approve(run, run.revision, Plan.model_validate(plan))
    started = set()
    all_started = asyncio.Event()
    release = asyncio.Event()

    class ParallelGateway:
        async def respond(self, role, payload, token, *, on_activity=None, on_text=None):
            step = payload["step"]
            started.add(step["id"])
            assert set(payload["artifacts"]) == set(step["depends_on"])
            if len(started) == 3:
                all_started.set()
            await release.wait()
            return f"Evidence for {step['id']}"

    service.gateway = ParallelGateway()
    task = asyncio.create_task(service.advance(run, ""))
    await asyncio.wait_for(all_started.wait(), timeout=2)
    assert started == {"public", "fundamentals", "workplace"}
    saved = await service.store.get("owner", run.id)
    assert saved is not None
    assert saved.results["extra"].status == saved.results["forecast"].status == "pending"
    assert sum(result.status == "running" for result in saved.results.values()) == 3
    release.set()
    await task
    assert run.status == "approved"
    await service.advance(run, "")
    assert run.results["extra"].status == "completed"
    assert run.results["forecast"].status == "pending"
    await service.advance(run, "")
    assert run.results["forecast"].status == "completed"
    assert run.results["report"].status == "pending"
    await service.advance(run, "")
    assert run.status == "completed"


async def test_parallel_failure_preserves_successful_sibling_for_retry(service):
    run = await new_run(service)
    await service.approve(run, run.revision, run.plan)

    class PartlyFailedGateway:
        async def respond(self, role, payload, token, *, on_activity=None, on_text=None):
            if role == "company":
                raise ResearchError("Web IQ unavailable.")
            await asyncio.sleep(0.01)
            return "Completed sibling evidence"

    service.gateway = PartlyFailedGateway()
    await service.advance(run, "")
    assert run.status == "failed"
    assert run.results["fundamentals"].status == "completed"
    assert run.results["public"].status == "failed"
    await service.approve(run, run.revision, run.plan)
    assert run.results["fundamentals"].text == "Completed sibling evidence"
    assert run.results["public"].status == "pending"


async def test_unauthorized_workplace_and_private_public_dependency_rejected(service):
    run = await new_run(service)
    private = (await new_run(service, workplace=True)).plan
    with pytest.raises(ValueError, match="not authorized"):
        await service.approve(run, run.revision, private)
    body = private.model_dump()
    body["steps"].insert(
        -1,
        {
            "id": "leak",
            "title": "Invalid public follow-up",
            "kind": "company",
            "instruction": "Must not receive internal context",
            "depends_on": ["workplace"],
        },
    )
    body["steps"][-1]["depends_on"].append("leak")
    with pytest.raises(ValidationError, match="Public research"):
        Plan.model_validate(body)


async def test_cycle_and_missing_report_dependencies_are_rejected(service):
    plan = (await new_run(service)).plan.model_dump()
    plan["steps"][0]["depends_on"] = ["report"]
    with pytest.raises(ValidationError, match="dependency order"):
        Plan.model_validate(plan)
    plan["steps"][0]["depends_on"] = []
    plan["steps"][-1]["depends_on"] = []
    with pytest.raises(ValidationError, match="every research step"):
        Plan.model_validate(plan)


async def test_failure_is_visible_retry_preserves_completed_work(service):
    run = await new_run(service)
    await service.approve(run, run.revision, run.plan)
    await service.advance(run, "")

    class FailedGateway:
        async def respond(self, role, payload, token, *, on_activity=None, on_text=None):
            raise ResearchError("Tool consent required.")

    service.gateway = FailedGateway()
    await service.advance(run, "")
    assert run.status == "failed"
    assert run.error == "Tool consent required."
    await service.approve(run, run.revision, run.plan)
    assert run.results["public"].status == "completed"
    assert run.results["fundamentals"].status == "completed"
    assert run.results["forecast"].status == "pending"


async def test_workiq_consent_keeps_signed_links_out_of_saved_history_and_preserves_siblings(service):
    run = await new_run(service, workplace=True)
    await service.approve(run, run.revision, run.plan)
    demo = DemoGateway()

    class ConsentGateway:
        async def respond(self, role, payload, token, *, on_activity=None, on_text=None):
            if role == "knowledge":
                raise WorkIQConsentRequired(
                    WorkIQAuthorization(
                        role=role,
                        status="consent_required",
                        consent_link="https://logic-apis-westus.consent.azure-apim.net/login?data=private-challenge",
                    )
                )
            return await demo.respond(role, payload, token, on_activity=on_activity, on_text=on_text)

    service.gateway = ConsentGateway()
    await service.advance(run, "")
    assert run.status == "failed"
    assert "Connect Work IQ" in (run.error or "")
    saved = await service.store.get("owner", run.id)
    assert saved is not None
    assert "private-challenge" not in saved.model_dump_json()
    assert saved.results["public"].status == saved.results["fundamentals"].status == "completed"
    service.gateway = demo
    await service.approve(run, run.revision, run.plan)
    assert run.results["public"].status == run.results["fundamentals"].status == "completed"
    assert run.results["workplace"].status == "pending"


async def test_expired_execution_can_be_reapproved(service):
    run = await new_run(service)
    run.status = "running"
    run.lease_until = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    await service.store.save(run)
    with pytest.raises(Conflict, match="still running"):
        await service.approve(run, run.revision, run.plan)
    run.lease_until = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    await service.store.save(run)
    await service.approve(run, run.revision, run.plan)
    assert run.status == "approved"


async def test_cancelled_execution_is_persisted_as_retryable_failure(service):
    started = asyncio.Event()

    class BlockingGateway:
        async def respond(self, role, payload, token, *, on_activity=None, on_text=None):
            started.set()
            await asyncio.Event().wait()
            return ""

    run = await new_run(service)
    await service.approve(run, run.revision, run.plan)
    service.gateway = BlockingGateway()
    task = asyncio.create_task(service.advance(run, ""))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    persisted = await service.store.get("owner", run.id)
    assert persisted is not None
    assert persisted.status == "failed"
    assert persisted.results["public"].status == "failed"
    assert persisted.lease_until is None


async def test_routing_keeps_internal_artifacts_out_of_public_calls(service):
    calls = []

    class RecordingGateway(DemoGateway):
        async def respond(self, role, payload, token, *, on_activity=None, on_text=None):
            calls.append((role, payload))
            return await super().respond(role, payload, token, on_activity=on_activity, on_text=on_text)

    service.gateway = RecordingGateway()
    run = await new_run(service, workplace=True)
    await service.approve(run, run.revision, run.plan)
    while run.status == "approved":
        await service.advance(run, "")
    assert [role for role, _ in calls] == [
        "planner",
        "company",
        "fundamental",
        "knowledge",
        "forecaster",
        "report",
    ]
    assert calls[1][1]["artifacts"] == {}
    assert set(calls[2][1]["artifacts"]) == set()
    assert set(calls[4][1]["artifacts"]) == {"public", "fundamentals", "workplace"}
    assert set(calls[-1][1]["artifacts"]) == {"public", "fundamentals", "workplace", "forecast"}


@pytest.mark.parametrize(
    "body",
    [
        {"status": "incomplete", "output": []},
        {"status": "completed", "output": [{"type": "oauth_consent_request"}]},
        {"status": "completed", "output": []},
    ],
)
async def test_gateway_rejects_non_answers(body):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)),
    ) as client:
        gateway = FoundryGateway(Settings(demo_mode=True, foundry_project_endpoint="https://foundry"), client)
        with pytest.raises(ResearchError):
            await gateway.respond("company", {"operation": "research"}, "test")


async def test_gateway_uses_role_endpoint_and_delegated_token_without_losing_source_links():
    artifact = "Reported revenue ([company release](https://example.com/earnings)), as of 2026-11-30."

    def respond(request):
        assert request.url.path == (
            "/api/projects/research/agents/financial-knowledge/endpoint/protocols/openai/responses"
        )
        assert request.headers["Authorization"] == "Bearer delegated-test-token"
        assert json.loads(request.content)["max_output_tokens"] == 8192
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": artifact}]}],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        gateway = FoundryGateway(
            Settings(demo_mode=True, foundry_project_endpoint="https://foundry/api/projects/research"),
            client,
        )
        assert (
            await gateway.respond("knowledge", {"operation": "research"}, "delegated-test-token") == artifact
        )


def test_demo_api_full_approval_flow(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="financial_research.usage")
    settings = Settings(demo_mode=True, sqlite_path=str(tmp_path / "api.db"), static_dir="missing")
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/runs",
            json={
                "objective": "Compare public earnings and internal context",
                "include_workplace": True,
            },
        )
        assert response.status_code == 201, response.text
        run = response.json()
        url = f"/api/runs/{run['id']}"
        assert client.get(f"{url}/report.pdf").status_code == 409
        assert client.post(f"{url}/advance").status_code == 409
        assert (
            client.put(
                f"{url}/approval",
                json={
                    "revision": run["revision"],
                    "plan": run["plan"],
                },
            ).status_code
            == 200
        )
        run = client.get(url).json()
        while run["status"] == "approved":
            response = client.post(f"{url}/advance")
            assert response.status_code == 200, response.text
            run = response.json()
        assert response.json()["status"] == "completed"
        assert client.get(f"{url}/report").text.startswith("# DEMO")
        pdf = client.get(f"{url}/report.pdf")
        assert pdf.status_code == 200
        assert pdf.headers["content-type"] == "application/pdf"
        assert pdf.headers["cache-control"] == "no-store"
        assert pdf.headers["content-disposition"] == f'attachment; filename="research-{run["id"]}.pdf"'
        assert pdf.content.startswith(b"%PDF-")
        assert client.get("/api/runs/not-found/report.pdf").status_code == 404
        assert client.get(url).headers["cache-control"] == "no-store"
        assert len(client.get("/api/runs").json()) == 1
        assert client.get("/api/runs/not-found").status_code == 404
    usage = [record for record in caplog.records if record.name == "financial_research.usage"]
    messages = [record.getMessage() for record in usage]
    assert messages[:2] == ["research.plan.created", "research.plan.approved"]
    assert messages.count("research.step.started") == len(run["plan"]["steps"])
    assert messages.count("research.step.completed") == len(run["plan"]["steps"])
    assert messages[-1] == "research.run.completed"
    assert all(record.__dict__["research.run.id"] == run["id"] for record in usage)
    assert all("Compare public earnings" not in str(record.__dict__) for record in usage)
    with TestClient(create_app(settings)) as client:
        assert client.get(url).json()["status"] == "completed"


def test_streaming_api_reports_progress_completion_and_approval_errors(tmp_path):
    settings = Settings(demo_mode=True, sqlite_path=str(tmp_path / "stream.db"), static_dir="missing")
    with TestClient(create_app(settings)) as client:
        run = client.post("/api/runs", json={"objective": "Research GME earnings and risks"}).json()
        url = f"/api/runs/{run['id']}"
        headers = {"Accept": "application/x-ndjson"}
        denied = client.post(f"{url}/advance", headers=headers)
        assert json.loads(denied.text)["type"] == "error"
        assert "Approve" in json.loads(denied.text)["detail"]
        client.put(f"{url}/approval", json={"revision": run["revision"], "plan": run["plan"]})
        response = client.post(f"{url}/advance", headers=headers)
        assert response.headers["content-type"].startswith("application/x-ndjson")
        assert response.headers["cache-control"] == "no-store"
        frames = [json.loads(line) for line in response.text.splitlines()]
        assert frames[-1]["type"] == "complete"
        assert frames[-1]["run"]["status"] == "approved"
        progress = [frame["run"] for frame in frames if frame["type"] == "run"]
        assert any(
            result["status"] == "running" and result["text"]
            for item in progress
            for result in item["results"].values()
        )
        assert client.get(url).json() == frames[-1]["run"]
        assert client.post("/api/runs/missing/advance", headers=headers).status_code == 404
