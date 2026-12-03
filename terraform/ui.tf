locals {
  api_environment = merge(local.telemetry_environment, {
    AZURE_TENANT_ID          = data.azurerm_client_config.current.tenant_id
    API_CLIENT_ID            = azuread_application.api.client_id
    BROWSER_CLIENT_ID        = azuread_application.browser.client_id
    AZURE_CLIENT_ID          = azurerm_user_assigned_identity.ui.client_id
    FOUNDRY_PROJECT_ENDPOINT = local.project_endpoint
    COSMOS_ENDPOINT          = azurerm_cosmosdb_account.this.endpoint
    COSMOS_DATABASE          = azurerm_cosmosdb_sql_database.research.name
    COSMOS_CONTAINER         = azurerm_cosmosdb_sql_container.runs.name
    AGENT_PLANNER            = local.agent_names.planner
    AGENT_COMPANY            = local.agent_names.company
    AGENT_FUNDAMENTAL        = local.agent_names.fundamental
    AGENT_KNOWLEDGE          = local.agent_names.knowledge
    AGENT_FORECASTER         = local.agent_names.forecaster
    AGENT_REPORT             = local.agent_names.report
    OTEL_SERVICE_NAME        = "financial-research-api"
  })
}

resource "azurerm_container_app_environment" "ui" {
  name                               = "cae-${local.name}-private"
  resource_group_name                = azurerm_resource_group.this.name
  location                           = azurerm_resource_group.this.location
  log_analytics_workspace_id         = azurerm_log_analytics_workspace.this.id
  infrastructure_subnet_id           = azurerm_subnet.app.id
  infrastructure_resource_group_name = "ME_cae-${local.name}-private_${azurerm_resource_group.this.name}_${azurerm_resource_group.this.location}"
  tags                               = local.tags

  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [
    azurerm_nat_gateway_public_ip_association.app,
    azurerm_subnet_nat_gateway_association.app,
  ]
}

resource "azurerm_container_app" "ui" {
  count = local.deploy_ui ? 1 : 0

  name                         = local.ui_app_name
  resource_group_name          = azurerm_resource_group.this.name
  container_app_environment_id = azurerm_container_app_environment.ui.id
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.ui.id]
  }

  registry {
    server   = azurerm_container_registry.this.login_server
    identity = azurerm_user_assigned_identity.ui.id
  }

  ingress {
    external_enabled           = true
    allow_insecure_connections = false
    target_port                = 8000
    transport                  = "http"
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = 1
    max_replicas = 2
    container {
      name   = "ui-api"
      image  = var.ui_image_uri
      cpu    = 0.5
      memory = "1Gi"

      dynamic "env" {
        for_each = local.api_environment
        content {
          name  = env.key
          value = env.value
        }
      }

      readiness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/healthz"
      }
    }
  }

  depends_on = [
    azurerm_private_endpoint.cosmos,
    azurerm_private_dns_zone_virtual_network_link.cosmos,
    azurerm_role_assignment.ui_acr,
    azurerm_role_assignment.ui_telemetry,
    azurerm_cosmosdb_sql_role_assignment.ui,
    azuread_application_identifier_uri.api,
    azuread_service_principal.api,
    azuread_service_principal.browser,
    azuread_application_pre_authorized.browser,
    azuread_application_federated_identity_credential.ui,
  ]

  lifecycle {
    create_before_destroy = true
  }
}
