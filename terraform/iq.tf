locals {
  managed_gateway_base = "https://${azapi_resource.gateway.output.properties.frontend.defaultHostname}/default/toolservers"
  managed_webiq_url    = "${local.managed_gateway_base}/webiq/mcp"
  managed_workiq_url   = "${local.managed_gateway_base}/workiq/mcp"
  webiq_backend = {
    id        = "webiq"
    kind      = "mcp"
    mode      = "failClosed"
    namespace = ""
    tools     = ["web", "news", "browse"]
    mcp = {
      endpoint  = { url = "https://api.microsoft.ai/v3/mcp" }
      transport = "streamableHttp"
    }
  }
}

resource "azapi_resource" "gateway_webiq" {
  count                     = var.manage_iq_connections ? 1 : 0
  type                      = "Microsoft.ApiManagement/aigateways/workspaces/toolServers@2026-11-01"
  name                      = "webiq"
  parent_id                 = local.gateway_workspace_id
  schema_validation_enabled = false
  response_export_values    = ["id"]
  body = {
    properties = {
      displayName          = "Web IQ financial research"
      toolServerType       = "mcp"
      accessState          = "active"
      path                 = "toolservers/webiq"
      subscriptionRequired = false
      versions             = ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
      endpoints            = [local.webiq_backend]
    }
  }
  # Include the complete endpoint: JSON merge-patch replaces arrays.
  sensitive_body = {
    properties = {
      endpoints = [merge(local.webiq_backend, {
        authentication = { headers = [{ name = "x-apikey", value = var.webiq_api_key }] }
      })]
    }
  }
}

resource "azapi_resource" "gateway_workiq" {
  count                     = var.manage_iq_connections ? 1 : 0
  type                      = "Microsoft.ApiManagement/aigateways/workspaces/toolServers@2026-11-01"
  name                      = "workiq"
  parent_id                 = local.gateway_workspace_id
  schema_validation_enabled = false
  response_export_values    = ["id"]
  body = {
    properties = {
      displayName          = "Work IQ delegated research"
      toolServerType       = "mcp"
      accessState          = "active"
      path                 = "toolservers/workiq"
      subscriptionRequired = false
      versions             = ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
      endpoints = [{
        id        = "workiq"
        kind      = "mcp"
        mode      = "failClosed"
        namespace = ""
        tools     = ["retrieve", "fetch", "get_schema", "search_paths"]
        mcp = {
          endpoint  = { url = "https://workiq.svc.cloud.microsoft/mcp" }
          transport = "streamableHttp"
        }
        authentication = {
          oauth2 = {
            grantType = "tokenExchange"
            tokenExchange = {
              profile = "entraOnBehalfOf"
              scopes  = ["api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask"]
              federatedClientApplication = {
                applicationId = azuread_application.gateway_exchange.client_id
                appCredential = {
                  type     = "userAssignedManagedIdentity"
                  clientId = azurerm_user_assigned_identity.gateway_exchange.client_id
                }
              }
            }
          }
        }
      }]
    }
  }
  depends_on = [
    azuread_application_federated_identity_credential.gateway_exchange,
    azuread_application_pre_authorized.gateway_exchange,
  ]
}

data "azuread_service_principal" "gateway" {
  count     = var.manage_iq_connections ? 1 : 0
  client_id = "18550318-e177-4205-a743-6816d6fcdc3f"
}

resource "azuread_application" "toolbox_oauth" {
  count            = var.manage_iq_connections ? 1 : 0
  display_name     = "${local.name}-toolbox-oauth"
  sign_in_audience = "AzureADMyOrg"
  owners           = [data.azurerm_client_config.current.object_id]
  required_resource_access {
    resource_app_id = data.azuread_service_principal.gateway[0].client_id
    resource_access {
      id   = data.azuread_service_principal.gateway[0].oauth2_permission_scope_ids["Data.All"]
      type = "Scope"
    }
  }
  lifecycle {
    ignore_changes = [web]
  }
}

resource "azuread_service_principal" "toolbox_oauth" {
  count     = var.manage_iq_connections ? 1 : 0
  client_id = azuread_application.toolbox_oauth[0].client_id
}

resource "azuread_application_password" "toolbox_oauth" {
  count          = var.manage_iq_connections ? 1 : 0
  application_id = azuread_application.toolbox_oauth[0].id
  display_name   = "foundry-toolbox"
}

resource "azapi_resource" "webiq_connection" {
  count                     = var.manage_iq_connections ? 1 : 0
  type                      = "Microsoft.CognitiveServices/accounts/projects/connections@2025-06-01"
  name                      = "webiq-gateway"
  parent_id                 = azapi_resource.project.id
  schema_validation_enabled = false
  response_export_values    = ["id"]
  body = {
    properties = {
      category      = "RemoteTool"
      authType      = "ProjectManagedIdentity"
      audience      = "https://ai.gateway.azure.com"
      target        = local.managed_webiq_url
      isSharedToAll = false
      metadata      = { type = "custom_MCP" }
    }
  }
  depends_on = [azapi_resource.gateway_webiq]
}

resource "azapi_resource" "workiq_connection" {
  count                     = var.manage_iq_connections ? 1 : 0
  type                      = "Microsoft.CognitiveServices/accounts/projects/connections@2025-06-01"
  name                      = "workiq-gateway"
  parent_id                 = azapi_resource.project.id
  schema_validation_enabled = false
  response_export_values    = ["properties.redirectUrl"]
  body = {
    properties = {
      category         = "RemoteTool"
      authType         = "OAuth2"
      target           = local.managed_workiq_url
      isSharedToAll    = false
      metadata         = { type = "custom_MCP" }
      authorizationUrl = "https://login.microsoftonline.com/${data.azurerm_client_config.current.tenant_id}/oauth2/v2.0/authorize"
      tokenUrl         = "https://login.microsoftonline.com/${data.azurerm_client_config.current.tenant_id}/oauth2/v2.0/token"
      refreshUrl       = "https://login.microsoftonline.com/${data.azurerm_client_config.current.tenant_id}/oauth2/v2.0/token"
      scopes           = ["https://ai.gateway.azure.com/Data.All", "offline_access"]
      credentials      = { clientId = azuread_application.toolbox_oauth[0].client_id }
    }
  }
  sensitive_body = {
    properties = {
      credentials = { clientSecret = azuread_application_password.toolbox_oauth[0].value }
    }
  }
  depends_on = [azapi_resource.gateway_workiq]
}

resource "azuread_application_redirect_uris" "toolbox_oauth" {
  count          = var.manage_iq_connections ? 1 : 0
  application_id = azuread_application.toolbox_oauth[0].id
  type           = "Web"
  redirect_uris  = [azapi_resource.workiq_connection[0].output.properties.redirectUrl]
}
