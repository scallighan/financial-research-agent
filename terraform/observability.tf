locals {
  # With local authentication disabled, this identifies the destination, not a credential.
  application_insights_connection_string = nonsensitive(azurerm_application_insights.this.connection_string)
  telemetry_environment = {
    APPLICATIONINSIGHTS_CONNECTION_STRING              = local.application_insights_connection_string
    ENABLE_SENSITIVE_DATA                              = tostring(var.capture_prompt_content)
    OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT = tostring(var.capture_prompt_content)
    TELEMETRY_SAMPLING_RATIO                           = tostring(var.telemetry_sampling_percentage / 100)
    OTEL_TRACES_SAMPLER                                = "parentbased_traceidratio"
    OTEL_TRACES_SAMPLER_ARG                            = tostring(var.telemetry_sampling_percentage / 100)
  }
  agent_telemetry_environment = merge(
    { for key, value in local.telemetry_environment : key => value if key != "APPLICATIONINSIGHTS_CONNECTION_STRING" },
    { RESEARCH_APPLICATIONINSIGHTS_CONNECTION_STRING = local.application_insights_connection_string },
  )
  diagnostic_resources = {
    foundry = azapi_resource.foundry.id
    cosmos  = azurerm_cosmosdb_account.this.id
  }
  foundry_telemetry_principals = {
    account = azapi_resource.foundry.output.identity.principalId
    project = azapi_resource.project.output.identity.principalId
  }
  gateway_telemetry = data.azapi_resource.application_insights_otlp.output.properties
}

resource "azurerm_application_insights" "this" {
  name                          = "appi-${local.name}"
  resource_group_name           = azurerm_resource_group.this.name
  location                      = azurerm_resource_group.this.location
  application_type              = "web"
  workspace_id                  = azurerm_log_analytics_workspace.this.id
  retention_in_days             = var.telemetry_retention_days
  sampling_percentage           = var.telemetry_sampling_percentage
  local_authentication_disabled = true
  tags                          = local.tags
}

# App* tables otherwise retain their own 90-day default despite the LAW default.
resource "azurerm_log_analytics_workspace_table" "application_insights" {
  for_each = toset([
    "AppAvailabilityResults",
    "AppBrowserTimings",
    "AppDependencies",
    "AppEvents",
    "AppExceptions",
    "AppMetrics",
    "AppPageViews",
    "AppPerformanceCounters",
    "AppRequests",
    "AppSystemEvents",
    "AppTraces",
  ])

  name                    = each.value
  workspace_id            = azurerm_log_analytics_workspace.this.id
  retention_in_days       = var.telemetry_retention_days
  total_retention_in_days = var.telemetry_retention_days

  depends_on = [azurerm_application_insights.this]
}

data "azapi_resource" "application_insights_otlp" {
  type        = "Microsoft.Insights/components@2020-02-02"
  resource_id = azurerm_application_insights.this.id
  response_export_values = [
    "properties.AzureMonitorWorkspaceIngestionMode",
    "properties.AzureMonitorWorkspaceResourceId",
    "properties.DataCollectionRuleResourceId",
    "properties.OTLPLogsEndpoint",
    "properties.OTLPTracesEndpoint",
    "properties.OTLPMetricsEndpoint",
  ]

  depends_on = [azapi_resource_action.application_insights_otlp]

  lifecycle {
    postcondition {
      condition = (
        self.output.properties.AzureMonitorWorkspaceIngestionMode == "Enabled" &&
        alltrue([for signal in ["OTLPLogsEndpoint", "OTLPTracesEndpoint", "OTLPMetricsEndpoint"] : can(regex("^https://", self.output.properties[signal]))])
      )
      error_message = "Application Insights OTLP enablement must finish and expose all three native ingestion endpoints."
    }
  }
}

data "azapi_resource" "gateway_telemetry_rule" {
  type                   = "Microsoft.Insights/dataCollectionRules@2024-03-11"
  resource_id            = local.gateway_telemetry.DataCollectionRuleResourceId
  response_export_values = ["properties.dataCollectionEndpointId"]
}

data "azurerm_monitor_workspace" "gateway" {
  name                = split("/", local.gateway_telemetry.AzureMonitorWorkspaceResourceId)[8]
  resource_group_name = split("/", local.gateway_telemetry.AzureMonitorWorkspaceResourceId)[4]
}

resource "azurerm_role_assignment" "gateway_telemetry" {
  scope                = local.gateway_telemetry.DataCollectionRuleResourceId
  role_definition_name = "Monitoring Metrics Publisher"
  principal_id         = azapi_resource.gateway.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}

resource "azapi_resource_action" "application_insights_otlp" {
  type        = "Microsoft.Insights/components@2020-02-02-preview"
  resource_id = azurerm_application_insights.this.id
  method      = "PATCH"
  body = {
    properties = {
      AzureMonitorWorkspaceIngestionMode = "Enabled"
    }
  }

  lifecycle {
    replace_triggered_by = [azurerm_application_insights.this]
  }
}

resource "azurerm_role_assignment" "gateway_metrics_readers" {
  for_each = var.user_object_ids

  scope                = data.azurerm_monitor_workspace.gateway.id
  role_definition_name = "Monitoring Data Reader"
  principal_id         = each.value
  principal_type       = "User"
}

resource "azapi_resource" "gateway_telemetry" {
  type                      = "Microsoft.ApiManagement/aigateways/workspaces/telemetryExporters@2026-11-01"
  name                      = "azure-monitor"
  parent_id                 = local.gateway_workspace_id
  schema_validation_enabled = false

  body = {
    properties = {
      telemetryExporterType = "OpenTelemetry"
      payloadCapture        = var.capture_prompt_content
      openTelemetry = {
        logsEndpoint    = { url = local.gateway_telemetry.OTLPLogsEndpoint }
        tracesEndpoint  = { url = local.gateway_telemetry.OTLPTracesEndpoint }
        metricsEndpoint = { url = local.gateway_telemetry.OTLPMetricsEndpoint }
      }
      authentication = {
        managedIdentity = {
          resource = "https://monitor.azure.com/"
        }
      }
    }
  }

  depends_on = [
    azurerm_role_assignment.gateway_telemetry,
    azapi_resource_action.application_insights_otlp,
  ]
}

resource "azurerm_role_assignment" "ui_telemetry" {
  scope                = azurerm_application_insights.this.id
  role_definition_name = "Monitoring Metrics Publisher"
  principal_id         = azurerm_user_assigned_identity.ui.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "agent_telemetry" {
  for_each = azapi_data_plane_resource.agent

  scope                = azurerm_application_insights.this.id
  role_definition_name = "Monitoring Metrics Publisher"
  principal_id         = each.value.output.instance_identity.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "foundry_telemetry" {
  for_each = local.foundry_telemetry_principals

  scope                = azurerm_application_insights.this.id
  role_definition_name = "Monitoring Metrics Publisher"
  principal_id         = each.value
  principal_type       = "ServicePrincipal"
}

resource "azapi_resource" "foundry_application_insights" {
  type                      = "Microsoft.CognitiveServices/accounts/connections@2025-06-01"
  name                      = "application-insights"
  parent_id                 = azapi_resource.foundry.id
  schema_validation_enabled = false
  retry                     = local.foundry_retry

  body = {
    properties = {
      category      = "AppInsights"
      authType      = "ProjectManagedIdentity"
      target        = azurerm_application_insights.this.id
      isSharedToAll = true
      metadata = {
        ApiType                             = "Azure"
        ResourceId                          = azurerm_application_insights.this.id
        ApplicationInsightsConnectionString = local.application_insights_connection_string
      }
    }
  }

  depends_on = [azapi_resource.model, azurerm_role_assignment.foundry_telemetry]
}

data "azurerm_monitor_diagnostic_categories" "this" {
  for_each = local.diagnostic_resources

  resource_id = each.value
}

resource "azurerm_monitor_diagnostic_setting" "this" {
  for_each = local.diagnostic_resources

  name                           = "shared-log-analytics"
  target_resource_id             = each.value
  log_analytics_workspace_id     = azurerm_log_analytics_workspace.this.id
  log_analytics_destination_type = each.key == "cosmos" ? "Dedicated" : null

  dynamic "enabled_log" {
    for_each = contains(data.azurerm_monitor_diagnostic_categories.this[each.key].log_category_groups, "allLogs") ? ["allLogs"] : []
    content {
      category_group = enabled_log.value
    }
  }

  dynamic "enabled_log" {
    for_each = contains(data.azurerm_monitor_diagnostic_categories.this[each.key].log_category_groups, "allLogs") ? toset([]) : data.azurerm_monitor_diagnostic_categories.this[each.key].log_category_types
    content {
      category = enabled_log.value
    }
  }

  dynamic "enabled_metric" {
    for_each = data.azurerm_monitor_diagnostic_categories.this[each.key].metrics
    content {
      category = enabled_metric.value
    }
  }
}
