resource "azapi_data_plane_resource" "agent" {
  for_each = local.deploy_agents ? local.agent_names : {}

  type      = "Microsoft.Foundry/agents@v1"
  name      = each.value
  parent_id = trimprefix(local.project_endpoint, "https://")
  delete_query_parameters = {
    force = ["true"]
  }

  body = {
    name = each.value
    definition = {
      kind = "hosted"
      container_configuration = {
        image = var.agent_image_uri
      }
      cpu    = var.agent_cpu
      memory = var.agent_memory
      protocol_versions = [{
        protocol = "responses"
        version  = "2.0.0"
      }]
      environment_variables = local.agent_environment[each.key]
    }
  }

  response_export_values = ["versions.latest.version", "instance_identity.principal_id", "instance_identity.client_id"]

  depends_on = [
    azapi_resource.registry,
    azurerm_role_assignment.project_foundry,
    azurerm_role_assignment.deployer_project_manager,
    azurerm_role_assignment.deployer_foundry,
    azapi_resource.gateway_alias,
    azapi_resource.gateway_telemetry,
    azapi_resource.foundry_application_insights,
    azurerm_role_assignment.toolbox_gateway_public,
    azurerm_role_assignment.users_gateway_workplace,
  ]
}

resource "azurerm_role_assignment" "agent_foundry" {
  for_each = azapi_data_plane_resource.agent

  scope                = azapi_resource.project.id
  role_definition_name = "Foundry User"
  principal_id         = each.value.output.instance_identity.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "external_toolbox" {
  for_each = local.deploy_agents ? {
    for role, scope in {
      company     = var.webiq_toolbox_project_id
      fundamental = var.webiq_toolbox_project_id
      knowledge   = var.workiq_toolbox_project_id
      forecaster  = var.workiq_toolbox_project_id
    } : role => scope if scope != null
  } : {}

  scope                = each.value
  role_definition_name = "Foundry User"
  principal_id         = azapi_data_plane_resource.agent[each.key].output.instance_identity.principal_id
  principal_type       = "ServicePrincipal"
}
