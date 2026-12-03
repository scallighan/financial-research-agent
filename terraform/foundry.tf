resource "azapi_resource" "foundry" {
  type                      = "Microsoft.CognitiveServices/accounts@2026-05-01"
  name                      = local.foundry_name
  parent_id                 = azurerm_resource_group.this.id
  location                  = azurerm_resource_group.this.location
  schema_validation_enabled = false
  retry                     = local.foundry_retry
  tags                      = local.tags

  body = {
    kind     = "AIServices"
    sku      = { name = "S0" }
    identity = { type = "SystemAssigned" }
    properties = {
      allowProjectManagement = true
      disableLocalAuth       = true
      customSubDomainName    = local.foundry_name
      publicNetworkAccess    = "Enabled"
      networkInjections = [{
        scenario                   = "agent"
        subnetArmId                = ""
        useMicrosoftManagedNetwork = true
      }]
    }
  }

  response_export_values = ["identity.principalId"]
}

resource "azurerm_role_assignment" "foundry_network" {
  scope                = azapi_resource.foundry.id
  role_definition_name = "Azure AI Enterprise Network Connection Approver"
  principal_id         = azapi_resource.foundry.output.identity.principalId
  principal_type       = "ServicePrincipal"
}

# This settings endpoint has no ARM ID in its response.
resource "azapi_resource_action" "managed_network" {
  type        = "Microsoft.CognitiveServices/accounts/managedNetworks@2025-10-01-preview"
  resource_id = "${azapi_resource.foundry.id}/managedNetworks/default"
  method      = "PUT"
  when        = "apply"
  retry       = local.foundry_retry

  body = {
    properties = {
      managedNetwork = {
        isolationMode      = "AllowInternetOutbound"
        managedNetworkKind = "V2"
      }
    }
  }

  depends_on = [azurerm_role_assignment.foundry_network]
}

resource "azapi_resource" "project" {
  type                      = "Microsoft.CognitiveServices/accounts/projects@2025-06-01"
  name                      = local.project_name
  parent_id                 = azapi_resource.foundry.id
  location                  = azurerm_resource_group.this.location
  schema_validation_enabled = false
  retry                     = local.foundry_retry

  body = {
    sku      = { name = "S0" }
    identity = { type = "SystemAssigned" }
    properties = {
      displayName = "Financial Research"
      description = "Planner with separate public and workplace research agents."
    }
  }

  response_export_values = ["identity.principalId"]
  depends_on             = [azapi_resource_action.managed_network]
}

resource "azapi_resource" "model" {
  type                      = "Microsoft.CognitiveServices/accounts/deployments@2024-10-01"
  name                      = var.chat_model
  parent_id                 = azapi_resource.foundry.id
  schema_validation_enabled = false
  retry                     = local.foundry_retry

  body = {
    sku = {
      name     = var.chat_model_sku
      capacity = var.chat_model_capacity
    }
    properties = {
      model = {
        format  = "OpenAI"
        name    = var.chat_model
        version = var.chat_model_version
      }
      versionUpgradeOption = "NoAutoUpgrade"
      raiPolicyName        = "Microsoft.Default"
    }
  }

  # Foundry serializes account and child mutations.
  depends_on = [azapi_resource.project]
}

resource "azurerm_role_assignment" "project_acr" {
  scope                = azurerm_container_registry.this.id
  role_definition_name = "AcrPull"
  principal_id         = azapi_resource.project.output.identity.principalId
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "project_foundry" {
  scope                = azapi_resource.foundry.id
  role_definition_name = "Foundry User"
  principal_id         = azapi_resource.project.output.identity.principalId
  principal_type       = "ServicePrincipal"
}

resource "azapi_resource" "registry" {
  type                      = "Microsoft.CognitiveServices/accounts/projects/connections@2025-06-01"
  name                      = "agent-images"
  parent_id                 = azapi_resource.project.id
  schema_validation_enabled = false
  retry                     = local.foundry_retry

  body = {
    properties = {
      category      = "ContainerRegistry"
      target        = azurerm_container_registry.this.login_server
      authType      = "ManagedIdentity"
      isSharedToAll = false
      credentials = {
        clientId   = azapi_resource.project.output.identity.principalId
        resourceId = azurerm_container_registry.this.id
      }
      metadata = {
        ApiType    = "Azure"
        ResourceId = azurerm_container_registry.this.id
      }
    }
  }

  depends_on = [azurerm_role_assignment.project_acr, azapi_resource.model]
}

resource "azurerm_role_assignment" "deployer_project_manager" {
  scope                = azapi_resource.project.id
  role_definition_name = "Foundry Project Manager"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_role_assignment" "deployer_foundry" {
  scope                = azapi_resource.project.id
  role_definition_name = "Foundry User"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_role_assignment" "deployer_acr" {
  scope                = azurerm_container_registry.this.id
  role_definition_name = "AcrPush"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_role_assignment" "users_foundry" {
  for_each = var.user_object_ids

  scope                = azapi_resource.project.id
  role_definition_name = "Foundry User"
  principal_id         = each.value
  principal_type       = "User"
}

resource "azurerm_role_assignment" "tenant_users_foundry" {
  for_each             = setsubtract(local.tenant_research_user_ids, toset([data.azurerm_client_config.current.object_id]))
  scope                = azapi_resource.project.id
  role_definition_name = "Foundry User"
  principal_id         = each.value
  principal_type       = "User"
}
