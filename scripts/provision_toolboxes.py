"""Publish immutable IQ toolboxes from the managed Terraform connection outputs."""

from __future__ import annotations

import json
import shlex
import subprocess
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import MCPToolboxTool
from azure.core.exceptions import ResourceNotFoundError
from azure.identity import AzureCliCredential


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    outputs = json.loads(
        subprocess.check_output(
            ["terraform", f"-chdir={root / 'terraform'}", "output", "-json"],
            text=True,
        )
    )
    endpoint = outputs["foundry_project_endpoint"]["value"]
    connections = outputs.get("iq_connections", {}).get("value")
    if not connections:
        raise ValueError("Apply with TF_VAR_manage_iq_connections=true before publishing toolboxes.")
    routes = outputs["gateway_route_setup"]["value"]
    exports: dict[str, str] = {}
    with (
        AzureCliCredential() as credential,
        AIProjectClient(endpoint=endpoint, credential=credential) as project,
    ):
        for alias, allowed in (
            ("webiq", ["web", "news", "browse"]),
            ("workiq", ["retrieve", "fetch", "get_schema", "search_paths"]),
        ):
            name = f"financial-{alias}"
            url = routes[f"{alias}_mcp_endpoint"]
            tool = MCPToolboxTool(
                server_label=alias,
                server_url=url,
                project_connection_id=connections[f"{alias}_id"],
                allowed_tools=allowed,
                require_approval="never",
            )
            try:
                toolbox = project.toolboxes.get(name)
            except ResourceNotFoundError:
                version = None
            else:
                version = project.toolboxes.get_version(name, toolbox.default_version)
            if version is None or [entry.as_dict() for entry in version.tools] != [tool.as_dict()]:
                version = project.toolboxes.create_version(
                    name, tools=[tool], description=f"Gateway-routed {alias} read-only research"
                )
            exports[f"TF_VAR_{alias}_toolbox_endpoint"] = (
                f"{endpoint}/toolboxes/{name}/versions/{version.version}/mcp?api-version=v1"
            )
            exports[f"TF_VAR_gateway_{alias}_mcp_endpoint"] = url
    for key, value in exports.items():
        print(f"export {key}={shlex.quote(value)}")


if __name__ == "__main__":
    main()
