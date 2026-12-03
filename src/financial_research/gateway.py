from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from azure.ai.projects.aio import AIProjectClient
from azure.ai.projects.models import MCPToolboxTool
from azure.core.credentials_async import AsyncTokenCredential

GATEWAY_SCOPE = "https://ai.gateway.azure.com/.default"

_TOOLBOX_PATH = re.compile(
    r"(?P<project>/api/projects/[^/]+)/toolboxes/(?P<name>[^/]+)"
    r"(?:/versions/(?P<version>[^/]+))?/mcp"
)


def https_endpoint(value: str) -> str:
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.fragment
    ):
        raise ValueError(
            "Gateway and toolbox endpoints must be absolute HTTPS URLs without credentials or fragments."
        )
    return value


def model_endpoint(value: str) -> str:
    parts = urlsplit(https_endpoint(value))
    if parts.query or not parts.path.rstrip("/").endswith("/openai/v1"):
        raise ValueError("AI_GATEWAY_MODEL_ENDPOINT must be the SDK base URL ending in /openai/v1.")
    return value.rstrip("/")


def mcp_endpoint(value: str) -> str:
    parts = urlsplit(https_endpoint(value))
    if not re.fullmatch(r"/[^/]+/toolservers/[^/]+/mcp", parts.path) or parts.query:
        raise ValueError("Copy the AI Gateway MCP endpoint ending in /<workspace>/toolservers/<server>/mcp.")
    return value


async def verified_toolbox_endpoint(
    credential: AsyncTokenCredential,
    toolbox_url: str,
    expected_gateway_url: str,
    alias: str,
) -> str:
    """Verify both endpoint sources, then pin the immutable toolbox version used for discovery."""
    expected = mcp_endpoint(expected_gateway_url)
    parts = urlsplit(https_endpoint(toolbox_url))
    match = _TOOLBOX_PATH.fullmatch(parts.path)
    if not match or parts.query != "api-version=v1":
        raise ValueError(
            "Use a Foundry toolbox /mcp?api-version=v1 URL, optionally with /versions/<version>."
        )
    project_url = urlunsplit((parts.scheme, parts.netloc, match["project"], "", ""))
    async with AIProjectClient(endpoint=project_url, credential=credential) as project:
        version = match["version"]
        if version is None:
            version = (await project.toolboxes.get(match["name"])).default_version
        toolbox = await project.toolboxes.get_version(match["name"], version)
        if len(toolbox.tools) != 1 or not isinstance(toolbox.tools[0], MCPToolboxTool):
            raise RuntimeError("Each research toolbox must contain exactly one gateway-routed MCP source.")
        tool = toolbox.tools[0]
        if tool.server_label != alias or tool.name not in (None, alias):
            raise RuntimeError(f"The toolbox MCP source must use the {alias!r} alias.")
        if tool.connector_id or tool.tunnel_id:
            raise RuntimeError(
                "Connector and tunnel routes cannot replace the verified gateway MCP endpoint."
            )
        if tool.server_url != expected:
            raise RuntimeError("The toolbox server_url must match its configured AI Gateway MCP endpoint.")
        if not tool.project_connection_id:
            raise RuntimeError("Use a Foundry project connection for gateway authentication.")
        connection = await project.connections.get(
            tool.project_connection_id.rsplit("/", 1)[-1],
            include_credentials=False,
        )
        if tool.project_connection_id not in (connection.id, connection.name):
            raise RuntimeError("The toolbox must reference a connection in its own Foundry project.")
        if connection.target != expected:
            raise RuntimeError("The project connection target bypasses or differs from the AI Gateway route.")
        if tool.authorization or tool.headers or tool.request_header_bindings:
            raise RuntimeError(
                "Configure gateway authentication in the project connection, not inline tool headers."
            )
    path = f"{match['project']}/toolboxes/{match['name']}/versions/{version}/mcp"
    return urlunsplit((parts.scheme, parts.netloc, path, "api-version=v1", ""))
