data "azuread_service_principal" "foundry" {
  client_id = "18a66f5f-dbdf-4c17-9dd7-1634712a9cbe"
}

data "azuread_users" "tenant_research_users" {
  count      = var.allow_all_tenant_users ? 1 : 0
  return_all = true
}

locals {
  tenant_research_user_ids = var.allow_all_tenant_users ? setsubtract(
    toset(data.azuread_users.tenant_research_users[0].object_ids), var.user_object_ids
  ) : toset([])
}

resource "random_uuid" "api_scope" {}

resource "azuread_application" "api" {
  display_name     = "${local.name}-api"
  sign_in_audience = "AzureADMyOrg"
  owners           = [data.azurerm_client_config.current.object_id]

  api {
    requested_access_token_version = 2
    oauth2_permission_scope {
      id                         = random_uuid.api_scope.result
      value                      = "access_as_user"
      type                       = "User"
      enabled                    = true
      admin_consent_display_name = "Use financial research"
      admin_consent_description  = "Call the financial research API as the signed-in user."
      user_consent_display_name  = "Use financial research"
      user_consent_description   = "Call the financial research API as you."
    }
  }

  required_resource_access {
    resource_app_id = data.azuread_service_principal.foundry.client_id
    resource_access {
      id   = data.azuread_service_principal.foundry.oauth2_permission_scope_ids["user_impersonation"]
      type = "Scope"
    }
  }

  lifecycle {
    ignore_changes = [identifier_uris]
  }
}

resource "azuread_application_identifier_uri" "api" {
  application_id = azuread_application.api.id
  identifier_uri = "api://${azuread_application.api.client_id}"
}

resource "azuread_service_principal" "api" {
  client_id = azuread_application.api.client_id
}

resource "azuread_application" "browser" {
  display_name     = "${local.name}-browser"
  sign_in_audience = "AzureADMyOrg"
  owners           = [data.azurerm_client_config.current.object_id]

  single_page_application {
    redirect_uris = setunion(["${local.ui_origin}/"], var.ui_additional_redirect_uris)
  }

  required_resource_access {
    resource_app_id = azuread_application.api.client_id
    resource_access {
      id   = random_uuid.api_scope.result
      type = "Scope"
    }
  }
}

resource "azuread_service_principal" "browser" {
  client_id = azuread_application.browser.client_id
}

resource "azuread_application_pre_authorized" "browser" {
  application_id       = azuread_application.api.id
  authorized_client_id = azuread_application.browser.client_id
  permission_ids       = [random_uuid.api_scope.result]
}

resource "azurerm_user_assigned_identity" "ui" {
  name                = "mi-${local.ui_name}"
  resource_group_name = azurerm_resource_group.this.name
  location            = azurerm_resource_group.this.location
  tags                = local.tags
}

# MSAL uses a managed-identity token as its confidential-client assertion.
resource "azuread_application_federated_identity_credential" "ui" {
  application_id = azuread_application.api.id
  display_name   = "ui-managed-identity"
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = "https://login.microsoftonline.com/${data.azurerm_client_config.current.tenant_id}/v2.0"
  subject        = azurerm_user_assigned_identity.ui.principal_id
}

resource "azurerm_role_assignment" "ui_acr" {
  scope                = azurerm_container_registry.this.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.ui.principal_id
  principal_type       = "ServicePrincipal"
}
