# financial-research-agent

Source-grounded equity research using the **Python Microsoft Agent Framework**, **Azure AI Gateway** for model and tool governance, **Web IQ** for public information, and opt-in **Work IQ** searches across OneDrive/SharePoint and email. Built as a new implementation inspired by the applications below, rather than a copy of their source.

## What is included

- Research dashboard with dynamic plans, editable steps/dependencies, explicit approval, streamed evidence, source-linked artifacts, PDF report download, and a hideable history drawer. The investigation form collapses after planning, and the original ask remains visible with the plan.
- Six Foundry-hosted Python agents: Planner/Orchestrator, Company, Fundamental & Technical, Knowledge, Forecaster, and Report.
- Per-step **X-ray vision** showing actual hosted-agent invocations and streamed tool calls, expandable input/output, statuses, correlation IDs, and observed durations. Activity survives reloads and retries.
- Prefilled **GME / AMC / KOSS** research, plus one-click deep-dive, dilution/squeeze-claim, and opt-in workplace presets. No typing is required to generate a plan.
- Keyless model inference through the new AI Gateway, plus gateway-routed MCP tools with verified Foundry toolbox connections. No direct-provider fallback.
- FastAPI web/API host with Entra sign-in, delegated on-behalf-of (OBO) calls to Foundry, and per-user Cosmos DB persistence.
- Terraform for the new AI Gateway, Foundry/model deployment, agent versions, Container Registry, Cosmos DB, managed identities, Entra applications, and the dashboard's Container App. Configuration uses `TF_VAR_*`.
- Workspace-based Application Insights, Azure Monitor resource diagnostics, and gateway OTLP telemetry for usage, research traces, and configurable prompt/response capture.
- An explicitly labeled local demo with synthetic responses and SQLite, plus backend and browser tests.

There is **no Yahoo Finance MCP server**, FMP dependency, or direct Microsoft Graph crawler. Web IQ provides searchable public evidence, not guaranteed live quotes or adjusted historical OHLCV. Agents must disclose unavailable data rather than manufacture indicators, valuation ratios, or prices.

## Architecture

```mermaid
flowchart TB
    User["User / browser dashboard<br/>Objective, tickers, workplace opt-in<br/>Connect Work IQ; authorize each agent<br/>Review plan, approve, view combined cited report"]
    Entra["Microsoft Entra ID<br/>User sign-in and delegated tokens"]

    subgraph Azure["Azure application"]
        subgraph AppNetwork["App virtual network"]
            API["FastAPI / Azure Container Apps<br/>Validate plans and approval<br/>Up to 3 dependency-ready steps in parallel<br/>Stream evidence and X-ray; persist results"]
            CosmosEndpoint["Cosmos private endpoint<br/>Private DNS"]
            Egress["NAT gateway<br/>Explicit outbound HTTPS"]
        end
        History[("Cosmos DB: public access disabled<br/>Per-user plans, results, history<br/>Separate full X-ray payloads; on-demand reads")]

        subgraph Foundry["Microsoft Foundry: Python Agent Framework hosted agents"]
            Planner["financial-planner<br/>Planner / Orchestrator<br/>Dynamic delegation plan; no retrieval tools"]
            Company["financial-company<br/>Company Agent<br/>Business, earnings, guidance, news"]
            Fundamental["financial-fundamental<br/>Fundamental & Technical Agent<br/>Filings, liquidity, dilution, market-data gaps"]
            Knowledge["financial-knowledge<br/>Knowledge Agent<br/>Opt-in files and email"]
            Forecaster["financial-forecaster<br/>Forecaster Agent<br/>Conditional scenarios + opt-in scoped SharePoint"]
            Report["financial-report<br/>Report Agent<br/>Cited synthesis; supplied evidence only"]
        end

        WebTools["Foundry Web IQ toolbox<br/>Allowlist: web, news, browse"]
        WorkTools["Foundry Work IQ toolbox<br/>Allowlist: retrieve, fetch,<br/>get_schema, search_paths"]

        subgraph Gateway["Azure AI Gateway - Microsoft.ApiManagement/aigateways"]
            Models["Model alias<br/>OpenAI Responses API"]
            PublicMCP["Public federated MCP route"]
            PrivateMCP["Workplace federated MCP route<br/>Per-user OBO to Work IQ"]
        end

        ModelBackend["Foundry model deployment<br/>Gateway managed identity"]

        subgraph Monitoring["Azure Monitor"]
            Insights["Application Insights<br/>API requests, research events,<br/>agent model/tool traces"]
            OTLP["Application Insights-managed OTLP<br/>Data collection rule<br/>Gateway managed identity"]
            Logs[("Shared Log Analytics workspace<br/>Application telemetry + resource diagnostics")]
            Metrics[("Azure Monitor workspace<br/>Gateway OTLP metrics")]
        end
    end

    WebIQ["Web IQ MCP"]
    PublicSources["Public sources<br/>Investor relations, SEC filings,<br/>earnings releases, financial news"]
    WorkIQ["Work IQ MCP<br/>Delegated user context"]
    M365["Microsoft 365<br/>OneDrive / SharePoint files + email<br/>User permissions apply"]

    User <-->|"Sign in"| Entra
    User <-->|"API token, approval, live X-ray, report"| API
    API <-->|"On-behalf-of token exchange"| Entra
    API <-->|"Save and resume over Private Link"| CosmosEndpoint
    CosmosEndpoint <--> History
    API -.->|"Public-service egress"| Egress
    API <-->|"Generate delegation plan"| Planner
    API <-->|"Approved company / earnings steps"| Company
    API <-->|"Approved fundamentals / SEC / technical steps"| Fundamental
    API <-->|"Approved opt-in knowledge steps"| Knowledge
    API -.->|"Minimal connection checks; return native consent links"| Knowledge
    API -.->|"Minimal connection checks; return native consent links"| Forecaster
    API <-->|"Cited public + authorized internal artifacts"| Forecaster
    API <-->|"All cited artifacts / final report"| Report
    Planner <-->|"Model inference: agent managed identity"| Models
    Company <--> Models
    Fundamental <--> Models
    Knowledge <--> Models
    Forecaster <--> Models
    Report <--> Models
    Models <--> ModelBackend
    Company <--> WebTools
    Fundamental <--> WebTools
    WebTools <-->|"Gateway-authorized managed identity"| PublicMCP
    PublicMCP <-->|"Upstream x-apikey: gateway only"| WebIQ
    WebIQ <--> PublicSources
    Knowledge <--> WorkTools
    Forecaster <-->|"Opt-in: retrieve only; fixed site scope"| WorkTools
    WorkTools <-->|"Delegated gateway user token"| PrivateMCP
    PrivateMCP <--> WorkIQ
    WorkIQ <--> M365
    API -.->|"Usage + prompts/responses"| Insights
    Planner -.-> Insights
    Company -.-> Insights
    Fundamental -.-> Insights
    Knowledge -.-> Insights
    Forecaster -.-> Insights
    Report -.-> Insights
    Gateway -.->|"Model/tool spans + payload capture"| OTLP
    OTLP --> Logs
    OTLP --> Metrics
    Insights -.->|"DCR association: gateway Monitoring dashboard"| OTLP
    Insights -->|"Workspace-based storage"| Logs
    Foundry -.->|"Resource diagnostics"| Logs
    History -.->|"Resource diagnostics"| Logs
    API -.->|"Container environment logs"| Logs
```

The dashboard calls the API, not the agents or source systems directly. All six hosted agents use the same published **gateway model alias**, rather than a direct Foundry model endpoint. The hosted Planner/Orchestrator proposes the delegation plan; the API validates approval and executes its dependencies. Company handles `company`/`earnings`; Fundamental & Technical handles `fundamentals`/`sec`/`technicals`; Knowledge handles `knowledge` and legacy `workplace` steps; Forecaster handles `forecast`; Report handles final synthesis. Agents do not call each other behind the approval boundary. Tool-free roles still make gateway model calls.

This follows the supplied specialist-agent architecture using the existing providers: **Web IQ** supplies public evidence and **Work IQ** supplies optional internal knowledge. No Foundry IQ index, separate financial-data provider, enterprise API, Teams/A2A channel, or evaluation service is implied to be deployed. Forecaster consumes cited artifacts, optionally including Knowledge results, and makes one site-scoped Work IQ search when workplace context is enabled; it does not invent a live forecasting API or price predictions.

The Container Apps environment is VNet-integrated. Cosmos uses a private endpoint and private DNS with public access disabled; Entra, Foundry, gateway, and telemetry HTTPS traffic uses NAT egress. The dashboard itself remains publicly reachable over authenticated HTTPS. The web/API keeps one replica warm (0.5 vCPU / 1 GiB each, maximum two replicas) to avoid scale-to-zero cold starts; idle compute remains billable. Local access to the Azure database requires connectivity to its private network.

Tool traffic follows **agent -> Foundry Toolbox -> AI Gateway -> Web IQ or Work IQ**. The toolbox preserves trusted Foundry caller context and manages its gateway connection credentials; it is not an alternate direct route to the upstream service. For workplace research, the toolbox obtains a delegated gateway token and the gateway exchanges it for a delegated Work IQ token. Neither the gateway's model managed identity nor a shared workplace account replaces the signed-in user.

The gateway can apply model aliases, access controls, model/tool policies, and observability to traffic routed through it. Registering a gateway alone does not reroute tools or configure telemetry. Terraform provisions telemetry and application infrastructure; enable managed IQ connections below to provision the MCP routes and Foundry connections too.

Workplace access is disabled unless selected on the request. The service validates plans before approval and execution, rejects cycles/unknown dependencies, and prevents public retrieval steps from depending on workplace results, including indirectly through a forecast. Forecaster and the tool-free Report agent can combine public and internal artifacts. With workplace context enabled, every forecast output is treated as private even without a Knowledge dependency, because Forecaster retrieves directly from SharePoint. **The research objective itself goes to public researchers**; use public company/topic identifiers there, not confidential excerpts.

### Forecaster SharePoint research

Set `TF_VAR_forecaster_sharepoint_site_url` to the canonical site root, for example
`https://YOUR_TENANT.sharepoint.com/sites/FinancialResearch`, and apply Terraform.
Use the site root rather than `/Shared%20Documents/Forms/AllItems.aspx`, which is
a document-library browser view. Terraform injects `RESEARCH_SHAREPOINT_SITE_URL`
and the Work IQ toolbox/gateway configuration into the Forecaster only.

When **Include relevant OneDrive/SharePoint files and email** is checked, the
Forecaster exposes only `workiq___retrieve`. Its application-owned wrapper fixes
`strategy="grounding"` and the native
`OneDriveAndSharePoint.items_by_url=[{"url": "<configured site>"}]` capability;
the model supplies only the search query and cannot override the scope, target
another agent, enable email, or invoke fetch/action tools. One non-parallel
retrieval call is followed by tool-free scenario synthesis. X-ray records the
actual `workiq___retrieve` call under the Forecaster.

Public-only forecasts make no Work IQ discovery or retrieval calls. An opted-in
forecast without a configured site fails explicitly. Work IQ uses the caller's
Microsoft 365 permissions and consent; an empty/unindexed site, denied access,
or missing consent must be distinguished from successful document retrieval.
The Knowledge Agent's existing files/email search behavior is unchanged.

Each advance executes a batch of **up to three dependency-ready steps concurrently**. Dependencies must complete before their consumers start; the final report still waits for all research. A compare-and-swap lease claims the batch once, and concurrent progress writes are serialized. Successful siblings are saved even when another step fails. The browser receives authenticated NDJSON progress, partial evidence, and X-ray updates directly from the advance request, rather than polling every second. Clients without the streaming Accept header retain the JSON API.

**View evidence and sources** stays collapsed by default, including while streaming.
A spinner beside its label indicates incoming evidence. Expand it to read live
updates or close it at any time; incoming updates preserve that choice.

Streaming does not bypass approval or act as a detached job queue. A disconnected request cancels unfinished work and records a retryable failure; already-completed results remain saved. Reopen a run in the history drawer and refresh/reapprove to resume. After a server crash, a five-minute execution lease must expire before recovery. Editing a plan invalidates prior results. Model inference, hosted-session cold starts, and upstream retrieval can still take time; parallelism overlaps independent work rather than making dependencies or provider latency disappear.

### X-ray vision

The API reads the hosted **Responses SSE stream** and persists observed agent/tool activity in the same owner-partitioned run as evidence arrives, streaming updates to the authenticated browser. X-ray shows actual agent names, tool names, parent relationships, returned/failed/interrupted status, Foundry response IDs, and **observer-side elapsed timings**; these are not claimed to be tool-server execution timings. A returned tool result is labeled `returned`, not assumed successful. Pending routes are labeled assignments, not calls.

Each planning and step X-ray section is a full accordion, collapsed by default. Expand the section, then **Input / output** on a call to inspect submitted payloads and returned artifacts. Open/closed state, including nested input/output panels, is preserved during streaming updates. Known credential fields, bearer tokens, and credential-bearing URL parameters are redacted; hidden reasoning and authentication headers are not collected. Full captured, redacted payloads are stored separately from run documents. Run history and streaming frames carry previews of at most 2,000 UTF-8 bytes each, sharing a 32,000-byte preview budget per hosted response; reaching that budget does not discard the full payload. Expanding **Input / output** fetches the full data through an owner-authenticated, non-cacheable API; failures show a retry control. A small account/run/version-keyed in-memory browser cache avoids refetching unchanged calls during streaming. Cosmos payloads use unindexed, size-bounded chunks in the same owner partition; local demo payloads use a separate SQLite table. Foundry transport and research-artifact size checks still apply. Output is rendered as inert text, not HTML. These records intentionally contain research and authorized workplace content and inherit the run's owner access controls. This X-ray redaction is separate from Application Insights/gateway payload capture settings.

Planning activity appears when the plan is returned. Existing saved runs remain readable; missing historical inputs/outputs are labeled **Not captured in this saved run**, rather than reconstructed. Payloads omitted or truncated under the previous limits cannot be recovered; full on-demand capture applies to new calls. Completed-step activity is retained on retry; editing a plan invalidates its evidence and activity. Demo activity is explicitly marked `DEMO` and never pretends that real Web IQ or Work IQ tools ran. The X-ray interaction is inspired by [maf-harness-workiq](https://github.com/scallighan/maf-harness-workiq).

Retrieval uses the framework's native budget: six model/tool rounds, 12 tool calls, or 100 seconds, followed by a final model response with tools disabled. Counts and elapsed time are checked after each batch, so these are best-effort bounds. Individual MCP requests time out after 30 seconds; tool errors are returned to the model so it can identify unavailable evidence instead of waiting indefinitely. Multi-stock plans should use focused questions and reuse earlier public artifacts. A budget-limited artifact must identify missing evidence rather than claim exhaustive coverage. The sample GlobalStandard deployment provides 300K TPM for the selected model to accommodate repeated model turns.

## Run locally

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js 22.12+ (Node.js 24 recommended),
and DejaVu fonts for PDF export (`fonts-dejavu-core` and `fonts-dejavu-extra` on Debian/Ubuntu).
The container image includes the fonts.

```bash
uv sync --extra dev --frozen
npm --prefix frontend ci
npm --prefix frontend run build
DEMO_MODE=true uv run financial-web
```

Open <http://127.0.0.1:8000>. The demo makes **no Azure, Web IQ, or Microsoft 365 calls** and labels every artifact as synthetic. SQLite persists history in `research.db`. It is not a fallback for failed live requests. Demo mode binds to loopback and must not be enabled in Azure.

For frontend development, run the API as above and `npm --prefix frontend run dev` in a second terminal; Vite proxies `/api` to the local backend. `.env.example` documents runtime settings. Production settings are emitted by Terraform; no secrets are needed in the browser.

## Sample prompts

The form opens with a complete GME/AMC/KOSS investigation and tickers already filled in. Click **Generate research plan**, review it, then **Approve and run**; or select a one-click preset. The prompts below are editable alternatives. These exercise live research only in a configured Azure deployment; local demo mode returns synthetic artifacts and a demonstration plan.

For examples 1-5, leave **Include relevant OneDrive/SharePoint files and email** unchecked. For examples 6-7, check it: requesting workplace information in the prompt does not enable access by itself. Use public topic/company names in the objective; do not paste confidential emails, document excerpts, or internal project identifiers into it.

### 1. Company overview and recent developments

**Tickers:** `GME` | **Workplace:** off

```text
Prepare a current research brief on GameStop (GME). Explain its business segments,
major revenue drivers, and three material developments reported in the last
30 days. Prefer investor-relations releases and primary sources; distinguish
company statements from news commentary. Cite source links and publication
dates, state the research as-of date, and end with risks and open questions.
```

### 2. Compare fundamentals across companies

**Tickers:** `GME, AMC, KOSS` | **Workplace:** off

```text
Compare GameStop, AMC Entertainment, and Koss using their latest annual filings
and quarterly results. Build a table of revenue growth, operating margin, free
cash flow, cash, and debt. Identify each fiscal period and any comparability
limitations. Show formulas and cited inputs for calculated metrics; mark
unavailable values rather than estimating them. Summarize the strongest and
weakest aspects of each business without making a personalized recommendation.
```

### 3. Earnings and guidance changes

**Tickers:** `AMC` | **Workplace:** off

```text
Review AMC Entertainment's two most recently reported quarters. Compare actual results,
management guidance, and commentary on demand, supply constraints, and margins.
Use earnings releases and publicly available call materials. Cite short direct
quotes where useful, with their dates and source links. Separate management
guidance from analyst expectations, and say when a transcript is unavailable.
```

### 4. SEC filings and risk analysis

**Tickers:** `GME, AMC` | **Workplace:** off

```text
Review GameStop's and AMC Entertainment's latest 10-K and available 10-Q filings.
Identify material discussion of liquidity, capital allocation, dilution,
debt maturities, and operating risks. Distinguish newly disclosed changes from
recurring risk language. Cite the filing dates, links, and returned section
locations. If earlier evidence is insufficient to establish a change, say so.
Finish with a prioritized due-diligence question list.
```

### 5. Technical analysis and market-data limitations

**Tickers:** `KOSS` | **Workplace:** off

```text
Assess whether the available public evidence supports a technical analysis
of Koss (KOSS). Look for sourced, dated price history sufficient for 50-day and
200-day moving averages and a 14-period RSI. Calculate indicators only if the
necessary series and adjustment basis are available; show the source and method.
Otherwise explain the missing inputs and omit the calculation. Do not treat
search snippets or delayed quotes as a live market feed.
```

This example tests evidence discipline as well as technical research. A clear explanation of missing data is a valid result, not a promise that Web IQ supplies historical OHLCV.

### 6. Discover relevant workplace files and email

**Tickers:** `GME, AMC, KOSS` | **Workplace:** on

```text
Find relevant OneDrive/SharePoint documents and email from the last 90 days
discussing GME, AMC, or KOSS research and earnings outlook. Search both files
and email within my existing access. Group findings by topic and source type,
and include returned titles or subjects, dates, authors or senders, and source
links when available. Clearly label internal context. Distinguish no relevant
results from inaccessible sources or missing consent; do not infer missing
metadata or source locations.
```

Try a public company/topic that you know appears in your accessible files and mail. Empty results are possible; this prompt does not assume your tenant contains research on these companies.

### 7. Combine public evidence with internal context

**Tickers:** `GME, AMC, KOSS` | **Workplace:** on

```text
Prepare a research memo on GME, AMC, and KOSS liquidity, dilution, and conditional
outlook. Research the latest public filings, earnings releases, and relevant
news. Separately find related OneDrive/SharePoint documents and email from the
last 90 days that I can access. In the final synthesis, compare the public
evidence with the internal commentary, label each source type, and highlight
agreements, contradictions, timing differences, and unresolved questions.
Keep internal evidence out of public web searches. Preserve citations and
limitations, and do not present internal opinions as public company guidance.
```

Select **Include relevant OneDrive/SharePoint files and email** to add workplace
context to either sample investigation. Connection status is checked after sign-in:
**Connected to Work IQ** appears in green when both agents are authorized; otherwise
**Connect Work IQ** is inline beside the checkbox. Its popup dialog lets you authorize
the Knowledge and Forecaster agents separately, then **Check connection again**.
The popup closes once connected; it does not add a connection panel to the page.
Authorization does not approve or resume research. An unchanged plan can be
explicitly reapproved and retried without losing completed results.

Connection checks only discover permitted tools; they do not call a model or
retrieve files/email. Only these minimal checks use Foundry response storage
to support native OAuth consent; research requests continue to use `store=false`.
Consent links are validated Microsoft connector URLs, kept out of saved research,
and refreshed by checking again.

To search the configured FinancialResearch SharePoint site for the `FRA-SP` PDF research pack,
include that request in the objective; the Forecaster searches this site when workplace context is enabled.
It distinguishes the pack's historical FY2025 baseline from later public evidence.
Upload the PDFs from `sample-documents/sharepoint/` and allow Microsoft 365 search
indexing before expecting them in results. Verify a `forecast` step is present
before approving; the site search happens within that step.

Before approving, verify that the plan includes a knowledge (or legacy workplace) step and a final report depending on all research steps. Public retrieval must not depend on private results, including indirectly through a forecast; the application rejects such plans.

### Try the workflow controls

| Feature | What to try | Expected behavior |
| --- | --- | --- |
| Approval checkpoint | Generate the comparison plan and inspect it before approving. | Planning is tool-free; no research steps run before approval. |
| Edit the plan | Open **Edit plan, dependencies, or step order**. Change an instruction, or remove a step and update its dependents. | IDs must stay unique, dependencies must precede their steps, and the final report must depend on every remaining research step. Plan edits invalidate prior results. |
| Inspect evidence | After execution, expand **View evidence and sources** on a completed step. | Each artifact exposes its reported findings, returned citations, and limitations. |
| X-ray vision | Leave **X-ray vision** checked and expand **Input / output** on a call; reopen the run from **Research history** afterward. | Live call metadata and previews remain lightweight; full captured, redacted inputs/outputs load on expansion and remain available in history for new calls. |
| Resume saved work | Reload the page, open the run from **Research history**, and select **Resume approved plan** if available. | Completed steps remain saved; unfinished approved steps can continue. An in-flight step may finish, but subsequent steps require browser requests. |
| Retry a failed step | After resolving a reported access, consent, or service issue, use **Reapprove and retry** with the unchanged plan. | Completed results are retained. A crashed execution may require the five-minute lease to expire first. |
| Export | Complete a run and select **Download report**. | The final cited synthesis downloads as a searchable PDF with headings, tables, page numbers, and clickable source links. |

## Configure AI Gateway, Web IQ, and Work IQ

Use the **new Azure AI Gateway** described in the [quickstart](https://learn.microsoft.com/en-us/azure/ai-gateway/quickstart-create-ai-gateway), resource type **`Microsoft.ApiManagement/aigateways`**. This is not a classic `Microsoft.ApiManagement/service` APIM deployment. Gateway runtime endpoints, Foundry toolbox endpoints, and upstream MCP endpoints are three different addresses; do not substitute one for another.

### Model inference

Terraform registers the Foundry model provider, model, and a Responses-compatible alias (default: `financial-chat`) on the gateway. Copy the **SDK base URL** and callable alias from the gateway catalog; do not derive the runtime hostname from the resource name. All six agents require:

```text
AI_GATEWAY_MODEL_ENDPOINT=https://<copied-runtime-host>/default/models/openai/v1
AI_GATEWAY_MODEL=<published-model-alias>
```

The Python agent uses Agent Framework's `OpenAIChatClient` (the **Responses API** client), which appends `/responses`. Do not supply that full operation URL as the SDK base. Responses supports reasoning-enabled function calls for models such as `gpt-6.1-sol`; Chat Completions rejects that combination. Its refreshable token provider requests **`https://ai.gateway.azure.com/.default`** using the hosted agent instance's managed identity, or Azure CLI for local agent development. Give each agent **AI Gateway Models User** access. The gateway's identity separately needs **Foundry User** on the model backend. No gateway runtime API key or provider key is needed in the application.

For toolbox calls, `FoundryToolbox` supplies the authenticated transport and trusted caller headers. A scoped MCP client uses `mode="legacy"` to negotiate a handshake-based protocol, and `MCPStreamableHTTPTool` exposes only the role's allowed tools. Automatic modern discovery otherwise adds per-request metadata that Foundry's older downstream MCP hop cannot forward. This compatibility setting does not bypass the toolbox or gateway, change user identity, or patch the SDK globally.

### Governed MCP routes

Set **`TF_VAR_manage_iq_connections=true`** and put **`TF_VAR_webiq_api_key`** in your ignored `terraform/.env` (or equivalent local environment file). Terraform creates both federated MCP routes and their Foundry connections. The Web IQ key is ephemeral/write-only and is never passed to agents or saved in plans/state. The generated confidential OAuth client secret is retained in Terraform state, so secure that state. Publish toolbox versions with `uv run python scripts/provision_toolboxes.py` after applying and completing administrator consent; copy its nonsecret endpoint exports into your local configuration.

Alternatively, leave managed IQ connections disabled and create **two separate federated MCP servers on the gateway**, then reference them from **two separate Foundry toolboxes**, preferably in the provisioned project:

| Gateway route | Upstream MCP backend | Gateway-to-backend authentication |
| --- | --- | --- |
| Public research | `https://api.microsoft.ai/v3/mcp` | Use your Web IQ entitlement with an `x-apikey` header or supported Entra authentication. Store upstream credentials in the gateway backend, not the application. |
| Workplace research | `https://workiq.svc.cloud.microsoft/mcp` | Select **OAuth 2.0 -> On behalf of**. Request the explicit backend scope `api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask`. Use the delegated exchange application and its federated managed identity; never select a shared account or app-only Work IQ access. |

Make each backend **required**, so backend failures are surfaced rather than silently omitted from discovery. Expose only `web`, `news`, and `browse` on the public server and `retrieve`, `fetch`, `get_schema`, and `search_paths` on the workplace server. Keep their upstream names unchanged: do not add a gateway backend namespace, since the Foundry toolbox adds the `webiq___` or `workiq___` prefix.

Copy each full gateway MCP endpoint from the portal, for example:

```text
https://<copied-runtime-host>/default/toolservers/<server-name>/mcp
```

For **each Foundry toolbox**, configure exactly one custom MCP source with the alias `webiq` or `workiq`. Set **both** its `server_url` and its **project connection target** to that source's gateway MCP URL, not `api.microsoft.ai` or `workiq.svc.cloud.microsoft`. Configure authentication in the project connection rather than inline tool headers:

| Foundry connection to gateway | Authentication and authorization |
| --- | --- |
| Public toolbox | Managed identity with a gateway-audience token and **AI Gateway Tools User** access to the public MCP server. Grant the role to the identity actually selected by that connection. |
| Workplace toolbox | Delegated OAuth requesting `https://ai.gateway.azure.com/Data.All` and `offline_access`. Consent the connection's OAuth client for Azure AI Gateway Dataplane and give intended users **AI Gateway Tools User** access to the workplace MCP server. |

For custom OAuth, register the connection's generated `properties.redirectUrl` as a **Web** redirect URI on its OAuth client application after creating the connection (automated for managed IQ connections). This is separate from the dashboard's SPA redirect; see the [Terraform setup guide](terraform/README.md#gateway-routes-and-existing-toolboxes).

Client-to-gateway consent and gateway-to-Work-IQ consent are separate. Prepare the gateway's Work IQ token-exchange application, delegated backend permission/admin consent, `FederationApp.Access` scope, gateway preauthorization, attached user-assigned managed identity, and federated trust as described in [Access backends with user credentials](https://ai.gateway.azure.com/docs/toolservers/access-backends-with-user-credentials). Terraform provisions the exchange identity/application foundation and, with managed IQ connections enabled, the backend OBO profile. Administrator API consent and first-use per-user Foundry consent remain required.

Work IQ also requires **AI Gateway Tools User** access on the gateway's Work IQ route. Without it, discovery can return HTTP 403 before a consent link is available. To admit all tenant user accounts, set `TF_VAR_allow_all_tenant_users=true`; Terraform discovers current member/guest accounts and grants project and Work IQ route access. **New tenant users are included on the next Terraform apply**, not automatically at sign-in. This requires directory read access, not group creation or Entra P1/P2. It does not grant access to other users' documents, email, research history, or telemetry. Allow RBAC propagation, sign out/in, and retry **Connect Work IQ**. The default remains an explicit `TF_VAR_user_object_ids` allowlist.

The initial infrastructure apply additionally requires **`TF_VAR_workiq_backend_application_id`**, the actual Work IQ API application/client UUID in your tenant, not its Application ID URI or the exchange application's client ID. `terraform -chdir=terraform output -json gateway_route_setup` shows the provisioned exchange application/identity IDs and the connection settings needed for setup. If the public toolbox is in another project, also supply `TF_VAR_webiq_toolbox_project_principal_id` so its project-managed identity receives gateway tool access; an ARM project resource ID is not a principal ID.

The public agent permits only **`webiq___web`**, **`webiq___news`**, and **`webiq___browse`**; tools outside this allowlist are not exposed even if accidentally included in the toolbox.

For Work IQ, this implementation permits only `workiq___retrieve`, `workiq___fetch`, `workiq___get_schema`, and `workiq___search_paths`; `ask`, write/action tools, and unrelated toolbox functions are not exposed. The retrieval tool supports relevant files and email under the signed-in user's Microsoft 365 permissions. An empty permitted tool set fails agent initialization explicitly.

### Application configuration and route verification

Set these Terraform inputs before deploying the agents:

| Input | Value |
| --- | --- |
| `TF_VAR_ai_gateway_model_endpoint` | Copied gateway OpenAI SDK base URL ending in `/openai/v1`. |
| `TF_VAR_ai_gateway_model` | Published callable model alias. |
| `TF_VAR_gateway_webiq_mcp_endpoint` | Full gateway public MCP endpoint. |
| `TF_VAR_gateway_workiq_mcp_endpoint` | Full gateway workplace MCP endpoint. |
| `TF_VAR_webiq_toolbox_endpoint` | Foundry public toolbox MCP endpoint. |
| `TF_VAR_workiq_toolbox_endpoint` | Foundry workplace toolbox MCP endpoint. |

A Foundry toolbox URL looks like:

```text
https://<account>.services.ai.azure.com/api/projects/<project>/toolboxes/<toolbox>/mcp?api-version=v1
```

Before discovery, the agent reads the toolbox definition and project connection **without requesting credentials**, checks both endpoint sources against its configured gateway MCP URL, and pins the verified immutable toolbox version. Direct-upstream routes, mismatched connections, additional toolbox sources, inline authentication, and incorrect aliases fail initialization. The agent identity therefore needs permission to read toolbox definitions and connection metadata as well as invoke its toolbox. Existing direct tool connections must be migrated explicitly; there is no direct-call fallback.

Configure read-only tool access/approval in Foundry before running the app; plan approval is separate from OAuth consent and MCP tool approval. For per-user Work IQ consent, use **Connect Work IQ** in the dashboard, complete each agent's Microsoft authorization link, then check again and explicitly retry the unchanged plan. Missing consent, denied requests, incomplete responses, and empty answers are surfaced rather than replaced with synthetic data.

The workplace agent forwards trusted Foundry caller headers through `FoundryToolbox`, while its managed identity authenticates to Foundry. The application does not accept a user ID from a browser form and never uses an app-only Microsoft 365 token. If toolboxes live in another project, grant the corresponding agent instance identity access there and give that project's selected public-tool connection identity gateway runtime access.

### Verify gateway governance

After deploying the Terraform telemetry configuration, run sample prompt 1 and sample prompt 7. Check that gateway traces show Responses requests for planning, research, and synthesis, plus calls to the correct public/workplace MCP routes. The API's user-to-Foundry orchestration calls remain direct Foundry calls: they host the agent and are not model-provider inference calls. Confirm a known workplace result respects the test user's permissions; a successful tool listing alone does not prove delegated access. Apply policies in AI Gateway and verify their effects in its telemetry before relying on them.

Setup references:

- [Create the new AI Gateway](https://learn.microsoft.com/en-us/azure/ai-gateway/quickstart-create-ai-gateway)
- [Agent Framework clients and gateway endpoints](https://ai.gateway.azure.com/docs/agent-access)
- [Gateway runtime Entra scopes and roles](https://ai.gateway.azure.com/docs/security/authenticate-entra)
- [Govern Foundry MCP tools through a gateway](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/governance)
- [Web IQ MCP and authentication](https://learn.microsoft.com/en-us/web-iq/integrations/mcp)
- [Connect a Foundry project to Work IQ](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/mcp/quickstart/foundry)
- [Foundry MCP/toolbox connections](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/model-context-protocol)

## Application usage, prompts, and diagnostics

Terraform connects the web/API and all six agents to **workspace-based Application Insights**, sharing the application's **Log Analytics workspace**. Keyless ingestion uses the runtime managed identities with **Monitoring Metrics Publisher** access. The new AI Gateway uses a **native Azure Monitor OTLP exporter** with the same Application Insights component's service-managed data collection rule and metrics workspace, not a classic APIM logger. Terraform enables native OTLP and uses the returned endpoints so **Monitoring > Settings > General shows Application Insights as the telemetry destination**, rather than a custom OTLP destination. Resource diagnostic settings and Container Apps environment logs also flow to Log Analytics. See [the Terraform observability configuration](terraform/README.md) for resource coverage, settings, and native gateway queries.

The deployed defaults are `TF_VAR_capture_prompt_content=true`, `TF_VAR_telemetry_sampling_percentage=100`, and `TF_VAR_telemetry_retention_days=30`. Set capture to `false` and reapply Terraform to disable new application, agent, and gateway content capture. Application telemetry includes HTTP requests/durations/errors, outbound dependencies, planning and approval events, step outcomes, and completed runs. The API records each agent invocation's JSON input and successful research artifact with run/step/role identifiers and a trace ID. Agent Framework additionally records model messages and tool arguments/results. This measures **server-side app usage**, not browser clicks or client-side JavaScript errors.

**Captured prompts, responses, and tool results can contain OneDrive documents and email content.** Telemetry readers can access that content independently of the original user's Microsoft 365 permissions. Restrict workspace access and set retention accordingly. There is no automatic content redaction. The application does not add authentication headers or delegated tokens to payload records; rejected upstream error bodies are not recorded. Prompt logs bypass console logging, and the SDK's unencrypted offline telemetry cache is disabled.

API payloads are split into numbered 4,000-character `AppTraces` records to avoid silently truncating long reports. Match `OperationId`, run/step, and message type, order by `payload.part`, and verify the received count matches `payload.parts` when reconstructing content. Native agent/gateway payloads have their own size limits. Telemetry can still be sampled, delayed, or dropped during failures; it is not the durable research history or a complete audit archive. Completed research remains in Cosmos DB.

In the shared workspace's **Logs**, inspect server-side usage:

```kusto
AppRequests
| where TimeGenerated > ago(24h)
| summarize Requests=count(), Failures=countif(Success == false),
            P95DurationMs=percentile(DurationMs, 95) by AppRoleName, Name
```

Find a research run's planning, approval, and execution events, then filter the `Run` column to follow one investigation:

```kusto
AppTraces
| where TimeGenerated > ago(24h)
| where Message startswith "research."
| project TimeGenerated, AppRoleName, Message, OperationId,
          Run=tostring(Properties["research.run.id"]),
          Step=tostring(Properties["research.step.id"]),
          Part=toint(Properties["payload.part"]),
          Parts=toint(Properties["payload.parts"]),
          Content=tostring(Properties["payload.text"])
| order by TimeGenerated asc, Part asc
```

Inspect native Agent Framework model/tool spans:

```kusto
AppDependencies
| where TimeGenerated > ago(24h)
| where isnotempty(Properties["gen_ai.operation.name"])
| project TimeGenerated, AppRoleName, Name, Success, OperationId,
          Input=Properties["gen_ai.input.messages"],
          Output=Properties["gen_ai.output.messages"],
          Arguments=Properties["gen_ai.tool.call.arguments"],
          Result=Properties["gen_ai.tool.call.result"]
```

Gateway-native telemetry uses `OTelLogs` and `OTelSpans` in the same workspace, rather than `AppTraces`; see the gateway queries in [terraform/README.md](terraform/README.md). The gateway uses Application Insights' own native DCR for its built-in Monitoring dashboard. Resource Graph indexing and the portal's cached destination lookup can take several minutes to reflect that link. Gateway metrics require **Monitoring Data Reader** access to the managed Azure Monitor workspace; Terraform grants this to `user_object_ids`. Terraform outputs `application_insights_id`, `log_analytics_workspace_id`, and `gateway_telemetry` identify the destinations.

For local development, telemetry is off unless `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. Use `ENABLE_SENSITIVE_DATA=true` only when content capture is intended, and grant the signed-in Azure CLI identity ingestion access to that Application Insights resource. `.env.example` lists the settings. Production Terraform injects the destination and capture flags automatically. Capture settings affect new telemetry only; disabling capture does not remove previously ingested content.

## Deploy to Azure

See [terraform/README.md](terraform/README.md) and [terraform/env.sample](terraform/env.sample) for required inputs, outputs, consent, and role assignments. Use an Azure region with hosted-agent availability and model quota.

1. Load your `TF_VAR_*` configuration and apply infrastructure with image URIs empty to provision the gateway and supporting resources.
2. Copy the gateway's actual model SDK endpoint and alias, configure its two MCP routes and the Foundry toolboxes above, and complete both gateway and Work IQ delegated consent. Grant the Entra API application's Foundry delegated permission/admin consent and give intended users Foundry project access.
3. Build and push both images to the provisioned registry. Use immutable image digests for releases.
4. Set the image URI/toolbox variables and apply Terraform again to publish all six agents and the dashboard. Complete browser redirect registration as described in the Terraform guide.

Build from the repository root, selecting the correct Docker target:

```bash
docker build --target runtime -t <registry>/financial-web:<release> .
docker build --target agent -t <registry>/financial-agent:<release> .
```

The `runtime` target starts `financial-web` on port 8000; the `agent` target starts the Foundry `ResponsesHostServer` (`financial-agent`). Both run as a non-root user. Hosted agents are stateless; the web service owns approved plans, artifacts, and history in Cosmos DB. AI Gateway governs routed inference and MCP traffic, not the dashboard's history storage. No deployment has been applied by creating this repository.

Production authentication validates JWT signature, tenant, issuer, audience, browser client, expiry, and delegated scope. A managed-identity federated assertion performs OBO to Foundry without a client secret. Data access is partitioned by validated tenant/user identity; API responses are marked `no-store`. Report Markdown is sanitized before display, and remote images are blocked.

## Checks

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run pyright
uv run pytest
npm --prefix frontend run build
npm --prefix frontend exec -- playwright install chromium
npm --prefix frontend test
terraform -chdir=terraform init -backend=false
terraform -chdir=terraform fmt -check
terraform -chdir=terraform validate
terraform -chdir=terraform test
```

The browser test starts and stops an isolated local demo using a temporary SQLite database. Gateway tests verify inference routing and reject direct MCP connections; Terraform tests use mocked providers. Automated tests do not require tenant credentials and do not establish live service connectivity. Before sharing an Azure deployment, sign in as an intended user, run one public-only investigation, then an opt-in workplace investigation with known accessible email and OneDrive sources; verify gateway traces, returned citations, denied-access behavior, and cross-user history isolation.

## Inspired By

* https://github.com/scallighan/maf-harness-workiq
* https://github.com/akshata29/agents/tree/main/finagent_dynamic_app