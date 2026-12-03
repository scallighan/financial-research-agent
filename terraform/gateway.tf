locals {
  gateway_workspace_id = "${azapi_resource.gateway.id}/workspaces/default"
  gateway_roles = {
    models_user = "a6b68e3d-a1f0-4c60-8678-237c050cf4ea"
    tools_user  = "dce03f8d-857f-4e40-a90d-67770fa6ecd2"
  }
}

# This is the new AI Gateway resource, not Microsoft.ApiManagement/service.
resource "azapi_resource" "gateway" {
  type                      = "Microsoft.ApiManagement/aigateways@2026-11-01"
  name                      = "aig-${local.name}"
  parent_id                 = azurerm_resource_group.this.id
  location                  = coalesce(var.gateway_location, var.location)
  schema_validation_enabled = false
  response_export_values    = ["properties.frontend.defaultHostname"]
  tags                      = local.tags

  identity {
    type         = "SystemAssigned, UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.gateway_exchange.id]
  }

  body = {
    sku = { name = "Standard" }
    properties = {
      publicNetworkAccess = "Enabled"
    }
  }
}

resource "azurerm_role_assignment" "gateway_foundry" {
  scope                = azapi_resource.foundry.id
  role_definition_name = "Foundry User"
  principal_id         = azapi_resource.gateway.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}

# The default workspace is service-created and read-only.
resource "azapi_resource" "gateway_foundry_provider" {
  type                      = "Microsoft.ApiManagement/aigateways/workspaces/modelProviders@2026-11-01"
  name                      = "foundry"
  parent_id                 = local.gateway_workspace_id
  schema_validation_enabled = false

  body = {
    properties = {
      displayName       = "Financial research Foundry"
      modelProviderType = "Foundry"
      foundry = {
        resourceIds = [azapi_resource.foundry.id]
        endpoint    = { url = "${local.foundry_endpoint}/openai" }
      }
      authentication = {
        managedIdentity = {
          resource = "https://cognitiveservices.azure.com/"
        }
      }
    }
  }

  depends_on = [azurerm_role_assignment.gateway_foundry, azapi_resource.model]
}

resource "azapi_resource" "gateway_model" {
  type                      = "Microsoft.ApiManagement/aigateways/workspaces/modelProviders/models@2026-11-01"
  name                      = "financial-chat"
  parent_id                 = azapi_resource.gateway_foundry_provider.id
  schema_validation_enabled = false

  body = {
    properties = {
      displayName        = var.chat_model
      supportedEndpoints = ["/v1/responses", "/v1/chat/completions"]
      deployment = {
        resourceId   = azapi_resource.model.id
        modelName    = azapi_resource.model.name
        modelVersion = var.chat_model_version
      }
    }
  }
}

resource "azapi_resource" "gateway_alias" {
  type                      = "Microsoft.ApiManagement/aigateways/workspaces/aliases@2026-11-01"
  name                      = "financial-chat"
  parent_id                 = local.gateway_workspace_id
  schema_validation_enabled = false

  body = {
    properties = {
      aliasName = var.gateway_model_alias
      backendModels = [{
        resourceId = azapi_resource.gateway_model.id
        priority   = 0
        weight     = 100
      }]
    }
  }
}

resource "azurerm_role_assignment" "agent_gateway_models" {
  for_each = azapi_data_plane_resource.agent

  scope              = azapi_resource.gateway_alias.id
  role_definition_id = "/subscriptions/${var.subscription_id}/providers/Microsoft.Authorization/roleDefinitions/${local.gateway_roles.models_user}"
  principal_id       = each.value.output.instance_identity.principal_id
  principal_type     = "ServicePrincipal"
}

# Foundry calls remote MCP connections with the toolbox project's identity.
resource "azurerm_role_assignment" "toolbox_gateway_public" {
  scope              = var.manage_iq_connections ? azapi_resource.gateway_webiq[0].id : coalesce(var.gateway_webiq_tool_server_id, local.gateway_workspace_id)
  role_definition_id = "/subscriptions/${var.subscription_id}/providers/Microsoft.Authorization/roleDefinitions/${local.gateway_roles.tools_user}"
  principal_id       = coalesce(var.webiq_toolbox_project_principal_id, azapi_resource.project.output.identity.principalId)
  principal_type     = "ServicePrincipal"
}

resource "azurerm_role_assignment" "users_gateway_workplace" {
  for_each = var.user_object_ids

  scope              = var.manage_iq_connections ? azapi_resource.gateway_workiq[0].id : coalesce(var.gateway_workiq_tool_server_id, local.gateway_workspace_id)
  role_definition_id = "/subscriptions/${var.subscription_id}/providers/Microsoft.Authorization/roleDefinitions/${local.gateway_roles.tools_user}"
  principal_id       = each.value
  principal_type     = "User"
}

resource "azurerm_role_assignment" "tenant_users_gateway_workplace" {
  for_each           = local.tenant_research_user_ids
  scope              = var.manage_iq_connections ? azapi_resource.gateway_workiq[0].id : coalesce(var.gateway_workiq_tool_server_id, local.gateway_workspace_id)
  role_definition_id = "/subscriptions/${var.subscription_id}/providers/Microsoft.Authorization/roleDefinitions/${local.gateway_roles.tools_user}"
  principal_id       = each.value
  principal_type     = "User"
}

data "azuread_service_principal" "workiq" {
  client_id = var.workiq_backend_application_id

  lifecycle {
    postcondition {
      condition     = contains(self.service_principal_names, "api://workiq.svc.cloud.microsoft")
      error_message = "workiq_backend_application_id must identify the tenant's WorkIQ API (api://workiq.svc.cloud.microsoft). Complete WorkIQ onboarding first."
    }
  }
}

resource "random_uuid" "gateway_federation_scope" {}

resource "azuread_application" "gateway_exchange" {
  display_name     = "${local.name}-workiq-exchange"
  sign_in_audience = "AzureADMyOrg"
  owners           = [data.azurerm_client_config.current.object_id]

  api {
    requested_access_token_version = 2
    oauth2_permission_scope {
      id                         = random_uuid.gateway_federation_scope.result
      value                      = "FederationApp.Access"
      type                       = "Admin"
      enabled                    = true
      admin_consent_display_name = "Exchange gateway user tokens"
      admin_consent_description  = "Allow Azure AI Gateway to exchange delegated user tokens for WorkIQ."
    }
  }

  required_resource_access {
    resource_app_id = data.azuread_service_principal.workiq.client_id
    resource_access {
      id   = data.azuread_service_principal.workiq.oauth2_permission_scope_ids["WorkIQAgent.Ask"]
      type = "Scope"
    }
  }

  lifecycle {
    ignore_changes = [identifier_uris]
  }
}

resource "azuread_application_identifier_uri" "gateway_exchange" {
  application_id = azuread_application.gateway_exchange.id
  identifier_uri = "api://${azuread_application.gateway_exchange.client_id}"
}

resource "azuread_service_principal" "gateway_exchange" {
  client_id = azuread_application.gateway_exchange.client_id
}

resource "azuread_application_pre_authorized" "gateway_exchange" {
  application_id       = azuread_application.gateway_exchange.id
  authorized_client_id = "18550318-e177-4205-a743-6816d6fcdc3f"
  permission_ids       = [random_uuid.gateway_federation_scope.result]
}

resource "azurerm_user_assigned_identity" "gateway_exchange" {
  name                = "mi-${local.name}-workiq-exchange"
  resource_group_name = azurerm_resource_group.this.name
  location            = coalesce(var.gateway_location, var.location)
  tags                = local.tags
}

resource "azuread_application_federated_identity_credential" "gateway_exchange" {
  application_id = azuread_application.gateway_exchange.id
  display_name   = "gateway-workiq-exchange"
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = "https://login.microsoftonline.com/${data.azurerm_client_config.current.tenant_id}/v2.0"
  subject        = azurerm_user_assigned_identity.gateway_exchange.principal_id
}
