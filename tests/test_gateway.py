from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from azure.ai.projects.models import MCPToolboxTool
from azure.core.credentials_async import AsyncTokenCredential

from financial_research import gateway

GATEWAY = "https://research.ai.gateway.azure.com/default/toolservers/workplace/mcp"
TOOLBOX = (
    "https://research.services.ai.azure.com/api/projects/research/toolboxes/workplace/mcp?api-version=v1"
)
CONNECTION = (
    "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.CognitiveServices"
    "/accounts/ai/projects/research/connections/workplace"
)


@pytest.fixture
def project(monkeypatch):
    project = MagicMock()
    project.__aenter__.return_value = project
    project.toolboxes.get = AsyncMock(return_value=SimpleNamespace(default_version="7"))
    project.toolboxes.get_version = AsyncMock(
        return_value=SimpleNamespace(
            tools=[
                MCPToolboxTool(
                    name="workiq",
                    server_label="workiq",
                    server_url=GATEWAY,
                    project_connection_id=CONNECTION,
                ),
            ]
        )
    )
    project.connections.get = AsyncMock(
        return_value=SimpleNamespace(
            name="workplace",
            id=CONNECTION,
            target=GATEWAY,
        )
    )
    monkeypatch.setattr(gateway, "AIProjectClient", MagicMock(return_value=project))
    return project


async def test_gateway_route_is_verified_and_default_version_is_pinned(project):
    url = await gateway.verified_toolbox_endpoint(
        AsyncMock(spec=AsyncTokenCredential), TOOLBOX, GATEWAY, "workiq"
    )
    assert url == TOOLBOX.replace("/mcp?", "/versions/7/mcp?")
    project.toolboxes.get_version.assert_awaited_once_with("workplace", "7")
    project.connections.get.assert_awaited_once_with("workplace", include_credentials=False)


async def test_explicit_toolbox_version_is_preserved(project):
    url = TOOLBOX.replace("/mcp?", "/versions/4/mcp?")
    assert (
        await gateway.verified_toolbox_endpoint(
            AsyncMock(spec=AsyncTokenCredential),
            url,
            GATEWAY,
            "workiq",
        )
        == url
    )
    project.toolboxes.get.assert_not_awaited()
    project.toolboxes.get_version.assert_awaited_once_with("workplace", "4")


@pytest.mark.parametrize(
    "change", ["server_url", "connection_target", "alias", "extra_source", "inline_auth"]
)
async def test_direct_or_ambiguous_routes_are_rejected(project, change):
    source = project.toolboxes.get_version.return_value.tools[0]
    if change == "server_url":
        source.server_url = "https://workiq.svc.cloud.microsoft/mcp"
    elif change == "connection_target":
        project.connections.get.return_value.target = "https://workiq.svc.cloud.microsoft/mcp"
    elif change == "alias":
        source.server_label = "another-source"
    elif change == "extra_source":
        project.toolboxes.get_version.return_value.tools.append(source)
    else:
        source.authorization = "static-user-token"
    with pytest.raises(RuntimeError):
        await gateway.verified_toolbox_endpoint(
            AsyncMock(spec=AsyncTokenCredential), TOOLBOX, GATEWAY, "workiq"
        )


@pytest.mark.parametrize(
    "url",
    [
        "http://gateway/default/models/openai/v1",
        "https://user:password@gateway/default/models/openai/v1",
        "https://gateway/default/models/openai/v1/chat/completions",
        "https://gateway/default/models/openai/v1?api-key=credential",
    ],
)
def test_model_requires_https_sdk_base_without_credentials(url):
    with pytest.raises(ValueError):
        gateway.model_endpoint(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://api.microsoft.ai/v3/mcp",
        "https://workiq.svc.cloud.microsoft/mcp",
        "https://gateway/default/toolservers/workplace/mcp?api-key=credential",
    ],
)
def test_gateway_mcp_setting_cannot_be_a_direct_upstream(url):
    with pytest.raises(ValueError):
        gateway.mcp_endpoint(url)
