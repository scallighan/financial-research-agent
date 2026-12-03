import { InteractionRequiredAuthError, PublicClientApplication } from "@azure/msal-browser";
import DOMPurify from "dompurify";
import { marked } from "marked";
import "./style.css";

type Step = { id: string; title: string; kind: string; instruction: string; depends_on: string[] };
type Plan = { title: string; steps: Step[] };
type Activity = {
  id: string; kind: "agent" | "tool"; name: string; role: string; status: string;
  started_at: string; duration_ms: number | null; response_id: string | null; demo: boolean;
  input?: string | null; output?: string | null;
  input_ref?: string | null; output_ref?: string | null;
};
type ActivityPayload = Pick<Activity, "input" | "output" | "input_ref" | "output_ref">;
type Result = { status: string; text: string; error: string | null; activity?: Activity[] };
type Run = {
  id: string; revision: number; status: string; plan: Plan; error: string | null;
  results: Record<string, Result>; lease_until: string | null;
  planning_activity?: Activity[];
  request: { objective: string; tickers: string[]; include_workplace: boolean };
};
type Config = {
  demo: boolean; tenantId: string; clientId: string; scope: string;
  agents?: Record<string, { name: string; label: string; source: string }>;
  routing?: Record<string, string>;
};
type WorkIQAuthorization = {
  role: "knowledge" | "forecaster"; status: "ready" | "consent_required"; consent_link: string | null;
};
const element = <T extends HTMLElement = HTMLElement>(id: string): T => {
  const found = document.getElementById(id);
  if (!found) throw new Error(`Missing interface element: ${id}`);
  return found as T;
};
let config: Config;
let auth: PublicClientApplication | undefined;
let current: Run | undefined;
let busy = false;
let selection = 0;
let workiqReadyUntil = 0;
let workiqAccount = "";
let workiqCheck: Promise<boolean> | undefined;
const activityPayloads = new Map<string, Promise<ActivityPayload>>();

function currentWorkIQAccount(): string {
  return config.demo ? "demo" : auth?.getActiveAccount()?.homeAccountId ?? "";
}

function workiqConnected(): boolean {
  const account = currentWorkIQAccount();
  return !!account && account === workiqAccount && Date.now() < workiqReadyUntil;
}

function renderWorkIQConnection(): void {
  const ready = workiqConnected();
  const activeRun = !!current?.request.include_workplace && current.status !== "completed";
  element("workiq-connected").hidden = !ready;
  element("workiq-connected-run").hidden = !ready || !activeRun;
  element("workiq-connect").hidden = ready;
  element("workiq-connect-run").hidden = ready || !activeRun;
  for (const id of ["workiq-connect", "workiq-connect-run"]) {
    const button = element<HTMLButtonElement>(id);
    button.textContent = workiqCheck ? "Checking Work IQ..." : "Connect Work IQ";
    button.disabled = busy || !!workiqCheck;
  }
}

async function authorizeWorkIQ(force = false, showDialog = true): Promise<boolean> {
  if (!force && workiqConnected()) {
    renderWorkIQConnection();
    return true;
  }
  const dialog = element<HTMLDialogElement>("workiq-authorization");
  if (showDialog && !dialog.open) dialog.showModal();
  if (!workiqCheck) {
    workiqCheck = checkWorkIQConnection().finally(() => {
      workiqCheck = undefined;
      renderWorkIQConnection();
    });
    renderWorkIQConnection();
  }
  return await workiqCheck;
}

async function checkWorkIQConnection(): Promise<boolean> {
  const account = currentWorkIQAccount();
  workiqReadyUntil = 0;
  element("workiq-links").replaceChildren();
  element("workiq-status").textContent = "Checking the Knowledge and Forecaster connections...";
  try {
    const connections = await api<WorkIQAuthorization[]>("/workiq/authorization", "POST", { include_workplace: true });
    if (account !== currentWorkIQAccount()) throw new Error("The signed-in account changed. Check Work IQ again.");
    if (connections.length !== 2 || new Set(connections.map((item) => item.role)).size !== 2 ||
        connections.some((item) => !["knowledge", "forecaster"].includes(item.role) ||
          !["ready", "consent_required"].includes(item.status))) {
      throw new Error("Work IQ returned an invalid connection status.");
    }
    for (const connection of connections) {
      if (connection.status !== "consent_required") continue;
      const url = new URL(connection.consent_link ?? "");
      if (url.protocol !== "https:" || !/^logic-apis-[a-z0-9-]+\.consent\.azure-apim\.net$/.test(url.hostname) ||
          (url.port && url.port !== "443") || url.username || url.password || url.hash ||
          url.pathname !== "/login" || !url.search) {
        throw new Error("Work IQ returned an unsupported consent destination.");
      }
      const link = document.createElement("a");
      link.href = url.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.referrerPolicy = "no-referrer";
      link.textContent = `Authorize ${connection.role === "knowledge" ? "Knowledge" : "Forecaster"} Agent`;
      element("workiq-links").append(link);
    }
    const ready = connections.every((item) => item.status === "ready");
    workiqAccount = account;
    if (ready) workiqReadyUntil = Date.now() + 5 * 60_000;
    element("workiq-status").textContent = ready
      ? config.demo ? "Demo connection ready. No Microsoft 365 connection was made."
        : "Work IQ is connected. Generate a plan, or explicitly approve/retry your existing research."
      : "Open each authorization link, complete Microsoft sign-in in the new tab, then check the connection again. Existing research is preserved; nothing resumes automatically.";
    if (ready) element<HTMLDialogElement>("workiq-authorization").close();
    return ready;
  } catch (error) {
    element("workiq-links").replaceChildren();
    element("workiq-status").textContent = `${error instanceof Error ? error.message : String(error)} Check again to retry.`;
    throw error;
  }
}

function showError(error: unknown): void {
  element("error").textContent = error instanceof Error ? error.message : String(error);
  element("error").hidden = false;
}

async function accessToken(): Promise<string> {
  if (config.demo) return "";
  if (!auth) throw new Error("Sign-in is unavailable.");
  const account = auth.getActiveAccount();
  if (!account) throw new Error("Sign in before starting research.");
  try {
    return (await auth.acquireTokenSilent({ account, scopes: [config.scope] })).accessToken;
  } catch (error) {
    if (!(error instanceof InteractionRequiredAuthError)) throw error;
    return (await auth.acquireTokenPopup({ account, scopes: [config.scope] })).accessToken;
  }
}

async function request(path: string, method = "GET", body?: unknown, accept = "application/json"): Promise<Response> {
  const token = await accessToken();
  const response = await fetch(`/api${path}`, {
    method,
    headers: { "Content-Type": "application/json", Accept: accept, ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  if (!response.ok) {
    const problem = await response.json();
    throw new Error(typeof problem.detail === "string" ? problem.detail : JSON.stringify(problem.detail));
  }
  return response;
}

async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  return await (await request(path, method, body)).json() as T;
}

function markdown(target: HTMLElement, text: string): void {
  target.innerHTML = DOMPurify.sanitize(marked.parse(text, { async: false }), {
    ALLOWED_TAGS: [
      "p", "a", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "strong", "em",
      "blockquote", "pre", "code", "br", "hr", "table", "thead", "tbody", "tr", "th", "td", "del",
    ],
    ALLOWED_ATTR: ["href", "title"],
  });
  for (const link of target.querySelectorAll("a")) {
    const url = new URL(link.href, location.origin);
    if (!["https:", "http:"].includes(url.protocol)) link.removeAttribute("href");
    link.rel = "noopener noreferrer";
    link.target = "_blank";
  }
}

function activityView(activity: Activity[], heading: string, key: string, runId: string): HTMLElement {
  const panel = document.createElement("details");
  panel.className = "accordion-panel xray-panel";
  panel.dataset.detail = key;
  panel.hidden = !element<HTMLInputElement>("xray").checked;
  const title = document.createElement("summary");
  title.textContent = heading;
  panel.append(title);
  if (!activity.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No calls recorded yet. Assigned routes are not execution evidence.";
    panel.append(empty);
    return panel;
  }
  const list = document.createElement("ol");
  list.className = "activity-list";
  for (const call of activity) {
    const item = document.createElement("li");
    item.className = `activity ${call.kind} ${call.status}`;
    const name = document.createElement("strong");
    const spec = config.agents?.[call.role];
    name.textContent = call.kind === "agent" ? spec?.label ?? call.name : call.name;
    const status = document.createElement("span");
    status.className = "badge";
    status.textContent = `${call.demo ? "DEMO / " : ""}${call.status}`;
    const meta = document.createElement("p");
    meta.className = "muted";
    const duration = call.duration_ms === null
      ? call.status === "running" ? "in progress" : "timing unavailable"
      : `${(call.duration_ms / 1000).toFixed(2)}s observed`;
    meta.textContent = `${call.kind} | ${call.kind === "agent" ? call.name + " | " : ""}${duration}`;
    item.append(name, status, meta);
    if (call.response_id) {
      const correlation = document.createElement("small");
      correlation.textContent = `Foundry response: ${call.response_id}`;
      item.append(correlation);
    }
    const details = document.createElement("details");
    details.className = "call-io";
    details.dataset.detail = `call-${call.id}`;
    const summary = document.createElement("summary");
    summary.textContent = "Input / output";
    details.append(summary);
    const bodies = new Map<"input" | "output", HTMLPreElement>();
    const display = (field: "input" | "output", value: string | null | undefined, full = false): void => {
      let text = value === "" && !call[`${field}_ref`] ? "Not captured: previous X-ray payload limit reached."
        : value === "" ? full ? "Empty payload." : "Full payload available on expansion."
        : value ?? (call.status === "running" ? "Waiting for data..." : "Not captured in this saved run.");
      try { text = JSON.stringify(JSON.parse(text), null, 2); } catch { /* Plain-text or preview payload. */ }
      bodies.get(field)!.textContent = text;
    };
    for (const field of ["input", "output"] as const) {
      const heading = document.createElement("h5");
      heading.textContent = field === "input" ? "Input" : "Output";
      const body = document.createElement("pre");
      bodies.set(field, body);
      display(field, call[field]);
      details.append(heading, body);
    }
    if (call.input_ref || call.output_ref) {
      const status = document.createElement("p");
      status.setAttribute("role", "status");
      const retry = document.createElement("button");
      retry.textContent = "Retry loading input / output";
      retry.dataset.localAction = "";
      retry.hidden = true;
      details.append(status, retry);
      let loading = false;
      let loaded = false;
      const load = async (): Promise<void> => {
        if (loading || loaded || !details.open || !panel.open || panel.hidden || !details.isConnected) return;
        loading = true;
        retry.hidden = true;
        status.className = "muted";
        status.textContent = "Loading full input / output...";
        const cacheKey = JSON.stringify([
          currentWorkIQAccount(), runId, call.id, call.input_ref, call.output_ref,
        ]);
        try {
          let pending = activityPayloads.get(cacheKey);
          if (!pending) {
            pending = api<ActivityPayload>(
              `/runs/${encodeURIComponent(runId)}/activities/${encodeURIComponent(call.id)}/payload`,
            );
            activityPayloads.set(cacheKey, pending);
            if (activityPayloads.size > 8) activityPayloads.delete(activityPayloads.keys().next().value!);
          }
          const payload = await pending;
          display("input", payload.input, true);
          display("output", payload.output, true);
          loaded = true;
          status.textContent = "";
        } catch (error) {
          activityPayloads.delete(cacheKey);
          status.className = "error";
          status.textContent = `Full X-ray data could not be loaded: ${error instanceof Error ? error.message : String(error)}`;
          retry.hidden = false;
        } finally {
          loading = false;
        }
      };
      details.addEventListener("toggle", () => { void load(); });
      panel.addEventListener("toggle", () => { void load(); });
      retry.onclick = () => { void load(); };
    }
    item.append(details);
    list.append(item);
  }
  panel.append(list);
  return panel;
}

function render(run: Run): void {
  const expanded = new Set(
    current?.id === run.id
      ? [...document.querySelectorAll<HTMLDetailsElement>("#workspace details[open][data-detail]")].map((item) => item.dataset.detail)
      : [],
  );
  if (current?.id !== run.id) element<HTMLDetailsElement>("investigation").open = false;
  current = run;
  element("workspace").hidden = false;
  element("run-title").textContent = run.plan.title;
  element("run-status").textContent = run.status.replaceAll("_", " ");
  element("run-error").hidden = !run.error;
  element("run-error").textContent = run.error;
  element("original-ask").textContent = run.request.objective;
  element("original-context").textContent =
    `${run.request.tickers.join(", ") || "No tickers specified"} | Workplace context ${run.request.include_workplace ? "enabled" : "off"}`;
  element("planning-activity").replaceChildren(activityView(
    run.planning_activity ?? [], "Plan generation X-ray", `xray-${run.id}-plan`, run.id,
  ));
  const steps = element("steps");
  steps.replaceChildren();
  for (const step of run.plan.steps) {
    const result = run.results[step.id];
    const card = document.createElement("li");
    card.className = `step ${result?.status ?? "pending"}`;
    const title = document.createElement("h3");
    title.textContent = `${step.title} - ${result?.status ?? "pending"}`;
    const meta = document.createElement("p");
    meta.className = "muted";
    meta.textContent = `${step.kind} | ${step.id} | Depends on: ${step.depends_on.join(", ") || "none"}`;
    const role = config.routing?.[step.kind];
    const assigned = role ? config.agents?.[role] : undefined;
    if (assigned) meta.textContent += ` | Assigned: ${assigned.label} (${assigned.source})`;
    const instruction = document.createElement("p");
    instruction.textContent = step.instruction;
    const prompt = document.createElement("details");
    prompt.className = "accordion-panel";
    prompt.dataset.detail = `prompt-${step.id}`;
    const promptSummary = document.createElement("summary");
    promptSummary.textContent = "Step prompt";
    prompt.append(promptSummary, instruction);
    card.append(title, meta, prompt);
    card.append(activityView(result?.activity ?? [], "Step X-ray", `xray-${run.id}-${step.id}`, run.id));
    if (result?.text || result?.status === "running") {
      const details = document.createElement("details");
      details.className = "accordion-panel";
      details.dataset.detail = `step-${step.id}`;
      const summary = document.createElement("summary");
      summary.textContent = "View evidence and sources";
      if (result.status === "running") {
        const spinner = document.createElement("span");
        spinner.className = "evidence-spinner";
        spinner.setAttribute("role", "img");
        spinner.setAttribute("aria-label", "Receiving evidence");
        spinner.style.animationDelay = `-${performance.now() % 800}ms`;
        summary.append(spinner);
      }
      const body = document.createElement("div");
      markdown(body, result.text || "Waiting for evidence...");
      details.append(summary, body);
      card.append(details);
    }
    if (result?.error) {
      const error = document.createElement("p");
      error.className = "error";
      error.textContent = result.error;
      card.append(error);
    }
    steps.append(card);
  }
  for (const detail of document.querySelectorAll<HTMLDetailsElement>("#workspace details[data-detail]")) {
    if (expanded.has(detail.dataset.detail)) detail.open = true;
  }
  element<HTMLTextAreaElement>("plan-json").value = JSON.stringify(run.plan, null, 2);
  element("editor").hidden = run.status === "running" || run.status === "completed" || busy;
  element("approve").hidden = !["awaiting_approval", "approved"].includes(run.status);
  element("approve").textContent =
    run.status === "approved" ? "Approve edited plan and run" : "Approve and run";
  element("resume").hidden = run.status !== "approved";
  element("recover").hidden = !["failed", "running"].includes(run.status);
  element<HTMLButtonElement>("recover").disabled =
    run.status === "running" && !!run.lease_until && Date.parse(run.lease_until) > Date.now();
  element("download").hidden = run.status !== "completed";
  renderWorkIQConnection();
  element("report").hidden = run.status !== "completed";
  if (run.status === "completed") markdown(element("report"), run.results[run.plan.steps.at(-1)!.id].text);
}

async function history(): Promise<void> {
  const runs = await api<{ id: string; title: string; status: string }[]>("/runs");
  const nav = element("history");
  nav.replaceChildren();
  for (const run of runs) {
    const button = document.createElement("button");
    button.textContent = `${run.title} (${run.status.replaceAll("_", " ")})`;
    button.disabled = busy;
    button.onclick = () => action(async () => {
      const version = ++selection;
      const loaded = await api<Run>(`/runs/${run.id}`);
      if (version === selection) {
        render(loaded);
        element<HTMLDialogElement>("history-drawer").close();
      }
    });
    nav.append(button);
  }
  if (!runs.length) nav.textContent = "No research runs yet.";
}

async function action(work: () => Promise<void>): Promise<void> {
  if (busy) return;
  busy = true;
  element("error").hidden = true;
  for (const button of document.querySelectorAll<HTMLButtonElement>("button:not([data-local-action])")) button.disabled = true;
  element("activity").textContent = "Working...";
  try {
    await work();
  } catch (error) {
    showError(error);
  } finally {
    busy = false;
    for (const button of document.querySelectorAll("button")) button.disabled = false;
    element("activity").textContent = "";
    if (current) render(current);
    else renderWorkIQConnection();
  }
}

async function execute(): Promise<void> {
  if (!current) return;
  if (current.request.include_workplace && !await authorizeWorkIQ()) return;
  const id = current.id;
  while (current.status === "approved") {
    element("activity").textContent = "Research in progress. Completed steps are saved automatically.";
    const response = await request(`/runs/${id}/advance`, "POST", undefined, "application/x-ndjson");
    if (!response.body || !response.headers.get("content-type")?.includes("application/x-ndjson")) {
      throw new Error("The server did not return a research stream. Refresh the run before retrying.");
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let complete = false;
    const consume = (line: string): void => {
      if (!line.trim()) return;
      const event = JSON.parse(line) as { type: string; run?: Run; detail?: string };
      if (event.type === "error") throw new Error(event.detail ?? "Research streaming failed.");
      if ((event.type === "run" || event.type === "complete") && event.run?.id === id) {
        render(event.run);
        if (event.type === "complete") complete = true;
      }
    };
    try {
      while (true) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value, { stream: !done });
        let boundary: number;
        while ((boundary = buffer.indexOf("\n")) !== -1) {
          consume(buffer.slice(0, boundary));
          buffer = buffer.slice(boundary + 1);
        }
        if (buffer.length > 4_000_000) throw new Error("The research stream exceeded its frame limit.");
        if (done) break;
      }
      consume(buffer);
      if (!complete) throw new Error("The research stream was interrupted. Refresh the run before retrying.");
    } finally {
      await reader.cancel();
      reader.releaseLock();
    }
  }
  await history();
  if (current.status === "failed" && current.request.include_workplace) workiqReadyUntil = 0;
}

async function approve(): Promise<void> {
  if (!current) return;
  if (current.request.include_workplace && !await authorizeWorkIQ()) return;
  const plan: unknown = JSON.parse(element<HTMLTextAreaElement>("plan-json").value);
  render(await api<Run>(`/runs/${current.id}/approval`, "PUT", { revision: current.revision, plan }));
  await execute();
}

element<HTMLFormElement>("research").onsubmit = (event) => {
  event.preventDefault();
  void action(async () => {
    if (element<HTMLInputElement>("workplace").checked && !await authorizeWorkIQ()) return;
    element("planning-spinner").hidden = false;
    element("create").setAttribute("aria-busy", "true");
    try {
      const tickers = element<HTMLInputElement>("tickers").value.split(",").map((s) => s.trim()).filter(Boolean);
      render(await api<Run>("/runs", "POST", {
        objective: element<HTMLTextAreaElement>("objective").value, tickers,
        include_workplace: element<HTMLInputElement>("workplace").checked,
      }));
      await history();
    } finally {
      element("planning-spinner").hidden = true;
      element("create").removeAttribute("aria-busy");
    }
  });
};
element("approve").onclick = () => { void action(approve); };
element("recover").onclick = () => { void action(approve); };
element("resume").onclick = () => { void action(execute); };
for (const id of ["workiq-connect", "workiq-connect-run", "workiq-check"]) {
  element(id).onclick = () => { void action(async () => { await authorizeWorkIQ(true); }); };
}
element("workiq-close").onclick = () => { element<HTMLDialogElement>("workiq-authorization").close(); };
element<HTMLInputElement>("workplace").onchange = () => {
  if (element<HTMLInputElement>("workplace").checked) {
    void authorizeWorkIQ(false, false).catch(showError);
  }
};
element("history-toggle").onclick = () => { element<HTMLDialogElement>("history-drawer").showModal(); };
element("history-close").onclick = () => { element<HTMLDialogElement>("history-drawer").close(); };
element("history-drawer").onclick = (event) => {
  if (event.target === event.currentTarget) {
    const dialog = element<HTMLDialogElement>("history-drawer");
    const bounds = dialog.getBoundingClientRect();
    if (event.clientX > bounds.right || event.clientY > bounds.bottom || event.clientY < bounds.top) dialog.close();
  }
};
element<HTMLInputElement>("xray").onchange = () => {
  if (current) render(current);
};
element("refresh").onclick = () => { void action(async () => {
  await history();
  if (current) render(await api<Run>(`/runs/${current.id}`));
}); };
element("download").onclick = () => { void action(async () => {
  if (!current) return;
  const response = await request(`/runs/${current.id}/report.pdf`, "GET", undefined, "application/pdf");
  if (!response.headers.get("content-type")?.startsWith("application/pdf")) {
    throw new Error("The server did not return a PDF report.");
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = `research-${current.id}.pdf`;
  link.click();
  URL.revokeObjectURL(url);
}); };
element("signin").onclick = () => { void action(async () => {
  if (!auth) return;
  const result = await auth.loginPopup({ scopes: [config.scope] });
  auth.setActiveAccount(result.account);
  workiqReadyUntil = 0;
  element("workiq-links").replaceChildren();
  element<HTMLDialogElement>("workiq-authorization").close();
  element("signin").textContent = result.account.name ?? "Signed in";
  await history();
  void authorizeWorkIQ(false, false).catch(showError);
}); };

const presets: Record<string, { objective: string; tickers: string }> = {
  comparison: {
    objective: element<HTMLTextAreaElement>("objective").defaultValue,
    tickers: "GME, AMC, KOSS",
  },
  gme: {
    objective: "Investigate GME using its latest available filings and earnings. Examine cash and investments, operating cash flow, business performance, capital allocation, dilution, and verifiable catalysts. Separate reported facts from market narratives and construct evidence-based scenarios without inventing price targets or squeeze probabilities.",
    tickers: "GME",
  },
};
for (const button of document.querySelectorAll<HTMLButtonElement>("[data-preset]")) {
  button.onclick = () => {
    const preset = presets[button.dataset.preset ?? ""];
    if (!preset) throw new Error("Unknown sample investigation.");
    element<HTMLTextAreaElement>("objective").value = preset.objective;
    element<HTMLInputElement>("tickers").value = preset.tickers;
  };
}

async function main(): Promise<void> {
  const response = await fetch("/api/config");
  if (!response.ok) throw new Error("Unable to load application configuration.");
  config = await response.json() as Config;
  element("demo").hidden = !config.demo;
  element("signin").hidden = config.demo;
  if (!config.demo) {
    auth = new PublicClientApplication({
      auth: {
        clientId: config.clientId,
        authority: `https://login.microsoftonline.com/${config.tenantId}`,
        redirectUri: location.origin,
      },
      cache: { cacheLocation: "sessionStorage" },
    });
    await auth.initialize();
    const redirect = await auth.handleRedirectPromise();
    const account = redirect?.account ?? auth.getAllAccounts()[0];
    if (account) {
      auth.setActiveAccount(account);
      element("signin").textContent = account.name ?? "Signed in";
    } else return;
  }
  await history();
  void authorizeWorkIQ(false, false).catch(showError);
}
void main().catch(showError);
