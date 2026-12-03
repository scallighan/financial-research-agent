# Infrastructure

Original minimal configuration following the provider versions and Foundry
resource schemas in `scallighan/maf-harness-workiq/terraform`. Terraform >= 1.11.
Uses the **new Azure AI Gateway** `Microsoft.ApiManagement/aigateways`, not
classic API Management (`Microsoft.ApiManagement/service`). Terraform creates
the gateway, Foundry model provider, registered Responses-compatible model, callable
alias, identities, RBAC, and WorkIQ token-exchange application/trust.
It also provisions keyless Application Insights, native gateway OTLP export,
and shared-workspace resource diagnostics, including prompt/response capture.
The account's keyless Application Insights connection is shared with its
projects; Foundry creates the inherited project connection automatically.
With `TF_VAR_manage_iq_connections=true`, Terraform also registers both gateway
MCP servers, their Foundry connections, and a dedicated delegated OAuth client,
including Foundry's generated Web reply URL. Application builds, toolbox
versions, and administrator/per-user consent are separate deployment steps.
The Web IQ key is ephemeral and sent through AzAPI's write-only `sensitive_body`,
not stored in state or plans. The generated OAuth client secret **is** retained
in Terraform state by AzureAD; use a secured backend and never commit state.

## Prerequisites and two-stage deployment

- Sign in with `az login`. The deploying principal needs resource creation and
  role-assignment permissions in the subscription, plus Entra application
  creation/ownership permissions. An administrator must grant delegated consent.
- Use a region supporting Foundry hosted agents and select an available model,
  exact version, deployment SKU, and capacity within your quota. There is no
  default model or model version. The default region is **West US** (`westus`),
  which supports hosted agents. West US 2 is a different region and must not be
  substituted without independently checking hosted-agent and model availability.
- Register `Microsoft.ApiManagement` in the subscription and choose a supported
  AI Gateway region shown in its portal (`TF_VAR_gateway_location` overrides
  the Foundry region). Gateway creation uses public network access and public
  backend routing; networking is creation-time configuration. The gateway uses
  the supported `Standard` SKU. Terraform also registers `Microsoft.Monitor`
  for its Azure Monitor metrics workspace.
- Complete WorkIQ onboarding in the same tenant. Set
  `TF_VAR_workiq_backend_application_id` to its enterprise API's **application
  client UUID**, not an object ID. Its Application ID URI must be
  `api://workiq.svc.cloud.microsoft`, exposing delegated `WorkIQAgent.Ask`.
  An authorized administrator can discover the client ID with:

  ```sh
  export TF_VAR_workiq_backend_application_id="$(az ad sp show \
    --id 'api://workiq.svc.cloud.microsoft' --query appId -o tsv)"
  ```

  Provision the Azure AI Gateway runtime enterprise application in this tenant
  if absent: `az ad sp create --id 18550318-e177-4205-a743-6816d6fcdc3f`.
- Copy `env.sample` to a local, untracked `*.local` file, replace the placeholders,
  and source it. Keep local configuration out of Git.
- Verify the exact model/version in the selected region before applying:

  ```sh
  az cognitiveservices model list --location "$TF_VAR_location" \
    --query "[?model.name=='${TF_VAR_chat_model}' && model.version=='${TF_VAR_chat_model_version}'].{name:model.name,version:model.version,skus:model.skus[].name}" \
    -o json
  az cognitiveservices usage list --location "$TF_VAR_location" \
    --query "[?contains(name.value,'${TF_VAR_chat_model}')].{name:name.value,used:currentValue,limit:limit}" \
    -o json
  ```

  Check both regional availability and quota; a quota entry alone doesn't prove
  that the selected model/version is deployable. Azure's
  `SpecialFeatureOrQuotaIdRequired` error can also indicate an unavailable
  model/version in the account's region. Hosted-agent availability is a
  separate regional requirement.
- With both image variables empty, `terraform init`, `terraform plan`, then
  `terraform apply` creates the supporting infrastructure and app registrations,
  but no hosted agents or UI Container App. The Container Apps environment is
  created immediately so the SPA redirect URI remains stable. Leave model
  endpoint/alias, both gateway MCP endpoints, and both Foundry toolbox endpoints
  empty for this stage. Terraform registers the model and
  `TF_VAR_gateway_model_alias` (default `financial-chat`) without any API key.
- Complete the **gateway routes and existing toolboxes** steps below. Verify the
  model in Catalog, then copy its exact SDK base URL ending `/openai/v1` to
  `TF_VAR_ai_gateway_model_endpoint`; set `TF_VAR_ai_gateway_model` to the
  published alias (`terraform output -raw ai_gateway_model_alias`).
- Separately publish the agent and UI/API images to the output ACR. Set
  `TF_VAR_agent_image_uri` and `TF_VAR_ui_image_uri` to those immutable image URIs.
  Digest references (`REGISTRY.azurecr.io/IMAGE@sha256:DIGEST`) are recommended
  over mutable tags. Any nonempty agent image requires the model endpoint and
  alias, **both gateway MCP URLs**, and **both Foundry toolbox URLs**; variable
  validation rejects missing values and direct-upstream gateway URLs. Review a
  second plan and apply. Either image can be supplied independently.

All Terraform commands above run from `terraform/`. For validation without
Azure changes: `terraform init -backend=false`, `terraform fmt -check`,
`terraform validate`. Store state securely; the default backend is local.
Run the credential-free gateway and observability configuration tests with
`terraform test`. Diagnostic category discovery is mocked in these tests.
These checks do not prove Azure regional availability, permissions, or backend
functionality. No Azure apply/deployment is performed by validation/tests.

The UI uses public HTTPS ingress on a VNet-integrated Container Apps environment.
Cosmos public network access is disabled; the app reaches it through a private
endpoint and the linked `privatelink.documents.azure.com` DNS zone. A NAT gateway
provides explicit outbound connectivity to Entra, Foundry, gateway, and telemetry
endpoints. Local database access requires connectivity to that private network.
Foundry and Cosmos disable key authentication. The UI identity gets only
container-scoped Cosmos data contributor and ACR pull access. Application code
must enforce owner isolation on every Cosmos request; `/owner` partitioning is
not an authorization boundary. Hosted agents do not receive Cosmos credentials
or access. Foundry uses its managed network with internet egress.

## Application usage, prompt/response logs, and diagnostics

Telemetry is configured by Terraform in both deployment stages; it doesn't
require manually enabling a gateway logger after apply.

| Variable | Default | Scope |
| --- | --- | --- |
| `TF_VAR_telemetry_retention_days` | `30` | Shared LAW default, Application Insights and its `App*` tables, including total retention |
| `TF_VAR_capture_prompt_content` | `true` | Application GenAI content and gateway request/response/tool payload capture |
| `TF_VAR_telemetry_sampling_percentage` | `100` | Application SDK tracing and Application Insights sampling; gateway native export remains unsampled |

Supported retention values are `30`, `60`, `90`, `120`, `180`, `270`, `365`,
`550`, and `730` days. Metrics in the Azure Monitor workspace have their own
service-managed retention, independent of LAW log retention. Azure retention
changes are not an immediate purge of historical data.

**Payload logging is enabled deliberately, as requested.** Prompts, responses,
and tool arguments/results can contain confidential financial or workplace
data. There is no built-in gateway PII redaction. Restrict LAW/Application
Insights query access and review retention, cost, and data-handling obligations.
Set `TF_VAR_capture_prompt_content=false` and reapply to disable future payload
capture while keeping usage and operational telemetry. Existing records remain
subject to retention. Native gateway payload attributes can be omitted when
unavailable or over its size limits; logging isn't a complete audit copy.

### Destinations and authentication

- One workspace-based Application Insights component is attached to the
  **existing shared** `azurerm_log_analytics_workspace.this`. SDK requests,
  dependencies, exceptions, usage, and structured prompt/response logs appear
  in `AppRequests`, `AppDependencies`, `AppExceptions`, and `AppTraces`.
  Explicit `App*` table retention overrides their otherwise independent
  90-day defaults.
- The new AI Gateway
  `Microsoft.ApiManagement/aigateways/workspaces/telemetryExporters@2026-11-01`
  uses `telemetryExporterType = "OpenTelemetry"` and
  `payloadCapture = var.capture_prompt_content`. Terraform enables native OTLP
  on the existing Application Insights component with an explicit **PATCH**
  action. Application Insights provisions and owns its DCE, DCR, and metrics
  workspace in an Azure-managed resource group. Terraform reads the component's
  actual OTLP endpoints and grants the gateway's identity access to that DCR.
  The DCR sends logs/traces to the **same LAW**, metrics to the managed Azure
  Monitor workspace, and associates telemetry with the **same Application Insights** component.
  Logs and spans use `OTelLogs` and `OTelSpans` (their payload fields are in
  `Attributes`), rather than SDK `App*` tables.
- This uses Azure Monitor's recommended **Application Insights-based OTLP**
  provisioning, not a separately constructed custom destination, the legacy
  `ApplicationInsights` exporter, or classic APIM logger/XML. The PATCH enables
  `AzureMonitorWorkspaceIngestionMode`; the service supplies
  `DataCollectionRuleResourceId` and all three endpoint URLs. The component's
  legacy PUT operation does not enable these newer settings. The action runs
  again when Terraform changes Application Insights. The gateway portal resolves
  the native exporter through the component's DCR association and enables its built-in
  Application Insights Monitoring dashboard. Resource Graph indexing and the
  portal's destination cache can take several minutes to reflect a new link;
  refresh the gateway page after propagation. No second exporter is created.
  Do not independently run the gateway's Configure telemetry wizard over this
  configuration: it can replace the managed exporter or create duplicate resources.
- Application Insights disables local/key-based authentication. Terraform
  grants **Monitoring Metrics Publisher** on the component to the API's
  user-assigned identity, each deployed hosted agent's instance identity, and
  the Foundry account/project identities. The Python Azure Monitor exporters
  must use `DefaultAzureCredential`/`ManagedIdentityCredential`; the connection
  string identifies a destination and isn't sufficient to authenticate.
  Hosted runtime identity selection uses `FOUNDRY_AGENT_INSTANCE_CLIENT_ID`;
  the API uses `AZURE_CLIENT_ID`. The gateway uses its **system-assigned MI**
  with audience `https://monitor.azure.com/` and publisher permission scoped
  to the DCR. No runtime ingestion keys are provisioned.
- Foundry account **and project** `AppInsights` connections use
  `ProjectManagedIdentity` and link to this component so project telemetry can
  be opened in the Foundry portal. RBAC can take time to propagate after apply;
  start the hosted agents only after their publisher assignments exist.
  Publishing permission doesn't grant dashboard/query access to human users.
  Users in `user_object_ids` receive **Monitoring Data Reader** on the managed
  metrics workspace for the gateway dashboard.
- Diagnostic settings discover supported categories from Azure for the
  Foundry account and Cosmos account. They enable `allLogs` if advertised,
  otherwise only the returned individual log categories, plus any advertised
  metric categories. They route to the shared LAW using resource-specific
  tables for Cosmos and the service-default destination for Foundry.
  No project/gateway diagnostic categories are guessed:
  the gateway has its native exporter instead. Container Apps already routes
  console/system logs through its environment's existing LAW integration;
  a second diagnostic setting would duplicate that route and isn't created.
  Prompt payloads are exported by SDK telemetry, not printed to console.

Every hosted role and the API receive:

```text
APPLICATIONINSIGHTS_CONNECTION_STRING=<shared component connection string; API only>
RESEARCH_APPLICATIONINSIGHTS_CONNECTION_STRING=<same destination; hosted agents only>
ENABLE_SENSITIVE_DATA=true
OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true
TELEMETRY_SAMPLING_RATIO=1
OTEL_TRACES_SAMPLER=parentbased_traceidratio
OTEL_TRACES_SAMPLER_ARG=1
OTEL_SERVICE_NAME=<financial-research-api | financial-planner | financial-company | financial-fundamental | financial-knowledge | financial-forecaster | financial-report>
```

Capture flags and ratios follow the variables above, including the string
`"false"` when capture is disabled. Local development with the keyless
connection string also requires `az login` and publisher access for that
developer identity; such local-development grants aren't made automatically.

Outputs: `application_insights_id`, `application_insights_connection_string`,
`log_analytics_workspace_id`, `gateway_telemetry` (exporter/DCR/DCE IDs, metrics
workspace ID/query endpoint, OTLP signal URLs, capture flag), plus the existing
`agent_environment` and `api_environment`. These identifiers aren't credentials
because ingestion requires Entra authentication.

After deployment, send a synthetic research request, allow for ingestion/RBAC
delay, then query the shared LAW:

```kusto
AppTraces
| where TimeGenerated > ago(1h)
| where Message in ("research.prompt", "research.response")
| project TimeGenerated, AppRoleName, Message,
          RunId=tostring(Properties["research.run.id"]),
          Part=toint(Properties["payload.part"]),
          Payload=tostring(Properties["payload.text"])
| order by TimeGenerated asc, Part asc
```

For individual model turns, including streamed Responses API output captured
by the agent SDK:

```kusto
AppDependencies
| where TimeGenerated > ago(1h)
| where AppRoleName in ("financial-planner", "financial-company", "financial-fundamental", "financial-knowledge", "financial-forecaster", "financial-report")
| where Name startswith "chat "
| project TimeGenerated, AppRoleName, Name,
          Prompt=Properties["gen_ai.input.messages"],
          Response=Properties["gen_ai.output.messages"]
```

Gateway payload fields depend on the protocol and streaming mode. Streamed
Responses API calls can have gateway input messages without output messages
even with payload capture enabled; use the SDK query above for those responses
and `AppTraces` for complete application research requests/artifacts.

```kusto
OTelLogs
| where TimeGenerated > ago(1h)
| project TimeGenerated, TraceId, Body,
          Prompt=Attributes["gen_ai.input.messages"],
          Response=Attributes["gen_ai.output.messages"],
          ToolArguments=Attributes["gen_ai.tool.call.arguments"],
          ToolResult=Attributes["gen_ai.tool.call.result"]
```

Gateway spans are in `OTelSpans`; gateway metrics are queried with PromQL using
the output Azure Monitor workspace, not LAW. A human opening metrics dashboards
may need the portal's Prometheus access-token sign-in. Provider registration,
regional native OTLP availability, network reachability, and real ingestion
must be checked in the target Azure subscription. Mock tests do not deploy
resources, contact Azure, or prove that telemetry has arrived.

Schema sources:
[native AI Gateway telemetry exporter ARM reference](https://learn.microsoft.com/azure/templates/microsoft.apimanagement/2026-11-01/aigateways/workspaces/telemetryexporters),
[native gateway telemetry setup](https://ai.gateway.azure.com/docs/observability/application-insights),
[payload capture](https://ai.gateway.azure.com/docs/observability/inspect-requests),
[gateway telemetry reference](https://ai.gateway.azure.com/docs/observability/telemetry-reference),
[Azure Monitor native OTLP ingestion](https://learn.microsoft.com/azure/azure-monitor/containers/opentelemetry-protocol-ingestion),
and its [published DCE/DCR template](https://github.com/microsoft/AzureMonitorCommunity/blob/master/Azure%20Services/Azure%20Monitor/OpenTelemetry/OTLP_DCE_DCR_ARM_Template.txt).

## Image build examples

Run these commands separately from the **repository root**, after the first
infrastructure deployment. The Dockerfile's `agent` target runs
`financial-agent`; its `runtime` target runs `financial-web` for the combined
UI/API. Do not use the default runtime stage for hosted-agent images.

```sh
ACR_NAME="$(terraform -chdir=terraform output -raw acr_name)"
REGISTRY="$(terraform -chdir=terraform output -raw acr_login_server)"
TAG="your-unique-release"
az acr login --name "$ACR_NAME"
docker build --target agent -t "$REGISTRY/financial-agent:$TAG" .
docker build --target runtime -t "$REGISTRY/financial-ui:$TAG" .
docker push "$REGISTRY/financial-agent:$TAG"
docker push "$REGISTRY/financial-ui:$TAG"
AGENT_DIGEST="$(az acr repository show --name "$ACR_NAME" --image "financial-agent:$TAG" --query digest -o tsv)"
UI_DIGEST="$(az acr repository show --name "$ACR_NAME" --image "financial-ui:$TAG" --query digest -o tsv)"
export TF_VAR_agent_image_uri="$REGISTRY/financial-agent@$AGENT_DIGEST"
export TF_VAR_ui_image_uri="$REGISTRY/financial-ui@$UI_DIGEST"
```

Use those variables with the second Terraform plan/apply. These examples are
manual instructions; Terraform does not execute Docker or build/push images.

## Gateway routes and existing toolboxes

### Terraform-managed IQ routes and connections

Set `TF_VAR_manage_iq_connections=true` and supply `TF_VAR_webiq_api_key` in
your ignored local environment file before applying. The key authenticates only
the gateway's upstream `https://api.microsoft.ai/v3/mcp` request using
`x-apikey`; it is never passed to the application or hosted agents. Keep it
available for subsequent plans/applies, including rotation. AzAPI tracks a
hash of this write-only body when no explicit version is supplied.

Terraform creates `webiq` and `workiq` tool servers with unprefixed, read-only
tool allowlists, narrows Tools User assignments to those servers, and creates
the `webiq-gateway` project-identity connection and `workiq-gateway` per-user
OAuth connection. Runtime URLs use the gateway's **published**
`properties.frontend.defaultHostname`, not a guessed hostname.
It registers the generated Work IQ connection callback on its own OAuth client.

After applying, read `gateway_route_setup` and `iq_connections`. Grant the
OAuth client's requested Gateway `Data.All` permission as an authorized admin:

```sh
OAUTH_CLIENT_ID="$(terraform output -json iq_connections | jq -r .oauth_client_id)"
az ad app permission admin-consent --id "$OAUTH_CLIENT_ID"
```

Also grant the exchange application's Work IQ permission as described below.
Publish the toolbox versions with `uv run python scripts/provision_toolboxes.py`
from the repository root, then copy its nonsecret exports into your local
environment file. Set the published agent image, review the plan, and apply.
The first Work IQ invocation still requires the signed-in user's Foundry
connection consent; administrator API consent does not replace that flow.

The following portal steps are the alternative when
`TF_VAR_manage_iq_connections=false` (the default). (manual)

Both **model and tool traffic must traverse AI Gateway**:

```text
hosted agent MI -> gateway model alias -> gateway system MI -> Foundry model
public agent -> Foundry public toolbox -> toolbox project MI -> gateway WebIQ MCP -> WebIQ
workplace agent + user -> Foundry workplace toolbox -> delegated gateway token
  -> gateway WorkIQ MCP -> OBO user token -> WorkIQ
```

Changing the model URL alone does not route tools. Setting an expected MCP URL
in Terraform does not change an existing toolbox connection.

1. In `https://ai.gateway.azure.com`, open the output `ai_gateway_id`. Under
   Models/Catalog, verify the Terraform-managed provider, Responses-compatible model,
   and alias. The gateway's **system-assigned identity** has Foundry User on the
   model's account and uses `https://cognitiveservices.azure.com/` for that hop.
   No manual model import is required. Copy the actual OpenAI SDK base URL from
   Catalog; do not construct the gateway hostname from its resource name, and do
   not supply the full `/responses` operation URL as a base.
2. Under MCP servers create **two federated MCP servers**, one for the existing
   WebIQ backend and one for the existing WorkIQ backend. Use their real upstream
   HTTPS MCP URLs and supported authentication. With managed IQ connections
   disabled, Terraform does **not** register these routes.
   For WorkIQ, perform the OBO activation below before connecting a toolbox.
   Copy each server's actual Streamable HTTP endpoint from Catalog to
   `TF_VAR_gateway_webiq_mcp_endpoint` / `TF_VAR_gateway_workiq_mcp_endpoint`.
   Copy each registered `toolServers` ARM ID to
   `TF_VAR_gateway_webiq_tool_server_id` / `TF_VAR_gateway_workiq_tool_server_id`
   to narrow runtime role assignments on the second apply.
3. Configure the existing **Foundry** public and workplace toolboxes so each has
   exactly one remote MCP source, labeled **`webiq`** or **`workiq`** respectively.
   Both that source's `server_url` and any associated project connection's
   effective `target` must equal the corresponding **gateway federated MCP URL**,
   never the direct upstream URL. Keep `server_label` exactly as above and
   `name` absent or identical. Do not configure inline authorization, headers,
   or request-header bindings that could override the gateway credential.

   - Public connection: managed identity authentication, audience/resource
     `https://ai.gateway.azure.com` (SDK scope
     `https://ai.gateway.azure.com/.default`). The caller is the **toolbox
     project's MI**, not the hosted agent's MI.
   - Workplace connection: **per-user delegated OAuth**, requesting
     `https://ai.gateway.azure.com/Data.All` and `offline_access`. Configure its
     supported client/redirect and tenant consent in Foundry; the gateway
     runtime resource application is `18550318-e177-4205-a743-6816d6fcdc3f`.
     Never configure shared OAuth, a runtime API key, or managed identity as a
     substitute for this user token.

   For custom OAuth, Foundry generates a per-connection reply URL when the
   connection is created. Read `properties.redirectUrl` from that connection's
   ARM record (`api-version=2025-06-01`) and register that exact URL as a **Web**
   redirect URI on its OAuth client application. Do not construct the URL or
   use the dashboard's SPA redirect. Preserve any other registered Web redirects.
   Complete the per-user Foundry consent challenge before retrying Work IQ.

   Startup resolves the configured Foundry toolbox version, verifies its sole
   labeled MCP source and effective connection target against the role's
   expected gateway URL, and pins an immutable version before use. A stale
   direct-backend toolbox fails closed; no direct-tool fallback exists.
   The hosted identity needs toolbox/connection read permissions in that
   project (the provisioned Foundry User role supplies them).
4. Set `TF_VAR_webiq_toolbox_endpoint` and `TF_VAR_workiq_toolbox_endpoint` to the
   complete Foundry URLs, for example
   `https://ACCOUNT.services.ai.azure.com/api/projects/PROJECT/toolboxes/TOOLBOX/mcp?api-version=v1`.
   An explicit `/toolboxes/TOOLBOX/versions/VERSION/mcp?api-version=v1`
   endpoint is also supported. Only `api-version=v1` is supported.
   Both agents use authenticated `FoundryToolbox` transport with a scoped
   handshake-based MCP client; neither connects directly to an IQ upstream.
   The planner receives neither toolbox URL and must remain tool-free.
   Preserve **unnamespaced** backend tool names at the gateway so Foundry adds
   the **only** namespace prefix (`webiq___` or `workiq___`). Verify gateway
   tool listings expose `web`, `news`, `browse` and `retrieve`, `fetch`,
   `get_schema`, `search_paths`, respectively. Do not double-prefix names.
   The public
   application's allowed tools are exactly `webiq___web`, `webiq___news`, and
   `webiq___browse`; the existing toolbox must expose these exact names.
   Configure the WorkIQ connection/tool alias as **`workiq`** and expose only
   read-only retrieval tools. The workplace application's allowed tools are
   exactly `workiq___retrieve`, `workiq___fetch`, `workiq___get_schema`, and
   `workiq___search_paths`; the existing toolbox must expose these exact names.
   Do not expose write/action tools or a broad ask tool. Terraform does not
   alter either existing toolbox's alias or tool exposure. Restrict tool
   availability at the gateway too; do not publish broader WorkIQ action tools.
5. If a toolbox lives in another project, set its
   `TF_VAR_webiq_toolbox_project_id` or `TF_VAR_workiq_toolbox_project_id` to grant
   the corresponding hosted identity Foundry User there. Alternatively grant
   this manually using `agent_principal_ids`. For external WebIQ, also supply
   `TF_VAR_webiq_toolbox_project_principal_id` (the toolbox project's system MI
   object ID) so gateway Tools User is assigned to the actual caller. An external
   WebIQ project ID without its MI principal ID fails validation.
   Grant participating users access to
   that external project as well; `user_object_ids` covers only this new project.
   Cross-tenant toolbox federation is not configured.
6. As a tenant administrator, grant the API application's requested **Azure AI
   / user_impersonation** delegated permission (resource
   `https://ai.azure.com`). For example:

   ```sh
   API_CLIENT_ID="$(terraform output -json api_environment | jq -r .API_CLIENT_ID)"
   az ad app permission admin-consent --id "$API_CLIENT_ID"
   ```

   The browser is pre-authorized for this API's `access_as_user` scope. If tenant
   policy requires explicit browser admin consent, grant its requested API
   permission too. No Microsoft Graph permissions are requested.
7. Add signed-in user object IDs to `TF_VAR_user_object_ids`; existing source
   access alone does not grant Foundry project access. Each user must complete
   any WebIQ/WorkIQ connection/toolbox consent flow in Foundry. Entra API consent
   does not replace toolbox/provider consent or expand the user's source access.
   Allow time for new role assignments and federation to propagate.

   To authorize every user account in this tenant, set
   `TF_VAR_allow_all_tenant_users=true`. Terraform discovers the tenant's user
   accounts and grants **Foundry User** on this project and **AI Gateway Tools
   User** on the Work IQ route. This includes current member/guest accounts, not
   service principals or users from other tenants without a guest account here.
   **Run Terraform apply again to include newly created users.** Directory read
   access is required, but directory group creation and Entra P1/P2 are not.
   Allow Azure RBAC to propagate, then sign out/in and retry **Connect Work IQ**. No telemetry-reader,
   administrator, shared-account, app-only Microsoft 365, or source-data
   permissions are granted by this flag. Per-user consent and source ACLs still
   apply. The flag defaults to false; explicit `user_object_ids` keep their
   existing grants.

### Activate WorkIQ backend OBO

Terraform creates a single-tenant exchange app exposing `FederationApp.Access`,
preauthorizes gateway application `18550318-e177-4205-a743-6816d6fcdc3f`, and
requests WorkIQ delegated `WorkIQAgent.Ask`. It attaches a dedicated UAMI to
the gateway and creates a federated credential **on the exchange app**:

- Issuer: `https://login.microsoftonline.com/TENANT_ID/v2.0`
- Subject: the exchange UAMI's **principal/object ID**, not its client ID
- Audience: `api://AzureADTokenExchange`

Inspect `terraform output -json gateway_route_setup` for the real IDs.
As an authorized tenant administrator, grant the exchange application's
requested delegated WorkIQ permission:

```sh
EXCHANGE_APP_ID="$(terraform output -json gateway_route_setup | jq -r .exchange_application_id)"
az ad app permission admin-consent --id "$EXCHANGE_APP_ID"
```

With managed IQ connections enabled, Terraform configures the backend OBO
profile. For manual routes, edit the gateway WorkIQ MCP server backend. Select
**Authentication: OAuth 2.0**, **OAuth profile: On behalf of**. Enter the output
exchange application client ID, select its attached exchange UAMI, and enter
the explicit, case-sensitive backend scope:

```text
api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask
```

Use **Validate** and **Save**. Portal directory validation may require
administrator consent to Microsoft Graph `Application.Read.All` for the
**portal**; this Terraform does not request Graph permissions for runtime apps.
Do not use `.default` for this backend profile. Do not use shared OAuth or
MI-to-WorkIQ: the UAMI authenticates the **exchange application**, while the
WorkIQ backend must receive a **delegated user token**. Client-to-gateway
`Data.All` consent and exchange-app-to-WorkIQ consent are separate grants.
Users still need their own WorkIQ permissions, licenses, and source access.

### Runtime authorization and verification

| Caller | Runtime role | Scope |
| --- | --- | --- |
| Each hosted agent MI | AI Gateway Models User (`a6b68e3d-a1f0-4c60-8678-237c050cf4ea`) | Terraform-managed model alias |
| Public toolbox project MI | AI Gateway Tools User (`dce03f8d-857f-4e40-a90d-67770fa6ecd2`) | WebIQ tool server, or workspace until its ID is supplied |
| Signed-in `user_object_ids` | AI Gateway Tools User | WorkIQ tool server, or workspace until its ID is supplied |

Broad scope is specifically `GATEWAY_ARM_ID/workspaces/default`, not the
gateway root. Narrow both tool-server scopes on the second apply.
AI Gateway User (`caad7a21-134e-43f4-a550-c5ffc17e051c`) combines model/tool
access but is intentionally not granted. Management Contributor is not a
runtime role. Agents receive Foundry User on their **project**, not the model
account; model runtime tokens target the gateway only.

After both applies, allow RBAC/federation propagation and restart agents if
they started before their identity's role assignment completed. Verify a
bounded Responses request, then actual read-only WebIQ and WorkIQ tool
calls. Confirm gateway traces for **both model and tools**, and WorkIQ data/audit
identity for two differently authorized users. Listing tools or a 200 response
alone does not prove user-scoped backend execution. No such live calls are
performed by Terraform tests.

## Runtime contract

The UI/API image serves the static SPA and API from one origin, listens on
`0.0.0.0:8000`, and answers readiness at `/healthz`. The SPA uses authorization
code + PKCE, its registered root redirect URI, and the `api_scope` output.
Terraform does not set `DEMO_MODE`; deploy the non-demo runtime, which binds to
`0.0.0.0`, and never bake `DEMO_MODE=true` into a production image.

The API must validate its **own** v2 Entra access token: tenant issuer/signature,
expiry, `aud = API_CLIENT_ID`, and `scp` containing `access_as_user`. Reject
Foundry-audience tokens sent directly to the API. Exchange that validated user
assertion using MSAL OBO for **`https://ai.azure.com/.default`**. The MSAL client
assertion callback obtains a signed token with
`ManagedIdentityCredential(client_id=AZURE_CLIENT_ID)` for
`api://AzureADTokenExchange/.default`; the API application's federated
credential trusts that UI managed identity. Do not generate a signing key or
set a client secret. The managed identity itself is not a substitute for the
user's delegated Foundry token.

The API explicitly sets `max_output_tokens=8192` on hosted requests, matching
the agent's per-turn budget. Public searches start with compact text results.
The sample model capacity is 300 units (300K TPM for the deployed
`gpt-6.1-sol` GlobalStandard model); check the selected model's units and quota.
Capacity must accommodate multiple model turns and retrieved context, not only
the initial planning prompt.
The framework's native function-invocation budget caps retrieval at six model
rounds, 12 tool calls, or 100 seconds, then requests a final response with tools
disabled. Tool-count/time limits are checked after each batch, so they are
best-effort bounds. Artifacts must identify gaps when a budget limits research.
The authenticated MCP client also applies a 30-second per-request timeout, so
an unresponsive lookup returns a tool error instead of bypassing the batch budget.

For opted-in forecasts, set `TF_VAR_forecaster_sharepoint_site_url` to the canonical
SharePoint site root, for example `https://YOUR_TENANT.sharepoint.com/sites/FinancialResearch`.
Do not use a `/Shared%20Documents/Forms/AllItems.aspx` library-view URL.
Terraform passes `RESEARCH_SHAREPOINT_SITE_URL`, `WORKIQ_TOOLBOX_ENDPOINT` and
`AI_GATEWAY_WORKIQ_MCP_ENDPOINT` to the Forecaster and grants its identity access
when the Work IQ toolbox is in an external project. Planner/Report remain tool-free;
public roles never receive Work IQ configuration.

Forecaster connects to Work IQ only when `request.include_workplace=true`. A native
`OneDriveAndSharePoint` capability scoped with `items_by_url` is bound in application
code, along with `strategy=grounding`; the model cannot override either. Only
`retrieve` is exposed, with one required, non-parallel call followed by synthesis.
Public-only forecasts never discover tools or require Work IQ consent. With opt-in
enabled, all forecast outputs are private for dependency validation, even without
a Knowledge step; they must never feed a public Web IQ step. A missing site setting
fails opted-in forecasts rather than silently searching the tenant.

`api_environment` contains exactly:

- `AZURE_TENANT_ID`, `API_CLIENT_ID`, `BROWSER_CLIENT_ID`, `AZURE_CLIENT_ID`
- `FOUNDRY_PROJECT_ENDPOINT`, `COSMOS_ENDPOINT`
- `COSMOS_DATABASE=research`, `COSMOS_CONTAINER=runs`
- `AGENT_PLANNER=financial-planner`
- `AGENT_COMPANY=financial-company`
- `AGENT_FUNDAMENTAL=financial-fundamental`
- `AGENT_KNOWLEDGE=financial-knowledge`
- `AGENT_FORECASTER=financial-forecaster`
- `AGENT_REPORT=financial-report`

The six hosted resources are keyed `planner`, `company`, `fundamental`, `knowledge`,
`forecaster`, and `report`, use the
same image, and each receive `RESEARCH_AGENT_ROLE`, `AZURE_AI_PROJECT_ENDPOINT`, and
`AI_GATEWAY_MODEL_ENDPOINT`, `AI_GATEWAY_MODEL`. Models use the OpenAI-compatible
Responses client (`OpenAIChatClient`) and agent MI token scope
`https://ai.gateway.azure.com/.default`, not a Foundry model endpoint or API key.
Only `company` and `fundamental` receive `WEBIQ_TOOLBOX_ENDPOINT` and
`AI_GATEWAY_WEBIQ_MCP_ENDPOINT`; only `knowledge` receives
`WORKIQ_TOOLBOX_ENDPOINT` and `AI_GATEWAY_WORKIQ_MCP_ENDPOINT`. The latter two
expected MCP URLs enforce toolbox routing; agents still invoke tools through
FoundryToolbox with the existing invocation/user context. The API's Foundry OBO
audience remains `https://ai.azure.com/.default` and must not be changed to the
gateway audience.

The API consumes hosted Responses SSE and streams authenticated NDJSON progress
to the browser, including partial research text and X-ray input/output. Up to
three dependency-ready steps execute concurrently under one compare-and-swap
batch lease. Progress writes are serialized; completed siblings survive retries.
Call metadata and short, credential-redacted previews are saved in owner-partitioned
run records. Full captured, redacted payloads are saved separately as unindexed
chunks in the same owner partition and loaded only when a call's input/output
is expanded. No additional storage service or IAM role is needed. Historical
missing/truncated payloads are not reconstructed.
This intentionally includes authorized workplace research content. X-ray
requires no Log Analytics query permission and is independent of telemetry
payload-capture settings.
Agent deletion uses `force=true` to retire attached hosting sessions as well.
This does not delete Cosmos research history. Existing saved step kinds remain
supported; `workplace` routes to Knowledge and final reports route to Report.

## Outputs

- Resource discovery: `resource_group_name`, `acr_name`, `acr_login_server`,
  `foundry_project_id`, `foundry_project_endpoint`, `model_deployment_name`.
- Agent integration: `agent_names`, `agent_versions`, `agent_principal_ids`,
  `agent_environment`. Versions/principals are empty maps before agent deployment.
- Browser/API: `ui_url` (null before deployment), `browser_redirect_uri`,
  `api_scope`, `api_environment`, `ui_identity_principal_id`.
- Storage: `cosmos_endpoint`, `cosmos_database`, `cosmos_container`.
- Gateway: `ai_gateway_id`, `ai_gateway_workspace_id`,
  `ai_gateway_principal_id`, `ai_gateway_model_alias`, `gateway_route_setup`.
  The setup object includes exact identity/consent/backend parameters and
  configured MCP URLs; it does not claim to provision tool routes or discover
  generated runtime hostnames.

Inspect with `terraform output -json`; no output contains a secret.

## Verified gateway references

- [Create AI Gateway](https://learn.microsoft.com/en-us/azure/ai-gateway/quickstart-create-ai-gateway)
  and [concepts](https://learn.microsoft.com/en-us/azure/ai-gateway/concepts)
- ARM `2026-11-01`: [gateway](https://learn.microsoft.com/en-us/azure/templates/microsoft.apimanagement/aigateways),
  [provider](https://learn.microsoft.com/en-us/azure/templates/microsoft.apimanagement/aigateways/workspaces/modelproviders),
  [model](https://learn.microsoft.com/en-us/azure/templates/microsoft.apimanagement/aigateways/workspaces/modelproviders/models),
  [alias](https://learn.microsoft.com/en-us/azure/templates/microsoft.apimanagement/aigateways/workspaces/aliases).
  AzAPI local schema validation is disabled because the pinned provider may not
  bundle these newly published schemas; request fields follow these references.
- In-product [agent access](https://ai.gateway.azure.com/docs/agent-access),
  [Entra/runtime roles](https://ai.gateway.azure.com/docs/security/authenticate-entra),
  [user credential/OBO setup](https://ai.gateway.azure.com/docs/toolservers/access-backends-with-user-credentials),
  [IaC](https://ai.gateway.azure.com/docs/quickstarts/iac)
- [Official sample](https://github.com/Azure-Samples/simple-foundry-hosted-agent-python-aigateway/tree/main/infra/ai-gateway)
  (its older preview child-resource payloads are not mixed with the stable
  `2026-11-01` schemas used here).
