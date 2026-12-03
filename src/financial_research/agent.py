from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from types import TracebackType
from urllib.parse import quote, unquote, urlsplit

from agent_framework import (
    Agent,
    AgentContext,
    AgentResponse,
    AgentResponseUpdate,
    Content,
    MCPStreamableHTTPTool,
    Message,
    ResponseStream,
    agent_middleware,
    tool,
)
from agent_framework.exceptions import AgentFrameworkException
from agent_framework.openai import OpenAIChatClient, OpenAIChatOptions
from agent_framework_foundry_hosting import FoundryToolbox, ResponsesHostServer
from azure.ai.agentserver.core import AgentConfig, get_request_context
from azure.identity.aio import AzureCliCredential, ManagedIdentityCredential, get_bearer_token_provider
from mcp import Client
from mcp.shared.exceptions import MCPError

from .config import TelemetrySettings
from .gateway import GATEWAY_SCOPE, https_endpoint, model_endpoint, verified_toolbox_endpoint
from .models import ResearchRequest, WorkIQAuthorization
from .prompts import PROMPTS
from .telemetry import configure_telemetry

WORKIQ_READ_TOOLS = (
    "workiq___retrieve",
    "workiq___fetch",
    "workiq___get_schema",
    "workiq___search_paths",
)
WEBIQ_READ_TOOLS = ("webiq___web", "webiq___news", "webiq___browse")


def sharepoint_site_url(value: str) -> str:
    if not value:
        raise ValueError("RESEARCH_SHAREPOINT_SITE_URL is required for workplace forecasts.")
    parts = urlsplit(https_endpoint(value))
    path = unquote(parts.path).strip("/").split("/")
    if (
        not re.fullmatch(r"[a-z0-9-]+\.sharepoint\.com", parts.hostname or "", re.IGNORECASE)
        or parts.port not in (None, 443)
        or len(path) < 2
        or path[0] not in ("sites", "teams")
        or path[1] in ("", ".", "..")
        or "\\" in path[1]
    ):
        raise ValueError("Configure an HTTPS SharePoint /sites/<name> or /teams/<name> URL.")
    return f"https://{parts.hostname}/{path[0]}/{quote(path[1], safe='-._~')}"


async def create_agent() -> Agent:
    role = os.environ["RESEARCH_AGENT_ROLE"]
    instructions = PROMPTS[role]
    platform = AgentConfig.from_env()
    caller = get_request_context()
    if platform.is_hosted and (not caller.call_id or not caller.user_id):
        raise RuntimeError("Hosted research requires trusted, user-invoked Foundry caller context.")
    endpoint = model_endpoint(os.environ["AI_GATEWAY_MODEL_ENDPOINT"])
    model = os.environ["AI_GATEWAY_MODEL"].strip()
    if not model:
        raise ValueError("AI_GATEWAY_MODEL must be a published gateway alias.")
    resources = AsyncExitStack()

    class ScopedClient(OpenAIChatClient):
        async def __aenter__(self):
            return self

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc_value: BaseException | None,
            traceback: TracebackType | None,
        ) -> None:
            await resources.__aexit__(exc_type, exc_value, traceback)

    try:
        credential = (
            ManagedIdentityCredential(client_id=os.environ["FOUNDRY_AGENT_INSTANCE_CLIENT_ID"])
            if platform.is_hosted
            else AzureCliCredential()
        )
        resources.push_async_callback(credential.close)
        client = ScopedClient(
            base_url=endpoint,
            model=model,
            api_key=get_bearer_token_provider(credential, GATEWAY_SCOPE),
            default_headers={"x-correlation-id": caller.call_id} if caller.call_id else None,
        )
        client.function_invocation_configuration.update(
            max_iterations=6,
            max_function_calls=12,
            max_duration_seconds=100.0,
        )
        resources.push_async_callback(client.close)

        async def connect_toolbox(
            source_name: str, allowed_tools: tuple[str, ...], resource_scope: AsyncExitStack
        ) -> MCPStreamableHTTPTool:
            endpoint = await verified_toolbox_endpoint(
                credential,
                os.environ[f"{source_name}_TOOLBOX_ENDPOINT"],
                os.environ[f"AI_GATEWAY_{source_name}_MCP_ENDPOINT"],
                source_name.lower(),
            )
            source = FoundryToolbox(
                credential,
                url=endpoint,
                load_tools=False,
                load_prompts=False,
            )
            resource_scope.push_async_callback(source.close)
            # Foundry's downstream MCP hop cannot forward modern per-request client metadata.
            connection = await resource_scope.enter_async_context(
                Client(server=source.get_mcp_client(), mode="legacy", read_timeout_seconds=30)
            )
            toolbox = MCPStreamableHTTPTool(
                name=f"financial-{role}-tools",
                mcp_client=connection,
                load_prompts=False,
                allowed_tools=allowed_tools,
            )
            await resource_scope.enter_async_context(toolbox)
            if not toolbox.functions:
                raise RuntimeError(f"No permitted {role} tools are available. Check connection and consent.")
            return toolbox

        class ScopedAgent(Agent):
            async def __aenter__(self):
                if role == "knowledge":
                    try:
                        toolbox = await connect_toolbox("WORKIQ", WORKIQ_READ_TOOLS, resources)
                        self.default_options["tools"] = [toolbox]
                    except BaseException as error:
                        await resources.aclose()
                        if isinstance(error, MCPError):
                            raise AgentFrameworkException(
                                "Work IQ connection requires attention.",
                                error,
                                log_level=None,
                            ) from error
                        raise
                return await super().__aenter__()

        @agent_middleware
        async def workiq_authorization(
            context: AgentContext,
            call_next: Callable[[], Awaitable[None]],
        ) -> None:
            message = next((item for item in reversed(context.messages) if item.role == "user"), None)
            payload = json.loads(message.text) if message else None
            if not isinstance(payload, dict) or payload.get("operation") != "workiq_authorization":
                await call_next()
                return
            contents = [Content.from_text('{"status":"ready"}')]
            if role == "forecaster":
                async with AsyncExitStack() as probe_resources:
                    try:
                        await connect_toolbox("WORKIQ", ("workiq___retrieve",), probe_resources)
                    except (AgentFrameworkException, MCPError) as error:
                        consent = (
                            error
                            if isinstance(error, MCPError)
                            else next(
                                (argument for argument in error.args if isinstance(argument, MCPError)),
                                None,
                            )
                        )
                        if consent is None or consent.code != -32006:
                            raise
                        text = consent.error.message
                        start = text.find("{")
                        if start < 0:
                            raise
                        details = json.loads(text[start:])
                        contents = []
                        for source in details.get("errors", []):
                            failure = source.get("error", {})
                            if source.get("type") == "mcp" and failure.get("code") == "CONSENT_REQUIRED":
                                challenge = WorkIQAuthorization(
                                    role=role,
                                    status="consent_required",
                                    consent_link=failure.get("message"),
                                )
                                contents.append(
                                    Content.from_oauth_consent_request(
                                        challenge.consent_link or "",
                                        additional_properties={"server_label": source.get("name", "workiq")},
                                    )
                                )
                        if not contents:
                            raise
            if context.stream:

                async def updates():
                    yield AgentResponseUpdate(role="assistant", contents=contents)

                context.result = ResponseStream(updates(), finalizer=AgentResponse.from_updates)
            else:
                context.result = AgentResponse(messages=[Message("assistant", contents=contents)])

        @agent_middleware
        async def forecast_workplace(context: AgentContext, call_next: Callable[[], Awaitable[None]]) -> None:
            message = next((item for item in reversed(context.messages) if item.role == "user"), None)
            payload = json.loads(message.text) if message else None
            if not isinstance(payload, dict) or "request" not in payload:
                raise ValueError("The Forecaster requires a structured research request.")
            request = ResearchRequest.model_validate(payload["request"])
            context.tools = []
            if request.include_workplace:
                site = sharepoint_site_url(os.environ.get("RESEARCH_SHAREPOINT_SITE_URL", ""))

                @tool(
                    name="workiq___retrieve",
                    description=(
                        f"Search financial research documents in {site} using Work IQ. "
                        "Only this SharePoint site is searched; scope is fixed by the application. "
                        "Use one focused query covering the companies and evidence needed for scenarios."
                    ),
                )
                async def search_research_site(query: str) -> list[Content]:
                    # MCP cancel scopes must be opened and closed in the same invocation task.
                    async with AsyncExitStack() as lookup_resources:
                        toolbox = await connect_toolbox("WORKIQ", ("workiq___retrieve",), lookup_resources)
                        return await toolbox.functions[0].invoke(
                            arguments={
                                "query": query,
                                "strategy": "grounding",
                                "capabilities": [
                                    {
                                        "name": "OneDriveAndSharePoint",
                                        "items_by_url": [{"url": site}],
                                    }
                                ],
                            }
                        )

                context.tools = [search_research_site]
                context.options = {
                    **(context.options or {}),
                    "tool_choice": "required",
                    "parallel_tool_calls": False,
                }
                client.function_invocation_configuration.update(max_iterations=1, max_function_calls=1)
            await call_next()

        tools = []
        if role in ("company", "fundamental"):
            tools.append(
                await connect_toolbox(
                    "WEBIQ",
                    WEBIQ_READ_TOOLS,
                    resources,
                )
            )
        return ScopedAgent(
            client=client,
            name=f"financial-{role}",
            instructions=instructions,
            tools=tools,
            middleware=(
                [workiq_authorization, forecast_workplace]
                if role == "forecaster"
                else [workiq_authorization]
                if role == "knowledge"
                else None
            ),
            default_options=OpenAIChatOptions(store=False, max_tokens=8192),
        )
    except BaseException:
        await resources.aclose()
        raise


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    configure_telemetry(TelemetrySettings(), f"financial-{os.environ['RESEARCH_AGENT_ROLE']}")
    asyncio.run(
        ResponsesHostServer(
            agent=create_agent, history_source="agent", configure_observability=None
        ).run_async()
    )
