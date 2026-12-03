mock_provider "azurerm" {}
mock_provider "azapi" {}
mock_provider "azuread" {}
mock_provider "random" {}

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

variables {
  subscription_id               = "66666666-6666-4666-8666-666666666666"
  chat_model                    = "test-chat"
  chat_model_version            = "test-version"
  workiq_backend_application_id = "44444444-4444-4444-8444-444444444444"
}

run "bootstrap_without_runtime_routes" {
  command = plan

  assert {
    condition     = length(azapi_data_plane_resource.agent) == 0 && local.agent_environment.company.AI_GATEWAY_MODEL_ENDPOINT == ""
    error_message = "Stage one must permit missing runtime routes without deploying agents."
  }

  assert {
    condition = (
      length(data.azuread_users.tenant_research_users) == 0 &&
      length(azurerm_role_assignment.tenant_users_foundry) == 0 &&
      length(azurerm_role_assignment.tenant_users_gateway_workplace) == 0
    )
    error_message = "Tenant-wide access must remain opt-in."
  }

  assert {
    condition = (
      contains(keys(azapi_resource.gateway_foundry_provider.body.properties.foundry), "endpoint") &&
      contains(azapi_resource.gateway_model.body.properties.supportedEndpoints, "/v1/responses") &&
      alltrue([for endpoint in azapi_resource.gateway_model.body.properties.supportedEndpoints : startswith(endpoint, "/")])
    )
    error_message = "Gateway projection requires an explicit Foundry backend endpoint and root-relative model API paths."
  }
}

run "tenant_wide_access_discovers_users_and_scopes_runtime_roles" {
  command = plan

  variables {
    allow_all_tenant_users       = true
    gateway_workiq_tool_server_id = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.ApiManagement/aigateways/test/workspaces/default/toolServers/workiq"
    user_object_ids              = ["bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"]
  }

  override_data {
    target          = data.azuread_users.tenant_research_users[0]
    override_during = plan
    values = {
      object_ids = [
        "22222222-2222-4222-8222-222222222222",
        "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
      ]
    }
  }

  override_resource {
    target          = azapi_resource.project
    override_during = plan
    values = {
      id = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.CognitiveServices/accounts/research/projects/research"
      output = {
        identity = { principalId = "99999999-9999-4999-8999-999999999999" }
      }
    }
  }

  assert {
    condition = (
      data.azuread_users.tenant_research_users[0].return_all &&
      toset(keys(azurerm_role_assignment.tenant_users_foundry)) == toset(["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"]) &&
      toset(keys(azurerm_role_assignment.tenant_users_gateway_workplace)) == toset([
        "22222222-2222-4222-8222-222222222222", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
      ]) &&
      alltrue([for id, role in azurerm_role_assignment.tenant_users_foundry :
        role.principal_id == id && role.principal_type == "User" &&
        role.scope == azapi_resource.project.id && role.role_definition_name == "Foundry User"
      ]) &&
      alltrue([for id, role in azurerm_role_assignment.tenant_users_gateway_workplace :
        role.principal_id == id && role.principal_type == "User" &&
        role.scope == var.gateway_workiq_tool_server_id &&
        endswith(role.role_definition_id, local.gateway_roles.tools_user)
      ]) &&
      toset(keys(azurerm_role_assignment.gateway_metrics_readers)) == var.user_object_ids
    )
    error_message = "Discovered tenant users must receive only runtime roles, without duplicating existing/deployer grants or adding telemetry access."
  }
}

run "tenant_wide_access_rejects_workspace_fallback" {
  command = plan

  variables {
    allow_all_tenant_users = true
  }

  override_data {
    target = data.azuread_users.tenant_research_users[0]
    values = { object_ids = [] }
  }

  expect_failures = [var.allow_all_tenant_users]
}

run "reject_missing_routes_before_agent_deployment" {
  command = plan

  variables {
    agent_image_uri = "example.azurecr.io/financial-agent:unit-test"
  }

  expect_failures = [
    var.ai_gateway_model_endpoint,
    var.ai_gateway_model,
    var.gateway_webiq_mcp_endpoint,
    var.gateway_workiq_mcp_endpoint,
    var.webiq_toolbox_endpoint,
    var.workiq_toolbox_endpoint,
  ]
}

run "reject_upstream_urls_as_gateway_routes" {
  command = plan

  variables {
    ai_gateway_model_endpoint   = "https://upstream.openai.azure.com/openai/v1"
    ai_gateway_model            = "direct-upstream-deployment"
    gateway_webiq_mcp_endpoint  = "https://upstream.example.com/mcp"
    gateway_workiq_mcp_endpoint = "https://upstream.services.ai.azure.com/api/projects/research/toolboxes/workiq/mcp?api-version=v1"
    webiq_toolbox_endpoint      = "https://example.services.ai.azure.com/api/projects/research/toolboxes/public/mcp?api-version=v2"
  }

  expect_failures = [
    var.ai_gateway_model_endpoint,
    var.ai_gateway_model,
    var.gateway_webiq_mcp_endpoint,
    var.gateway_workiq_mcp_endpoint,
    var.webiq_toolbox_endpoint,
  ]
}

run "reject_external_public_project_without_caller_identity" {
  command = plan

  variables {
    webiq_toolbox_project_id = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/external/providers/Microsoft.CognitiveServices/accounts/tools/projects/public"
  }

  expect_failures = [var.webiq_toolbox_project_principal_id]
}

run "reject_sharepoint_library_view_as_site_scope" {
  command = plan

  variables {
    forecaster_sharepoint_site_url = "https://tenant.sharepoint.com/sites/FinancialResearch/Shared%20Documents/Forms/AllItems.aspx"
  }

  expect_failures = [var.forecaster_sharepoint_site_url]
}

run "gateway_configuration_preserves_role_isolation" {
  command = plan

  variables {
    agent_image_uri                    = "example.azurecr.io/financial-agent:unit-test"
    ai_gateway_model_endpoint          = "https://example.eastus2-01.ai.gateway.azure.com/default/models/openai/v1"
    ai_gateway_model                   = "financial-chat"
    gateway_webiq_mcp_endpoint         = "https://example.eastus2-01.ai.gateway.azure.com/default/toolservers/public/mcp"
    gateway_workiq_mcp_endpoint        = "https://example.eastus2-01.ai.gateway.azure.com/default/toolservers/workplace/mcp"
    webiq_toolbox_endpoint             = "https://example.services.ai.azure.com/api/projects/research/toolboxes/public/mcp?api-version=v1"
    workiq_toolbox_endpoint            = "https://example.services.ai.azure.com/api/projects/research/toolboxes/workplace/versions/1/mcp?api-version=v1"
    forecaster_sharepoint_site_url     = "https://tenant.sharepoint.com/sites/FinancialResearch"
    workiq_toolbox_project_id          = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/external/providers/Microsoft.CognitiveServices/accounts/tools/projects/workplace"
    webiq_toolbox_project_principal_id = "77777777-7777-4777-8777-777777777777"
  }

  assert {
    condition = (
      length(azapi_data_plane_resource.agent) == 6 &&
      alltrue([for agent in azapi_data_plane_resource.agent : toset(agent.delete_query_parameters.force) == toset(["true"])]) &&
      alltrue([for env in values(local.agent_environment) : env.AI_GATEWAY_MODEL == var.ai_gateway_model && env.AI_GATEWAY_MODEL_ENDPOINT == var.ai_gateway_model_endpoint && !contains(keys(env), "AZURE_AI_MODEL_DEPLOYMENT_NAME")]) &&
      !contains(keys(local.agent_environment.planner), "WEBIQ_TOOLBOX_ENDPOINT") &&
      !contains(keys(local.agent_environment.planner), "WORKIQ_TOOLBOX_ENDPOINT") &&
      alltrue([
        for role in ["planner", "report"] :
        !contains(keys(local.agent_environment[role]), "WEBIQ_TOOLBOX_ENDPOINT") &&
        !contains(keys(local.agent_environment[role]), "WORKIQ_TOOLBOX_ENDPOINT")
      ]) &&
      alltrue([
        for role in ["company", "fundamental"] :
        !contains(keys(local.agent_environment[role]), "AI_GATEWAY_WORKIQ_MCP_ENDPOINT") &&
        local.agent_environment[role].AI_GATEWAY_WEBIQ_MCP_ENDPOINT == var.gateway_webiq_mcp_endpoint
      ]) &&
      !contains(keys(local.agent_environment.knowledge), "AI_GATEWAY_WEBIQ_MCP_ENDPOINT") &&
      local.agent_environment.knowledge.AI_GATEWAY_WORKIQ_MCP_ENDPOINT == var.gateway_workiq_mcp_endpoint &&
      !contains(keys(local.agent_environment.forecaster), "WEBIQ_TOOLBOX_ENDPOINT") &&
      local.agent_environment.forecaster.AI_GATEWAY_WORKIQ_MCP_ENDPOINT == var.gateway_workiq_mcp_endpoint &&
      local.agent_environment.forecaster.RESEARCH_SHAREPOINT_SITE_URL == var.forecaster_sharepoint_site_url &&
      azurerm_role_assignment.external_toolbox["forecaster"].scope == var.workiq_toolbox_project_id &&
      alltrue([
        for role, env in local.agent_environment :
        role == "forecaster" || !contains(keys(env), "RESEARCH_SHAREPOINT_SITE_URL")
      ])
    )
    error_message = "Every agent must use the gateway model, while only its role's toolbox and expected gateway MCP URL are exposed."
  }

  assert {
    condition     = azurerm_role_assignment.toolbox_gateway_public.principal_id == var.webiq_toolbox_project_principal_id
    error_message = "Public remote MCP access must use the explicitly supplied toolbox project's identity."
  }
}

run "managed_iq_routes_preserve_backend_auth_and_tool_isolation" {
  command = plan

  variables {
    manage_iq_connections = true
    webiq_api_key         = "synthetic-test-key"
    user_object_ids       = ["22222222-2222-4222-8222-222222222222"]
  }

  override_data {
    target = data.azuread_service_principal.gateway[0]
    values = {
      client_id = "18550318-e177-4205-a743-6816d6fcdc3f"
      oauth2_permission_scope_ids = {
        "Data.All" = "88888888-8888-4888-8888-888888888888"
      }
    }
  }

  override_resource {
    target          = azapi_resource.gateway
    override_during = plan
    values = {
      id = "/subscriptions/66666666-6666-4666-8666-666666666666/resourceGroups/test/providers/Microsoft.ApiManagement/aigateways/test"
      output = {
        properties = {
          frontend = { defaultHostname = "published.westus-01.ai.gateway.azure.com" }
        }
      }
    }
  }

  override_resource {
    target          = azapi_resource.workiq_connection[0]
    override_during = plan
    values = {
      output = {
        properties = { redirectUrl = "https://global.consent.azure-apim.net/redirect/test-connector" }
      }
    }
  }

  assert {
    condition = (
      local.managed_webiq_url == "https://published.westus-01.ai.gateway.azure.com/default/toolservers/webiq/mcp" &&
      azapi_resource.webiq_connection[0].body.properties.authType == "ProjectManagedIdentity" &&
      azapi_resource.webiq_connection[0].body.properties.audience == "https://ai.gateway.azure.com" &&
      !contains(keys(azapi_resource.gateway_webiq[0].body.properties.endpoints[0]), "authentication") &&
      contains(azapi_resource.gateway_webiq[0].body.properties.versions, "2026-07-28") &&
      azapi_resource.gateway_webiq[0].body.properties.path == "toolservers/webiq" &&
      toset(azapi_resource.gateway_webiq[0].body.properties.endpoints[0].tools) == toset(["web", "news", "browse"])
    )
    error_message = "Web IQ must use the published gateway hostname, project identity and a write-only backend credential."
  }

  assert {
    condition = (
      azapi_resource.workiq_connection[0].body.properties.authType == "OAuth2" &&
      toset(azapi_resource.workiq_connection[0].body.properties.scopes) == toset(["https://ai.gateway.azure.com/Data.All", "offline_access"]) &&
      azapi_resource.gateway_workiq[0].body.properties.endpoints[0].authentication.oauth2.tokenExchange.profile == "entraOnBehalfOf" &&
      azapi_resource.gateway_workiq[0].body.properties.endpoints[0].authentication.oauth2.grantType == "tokenExchange" &&
      contains(azapi_resource.gateway_workiq[0].body.properties.versions, "2026-07-28") &&
      azapi_resource.gateway_workiq[0].body.properties.path == "toolservers/workiq" &&
      toset(azapi_resource.gateway_workiq[0].body.properties.endpoints[0].tools) == toset(["retrieve", "fetch", "get_schema", "search_paths"]) &&
      azuread_application_redirect_uris.toolbox_oauth[0].redirect_uris == toset(["https://global.consent.azure-apim.net/redirect/test-connector"])
    )
    error_message = "Work IQ must preserve per-user OAuth, OBO, generated reply URL and read-only tool exposure."
  }
}

