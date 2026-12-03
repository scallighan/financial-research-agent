mock_provider "azurerm" {}
mock_provider "azapi" {}
mock_provider "azuread" {}
mock_provider "random" {}

override_resource {
  target          = azurerm_resource_group.this
  override_during = plan
  values = {
    id = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test"
  }
}

override_data {
  target = data.azurerm_client_config.current
  values = {
    tenant_id = "11111111-1111-4111-8111-111111111111"
    object_id = "22222222-2222-4222-8222-222222222222"
  }
}

override_data {
  target = data.azuread_service_principal.foundry
  values = {
    client_id = "18a66f5f-dbdf-4c17-9dd7-1634712a9cbe"
    oauth2_permission_scope_ids = {
      user_impersonation = "33333333-3333-4333-8333-333333333333"
    }
  }
}

override_data {
  target = data.azuread_service_principal.workiq
  values = {
    client_id               = "44444444-4444-4444-8444-444444444444"
    service_principal_names = ["api://workiq.svc.cloud.microsoft"]
    oauth2_permission_scope_ids = {
      "WorkIQAgent.Ask" = "55555555-5555-4555-8555-555555555555"
    }
  }
}

override_data {
  target = data.azurerm_monitor_diagnostic_categories.this["foundry"]
  values = {
    log_category_groups = ["allLogs", "audit"]
    log_category_types  = ["Audit", "RequestResponse"]
    metrics             = ["AllMetrics"]
  }
}

override_data {
  target = data.azurerm_monitor_diagnostic_categories.this["cosmos"]
  values = {
    log_category_groups = []
    log_category_types  = ["DataPlaneRequests", "QueryRuntimeStatistics"]
    metrics             = []
  }
}

override_resource {
  target          = azapi_resource.foundry
  override_during = plan
  values = {
    id = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.CognitiveServices/accounts/research"
    output = {
      identity = { principalId = "99999999-9999-4999-8999-999999999999" }
    }
  }
}

override_resource {
  target          = azurerm_cosmosdb_account.this
  override_during = plan
  values = {
    id = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.DocumentDB/databaseAccounts/research"
  }
}

override_resource {
  target          = azurerm_log_analytics_workspace.this
  override_during = plan
  values = {
    id                   = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.OperationalInsights/workspaces/shared"
    workspace_id         = "77777777-7777-4777-8777-777777777777"
    primary_shared_key   = "bW9jay1wcmltYXJ5"
    secondary_shared_key = "bW9jay1zZWNvbmRhcnk="
  }
}

override_resource {
  target          = azurerm_application_insights.this
  override_during = plan
  values = {
    id                  = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.Insights/components/research"
    connection_string   = "InstrumentationKey=77777777-7777-4777-8777-777777777777;IngestionEndpoint=https://example.in.applicationinsights.azure.com/"
    app_id              = "77777777-7777-4777-8777-777777777777"
    instrumentation_key = "77777777-7777-4777-8777-777777777777"
  }
}

override_data {
  target          = data.azapi_resource.application_insights_otlp
  override_during = plan
  values = {
    output = {
      properties = {
        AzureMonitorWorkspaceIngestionMode = "Enabled"
        AzureMonitorWorkspaceResourceId    = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.Monitor/accounts/research"
        DataCollectionRuleResourceId       = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.Insights/dataCollectionRules/research"
        OTLPLogsEndpoint                   = "https://example.eastus2-1.ingest.monitor.azure.com/dataCollectionRules/dcr-88888888888848888888888888888888/streams/Microsoft-OTLP-Logs/otlp/v1/logs"
        OTLPTracesEndpoint                 = "https://example.eastus2-1.ingest.monitor.azure.com/dataCollectionRules/dcr-88888888888848888888888888888888/streams/Microsoft-OTLP-Traces/otlp/v1/traces"
        OTLPMetricsEndpoint                = "https://example.eastus2-1.metrics.ingest.monitor.azure.com/dataCollectionRules/dcr-88888888888848888888888888888888/streams/Microsoft-OtelMetrics/otlp/v1/metrics"
      }
    }
  }
}

override_data {
  target          = data.azapi_resource.gateway_telemetry_rule
  override_during = plan
  values = {
    id = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.Insights/dataCollectionRules/research"
    output = {
      properties = { dataCollectionEndpointId = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.Insights/dataCollectionEndpoints/research" }
    }
  }
}

override_data {
  target          = data.azurerm_monitor_workspace.gateway
  override_during = plan
  values = {
    id = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.Monitor/accounts/research"
  }
}

variables {
  webiq_api_key                 = "mock-webiq-key"
  subscription_id               = "66666666-6666-4666-8666-666666666666"
  chat_model                    = "test-chat"
  chat_model_version            = "test-version"
  workiq_backend_application_id = "44444444-4444-4444-8444-444444444444"
}

run "shared_workspace_and_keyless_portal_connections" {
  command = plan

  assert {
    condition = (
      azurerm_application_insights.this.workspace_id == azurerm_log_analytics_workspace.this.id &&
      azurerm_application_insights.this.local_authentication_disabled &&
      azurerm_application_insights.this.retention_in_days == 30 &&
      azurerm_log_analytics_workspace.this.retention_in_days == 30 &&
      alltrue([for table in azurerm_log_analytics_workspace_table.application_insights : table.retention_in_days == 30 && table.total_retention_in_days == 30]) &&
      azurerm_application_insights.this.sampling_percentage == 100 &&
      azurerm_container_app_environment.ui.log_analytics_workspace_id == azurerm_log_analytics_workspace.this.id
    )
    error_message = "Application and Container Apps telemetry must share the existing LAW with 30-day retention, full application sampling and Entra-only ingestion."
  }

  assert {
    condition = (
      azapi_resource.foundry_application_insights.body.properties.target == azurerm_application_insights.this.id &&
      azapi_resource.foundry_application_insights.body.properties.isSharedToAll &&
      azapi_resource.foundry_application_insights.body.properties.authType == "ProjectManagedIdentity" &&
      azurerm_role_assignment.ui_telemetry.scope == azurerm_application_insights.this.id &&
      azurerm_role_assignment.ui_telemetry.role_definition_name == "Monitoring Metrics Publisher" &&
      alltrue([for role in azurerm_role_assignment.foundry_telemetry : role.scope == azurerm_application_insights.this.id])
    )
    error_message = "Foundry account/project connections and the API publisher must use the shared Application Insights component without API keys."
  }
}

run "private_database_connectivity" {
  command = plan

  assert {
    condition = (
      !azurerm_cosmosdb_account.this.public_network_access_enabled &&
      one(azurerm_private_endpoint.cosmos.private_service_connection).private_connection_resource_id == azurerm_cosmosdb_account.this.id &&
      contains(one(azurerm_private_endpoint.cosmos.private_service_connection).subresource_names, "Sql") &&
      !one(azurerm_private_endpoint.cosmos.private_service_connection).is_manual_connection &&
      length(one(azurerm_private_endpoint.cosmos.private_dns_zone_group).private_dns_zone_ids) == 1 &&
      azurerm_private_dns_zone.cosmos.name == "privatelink.documents.azure.com"
    )
    error_message = "The keyless Cosmos account must be private-only, with an approved SQL private endpoint and private DNS integration."
  }
}

run "enable_native_telemetry" {
  command = apply

  plan_options {
    target = [azapi_resource_action.application_insights_otlp]
  }
}

run "native_gateway_otlp_and_payload_capture" {
  command = plan

  assert {
    condition = (
      azapi_resource.gateway_telemetry.type == "Microsoft.ApiManagement/aigateways/workspaces/telemetryExporters@2026-11-01" &&
      azapi_resource.gateway_telemetry.body.properties.telemetryExporterType == "OpenTelemetry" &&
      azapi_resource_action.application_insights_otlp.resource_id == azurerm_application_insights.this.id &&
      azapi_resource_action.application_insights_otlp.method == "PATCH" &&
      azapi_resource_action.application_insights_otlp.body.properties.AzureMonitorWorkspaceIngestionMode == "Enabled" &&
      azapi_resource.gateway_telemetry.body.properties.payloadCapture &&
      azapi_resource.gateway_telemetry.body.properties.authentication.managedIdentity.resource == "https://monitor.azure.com/" &&
      !contains(keys(azapi_resource.gateway_telemetry.body.properties.authentication.managedIdentity), "clientId") &&
      azurerm_role_assignment.gateway_telemetry.scope == local.gateway_telemetry.DataCollectionRuleResourceId &&
      azurerm_role_assignment.gateway_telemetry.role_definition_name == "Monitoring Metrics Publisher"
    )
    error_message = "The new gateway must publish native OTLP using its system MI's DCR permission and enable requested prompt/tool payload capture."
  }

  assert {
    condition = (
      data.azapi_resource.application_insights_otlp.resource_id == azurerm_application_insights.this.id &&
      local.gateway_telemetry.AzureMonitorWorkspaceResourceId == data.azurerm_monitor_workspace.gateway.id &&
      azapi_resource.gateway_telemetry.body.properties.openTelemetry.logsEndpoint.url == "https://example.eastus2-1.ingest.monitor.azure.com/dataCollectionRules/dcr-88888888888848888888888888888888/streams/Microsoft-OTLP-Logs/otlp/v1/logs" &&
      azapi_resource.gateway_telemetry.body.properties.openTelemetry.tracesEndpoint.url == "https://example.eastus2-1.ingest.monitor.azure.com/dataCollectionRules/dcr-88888888888848888888888888888888/streams/Microsoft-OTLP-Traces/otlp/v1/traces" &&
      azapi_resource.gateway_telemetry.body.properties.openTelemetry.metricsEndpoint.url == "https://example.eastus2-1.metrics.ingest.monitor.azure.com/dataCollectionRules/dcr-88888888888848888888888888888888/streams/Microsoft-OtelMetrics/otlp/v1/metrics"
    )
    error_message = "Gateway signal endpoints and metrics workspace must come from the same OTLP-enabled Application Insights component, not a separately constructed custom destination."
  }
}

run "supported_diagnostics_only_without_duplicate_logs" {
  command = plan

  assert {
    condition = (
      toset(keys(azurerm_monitor_diagnostic_setting.this)) == toset(["foundry", "cosmos"]) &&
      alltrue([for setting in azurerm_monitor_diagnostic_setting.this : setting.log_analytics_workspace_id == azurerm_log_analytics_workspace.this.id]) &&
      length(azurerm_monitor_diagnostic_setting.this["foundry"].enabled_log) == 1 &&
      one(azurerm_monitor_diagnostic_setting.this["foundry"].enabled_log).category_group == "allLogs" &&
      toset([for log in azurerm_monitor_diagnostic_setting.this["cosmos"].enabled_log : log.category]) == toset(["DataPlaneRequests", "QueryRuntimeStatistics"]) &&
      length(azurerm_monitor_diagnostic_setting.this["cosmos"].enabled_metric) == 0
    )
    error_message = "Discover supported diagnostic categories, prefer allLogs without duplicates, and keep Container Apps on its single existing LAW integration."
  }
}

run "all_hosted_agents_and_api_capture_content" {
  command = plan

  variables {
    agent_image_uri             = "example.azurecr.io/financial-agent:unit-test"
    ai_gateway_model_endpoint   = "https://example.eastus2-01.ai.gateway.azure.com/default/models/openai/v1"
    ai_gateway_model            = "financial-chat"
    gateway_webiq_mcp_endpoint  = "https://example.eastus2-01.ai.gateway.azure.com/default/toolservers/public/mcp"
    gateway_workiq_mcp_endpoint = "https://example.eastus2-01.ai.gateway.azure.com/default/toolservers/workplace/mcp"
    webiq_toolbox_endpoint      = "https://example.services.ai.azure.com/api/projects/research/toolboxes/public/mcp?api-version=v1"
    workiq_toolbox_endpoint     = "https://example.services.ai.azure.com/api/projects/research/toolboxes/workplace/mcp?api-version=v1"
  }

  assert {
    condition = (
      length(azurerm_role_assignment.agent_telemetry) == 6 &&
      alltrue([for role in azurerm_role_assignment.agent_telemetry : role.scope == azurerm_application_insights.this.id && role.role_definition_name == "Monitoring Metrics Publisher"]) &&
      alltrue([
        for env in concat(values(local.agent_environment), [local.api_environment]) :
        try(env.RESEARCH_APPLICATIONINSIGHTS_CONNECTION_STRING, env.APPLICATIONINSIGHTS_CONNECTION_STRING) == azurerm_application_insights.this.connection_string &&
        env.ENABLE_SENSITIVE_DATA == "true" &&
        env.OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT == "true" &&
        env.TELEMETRY_SAMPLING_RATIO == "1"
      ]) &&
      toset([for env in values(local.agent_environment) : env.OTEL_SERVICE_NAME]) == toset(values(local.agent_names)) &&
      local.api_environment.OTEL_SERVICE_NAME == "financial-research-api"
    )
    error_message = "Every application process must capture content to shared AppInsights with distinct service names, 100% trace sampling and MI ingestion RBAC."
  }

  assert {
    condition = alltrue(flatten([
      for env in values(local.agent_environment) : [
        for key in keys(env) :
        !startswith(key, "AGENT_") && !startswith(key, "FOUNDRY_") && key != "APPLICATIONINSIGHTS_CONNECTION_STRING"
      ]
    ]))
    error_message = "Hosted agent environment variables must not override platform-reserved names."
  }
}

run "disable_capture_and_customize_retention_sampling" {
  command = plan

  variables {
    capture_prompt_content        = false
    telemetry_retention_days      = 60
    telemetry_sampling_percentage = 25
  }

  assert {
    condition = (
      !azapi_resource.gateway_telemetry.body.properties.payloadCapture &&
      azurerm_log_analytics_workspace.this.retention_in_days == 60 &&
      azurerm_application_insights.this.retention_in_days == 60 &&
      alltrue([for table in azurerm_log_analytics_workspace_table.application_insights : table.retention_in_days == 60 && table.total_retention_in_days == 60]) &&
      alltrue([
        for env in concat(values(local.agent_environment), [local.api_environment]) :
        env.ENABLE_SENSITIVE_DATA == "false" &&
        env.OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT == "false" &&
        env.TELEMETRY_SAMPLING_RATIO == "0.25" &&
        env.OTEL_TRACES_SAMPLER_ARG == "0.25"
      ])
    )
    error_message = "Capture opt-out must disable both application and gateway payload capture without disabling usage telemetry; retention and sampling must propagate."
  }
}

run "reject_invalid_retention_and_sampling" {
  command = plan

  variables {
    telemetry_retention_days      = 1
    telemetry_sampling_percentage = 101
  }

  expect_failures = [var.telemetry_retention_days, var.telemetry_sampling_percentage]
}
