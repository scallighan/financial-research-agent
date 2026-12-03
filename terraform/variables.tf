variable "subscription_id" {
  type        = string
  description = "Azure subscription used for all newly created resources."
}

variable "location" {
  type        = string
  description = "Region supporting Foundry hosted agents and the selected model/version."
  default     = "westus"
}

variable "gh_repo" {
  type        = string
  description = "Repository owner/name, used in resource tags."
  default     = "scallighan/financial-research-agent"
}

variable "chat_model" {
  type        = string
  description = "Available Azure OpenAI model name; also the deployment name. Required."

  validation {
    condition     = trimspace(var.chat_model) != ""
    error_message = "Choose an available chat model explicitly."
  }
}

variable "chat_model_version" {
  type        = string
  description = "Exact model version available in the chosen region. Required."

  validation {
    condition     = trimspace(var.chat_model_version) != ""
    error_message = "Choose an available model version explicitly."
  }
}

variable "chat_model_capacity" {
  type        = number
  description = "Model deployment capacity in the selected model's capacity units."
  default     = 300

  validation {
    condition     = var.chat_model_capacity >= 1 && floor(var.chat_model_capacity) == var.chat_model_capacity
    error_message = "Model capacity must be a positive integer supported by your quota."
  }
}

variable "chat_model_sku" {
  type        = string
  description = "Model deployment SKU; availability and quota depend on region and model."
  default     = "GlobalStandard"
}

variable "manage_iq_connections" {
  type        = bool
  description = "Create gateway IQ routes, Foundry connections and the delegated OAuth client. Toolboxes are published separately."
  default     = false
}

variable "webiq_api_key" {
  type        = string
  description = "Upstream Web IQ API key for gateway tool configuration; never passed to hosted agents."
  sensitive   = true
  ephemeral   = true
  default     = ""

  validation {
    condition     = !var.manage_iq_connections || trimspace(var.webiq_api_key) != ""
    error_message = "Managed IQ connections require the upstream Web IQ key in TF_VAR_webiq_api_key."
  }
}

variable "agent_image_uri" {
  type        = string
  description = "One published image for all six specialist agents; prefer an immutable digest reference. Empty skips hosted-agent creation."
  default     = ""
}

variable "ui_image_uri" {
  type        = string
  description = "Published image serving API and static UI on port 8000; prefer an immutable digest reference. Empty skips the Container App."
  default     = ""
}

variable "agent_cpu" {
  type        = string
  description = "Foundry hosted-agent CPU allocation."
  default     = "1"
}

variable "agent_memory" {
  type        = string
  description = "Foundry hosted-agent memory allocation."
  default     = "2Gi"
}

variable "webiq_toolbox_endpoint" {
  type        = string
  description = "Existing Foundry WebIQ toolbox MCP URL with api-version=v1; optionally pins /versions/VERSION."
  default     = ""

  validation {
    condition = (
      var.agent_image_uri == "" && var.webiq_toolbox_endpoint == "" ||
      can(regex("^https://[^/?#[:space:]]+/api/projects/[^/?#[:space:]]+/toolboxes/[^/?#[:space:]]+(/versions/[^/?#[:space:]]+)?/mcp\\?api-version=v1$", var.webiq_toolbox_endpoint))
    )
    error_message = "Before deploying agents, supply an existing HTTPS Foundry WebIQ toolbox [/versions/VERSION]/mcp?api-version=v1 URL."
  }
}

variable "workiq_toolbox_endpoint" {
  type        = string
  description = "Existing Foundry WorkIQ toolbox MCP URL with api-version=v1; optionally pins /versions/VERSION."
  default     = ""

  validation {
    condition = (
      var.agent_image_uri == "" && var.workiq_toolbox_endpoint == "" ||
      can(regex("^https://[^/?#[:space:]]+/api/projects/[^/?#[:space:]]+/toolboxes/[^/?#[:space:]]+(/versions/[^/?#[:space:]]+)?/mcp\\?api-version=v1$", var.workiq_toolbox_endpoint))
    )
    error_message = "Before deploying agents, supply an existing HTTPS Foundry WorkIQ toolbox [/versions/VERSION]/mcp?api-version=v1 URL."
  }
}

variable "webiq_toolbox_project_id" {
  type        = string
  description = "Optional ARM project ID hosting an external WebIQ toolbox; grants its public agent Foundry User there."
  default     = null
  nullable    = true
}

variable "workiq_toolbox_project_id" {
  type        = string
  description = "Optional ARM project ID hosting an external WorkIQ toolbox; grants its workplace agent Foundry User there."
  default     = null
  nullable    = true
}

variable "user_object_ids" {
  type        = set(string)
  description = "Entra user object IDs granted Foundry User for delegated agent calls. Does not grant source-data access."
  default     = []
}

variable "allow_all_tenant_users" {
  type        = bool
  description = "Authorize all tenant user accounts, including guests, discovered at Terraform apply time. Future users are included on the next apply; grants no Microsoft 365 source-data or telemetry access."
  default     = false

  validation {
    condition     = !var.allow_all_tenant_users || var.manage_iq_connections || var.gateway_workiq_tool_server_id != null
    error_message = "Tenant-wide access requires managed IQ routes or an explicit Work IQ tool-server ID; workspace-wide tool access is not permitted."
  }
}

variable "ui_additional_redirect_uris" {
  type        = set(string)
  description = "Additional exact SPA redirect URIs, such as http://localhost:8000/ for development."
  default     = []
}

variable "gateway_location" {
  type        = string
  description = "AI Gateway supported region; null uses location. Select a region offered in the AI Gateway portal."
  default     = null
  nullable    = true
}

variable "gateway_model_alias" {
  type        = string
  description = "Callable Responses-compatible model alias registered in the gateway."
  default     = "financial-chat"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+$", var.gateway_model_alias))
    error_message = "Use a nonempty model alias containing only letters, numbers, underscores, dots, and hyphens."
  }
}

variable "ai_gateway_model_endpoint" {
  type        = string
  description = "Exact gateway SDK base URL copied from Catalog, ending /openai/v1. Empty only before agent deployment."
  default     = ""

  validation {
    condition = (
      var.agent_image_uri == "" && var.ai_gateway_model_endpoint == "" ||
      can(regex("^https://[A-Za-z0-9.-]+\\.ai\\.gateway\\.azure\\.com/[^?#[:space:]]*/openai/v1/?$", var.ai_gateway_model_endpoint))
    )
    error_message = "Before deploying agents, copy the HTTPS AI Gateway OpenAI SDK base URL ending /openai/v1 from Catalog; do not construct its hostname."
  }
}

variable "ai_gateway_model" {
  type        = string
  description = "Callable alias copied from gateway Catalog after registration; must match gateway_model_alias. Empty only before agent deployment."
  default     = ""

  validation {
    condition = (
      var.agent_image_uri == "" && var.ai_gateway_model == "" ||
      var.ai_gateway_model == var.gateway_model_alias
    )
    error_message = "Before deploying agents, set ai_gateway_model to the published gateway_model_alias."
  }
}

variable "gateway_webiq_mcp_endpoint" {
  type        = string
  description = "Actual federated WebIQ Streamable HTTP MCP URL copied from gateway Catalog; the public Foundry toolbox must target this exact URL."
  default     = ""

  validation {
    condition = (
      var.agent_image_uri == "" && var.gateway_webiq_mcp_endpoint == "" ||
      can(regex("^https://[A-Za-z0-9.-]+\\.ai\\.gateway\\.azure\\.com/[^?#[:space:]]*/mcp$", var.gateway_webiq_mcp_endpoint))
    )
    error_message = "Before deploying agents, copy the HTTPS federated WebIQ MCP endpoint from AI Gateway Catalog."
  }
}

variable "gateway_workiq_mcp_endpoint" {
  type        = string
  description = "Actual federated WorkIQ Streamable HTTP MCP URL copied from gateway Catalog; the workplace Foundry toolbox must target this exact URL."
  default     = ""

  validation {
    condition = (
      var.agent_image_uri == "" && var.gateway_workiq_mcp_endpoint == "" ||
      can(regex("^https://[A-Za-z0-9.-]+\\.ai\\.gateway\\.azure\\.com/[^?#[:space:]]*/mcp$", var.gateway_workiq_mcp_endpoint))
    )
    error_message = "Before deploying agents, copy the HTTPS federated WorkIQ MCP endpoint from AI Gateway Catalog."
  }
}

variable "forecaster_sharepoint_site_url" {
  type        = string
  description = "Canonical SharePoint site searched by opted-in forecasts through native Work IQ capability scoping; empty disables workplace forecasts."
  default     = ""

  validation {
    condition = (
      var.forecaster_sharepoint_site_url == "" ||
      can(regex("^https://[a-zA-Z0-9-]+\\.sharepoint\\.com/(sites|teams)/[^/?#[:space:]]+/?$", var.forecaster_sharepoint_site_url))
    )
    error_message = "Use an HTTPS SharePoint site root, not a document-library Forms/AllItems.aspx view URL."
  }
}

variable "gateway_webiq_tool_server_id" {
  type        = string
  description = "Registered WebIQ gateway toolServers ARM ID to restrict Tools User. Null temporarily uses the default workspace."
  default     = null
  nullable    = true
}

variable "gateway_workiq_tool_server_id" {
  type        = string
  description = "Registered WorkIQ gateway toolServers ARM ID to restrict delegated users' Tools User. Null temporarily uses the default workspace."
  default     = null
  nullable    = true
}

variable "webiq_toolbox_project_principal_id" {
  type        = string
  description = "System MI principal/object ID of an external WebIQ toolbox's Foundry project; null uses this Terraform project's MI."
  default     = null
  nullable    = true

  validation {
    condition     = var.webiq_toolbox_project_id == null || var.webiq_toolbox_project_principal_id != null
    error_message = "An external WebIQ toolbox project requires its project MI principal ID for gateway Tools User; the hosted agent MI is not the remote MCP caller."
  }
}

variable "workiq_backend_application_id" {
  type        = string
  description = "Tenant WorkIQ enterprise API application/client ID, whose identifier URI is api://workiq.svc.cloud.microsoft; obtain during WorkIQ onboarding."

  validation {
    condition     = can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.workiq_backend_application_id))
    error_message = "Supply the actual WorkIQ API application/client UUID, not its Application ID URI or service principal object ID."
  }
}

variable "telemetry_retention_days" {
  type        = number
  description = "Retention for shared Log Analytics logs/traces and Application Insights application tables."
  default     = 30

  validation {
    condition     = contains([30, 60, 90, 120, 180, 270, 365, 550, 730], var.telemetry_retention_days)
    error_message = "Use an Application Insights-supported retention: 30, 60, 90, 120, 180, 270, 365, 550, or 730 days."
  }
}

variable "capture_prompt_content" {
  type        = bool
  description = "Capture prompts, responses and tool payloads in Azure Monitor. Enabled by explicit request; no built-in PII redaction."
  default     = true
}

variable "telemetry_sampling_percentage" {
  type        = number
  description = "Application Insights and application SDK trace sampling percentage (gateway export is unsampled)."
  default     = 100

  validation {
    condition     = var.telemetry_sampling_percentage > 0 && var.telemetry_sampling_percentage <= 100
    error_message = "telemetry_sampling_percentage must be greater than 0 and no greater than 100."
  }
}

