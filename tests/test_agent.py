import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx2 as httpx
import pytest
from agent_framework.exceptions import ToolExecutionException
from agent_framework.openai import OpenAIChatOptions
from azure.core.credentials import AccessToken
from azure.core.credentials_async import AsyncTokenCredential
from openai import AsyncOpenAI

from financial_research import agent as agent_module
from financial_research.agent import create_agent, sharepoint_site_url
from financial_research.gateway import GATEWAY_SCOPE


@pytest.mark.parametrize("role", ["planner", "forecaster", "report"])
async def test_real_sdk_tool_free_agent_lifecycle(monkeypatch, role):
    monkeypatch.setenv("RESEARCH_AGENT_ROLE", role)
    monkeypatch.setenv(
        "AI_GATEWAY_MODEL_ENDPOINT", "https://example.ai.gateway.azure.com/default/models/openai/v1"
    )
    monkeypatch.setenv("AI_GATEWAY_MODEL", "financial-research")
    agent = await create_agent()
    async with agent:
        assert agent.name == f"financial-{role}"
        assert not agent.default_options.get("tools")


async def test_invalid_role_fails_before_connecting(monkeypatch):
    monkeypatch.setenv("RESEARCH_AGENT_ROLE", "unrestricted")
    with pytest.raises(KeyError):
        await create_agent()


@pytest.mark.parametrize(
    "role,source,alias",
    [
        ("company", "WEBIQ", "webiq"),
        ("fundamental", "WEBIQ", "webiq"),
        ("knowledge", "WORKIQ", "workiq"),
    ],
)
async def test_unverified_tool_routes_fail_before_discovery_and_release_resources(
    monkeypatch, role, source, alias
):
    monkeypatch.setenv("RESEARCH_AGENT_ROLE", role)
    monkeypatch.setenv(
        "AI_GATEWAY_MODEL_ENDPOINT", "https://research.ai.gateway.azure.com/default/models/openai/v1"
    )
    monkeypatch.setenv("AI_GATEWAY_MODEL", "research-alias")
    toolbox = f"https://foundry/api/projects/research/toolboxes/{alias}/mcp?api-version=v1"
    mcp = f"https://research.ai.gateway.azure.com/default/toolservers/{alias}/mcp"
    monkeypatch.setenv(f"{source}_TOOLBOX_ENDPOINT", toolbox)
    monkeypatch.setenv(f"AI_GATEWAY_{source}_MCP_ENDPOINT", mcp)
    credential = AsyncMock(spec=AsyncTokenCredential)
    monkeypatch.setattr(agent_module, "AzureCliCredential", lambda: credential)
    verify = AsyncMock(side_effect=RuntimeError("The connection target bypasses the gateway."))
    discover = Mock()
    monkeypatch.setattr(agent_module, "verified_toolbox_endpoint", verify)
    monkeypatch.setattr(agent_module, "FoundryToolbox", discover)
    with pytest.raises(RuntimeError, match="bypasses"):
        async with await create_agent():
            pytest.fail("An unverified route must not be used.")
    verify.assert_awaited_once_with(credential, toolbox, mcp, alias)
    discover.assert_not_called()
    credential.close.assert_awaited_once()


@pytest.mark.parametrize("role", ["knowledge", "forecaster"])
@pytest.mark.parametrize("consent_required", [False, True])
async def test_hosted_workiq_connection_probe_emits_native_consent_without_model_or_retrieval(
    monkeypatch,
    role,
    consent_required,
):
    import httpx as api_httpx
    from agent_framework_foundry_hosting import ResponsesHostServer

    endpoint = "https://foundry/api/projects/research/toolboxes/workiq/mcp"
    link = "https://logic-apis-westus.consent.azure-apim.net/login?data=opaque-test-challenge"
    monkeypatch.setenv("RESEARCH_AGENT_ROLE", role)
    monkeypatch.setenv("AI_GATEWAY_MODEL_ENDPOINT", "https://gateway/default/models/openai/v1")
    monkeypatch.setenv("AI_GATEWAY_MODEL", "research")
    monkeypatch.setenv("WORKIQ_TOOLBOX_ENDPOINT", endpoint)
    monkeypatch.setenv("AI_GATEWAY_WORKIQ_MCP_ENDPOINT", "https://gateway/default/toolservers/workiq/mcp")
    credential = AsyncMock(spec=AsyncTokenCredential)
    credential.get_token.return_value = AccessToken("access-token", int(time.time()) + 3600)
    monkeypatch.setattr(agent_module, "AzureCliCredential", lambda: credential)
    monkeypatch.setattr(agent_module, "verified_toolbox_endpoint", AsyncMock(return_value=endpoint))
    inference = Mock(side_effect=AssertionError("A connection probe must not call the model."))
    monkeypatch.setattr(agent_module.OpenAIChatClient, "get_response", inference)
    methods = []
    clients = []

    def respond(request):
        assert str(request.url) == endpoint
        body = json.loads(request.content)
        method = body["method"]
        methods.append(method)
        if method.startswith("notifications/"):
            return httpx.Response(202)
        if method == "initialize":
            result = {
                "protocolVersion": "2025-11-25",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "workiq", "version": "1"},
            }
        elif method == "tools/list":
            if consent_required:
                details = {
                    "errors": [
                        {
                            "name": "workiq",
                            "type": "mcp",
                            "error": {"code": "CONSENT_REQUIRED", "message": link},
                        }
                    ]
                }
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "error": {"code": -32006, "message": f"tools/list failed {json.dumps(details)}"},
                    },
                )
            result = {
                "tools": [
                    {
                        "name": "workiq___retrieve",
                        "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}},
                    }
                ]
            }
        elif method == "ping":
            result = {}
        else:
            pytest.fail(f"A connection probe must not retrieve content: {method}")
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    def http_client(**kwargs):
        client = httpx.AsyncClient(transport=httpx.MockTransport(respond), **kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(
        "agent_framework_foundry_hosting._toolbox.httpx",
        SimpleNamespace(**(vars(httpx) | {"AsyncClient": http_client})),
    )
    server = ResponsesHostServer(agent=create_agent, history_source="agent", configure_observability=None)
    try:
        async with api_httpx.AsyncClient(
            transport=api_httpx.ASGITransport(app=server),
            base_url="http://test",
        ) as client:
            response = await client.post(
                "/responses",
                json={
                    "input": json.dumps({"operation": "workiq_authorization"}),
                    "stream": True,
                    "store": True,
                },
            )
        assert response.status_code == 200
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: {")]
        assert not any(item["type"] == "response.failed" for item in events), response.text
        output = [item["item"] for item in events if item["type"] == "response.output_item.done"]
        if consent_required:
            assert output[0]["type"] == "oauth_consent_request"
            assert output[0]["consent_link"] == link
            assert events[-1]["type"] == "response.incomplete"
        else:
            assert output[0]["content"][0]["text"] == '{"status":"ready"}'
            assert events[-1]["type"] == "response.completed"
        assert methods.count("tools/list") == 1
        inference.assert_not_called()
        credential.close.assert_awaited_once()
    finally:
        for client in clients:
            await client.aclose()


@pytest.mark.parametrize("tool_rounds", [0, 1, 20])
async def test_model_inference_uses_gateway_responses_with_reasoning_and_tools(monkeypatch, tool_rounds):
    with_tools = tool_rounds > 0
    monkeypatch.setenv("RESEARCH_AGENT_ROLE", "planner")
    monkeypatch.setenv(
        "AI_GATEWAY_MODEL_ENDPOINT", "https://research.ai.gateway.azure.com/default/models/openai/v1"
    )
    monkeypatch.setenv("AI_GATEWAY_MODEL", "research-alias")
    credential = AsyncMock(spec=AsyncTokenCredential)
    credential.get_token.return_value = AccessToken("gateway-access-token", int(time.time()) + 3600)
    monkeypatch.setattr(agent_module, "AzureCliCredential", lambda: credential)

    requests = []
    invocations = []

    def read_evidence() -> str:
        """Read verified financial evidence."""
        invocations.append(True)
        return "Verified financial evidence"

    def respond(request):
        assert str(request.url) == "https://research.ai.gateway.azure.com/default/models/openai/v1/responses"
        assert request.headers["Authorization"] == "Bearer gateway-access-token"
        body = json.loads(request.content)
        assert body["model"] == "research-alias"
        assert body["store"] is False
        assert body["max_output_tokens"] == 8192
        assert body["reasoning"]["effort"] == "medium"
        requests.append(body)
        output = [
            {
                "type": "message",
                "id": "message-test",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "Gateway response", "annotations": []}],
            }
        ]
        if with_tools:
            assert body["tools"][0]["name"] == "read_evidence"
            if len(requests) <= tool_rounds and body.get("tool_choice") != "none":
                output = [
                    {
                        "type": "function_call",
                        "id": f"function-test-{len(requests)}",
                        "call_id": f"call-test-{len(requests)}",
                        "name": "read_evidence",
                        "arguments": "{}",
                        "status": "completed",
                    }
                ]
            else:
                assert any(
                    item.get("type") == "function_call_output"
                    and item["output"] == "Verified financial evidence"
                    for item in body["input"]
                )
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "response",
                "created_at": 0,
                "model": "research-alias",
                "status": "completed",
                "output": output,
            },
        )

    original_client = agent_module.OpenAIChatClient
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        clients: list[AsyncOpenAI] = []

        class TestClient(original_client):
            def __init__(self, **kwargs):
                sdk = AsyncOpenAI(base_url=kwargs["base_url"], api_key=kwargs["api_key"], http_client=http)
                clients.append(sdk)
                super().__init__(**kwargs, async_client=sdk)

        monkeypatch.setattr(agent_module, "OpenAIChatClient", TestClient)
        try:
            async with await create_agent() as agent:
                result = await agent.run(
                    "Return a short response.",
                    tools=[read_evidence] if with_tools else None,
                    options=OpenAIChatOptions(reasoning={"effort": "medium"}),
                )
                assert result.text == "Gateway response"
                assert invocations == [True] * min(tool_rounds, 6)
                if tool_rounds > 6:
                    assert requests[-1]["tool_choice"] == "none"
        finally:
            for sdk in clients:
                await sdk.close()
    credential.get_token.assert_awaited_once_with(GATEWAY_SCOPE)
    credential.close.assert_awaited_once()


@pytest.mark.parametrize("stalled", [False, True])
@pytest.mark.parametrize(
    "role,source,label,tool_name",
    [
        ("company", "WEBIQ", "webiq", "webiq___web"),
        ("fundamental", "WEBIQ", "webiq", "webiq___browse"),
        ("knowledge", "WORKIQ", "workiq", "workiq___get_schema"),
    ],
)
async def test_toolbox_legacy_calls_preserve_auth_context_and_allowlist(
    monkeypatch, role, source, label, tool_name, stalled
):
    monkeypatch.setenv("RESEARCH_AGENT_ROLE", role)
    monkeypatch.setenv(
        "AI_GATEWAY_MODEL_ENDPOINT", "https://research.ai.gateway.azure.com/default/models/openai/v1"
    )
    monkeypatch.setenv("AI_GATEWAY_MODEL", "research-alias")
    endpoint = f"https://foundry/api/projects/research/toolboxes/{label}/versions/1/mcp?api-version=v1"
    monkeypatch.setenv(f"{source}_TOOLBOX_ENDPOINT", endpoint)
    monkeypatch.setenv(
        f"AI_GATEWAY_{source}_MCP_ENDPOINT",
        f"https://research.ai.gateway.azure.com/default/toolservers/{label}/mcp",
    )
    credential = AsyncMock(spec=AsyncTokenCredential)
    credential.get_token.return_value = AccessToken("toolbox-access-token", int(time.time()) + 3600)
    monkeypatch.setattr(agent_module, "AzureCliCredential", lambda: credential)
    monkeypatch.setattr(agent_module, "verified_toolbox_endpoint", AsyncMock(return_value=endpoint))
    caller = Mock(call_id="call-test", user_id="user-test")
    caller.platform_headers.return_value = {"x-test-caller-context": "trusted-platform-context"}
    monkeypatch.setattr(agent_module, "get_request_context", lambda: caller)
    monkeypatch.setattr("agent_framework_foundry_hosting._toolbox.get_request_context", lambda: caller)
    requests = []
    tools = []
    clients = []

    async def respond(request):
        assert str(request.url) == endpoint
        assert request.headers["Authorization"] == "Bearer toolbox-access-token"
        assert request.headers["x-test-caller-context"] == "trusted-platform-context"
        body = json.loads(request.content)
        requests.append(body)
        assert "io.modelcontextprotocol/clientInfo" not in body.get("params", {}).get("_meta", {})
        method = body["method"]
        if method in ("notifications/initialized", "notifications/cancelled"):
            return httpx.Response(202)
        if method == "initialize":
            result = {
                "protocolVersion": "2025-11-25",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "legacy-foundry-hop", "version": "1"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {"name": name, "inputSchema": {"type": "object", "properties": {}}}
                    for name in [tool_name, "delete_records"]
                ]
            }
        elif method == "tools/call":
            assert body["params"]["name"] == tool_name
            if stalled:
                await asyncio.sleep(0.2)
            result = {"content": [{"type": "text", "text": "Verified source evidence"}]}
        elif method == "ping":
            result = {}
        else:
            pytest.fail(f"Unexpected MCP method: {method}")
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    def http_client(**kwargs):
        client = httpx.AsyncClient(transport=httpx.MockTransport(respond), **kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(
        "agent_framework_foundry_hosting._toolbox.httpx",
        SimpleNamespace(**(vars(httpx) | {"AsyncClient": http_client})),
    )
    original_tool = agent_module.MCPStreamableHTTPTool

    def tool(**kwargs):
        created = original_tool(**kwargs)
        tools.append(created)
        return created

    monkeypatch.setattr(agent_module, "MCPStreamableHTTPTool", tool)
    original_client = agent_module.Client

    def bounded_client(**kwargs):
        assert kwargs["read_timeout_seconds"] == 30
        if stalled:
            kwargs["read_timeout_seconds"] = 0.02
        return original_client(**kwargs)

    monkeypatch.setattr(agent_module, "Client", bounded_client)
    try:
        async with await create_agent():
            assert [function.name for function in tools[0].functions] == [tool_name]
            if stalled:
                with pytest.raises(ToolExecutionException, match="[Tt]imed out"):
                    await asyncio.wait_for(tools[0].functions[0].invoke(arguments={}), timeout=1)
            else:
                result = await tools[0].functions[0].invoke(arguments={})
                assert result[0].text == "Verified source evidence"
        assert requests[0]["method"] == "initialize"
        assert any(request["method"] == "tools/call" for request in requests)
        credential.close.assert_awaited_once()
    finally:
        for client in clients:
            await client.aclose()


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("include_workplace", [False, True])
async def test_forecaster_gates_discovery_and_binds_native_sharepoint_scope(
    monkeypatch, stream, include_workplace
):
    endpoint = "https://foundry/api/projects/research/toolboxes/workiq/versions/1/mcp?api-version=v1"
    monkeypatch.setenv("RESEARCH_AGENT_ROLE", "forecaster")
    monkeypatch.setenv("AI_GATEWAY_MODEL_ENDPOINT", "https://gateway/default/models/openai/v1")
    monkeypatch.setenv("AI_GATEWAY_MODEL", "research")
    monkeypatch.setenv("WORKIQ_TOOLBOX_ENDPOINT", endpoint)
    monkeypatch.setenv("AI_GATEWAY_WORKIQ_MCP_ENDPOINT", "https://gateway/default/toolservers/workiq/mcp")
    monkeypatch.setenv(
        "RESEARCH_SHAREPOINT_SITE_URL",
        "https://tenant.sharepoint.com/sites/FinancialResearch/Shared%20Documents/Forms/AllItems.aspx"
        if include_workplace
        else "",
    )
    credential = AsyncMock(spec=AsyncTokenCredential)
    credential.get_token.return_value = AccessToken("access-token", int(time.time()) + 3600)
    monkeypatch.setattr(agent_module, "AzureCliCredential", lambda: credential)
    verify = AsyncMock(return_value=endpoint)
    monkeypatch.setattr(agent_module, "verified_toolbox_endpoint", verify)
    calls = []
    model_requests = []

    def respond(request):
        body = json.loads(request.content)
        if request.url.path.endswith("/responses"):
            model_requests.append(body)
            output = {
                "type": "message",
                "id": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "Cited conditional forecast", "annotations": []}],
            }
            if include_workplace and len(model_requests) == 1:
                assert body["tool_choice"] == "required"
                assert body["parallel_tool_calls"] is False
                assert len(body["tools"]) == 1
                assert set(body["tools"][0]["parameters"]["properties"]) == {"query"}
                output = {
                    "type": "function_call",
                    "id": "function",
                    "call_id": "site-call",
                    "name": "workiq___retrieve",
                    "arguments": '{"query":"GME AMC KOSS risks"}',
                    "status": "completed",
                }
            elif include_workplace:
                assert body["tool_choice"] == "none"
                assert any(item.get("type") == "function_call_output" for item in body["input"])
            else:
                assert not body.get("tools")
            response = {
                "id": f"response-{len(model_requests)}",
                "object": "response",
                "created_at": 0,
                "model": "research",
                "status": "completed",
                "output": [output],
            }
            if not stream:
                return httpx.Response(200, json=response)
            events = [
                {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {**output, "arguments": ""}
                    if output["type"] == "function_call"
                    else {
                        **output,
                        "content": [],
                    },
                }
            ]
            if output["type"] == "function_call":
                events.append(
                    {
                        "type": "response.function_call_arguments.delta",
                        "output_index": 0,
                        "item_id": "function",
                        "delta": output["arguments"],
                    }
                )
            else:
                events.append(
                    {
                        "type": "response.output_text.delta",
                        "output_index": 0,
                        "content_index": 0,
                        "item_id": "message",
                        "delta": "Cited conditional forecast",
                    }
                )
            events.extend(
                [
                    {"type": "response.output_item.done", "output_index": 0, "item": output},
                    {"type": "response.completed", "response": response},
                ]
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text="".join(f"data: {json.dumps(item)}\n\n" for item in events),
            )
        assert include_workplace, "Opted-out forecasts must never connect to Work IQ."
        assert str(request.url) == endpoint
        method = body["method"]
        if method.startswith("notifications/"):
            return httpx.Response(202)
        if method == "initialize":
            result = {
                "protocolVersion": "2025-11-25",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "workiq", "version": "1"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": name,
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string"},
                                "strategy": {"type": "string"},
                                "capabilities": {"type": "array", "items": {"type": "object"}},
                            },
                        },
                    }
                    for name in ("workiq___retrieve", "workiq___fetch")
                ]
            }
        elif method == "tools/call":
            calls.append(body["params"])
            result = {"content": [{"type": "text", "text": "Cited historical SharePoint evidence"}]}
        elif method == "ping":
            result = {}
        else:
            pytest.fail(f"Unexpected MCP method: {method}")
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    original_client = agent_module.OpenAIChatClient
    clients = []

    def http_client(**kwargs):
        client = httpx.AsyncClient(transport=httpx.MockTransport(respond), **kwargs)
        clients.append(client)
        return client

    class TestClient(original_client):
        def __init__(self, **kwargs):
            super().__init__(
                **kwargs,
                async_client=AsyncOpenAI(
                    base_url=kwargs["base_url"],
                    api_key=kwargs["api_key"],
                    http_client=http_client(),
                ),
            )

    monkeypatch.setattr(agent_module, "OpenAIChatClient", TestClient)
    monkeypatch.setattr(
        "agent_framework_foundry_hosting._toolbox.httpx",
        SimpleNamespace(**(vars(httpx) | {"AsyncClient": http_client})),
    )
    try:
        async with await create_agent() as agent:
            payload = json.dumps(
                {
                    "request": {
                        "objective": "Compare GME AMC and KOSS scenarios",
                        "include_workplace": include_workplace,
                    }
                }
            )

            async def consume():
                if stream:
                    return await agent.run(payload, stream=True).get_final_response()
                return await agent.run(payload)

            result = await asyncio.create_task(consume())
            assert result.text == "Cited conditional forecast"
        if include_workplace:
            verify.assert_awaited_once()
            assert len(model_requests) == 2
            assert calls == [
                {
                    "name": "workiq___retrieve",
                    "arguments": {
                        "query": "GME AMC KOSS risks",
                        "strategy": "grounding",
                        "capabilities": [
                            {
                                "name": "OneDriveAndSharePoint",
                                "items_by_url": [
                                    {"url": "https://tenant.sharepoint.com/sites/FinancialResearch"}
                                ],
                            }
                        ],
                    },
                }
            ]
        else:
            verify.assert_not_awaited()
            assert not calls
    finally:
        for client in clients:
            await client.aclose()


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://tenant.sharepoint.com.evil.example/sites/FinancialResearch",
        "http://tenant.sharepoint.com/sites/FinancialResearch",
        "https://user:password@tenant.sharepoint.com/sites/FinancialResearch",
        "https://tenant.sharepoint.com/sites/..",
        "https://tenant.sharepoint.com",
    ],
)
def test_forecaster_rejects_invalid_sharepoint_scope(url):
    with pytest.raises(ValueError):
        sharepoint_site_url(url)
