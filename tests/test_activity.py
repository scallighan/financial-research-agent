import json
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from azure.cosmos import exceptions
from pydantic import ValidationError

from financial_research.config import Settings
from financial_research.models import Activity, Plan, ResearchRequest, Run, WorkIQAuthorization
from financial_research.research import DemoGateway, FoundryGateway, ResearchError, ResearchService
from financial_research.responses import HostedResponse
from financial_research.store import CosmosStore, SQLiteStore


def event(kind, **values):
    return f"data: {json.dumps({'type': kind, **values})}\n\n".encode()


def completed():
    return event(
        "response.completed",
        response={
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "Verified source https://www.sec.gov/"}],
                }
            ],
        },
    )


@pytest.mark.parametrize("role", ["knowledge", "forecaster"])
@pytest.mark.parametrize("consent_required", [False, True])
async def test_workiq_probe_returns_ephemeral_consent_and_sends_only_fixed_operation(role, consent_required):
    link = "https://logic-apis-westus.consent.azure-apim.net/login?data=opaque-test-challenge"

    def respond(request):
        body = json.loads(request.content)
        assert body["store"] is True
        assert json.loads(body["input"]) == {"operation": "workiq_authorization"}
        assert request.headers["Authorization"] == "Bearer delegated-user"
        assert f"/agents/financial-{role}/" in request.url.path
        output = (
            {"type": "oauth_consent_request", "consent_link": link}
            if consent_required
            else {
                "type": "message",
                "content": [{"type": "output_text", "text": '{"status":"ready"}'}],
            }
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=event(
                "response.output_item.added",
                item=output,
            )
            + event(
                "response.incomplete" if consent_required else "response.completed",
                response={"status": "incomplete" if consent_required else "completed", "output": [output]},
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        gateway = FoundryGateway(Settings(demo_mode=True, foundry_project_endpoint="https://foundry"), client)
        result = await gateway.authorize_workiq(role, "delegated-user")
    assert result.role == role
    assert result.status == ("consent_required" if consent_required else "ready")
    assert result.consent_link == (link if consent_required else None)


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example/login?data=secret",
        "http://logic-apis-westus.consent.azure-apim.net/login?data=secret",
        "https://logic-apis-westus.consent.azure-apim.net.evil.example/login?data=secret",
        "https://user@logic-apis-westus.consent.azure-apim.net/login?data=secret",
        "https://logic-apis-westus.consent.azure-apim.net:8443/login?data=secret",
        "https://logic-apis-westus.consent.azure-apim.net/other?data=secret",
        "https://logic-apis-westus.consent.azure-apim.net/login?data=secret#fragment",
        "https://logic-apis-westus.consent.azure-apim.net/login?data=with\nnewline",
        "https://logic-apis-westus.consent.azure-apim.net/login",
    ],
)
def test_workiq_consent_rejects_unexpected_or_unsafe_destinations(link):
    with pytest.raises(ValidationError):
        WorkIQAuthorization(role="knowledge", status="consent_required", consent_link=link)


async def test_real_stream_saves_live_text_and_redacted_call_input_output(tmp_path):
    store = SQLiteStore(str(tmp_path / "activity.db"))
    service = ResearchService(store, DemoGateway())
    run = await service.create("owner", ResearchRequest(objective="Research GME earnings and risks"), "")
    run.plan.steps[1].depends_on = ["public"]
    await service.approve(run, run.revision, run.plan)
    observed_running = []

    class Events(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield event("response.created", response={"id": "response-test"})
            call = {
                "type": "function_call",
                "call_id": "call-test",
                "name": "webiq___web",
                "arguments": '{"query":"GME earnings","Authorization":"Bearer input-secret"}',
            }
            yield event("response.output_item.added", item=call)
            saved = await store.get("owner", run.id)
            assert saved is not None
            activity = saved.results["public"].activity
            assert [item.kind for item in activity] == ["agent", "tool"]
            assert activity[1].status == "running"
            assert activity[1].parent_id == activity[0].id
            observed_running.append(True)
            yield event("response.output_item.done", item=call)
            yield event(
                "response.output_item.done",
                item={
                    "type": "function_call_output",
                    "call_id": "call-test",
                    "output": '{"results":["source-result"],"access_token":"output-secret"}',
                },
            )
            saved = await store.get("owner", run.id)
            assert saved is not None
            tool = saved.results["public"].activity[1]
            assert tool.output_ref is not None
            full = await store.get_payload("owner", run.id, tool.id, tool.output_ref)
            assert full is not None
            assert json.loads(full)["access_token"] == "[REDACTED]"
            yield event("response.output_text.delta", delta="Verified source ")
            saved = await store.get("owner", run.id)
            assert saved is not None
            assert saved.results["public"].status == "running"
            assert saved.results["public"].text == "Verified source "
            yield completed()

    def respond(request):
        assert json.loads(request.content)["stream"] is True
        assert request.headers["Authorization"] == "Bearer delegated-token"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Events())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        service.gateway = FoundryGateway(
            Settings(demo_mode=True, foundry_project_endpoint="https://foundry"), client
        )
        await service.advance(run, "delegated-token")
    assert observed_running == [True]
    activity = run.results["public"].activity
    assert len(activity) == 2
    assert activity[0].name == "financial-company"
    assert activity[0].status == "completed"
    assert activity[1].name == "webiq___web"
    assert activity[1].status == "returned"
    assert activity[1].duration_ms is not None
    assert activity[0].response_id == "response-test"
    tool_activity = activity[1]
    assert tool_activity.input is not None and tool_activity.output is not None
    assert json.loads(tool_activity.input)["query"] == "GME earnings"
    assert json.loads(tool_activity.output)["results"] == ["source-result"]
    assert "secret" not in json.dumps([item.model_dump() for item in activity])
    assert activity[0].output == "Verified source https://www.sec.gov/"
    await service.approve(run, run.revision, run.plan)
    assert run.results["public"].activity == activity
    assert await store.get("different-owner", run.id) is None


@pytest.mark.parametrize("ending", ["truncated", "invalid_json", "unknown_result", "consent"])
async def test_failed_or_invalid_streams_remain_visible_and_close_running_activity(ending):
    content = event("response.created", response={"id": "test"})
    content += event(
        "response.output_item.added",
        item={
            "type": "function_call",
            "call_id": "one",
            "name": "webiq___browse",
        },
    )
    if ending == "invalid_json":
        content += b"data: not-json\n\n"
    elif ending == "unknown_result":
        content += event(
            "response.output_item.done",
            item={
                "type": "function_call_output",
                "call_id": "unknown",
                "output": "result",
            },
        )
    elif ending == "consent":
        content += event("response.output_item.done", item={"type": "oauth_consent_request"})
    activity = {}

    async def record(item):
        activity[item.id] = item.model_copy()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, headers={"content-type": "text/event-stream"}, content=content
            )
        )
    ) as client:
        gateway = FoundryGateway(Settings(demo_mode=True, foundry_project_endpoint="https://foundry"), client)
        with pytest.raises(ResearchError):
            await gateway.respond("company", {"operation": "research"}, "token", on_activity=record)
    assert [item.status for item in activity.values()] == ["failed", "interrupted"]


async def test_private_knowledge_can_feed_forecaster_but_never_public_followup(tmp_path):
    service = ResearchService(SQLiteStore(str(tmp_path / "runs.db")), DemoGateway())
    run = await service.create(
        "owner",
        ResearchRequest(objective="Research GME using authorized internal context", include_workplace=True),
        "",
    )
    body = run.plan.model_dump()
    body["steps"].insert(
        -1,
        {
            "id": "leak",
            "title": "Invalid public follow-up",
            "kind": "company",
            "instruction": "Must not receive private scenarios",
            "depends_on": ["forecast"],
        },
    )
    body["steps"][-1]["depends_on"].append("leak")
    with pytest.raises(ValidationError, match="Public research"):
        Plan.model_validate(body)


def test_direct_sharepoint_forecast_is_private_even_without_knowledge_dependency():
    plan = Plan.model_validate(
        {
            "title": "Forecast followed by an invalid public lookup",
            "steps": [
                {
                    "id": "forecast",
                    "title": "Scenarios",
                    "kind": "forecast",
                    "instruction": "Build scenarios",
                },
                {
                    "id": "leak",
                    "title": "Public lookup",
                    "kind": "company",
                    "instruction": "Research",
                    "depends_on": ["forecast"],
                },
                {
                    "id": "report",
                    "title": "Report",
                    "kind": "report",
                    "instruction": "Synthesize",
                    "depends_on": ["forecast", "leak"],
                },
            ],
        }
    )
    run = Run(
        owner="owner",
        plan=plan,
        request=ResearchRequest(
            objective="Compare equity scenarios",
            include_workplace=False,
        ),
    )
    run.check_workplace()
    run.request.include_workplace = True
    with pytest.raises(ValueError, match="Public research"):
        run.check_workplace()


def test_xray_redacts_full_payloads_and_bounds_only_previews():
    agent = Activity(kind="agent", name="financial-company", role="company")
    observer = HostedResponse(agent, None)
    observer.capture(
        agent,
        "input",
        {
            "request": {"objective": "Keep the user's objective visible"},
            "nested": '{"headers":{"Authorization":"Bearer secret"},"api_key":"secret"}',
            "url": "https://example.com/callback?code=secret&state=secret&document=visible",
        },
    )
    assert agent.input is not None
    assert "secret" not in agent.input
    assert "objective visible" in agent.input
    assert "document=visible" in agent.input
    assert "secret" not in agent.payloads["input"]
    assert "payloads" not in agent.model_dump()
    for index in range(20):
        call = Activity(kind="tool", name=f"tool-{index}", role="company")
        full = {"result": "x" * 50_000 + "complete ending", "access_token": "private-token"}
        observer.capture(call, "output", full)
        assert call.output is not None
        assert len(call.output.encode()) <= 2000
        assert call.output_ref
        assert json.loads(call.payloads["output"]) == {**full, "access_token": "[REDACTED]"}
        assert "complete ending" not in call.model_dump_json()
    assert observer.preview_bytes <= 32_000


async def test_full_payloads_survive_reload_without_entering_run_updates(tmp_path):
    class LargeGateway(DemoGateway):
        async def respond(self, role, payload, token, *, on_activity=None, on_text=None):
            if payload["operation"] == "plan":
                return await super().respond(role, payload, token, on_activity=on_activity)
            activity = Activity(kind="agent", name="large-test-agent", role=role)
            observer = HostedResponse(activity, on_activity)
            for index in range(6):
                tool = Activity(kind="tool", name=f"tool-{index}", role=role)
                observer.capture(tool, "output", {"text": "é" * 70_000 + f"ending-{index}"})
                await observer.emit(tool)
            observer.capture(activity, "output", "Final research result")
            await observer.emit(activity)
            return "Final research result"

    store = SQLiteStore(str(tmp_path / "payloads.db"))
    service = ResearchService(store, LargeGateway())
    run = await service.create("owner", ResearchRequest(objective="Research GME earnings and risks"), "")
    await service.approve(run, run.revision, run.plan)
    frames = []

    async def observe(updated):
        frames.append(updated.model_dump_json())

    await service.advance(run, "", on_update=observe)
    assert all("ending-" not in frame for frame in frames)
    assert all(len(frame.encode()) < 50_000 for frame in frames)
    loaded = await store.get("owner", run.id)
    assert loaded is not None
    assert loaded.results["public"].text == "Final research result"
    for index, call in enumerate(loaded.results["public"].activity[:-1]):
        assert call.output_ref
        full = await store.get_payload("owner", run.id, call.id, call.output_ref)
        assert full is not None
        assert json.loads(full)["text"] == "é" * 70_000 + f"ending-{index}"
        assert await store.get_payload("other-owner", run.id, call.id, call.output_ref) is None


async def test_cosmos_payload_chunks_round_trip_without_entering_history_queries():
    documents = {}

    async def write(body, **kwargs):
        assert kwargs["initial_headers"] == {"x-ms-indexing-directive": "Exclude"}
        assert len(json.dumps(body).encode()) < 2_000_000
        documents[(body["owner"], body["id"])] = body

    async def read(item, partition_key):
        try:
            return documents[(partition_key, item)]
        except KeyError:
            raise exceptions.CosmosResourceNotFoundError(status_code=404) from None

    container = MagicMock()
    container.upsert_item = AsyncMock(side_effect=write)
    container.read_item = AsyncMock(side_effect=read)
    client = MagicMock()
    client.get_database_client.return_value.get_container_client.return_value = container
    store = CosmosStore(client, "research", "runs")
    text = '"\\\né' * 70_000 + "complete ending"
    await store.save_payload("owner", "run", "call", "ref", text)
    assert len(documents) > 1
    assert await store.get("owner", "xray-run-call-ref-0") is None
    assert await store.get_payload("owner", "run", "call", "ref") == text
    assert await store.get_payload("other-owner", "run", "call", "ref") is None
    assert await store.get_payload("owner", "different-run", "call", "ref") is None
    del documents[("owner", "xray-run-call-ref-1")]
    assert await store.get_payload("owner", "run", "call", "ref") is None
