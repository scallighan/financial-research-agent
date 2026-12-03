resource "random_string" "suffix" {
  length  = 6
  upper   = false
  special = false
}

locals {
  name             = "fra${random_string.suffix.result}"
  foundry_name     = "ai-${local.name}"
  project_name     = "research"
  foundry_endpoint = "https://${local.foundry_name}.services.ai.azure.com"
  project_endpoint = "${local.foundry_endpoint}/api/projects/${local.project_name}"
  ui_name          = "ui-${local.name}"
  ui_app_name      = "${local.ui_name}-private"
  ui_origin        = "https://${local.ui_app_name}.${azurerm_container_app_environment.ui.default_domain}"
  deploy_agents    = var.agent_image_uri != ""
  deploy_ui        = var.ui_image_uri != ""
  agent_names = {
    planner     = "financial-planner"
    company     = "financial-company"
    fundamental = "financial-fundamental"
    knowledge   = "financial-knowledge"
    forecaster  = "financial-forecaster"
    report      = "financial-report"
  }
  agent_environment = {
    for role, name in local.agent_names : role => merge(
      {
        RESEARCH_AGENT_ROLE       = role
        AZURE_AI_PROJECT_ENDPOINT = local.project_endpoint
        AI_GATEWAY_MODEL_ENDPOINT = var.ai_gateway_model_endpoint
        AI_GATEWAY_MODEL          = var.ai_gateway_model
        OTEL_SERVICE_NAME         = name
      },
      local.agent_telemetry_environment,
      contains(["company", "fundamental"], role) ? {
        WEBIQ_TOOLBOX_ENDPOINT        = var.webiq_toolbox_endpoint
        AI_GATEWAY_WEBIQ_MCP_ENDPOINT = var.gateway_webiq_mcp_endpoint
      } : {},
      contains(["knowledge", "forecaster"], role) ? {
        WORKIQ_TOOLBOX_ENDPOINT        = var.workiq_toolbox_endpoint
        AI_GATEWAY_WORKIQ_MCP_ENDPOINT = var.gateway_workiq_mcp_endpoint
      } : {},
      role == "forecaster" ? {
        RESEARCH_SHAREPOINT_SITE_URL = var.forecaster_sharepoint_site_url
      } : {},
    )
  }
  foundry_retry = {
    error_message_regex = [
      "(?i)Another operation is in progress",
      "(?is)CannotDeleteResource.*nested resources",
      "(?is)RequestConflict.*provisioning state is not terminal",
    ]
    interval_seconds     = 5
    max_interval_seconds = 30
  }
  tags = {
    managed_by = "terraform"
    repo       = var.gh_repo
    workload   = "financial-research-agent"
  }
}

resource "azurerm_resource_group" "this" {
  name     = "rg-${local.name}"
  location = var.location
  tags     = local.tags
}

resource "azurerm_container_registry" "this" {
  name                = "acr${local.name}"
  resource_group_name = azurerm_resource_group.this.name
  location            = azurerm_resource_group.this.location
  sku                 = "Basic"
  admin_enabled       = false
  tags                = local.tags
}

resource "azurerm_log_analytics_workspace" "this" {
  name                = "log-${local.name}"
  resource_group_name = azurerm_resource_group.this.name
  location            = azurerm_resource_group.this.location
  sku                 = "PerGB2018"
  retention_in_days   = var.telemetry_retention_days
  tags                = local.tags
}
