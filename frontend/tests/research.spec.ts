import { expect, test } from "@playwright/test";

test("plan generation shows a spinner beside the button and clears it when complete", async ({ page }) => {
  let release = () => {};
  const ready = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/runs", async (route) => {
    if (route.request().method() === "POST") await ready;
    await route.continue();
  });
  await page.goto("/");
  const generate = page.getByRole("button", { name: "Generate research plan", exact: true });
  await generate.click();
  try {
    await expect(page.getByRole("img", { name: "Generating research plan", exact: true })).toBeVisible();
    await expect(generate).toBeDisabled();
    await expect(generate).toHaveAttribute("aria-busy", "true");
  } finally {
    release();
  }
  await expect(page.locator("#run-status")).toHaveText("awaiting approval");
  await expect(page.locator("#planning-spinner")).toBeHidden();
  await expect(page.locator("#create")).not.toHaveAttribute("aria-busy");
  await expect(page.locator(".xray-help")).toHaveText(
    "Expand an X-ray section, then Input / output to inspect calls.",
  );
});

test("plan generation failure removes the spinner and allows retry", async ({ page }) => {
  await page.route("**/api/runs", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    await route.fulfill({ status: 502, json: { detail: "Planner is temporarily unavailable." } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Generate research plan", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Planner is temporarily unavailable.");
  await expect(page.locator("#planning-spinner")).toBeHidden();
  await expect(page.locator("#create")).toBeEnabled();
  await expect(page.locator("#create")).not.toHaveAttribute("aria-busy");
});

test("already connected Work IQ shows an inline green status without a popup", async ({ page }) => {
  let checks = 0;
  await page.route("**/api/workiq/authorization", async (route) => {
    checks++;
    await route.fulfill({ json: ["knowledge", "forecaster"].map((role) => ({
      role, status: "ready", consent_link: null,
    })) });
  });
  await page.goto("/");
  await expect(page.locator("#workiq-connected")).toBeVisible();
  await expect(page.locator("#workiq-connected")).toHaveText("Connected to Work IQ");
  await expect(page.locator("#workiq-connected")).toHaveCSS("color", "rgb(23, 99, 69)");
  await expect(page.locator("#workiq-connect")).toBeHidden();
  await expect(page.getByRole("dialog", { name: "Work IQ connection" })).toBeHidden();
  await expect(page.locator(".workplace-option").getByLabel("Include relevant OneDrive")).not.toBeChecked();
  await page.getByLabel("Include relevant OneDrive").check();
  await page.getByRole("button", { name: "Generate research plan" }).click();
  await expect(page.locator("#run-status")).toHaveText("awaiting approval");
  await expect(page.locator("#workiq-connected-run")).toBeVisible();
  await expect(page.locator("#workiq-connect-run")).toBeHidden();
  expect(checks).toBe(1);
});

test("Work IQ consent links block planning until rechecked and never approve automatically", async ({ page }) => {
  let connected = false;
  let plans = 0;
  let approvals = 0;
  await page.route("**/api/workiq/authorization", async (route) => {
    expect(route.request().postDataJSON()).toEqual({ include_workplace: true });
    await route.fulfill({ json: ["knowledge", "forecaster"].map((role) => ({
      role, status: connected ? "ready" : "consent_required",
      consent_link: connected ? null : `https://logic-apis-westus.consent.azure-apim.net/login?data=${role}-challenge`,
    })) });
  });
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().endsWith("/api/runs")) plans++;
    if (request.url().endsWith("/approval")) approvals++;
  });
  await page.goto("/");
  await expect(page.locator("#workiq-connect")).toHaveText("Connect Work IQ");
  await expect(page.locator(".workplace-option").getByRole("button", { name: "Connect Work IQ" })).toBeVisible();
  await expect(page.locator("#workiq-connected")).toBeHidden();
  await expect(page.getByRole("dialog", { name: "Work IQ connection" })).toBeHidden();
  await page.getByLabel("Include relevant OneDrive").check();
  await expect(page.getByRole("button", { name: "Connect Work IQ", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Generate research plan" }).click();
  await expect(page.getByRole("dialog", { name: "Work IQ connection" })).toBeVisible();
  await expect(page.locator("#workiq-status")).toContainText("Open each authorization link");
  expect(plans).toBe(0);
  for (const role of ["Knowledge", "Forecaster"]) {
    const link = page.getByRole("link", { name: `Authorize ${role} Agent` });
    await expect(link).toHaveAttribute("href", /logic-apis-westus\.consent\.azure-apim\.net\/login\?data=/);
    await expect(link).toHaveAttribute("target", "_blank");
    await expect(link).toHaveAttribute("rel", "noopener noreferrer");
  }
  connected = true;
  await page.getByRole("button", { name: "Check connection again" }).click();
  await expect(page.getByRole("dialog", { name: "Work IQ connection" })).toBeHidden();
  await expect(page.locator("#workiq-connected")).toBeVisible();
  await expect(page.locator("#workiq-connect")).toBeHidden();
  await expect(page.locator("#workiq-links a")).toHaveCount(0);
  expect(plans).toBe(0);
  expect(approvals).toBe(0);
  await page.getByRole("button", { name: "Generate research plan" }).click();
  await expect(page.locator("#run-status")).toHaveText("awaiting approval");
  expect(plans).toBe(1);
  expect(approvals).toBe(0);
  await expect(page.locator("#planning-activity")).not.toContainText("challenge");
});

test("failed Work IQ connection checks surface errors and can be retried", async ({ page }) => {
  let checks = 0;
  await page.route("**/api/workiq/authorization", async (route) => {
    checks++;
    if (checks === 1) {
      await route.fulfill({ status: 502, json: { detail: "Work IQ could not be reached." } });
    } else {
      await route.fulfill({ json: ["knowledge", "forecaster"].map((role) => ({
        role, status: "ready", consent_link: null,
      })) });
    }
  });
  await page.goto("/");
  await expect(page.getByRole("alert")).toContainText("Work IQ could not be reached");
  await expect(page.locator("#workiq-connect")).toBeEnabled();
  await page.getByRole("button", { name: "Connect Work IQ", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Work IQ connection" })).toBeHidden();
  await expect(page.locator("#workiq-connected")).toBeVisible();
  await expect(page.locator("#workspace")).toBeHidden();
});

test("Work IQ connection popup can be dismissed with close or Escape on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/api/workiq/authorization", async (route) => {
    await route.fulfill({ json: ["knowledge", "forecaster"].map((role) => ({
      role, status: "consent_required",
      consent_link: `https://logic-apis-westus.consent.azure-apim.net/login?data=${role}-challenge`,
    })) });
  });
  await page.goto("/");
  const connect = page.locator("#workiq-connect");
  const dialog = page.getByRole("dialog", { name: "Work IQ connection" });
  await expect(connect).toBeEnabled();
  await expect(connect).toHaveText("Connect Work IQ");
  await connect.click();
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("link", { name: "Authorize Knowledge Agent" })).toBeVisible();
  expect(await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(connect).toBeFocused();
  await connect.click();
  await page.getByRole("button", { name: "Close connection dialog" }).click();
  await expect(dialog).toBeHidden();
  await expect(connect).toBeVisible();
  await expect(page.getByLabel("Include relevant OneDrive")).not.toBeChecked();
});

test("reconnecting a saved failed run preserves completed evidence and requires explicit retry", async ({ page }) => {
  let requireConsent = false;
  let failedOnce = false;
  let approvals = 0;
  await page.route("**/api/workiq/authorization", async (route) => {
    await route.fulfill({ json: ["knowledge", "forecaster"].map((role) => ({
      role, status: requireConsent && role === "knowledge" ? "consent_required" : "ready",
      consent_link: requireConsent && role === "knowledge"
        ? "https://logic-apis-westus.consent.azure-apim.net/login?data=retry-challenge" : null,
    })) });
  });
  await page.route("**/api/runs/*/advance", async (route) => {
    const response = await route.fetch();
    if (failedOnce) return route.fulfill({ response });
    failedOnce = true;
    requireConsent = true;
    const frames = (await response.text()).trim().split("\n").map((line) => JSON.parse(line));
    const run = frames.at(-1).run;
    run.status = "failed";
    run.error = "Work IQ authorization is required.";
    run.results.workplace.status = "failed";
    run.results.workplace.error = run.error;
    await route.fulfill({ response, body: JSON.stringify({ type: "complete", run }) + "\n" });
  });
  page.on("request", (request) => { if (request.url().endsWith("/approval")) approvals++; });
  await page.goto("/");
  await page.getByLabel("Include relevant OneDrive").check();
  await page.getByRole("button", { name: "Generate research plan" }).click();
  await page.getByRole("button", { name: "Approve and run" }).click();
  await expect(page.locator("#run-status")).toHaveText("failed");
  const completed = await page.locator('#steps > li').first().locator('details[data-detail="step-public"] > div').textContent();
  await page.getByRole("button", { name: "Connect Work IQ", exact: true }).click();
  await expect(page.getByRole("link", { name: "Authorize Knowledge Agent" })).toBeVisible();
  expect(approvals).toBe(1);
  requireConsent = false;
  await page.getByRole("button", { name: "Check connection again" }).click();
  await expect(page.getByRole("dialog", { name: "Work IQ connection" })).toBeHidden();
  await expect(page.locator("#workiq-connected-run")).toBeVisible();
  await expect(page.locator("#run-status")).toHaveText("failed");
  await expect(page.locator("#steps > li").first().locator('details[data-detail="step-public"] > div')).toHaveText(completed ?? "");
  expect(approvals).toBe(1);
  await page.getByRole("button", { name: "Reapprove and retry", exact: true }).click();
  await expect(page.locator("#run-status")).toHaveText("completed");
  expect(approvals).toBe(2);
});

test("step prompts and evidence have matching independently controlled accordions", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Generate research plan" }).click();
  const step = page.locator("#steps > li").first();
  const prompt = step.locator('details[data-detail="prompt-public"]');
  await expect(prompt).toHaveJSProperty("open", false);
  await expect(prompt.locator("> p")).toBeHidden();
  await prompt.locator("> summary").focus();
  await page.keyboard.press("Enter");
  await expect(prompt.locator("> p")).toBeVisible();
  const instruction = await prompt.locator("> p").textContent();
  await page.getByRole("button", { name: "Approve and run" }).click();
  await expect(page.locator("#run-status")).toHaveText("completed");
  await expect(prompt).toHaveJSProperty("open", true);
  await expect(prompt.locator("> p")).toHaveText(instruction ?? "");
  const evidence = step.locator('details[data-detail="step-public"]');
  const xray = step.locator(".xray-panel");
  await expect(evidence).toHaveJSProperty("open", false);
  const appearance = async (selector: string) => step.locator(selector).evaluate((panel) => {
    const style = getComputedStyle(panel);
    const summary = getComputedStyle(panel.querySelector("summary")!);
    return [style.border, style.borderRadius, style.backgroundColor, style.padding, summary.color, summary.fontWeight];
  });
  const xrayAppearance = await appearance(".xray-panel");
  expect(await appearance('[data-detail="prompt-public"]')).toEqual(xrayAppearance);
  expect(await appearance('[data-detail="step-public"]')).toEqual(xrayAppearance);
  await page.getByLabel("X-ray vision").uncheck();
  await expect(xray).toBeHidden();
  await expect(prompt.locator("> p")).toBeVisible();
  await expect(evidence).toBeVisible();
  await evidence.locator("> summary").click();
  await expect(evidence.locator("> div")).toBeVisible();
  await prompt.locator("> summary").click();
  await expect(prompt.locator("> p")).toBeHidden();
  await expect(evidence.locator("> div")).toBeVisible();
});

test("full X-ray payloads load only on expansion, retry failures, and remain inert", async ({ page }) => {
  let requests = 0;
  let release = () => {};
  const ready = new Promise<void>((resolve) => { release = resolve; });
  const fullOutput = JSON.stringify({
    result: "full evidence ".repeat(5000) + "complete payload ending",
    markup: "<script>window.__injected=true</script>",
  });
  await page.route("**/api/runs/*/activities/*/payload", async (route) => {
    requests++;
    if (requests === 1) {
      return route.fulfill({ status: 502, json: { detail: "Payload storage is temporarily unavailable." } });
    }
    await ready;
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), output: fullOutput } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Generate research plan" }).click();
  await expect(page.locator("#run-status")).toHaveText("awaiting approval");
  await expect(page.locator("#create")).toBeEnabled();
  expect(requests).toBe(0);
  const panel = page.locator("#planning-activity > details");
  await panel.locator("> summary").click();
  expect(requests).toBe(0);
  const io = panel.locator(".call-io").first();
  await io.locator("> summary").click();
  await expect(io.getByRole("status")).toContainText("Payload storage is temporarily unavailable.");
  await io.getByRole("button", { name: "Retry loading input / output" }).click();
  try {
    await expect(io.getByRole("status")).toHaveText("Loading full input / output...");
    await io.locator("> summary").click();
  } finally {
    release();
  }
  await expect(io.locator("pre").last()).toContainText("complete payload ending");
  await expect(io).toHaveJSProperty("open", false);
  await expect(io.locator("pre").last()).toBeHidden();
  await io.locator("> summary").click();
  await expect(io.locator("pre").last()).toBeVisible();
  await expect(io.locator("script")).toHaveCount(0);
  await page.getByLabel("X-ray vision").uncheck();
  await page.getByLabel("X-ray vision").check();
  await expect(io.locator("pre").last()).toContainText("complete payload ending");
  expect(requests).toBe(2);
});

test("approve a plan, view sources, and reload saved history", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("DEMO MODE - synthetic output only.", { exact: false })).toBeVisible();
  await expect(page.getByLabel("Research objective")).toHaveValue(/Compare GME, AMC, and KOSS/);
  await expect(page.getByLabel("Tickers")).toHaveValue("GME, AMC, KOSS");
  await expect(page.getByLabel("Include relevant OneDrive")).not.toBeChecked();
  await expect(page.getByRole("group", { name: "Sample investigations" }).getByRole("button")).toHaveText([
    "GME / AMC / KOSS comparison", "GME Deep dive",
  ]);
  await expect(page.getByText("Ready to run:", { exact: false })).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText(/meme.stock/i);
  await page.getByRole("button", { name: "GME Deep dive" }).click();
  await expect(page.getByLabel("Tickers")).toHaveValue("GME");
  await page.getByRole("button", { name: "GME / AMC / KOSS comparison" }).click();
  await page.getByLabel("Include relevant OneDrive").check();
  await expect(page.getByLabel("Include relevant OneDrive")).toBeChecked();
  const originalAsk = await page.getByLabel("Research objective").inputValue();
  await page.getByRole("button", { name: "Generate research plan" }).click();
  await expect(page.locator("#investigation")).toHaveJSProperty("open", false);
  await expect(page.locator("#original-ask")).toHaveText(originalAsk);
  await expect(page.getByLabel("Research objective")).toBeHidden();
  await expect(page.locator("#run-status")).toHaveText("awaiting approval");
  await expect(page.locator("#steps > li")).toHaveCount(5);
  await expect(page.locator("#planning-activity")).toContainText("Planner / Orchestrator");
  await expect(page.locator("#report")).toBeHidden();
  await page.getByRole("button", { name: "Approve and run" }).click();
  await expect(page.locator("#run-status")).toHaveText("completed");
  await expect(page.locator("#report")).toContainText("No Web IQ, Work IQ, or financial data was queried.");
  await expect(page.locator("#steps")).toContainText("Fundamental & Technical Agent");
  await expect(page.locator("#steps")).toContainText("Forecaster Agent");
  await expect(page.locator("#steps")).toContainText("Knowledge Agent");
  await expect(page.locator("#steps")).toContainText("Report Agent");
  const reportXray = page.locator("#steps > li").last().locator(".xray-panel");
  await reportXray.locator(":scope > summary").click();
  await reportXray.getByText("Input / output", { exact: true }).click();
  await page.getByLabel("X-ray vision").uncheck();
  await expect(page.locator(".xray-panel:visible")).toHaveCount(0);
  await page.getByLabel("X-ray vision").check();
  await expect(page.locator(".xray-panel:visible")).toHaveCount(6);
  await expect(reportXray).toHaveJSProperty("open", true);
  await expect(reportXray.locator("pre").first()).toBeVisible();
  await page.reload();
  await expect(page.locator("#history-drawer")).not.toBeVisible();
  await page.getByRole("button", { name: "Research history", exact: true }).click();
  await page.locator("#history button").first().click();
  await expect(page.locator("#history-drawer")).not.toBeVisible();
  await expect(page.locator("#run-status")).toHaveText("completed");
  await expect(page.locator("#original-ask")).toHaveText(originalAsk);
  await expect(page.getByRole("button", { name: "Download report" })).toBeVisible();
  const downloaded = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download report" }).click();
  const download = await downloaded;
  expect(download.suggestedFilename()).toMatch(/^research-.+\.pdf$/);
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream!) chunks.push(Buffer.from(chunk));
  expect(Buffer.concat(chunks).subarray(0, 5).toString()).toBe("%PDF-");
});

test("rendered artifacts cannot run HTML or load remote media", async ({ page }) => {
  await page.route("**/api/runs/*/advance", async (route) => {
    const response = await route.fetch();
    const body = (await response.text()).split("\n").filter(Boolean).map((line) => {
      const event = JSON.parse(line);
      if (event.run) for (const result of Object.values(event.run.results) as { status: string; text: string }[]) {
        if (result.status === "completed") result.text =
          '<script>window.__injected=true</script><img src="https://invalid.example/tracker">' +
          '<video poster="https://invalid.example/poster"></video>\n\n' +
          '[Unsafe](javascript:alert(1)) [Source](https://www.sec.gov/)';
      }
      return JSON.stringify(event);
    }).join("\n") + "\n";
    await route.fulfill({ response, body });
  });

  await page.goto("/");
  await page.getByLabel("Research objective").fill("Research public earnings and source disclosures");
  await page.getByRole("button", { name: "Generate research plan" }).click();
  await page.getByRole("button", { name: "Approve and run" }).click();
  await expect(page.locator("#run-status")).toHaveText("completed");
  await expect(page.locator("#report script, #report img, #report video")).toHaveCount(0);
  await expect(page.locator('#report a[href^="javascript:"]')).toHaveCount(0);
  await expect(page.locator("#report").getByRole("link", { name: "Source" })).toHaveAttribute(
    "href", "https://www.sec.gov/",
  );
});

test("streamed evidence and X-ray input/output appear before completion", async ({ page }) => {
  await page.addInitScript(() => {
    const originalFetch = window.fetch.bind(window);
    let held = false;
    window.fetch = async (...args: Parameters<typeof fetch>) => {
      const response = await originalFetch(...args);
      if (!String(args[0]).endsWith("/advance") || held) return response;
      held = true;
      const body = await response.text();
      const frames = body.trim().split("\n").map((line) => JSON.parse(line));
      const run = structuredClone(frames.at(-1).run);
      run.status = "running";
      run.results.public.status = "running";
      run.results.public.text = "";
      run.results.public.activity.push({
        id: "streamed-tool", kind: "tool", name: "webiq___web", role: "company",
        status: "returned", started_at: new Date().toISOString(), duration_ms: 3000,
        response_id: "response-live-test", demo: false, input: '{"query":"GME earnings"}',
        output: '{"results":["<script>window.__injected=true</script>","source evidence"]}',
      });
      return new Response(new ReadableStream({
        start(controller) {
          const encoder = new TextEncoder();
          controller.enqueue(encoder.encode(JSON.stringify({ type: "run", run }) + "\n"));
          Object.assign(window, { updateResearchStream: (text?: string) => {
            if (text !== undefined) run.results.public.text = text;
            controller.enqueue(encoder.encode(JSON.stringify({ type: "run", run }) + "\n"));
          }, releaseResearchStream: () => {
            controller.enqueue(encoder.encode(body));
            controller.close();
          } });
        },
      }), { headers: { "Content-Type": "application/x-ndjson" } });
    };
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Generate research plan" }).click();
  await page.getByRole("button", { name: "Approve and run" }).click();
  try {
    await expect(page.locator("#steps .activity.tool")).toContainText("webiq___web");
    await expect(page.locator("#run-status")).toHaveText("running");
    const evidence = page.locator('#steps > li').first().locator('details[data-detail="step-public"]');
    await expect(evidence).toHaveJSProperty("open", false);
    await expect(evidence.getByRole("img", { name: "Receiving evidence" })).toBeVisible();
    await expect(evidence.locator("> div")).toBeHidden();
    await evidence.locator("> summary").click();
    await expect(evidence.locator("> div")).toHaveText("Waiting for evidence...");
    await page.evaluate(() => Reflect.get(window, "updateResearchStream")("Partial evidence as it arrives"));
    await expect(evidence).toHaveJSProperty("open", true);
    await expect(evidence.locator("> div")).toHaveText("Partial evidence as it arrives");
    await evidence.locator("> summary").click();
    await page.evaluate(() => Reflect.get(window, "updateResearchStream")("More evidence as it arrives"));
    await expect(evidence).toHaveJSProperty("open", false);
    await expect(evidence.locator("> div")).toHaveText("More evidence as it arrives");
    await expect(evidence.locator("> div")).toBeHidden();
    await expect(evidence.getByRole("img", { name: "Receiving evidence" })).toBeVisible();
    const call = page.locator("#steps .activity.tool");
    const panel = page.locator("#steps > li").first().locator(".xray-panel");
    await expect(panel).toHaveJSProperty("open", false);
    await panel.locator(":scope > summary").click();
    await expect(call.locator(".badge")).toHaveText("returned");
    await call.getByText("Input / output", { exact: true }).click();
    await expect(call.locator("pre").first()).toContainText('"query": "GME earnings"');
    await expect(call.locator("pre").last()).toContainText("source evidence");
    await expect(call.locator("script")).toHaveCount(0);
    await page.evaluate(() => Reflect.get(window, "updateResearchStream")());
    await expect(panel).toHaveJSProperty("open", true);
    await expect(call.locator("pre").first()).toBeVisible();
    await page.getByLabel("X-ray vision").uncheck();
    await page.getByLabel("X-ray vision").check();
    await expect(panel).toHaveJSProperty("open", true);
    await expect(call.locator("pre").first()).toBeVisible();
    await panel.locator(":scope > summary").click();
    await expect(call.locator("pre").first()).toBeHidden();
    await page.evaluate(() => Reflect.get(window, "updateResearchStream")());
    await expect(panel).toHaveJSProperty("open", false);
    await page.getByLabel("X-ray vision").uncheck();
    await page.getByLabel("X-ray vision").check();
    await expect(panel).toHaveJSProperty("open", false);
    await expect(evidence).toHaveJSProperty("open", false);
    await expect(page.locator("#steps")).toContainText("More evidence as it arrives");
    await page.getByRole("button", { name: "Research history", exact: true }).click();
    await expect(page.locator("#history-drawer")).toBeVisible();
    await page.getByRole("button", { name: "Close history" }).click();
  } finally {
    await page.evaluate(() => Reflect.get(window, "releaseResearchStream")?.());
  }
  await expect(page.locator("#run-status")).toHaveText("completed");
  await expect(page.locator("#steps .evidence-spinner")).toHaveCount(0);
  await expect(page.locator('#steps details[data-detail="step-public"]')).toHaveJSProperty("open", false);
});

test("history drawer and investigation accordion work on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("button", { name: "Research history", exact: true }).click();
  await expect(page.locator("#history-drawer")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator("#history-drawer")).toBeHidden();
  await page.getByRole("button", { name: "Generate research plan" }).click();
  await expect(page.locator("#original-ask")).toContainText("Compare GME, AMC, and KOSS");
  await expect(page.locator("#investigation")).toHaveJSProperty("open", false);
  await page.locator("#investigation > summary").click();
  await expect(page.getByLabel("Research objective")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
