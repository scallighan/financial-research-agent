output "resource_group_name" {
  value = azurerm_resource_group.this.name
}

output "acr_name" {
  value = azurerm_container_registry.this.name
}

output "acr_login_server" {
  value = azurerm_container_registry.this.login_server
}

output "foundry_project_endpoint" {
  value = local.project_endpoint
}

output "foundry_project_id" {
  value = azapi_resource.project.id
}

output "tenant_research_users_count" {
  description = "Number of tenant user accounts discovered for runtime access, or zero when tenant-wide access is disabled."
  value       = var.allow_all_tenant_users ? length(data.azuread_users.tenant_research_users[0].object_ids) : 0
}

output "model_deployment_name" {
  value = azapi_resource.model.name
}

output "agent_names" {
  value = local.agent_names
}

output "agent_versions" {
  value = { for role, agent in azapi_data_plane_resource.agent : role => agent.output.versions.latest.version }
}

output "agent_principal_ids" {
  value = { for role, agent in azapi_data_plane_resource.agent : role => agent.output.instance_identity.principal_id }
}

output "agent_environment" {
  description = "Exact per-role environment injected into the shared hosted image."
  value       = local.agent_environment
}

output "ui_url" {
  description = "Null until ui_image_uri is provided."
  value       = local.deploy_ui ? local.ui_origin : null
}

output "browser_redirect_uri" {
  description = "Stable SPA redirect URI, registered even before the UI image is supplied."
  value       = "${local.ui_origin}/"
}

output "api_scope" {
  value = "api://${azuread_application.api.client_id}/access_as_user"
}

output "api_environment" {
  description = "Exact UI/API runtime configuration, including all six hosted-agent names; contains no secrets."
  value       = local.api_environment
}

output "ui_identity_principal_id" {
  value = azurerm_user_assigned_identity.ui.principal_id
}

output "cosmos_endpoint" {
  value = azurerm_cosmosdb_account.this.endpoint
}

output "cosmos_database" {
  value = azurerm_cosmosdb_sql_database.research.name
}

output "cosmos_container" {
  value = azurerm_cosmosdb_sql_container.runs.name
}

output "ai_gateway_id" {
  value = azapi_resource.gateway.id
}

output "ai_gateway_workspace_id" {
  value = local.gateway_workspace_id
}

output "ai_gateway_principal_id" {
  description = "System identity used for gateway-to-Foundry model authentication and native Azure Monitor OTLP publishing."
  value       = azapi_resource.gateway.identity[0].principal_id
}

output "application_insights_id" {
  value = azurerm_application_insights.this.id
}

output "application_insights_connection_string" {
  description = "Destination identifier, not an ingestion credential: Entra authentication is required."
  value       = local.application_insights_connection_string
}

output "log_analytics_workspace_id" {
  value = azurerm_log_analytics_workspace.this.id
}

output "gateway_telemetry" {
  description = "Native Azure Monitor OTLP destination: Application Insights-managed DCR, DCE and metrics workspace."
  value = {
    application_insights_id     = azurerm_application_insights.this.id
    exporter_id                 = azapi_resource.gateway_telemetry.id
    data_collection_rule_id     = local.gateway_telemetry.DataCollectionRuleResourceId
    data_collection_endpoint_id = data.azapi_resource.gateway_telemetry_rule.output.properties.dataCollectionEndpointId
    monitor_workspace_id        = data.azurerm_monitor_workspace.gateway.id
    metrics_query_endpoint      = data.azurerm_monitor_workspace.gateway.query_endpoint
    logs_endpoint               = local.gateway_telemetry.OTLPLogsEndpoint
    traces_endpoint             = local.gateway_telemetry.OTLPTracesEndpoint
    metrics_endpoint            = local.gateway_telemetry.OTLPMetricsEndpoint
    payload_capture             = var.capture_prompt_content
  }
}

output "ai_gateway_model_alias" {
  description = "Terraform-registered callable alias; copy to TF_VAR_ai_gateway_model after verifying it in Catalog."
  value       = var.gateway_model_alias
}

output "gateway_route_setup" {
  description = "Nonsecret setup values. Null/empty endpoints are not discovered or generated: copy actual URLs from gateway Catalog after registration."
  value = {
    portal_url                 = "https://ai.gateway.azure.com"
    gateway_id                 = azapi_resource.gateway.id
    workspace_id               = local.gateway_workspace_id
    model_alias_id             = azapi_resource.gateway_alias.id
    model_alias                = var.gateway_model_alias
    configured_model_endpoint  = var.ai_gateway_model_endpoint
    model_caller_scope         = "https://ai.gateway.azure.com/.default"
    tool_routes_managed_by     = var.manage_iq_connections ? "Terraform" : "manual portal configuration"
    webiq_mcp_endpoint         = var.manage_iq_connections ? local.managed_webiq_url : var.gateway_webiq_mcp_endpoint
    workiq_mcp_endpoint        = var.manage_iq_connections ? local.managed_workiq_url : var.gateway_workiq_mcp_endpoint
    webiq_tool_server_id       = var.manage_iq_connections ? azapi_resource.gateway_webiq[0].id : var.gateway_webiq_tool_server_id
    workiq_tool_server_id      = var.manage_iq_connections ? azapi_resource.gateway_workiq[0].id : var.gateway_workiq_tool_server_id
    webiq_project_principal_id = coalesce(var.webiq_toolbox_project_principal_id, azapi_resource.project.output.identity.principalId)
    webiq_connection_auth      = "ManagedIdentity"
    webiq_connection_audience  = "https://ai.gateway.azure.com"
    workiq_connection_auth     = "OAuth delegated user"
    workiq_connection_scopes   = ["https://ai.gateway.azure.com/Data.All", "offline_access"]
    workiq_backend_auth        = "OAuth 2.0 / On behalf of"
    workiq_backend_scope       = "api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask"
    exchange_tenant_id         = data.azurerm_client_config.current.tenant_id
    exchange_application_id    = azuread_application.gateway_exchange.client_id
    exchange_identity_id       = azurerm_user_assigned_identity.gateway_exchange.id
    exchange_identity_client   = azurerm_user_assigned_identity.gateway_exchange.client_id
    exchange_identity_subject  = azurerm_user_assigned_identity.gateway_exchange.principal_id
  }
}

output "iq_connections" {
  description = "Managed Foundry MCP connections and delegated OAuth client; no credentials."
  value = var.manage_iq_connections ? {
    webiq_id        = azapi_resource.webiq_connection[0].id
    workiq_id       = azapi_resource.workiq_connection[0].id
    oauth_client_id = azuread_application.toolbox_oauth[0].client_id
    oauth_reply_url = azapi_resource.workiq_connection[0].output.properties.redirectUrl
  } : null
}
