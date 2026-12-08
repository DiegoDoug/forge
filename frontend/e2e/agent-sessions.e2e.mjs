// Browser E2E for Agent Sessions v1 (T10). Run with e2e/run.sh, which
// starts a fresh backend and the built frontend first.
//
//   FORGE_E2E_BASE      frontend origin            (default http://localhost:3000)
//   FORGE_E2E_BACKEND   backend origin for the MCP agent (default http://127.0.0.1:8000)
//   FORGE_E2E_LAN_BASE  a non-loopback http:// origin for the same frontend; the
//                       plain-HTTP lease test is skipped when unset
//
// Every flow uses the real app: Playwright drives Chromium, and the agent is
// an MCP client (e2e/agent.mjs) holding a project-bound token.

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

import { Agent } from "./agent.mjs";

// CommonJS resolution, so a globally installed Playwright works too.
const { chromium, request: playwrightRequest } = createRequire(import.meta.url)("playwright");

const BASE = process.env.FORGE_E2E_BASE ?? "http://localhost:3000";
const BACKEND = process.env.FORGE_E2E_BACKEND ?? "http://127.0.0.1:8000";
const LAN_BASE = process.env.FORGE_E2E_LAN_BASE ?? "";
const PASSWORD = "correct horse battery";
const KEY = "ghp_" + "k".repeat(36);
const FRONTEND = dirname(dirname(fileURLToPath(import.meta.url)));
const CARD = { name: "Agent approval request" };

const tests = [];
const test = (name, fn) => tests.push({ name, fn });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function eventually(check, { timeout = 15000, message = "condition" } = {}) {
  const until = Date.now() + timeout;
  let last;
  while (Date.now() < until) {
    try {
      const value = await check();
      if (value) return value;
    } catch (err) {
      last = err;
    }
    await sleep(200);
  }
  throw new Error(`timed out waiting for ${message}${last ? `: ${last.message}` : ""}`);
}

// ------------------------------------------------------------------ setup --

let admin;
let browser;

async function api(method, path, data) {
  const res = await admin.fetch(path, { method, data });
  const text = await res.text();
  if (!res.ok()) throw new Error(`${method} ${path} -> ${res.status()}: ${text}`);
  return text ? JSON.parse(text) : null;
}

async function unlock(requestContext, base = BASE) {
  const status = await (await requestContext.get(`${base}/api/setup/status`)).json();
  const path = status.setup_completed ? "/api/auth/unlock" : "/api/setup";
  const res = await requestContext.post(`${base}${path}`, { data: { master_password: PASSWORD } });
  assert.ok(res.ok(), `unlock failed: ${res.status()}`);
}

/** A project with an agent-enabled secret and a connected, bound agent. */
let worldCount = 0;
async function world(clientName = "Claude Code") {
  worldCount += 1;
  const project = await api("POST", "/api/projects", { name: `e2e-${worldCount}` });
  const secret = await api("POST", "/api/secrets/secrets", {
    name: `GITHUB_TOKEN_${worldCount}`,
    type: "api_key",
    value: KEY,
    project_id: project.id,
  });
  await api("PUT", `/api/secrets/secrets/${secret.id}/agent-access`, {
    enabled: true,
    allowed_hosts: ["api.github.com"],
    auth_style: "bearer",
  });
  const token = await api("POST", "/api/mcp/tokens", {
    name: `agent ${worldCount}`,
    scopes: ["forge:read", "forge:secrets"],
    project_id: project.id,
  });
  const agent = await new Agent(BACKEND, token.token).connect();
  const started = await agent.tool("forge_start_session", { client_name: clientName });
  return { project, secret, token, agent, sessionId: started.session_id, label: `${clientName} · ${project.name}` };
}

/** Each test starts with an empty approval queue. */
async function clearQueue() {
  for (const grant of await api("GET", "/api/agent-sessions/pending-grants")) {
    await admin.fetch(`/api/agent-sessions/grants/${grant.id}/deny`, { method: "POST" });
  }
}

async function newContext(options = {}, base = BASE) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, ...options });
  await unlock(context.request, base);
  return context;
}

async function openPage(context, path, base = BASE) {
  const page = await context.newPage();
  page.errors = [];
  page.on("pageerror", (e) => page.errors.push(String(e)));
  await page.goto(`${base}${path}`);
  return page;
}

function streamRequests(context) {
  const opened = [];
  context.on("request", (req) => {
    if (req.url().includes("/api/agent-sessions/stream")) opened.push(req.frame().page());
  });
  return opened;
}

const timelineRows = (page) => page.locator('ol[aria-label^="Session timeline"] > li');

// ------------------------------------------------------------------ tests --

test("only live-events.ts opens an EventSource", async () => {
  const offenders = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) walk(path);
      else if (/\.(ts|tsx|js|jsx|mjs)$/.test(name) && readFileSync(path, "utf8").includes("new EventSource")) {
        offenders.push(relative(FRONTEND, path));
      }
    }
  };
  for (const dir of ["app", "components", "features", "lib", "hooks"]) walk(join(FRONTEND, dir));
  assert.deepEqual(offenders, ["features/agent-sessions/live-events.ts"]);
});

test("the card arrives without taking focus, queues, and decides one at a time", async () => {
  await clearQueue();
  const w = await world();
  const context = await newContext();
  const page = await openPage(context, "/agent-sessions");
  await page.getByRole("link", { name: new RegExp(w.label) }).first().focus();
  const focused = await page.evaluate(() => document.activeElement?.outerHTML);

  const grants = [];
  for (const [method, reason] of [
    ["POST", "open an issue"],
    ["PUT", "update the label"],
    ["DELETE", "remove the branch"],
  ]) {
    grants.push(await w.agent.request(w.secret.id, method, reason));
  }
  const card = page.getByRole("region", CARD);
  await card.getByText("1 of 3").waitFor();
  assert.equal(await page.evaluate(() => document.activeElement?.outerHTML), focused, "focus stayed put");
  assert.match(await page.getByRole("navigation", { name: "Primary" }).innerText(), /3\s*pending approvals/);

  await page.keyboard.press("Control+Shift+A");
  await eventually(() => page.evaluate(() => !!document.activeElement?.closest('[aria-label="Agent approval request"]')), {
    message: "Ctrl+Shift+A to focus the card",
  });
  // No default button and no form: Enter on the focused card decides nothing.
  await page.keyboard.press("Enter");
  await sleep(300);
  assert.equal((await api("GET", "/api/agent-sessions/pending-grants")).length, 3, "Enter decided nothing");
  // Regression: ISSUE-001 — Prev/Next/Hide came before the method checkboxes in Tab order
  // Found by /qa on 2026-12-06
  // Report: .gstack/qa-reports/qa-report-agent-sessions-2026-12-06.md
  // The real Tab sequence from the focused card (design review 6B): method
  // checkboxes → duration → Deny only → Deny & end session → Allow, with the
  // header controls after Allow.
  const order = [];
  for (let i = 0; i < 14 && !order.includes("Allow"); i += 1) {
    await page.keyboard.press("Tab");
    order.push(
      await page.evaluate(() => {
        const el = document.activeElement;
        if (el.tagName === "INPUT") return el.getAttribute("role") ?? el.type;
        return el.getAttribute("role") ?? el.getAttribute("aria-label") ?? el.textContent?.trim() ?? el.tagName;
      }),
    );
  }
  const at = (label) => order.indexOf(label);
  assert.equal(order[0], "checkbox", `Tab starts at a method checkbox: ${order}`);
  assert.ok(at("radio") > at("checkbox"), `duration after the methods: ${order}`);
  assert.ok(at("Deny only") > at("radio") && at("Deny & end session") > at("Deny only"), `tab order: ${order}`);
  assert.ok(at("Allow") > at("Deny & end session"), `tab order: ${order}`);
  for (const control of ["Previous request", "Next request", "Hide"]) {
    assert.equal(at(control), -1, `${control} comes after Allow: ${order}`);
  }
  await page.keyboard.press("Tab");
  assert.match(
    await page.evaluate(() => document.activeElement?.getAttribute("aria-label") ?? document.activeElement?.textContent ?? ""),
    /Next request|Hide/,
    "the header controls follow Allow",
  );

  await card.getByText("1 hour").click();
  await card.getByRole("button", { name: "Allow" }).click();
  await page.getByText(/Granted GITHUB_TOKEN_\d+ · POST · 1 hour/).waitFor();
  await card.getByText("1 of 2").waitFor();
  await card.getByText("update the label").waitFor();

  await card.getByRole("button", { name: "Deny only" }).click();
  await card.getByText("remove the branch").waitFor();
  assert.equal(await card.getByText(/of \d/).count(), 0, "no counter for the last one");

  await card.focus();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /1 approval waiting/ }).waitFor();
  await eventually(
    () => page.evaluate(() => /1 approval waiting/.test(document.activeElement?.textContent ?? "")),
    { message: "focus moves to the collapsed card, not the page body" },
  );
  assert.equal((await api("GET", "/api/agent-sessions/pending-grants")).length, 1, "Esc decided nothing");
  await page.getByRole("button", { name: /1 approval waiting/ }).click();
  await card.getByRole("button", { name: "Deny only" }).click();
  await card.waitFor({ state: "detached" });

  const statuses = await w.agent.tool("forge_grant_status", { grant_id: grants[0].grant_id });
  assert.equal(statuses.status, "approved");
  assert.deepEqual(page.errors, []);
  await context.close();
});

test("a request decided in another tab shows its real state, then dismisses", async () => {
  await clearQueue();
  const w = await world();
  const context = await newContext();
  const a = await openPage(context, "/agent-sessions");
  const b = await openPage(context, "/secrets");
  await w.agent.request(w.secret.id, "POST", "tab race");
  await a.getByRole("region", CARD).getByText("tab race").waitFor();
  await b.getByRole("region", CARD).getByText("tab race").waitFor();

  await a.getByRole("region", CARD).getByRole("button", { name: "Deny only" }).click();
  await a.getByRole("region", CARD).waitFor({ state: "detached" });
  const cardB = b.getByRole("region", CARD);
  await cardB.getByText("Already denied").waitFor();
  assert.equal(await cardB.getByRole("button", { name: "Allow" }).count(), 0, "no Allow on a settled request");
  await cardB.getByRole("button", { name: "Dismiss" }).click();
  await cardB.waitFor({ state: "detached" });
  await context.close();
});

test("a request that leaves the queue while the stream is down stays on screen, not the next one", async () => {
  await clearQueue();
  const w = await world();
  const context = await newContext();
  // No live stream: the card learns of changes only from the 5s poll, which
  // brings no grant message (a resync).
  await context.route("**/api/agent-sessions/stream", (route) => route.abort());
  const page = await openPage(context, "/secrets");
  const first = await w.agent.request(w.secret.id, "POST", "first in line");
  await w.agent.request(w.secret.id, "DELETE", "second in line");
  const card = page.getByRole("region", CARD);
  await card.getByText("first in line").waitFor({ timeout: 20000 });

  await api("POST", `/api/agent-sessions/grants/${first.grant_id}/deny`);
  await card.getByText("No longer waiting").waitFor({ timeout: 20000 });
  assert.equal(await card.getByText("first in line").count(), 1, "the decided request stays shown");
  assert.equal(await card.getByText("second in line").count(), 0, "the next request isn't swapped in");
  assert.equal(await card.getByRole("button", { name: "Allow" }).count(), 0);

  await card.getByRole("button", { name: "Dismiss" }).click();
  await card.getByText("second in line").waitFor();
  assert.deepEqual(page.errors, []);
  await context.close();
});

// Regression: ISSUE-005 — the project line counted all secrets and linked every count to the project page
// Found by /qa on 2026-12-06
// Report: .gstack/qa-reports/qa-report-agent-sessions-2026-12-06.md
test("the session's project line counts what the agent can use, each count linking to its list", async () => {
  const w = await world();
  // One more secret in the project, without agent access: not grantable.
  await api("POST", "/api/secrets/secrets", {
    name: `NOT_FOR_AGENTS_${worldCount}`,
    type: "api_key",
    value: "n".repeat(40),
    project_id: w.project.id,
  });
  await api("POST", "/api/notes", { title: "Decision: e2e", content: "memo", project_id: w.project.id });
  const reported = await w.agent.tool("forge_start_session", { client_name: "Claude Code" });
  const context = await newContext();
  const page = await openPage(context, `/agent-sessions/${w.sessionId}`);
  const line = page.locator("p", { hasText: w.project.name }).filter({ has: page.locator("a") }).first();
  await line.getByText(/grantable secret/).waitFor();
  const text = (await line.innerText()).replace(/\s+/g, " ");
  const { grantable_secrets: g, memories: m, prompts: p } = reported.counts;
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  assert.equal(
    text,
    `${w.project.name} · ${plural(g, "grantable secret")} · ${m === 1 ? "1 memory" : `${m} memories`} · ${plural(p, "prompt")}`,
    "same counts the agent gets from forge_start_session (design review 4A)",
  );
  const hrefs = await line.locator("a").evaluateAll((as) => as.map((a) => a.getAttribute("href")));
  assert.deepEqual(hrefs.slice(1), [
    `/secrets?project_id=${w.project.id}&agent=on`,
    `/notes?project_id=${w.project.id}`,
    `/prompt-studio?project_id=${w.project.id}`,
  ]);

  await line.getByRole("link", { name: /grantable secret/ }).click();
  await page.waitForURL(/\/secrets\?/);
  await page.getByText(w.secret.name).first().waitFor();
  assert.equal(await page.getByText(`NOT_FOR_AGENTS_${worldCount}`).count(), 0, "the list shows only agent-enabled secrets");
  assert.deepEqual(page.errors, []);
  await context.close();
});

test("Deny & end session pauses the agent until Resume, which starts a new session", async () => {
  await clearQueue();
  const w = await world();
  const context = await newContext();
  const page = await openPage(context, `/agent-sessions/${w.sessionId}`);
  await page.getByRole("heading", { name: "Active grants" }).waitFor();
  await w.agent.request(w.secret.id, "POST", "looks wrong");
  await page.getByRole("region", CARD).getByRole("button", { name: "Deny & end session" }).click();
  await page.getByText("Denied, ended the session and paused the agent").waitFor();
  await page.getByRole("button", { name: "Resume agent" }).waitFor();
  await assert.rejects(w.agent.tool("forge_start_session", {}), /\[agent_paused\]/);

  const settings = await openPage(context, "/settings");
  await settings.getByText(`agent ${worldCount}`).waitFor();
  await settings.getByText("Paused").first().waitFor();

  await page.getByRole("button", { name: "Resume agent" }).click();
  await page.getByText("Agent resumed").waitFor();
  const fresh = await w.agent.tool("forge_start_session", {});
  assert.notEqual(fresh.session_id, w.sessionId);
  assert.equal(fresh.client_name, "Claude Code");
  await page.locator('aside[aria-label="Sessions"]').getByRole("link", { name: new RegExp(w.label) }).first().waitFor();
  await context.close();
});

test("a paused agent with two sessions has one Paused entry; the older session is under Recent", async () => {
  await clearQueue();
  const w = await world();
  await api("POST", `/api/agent-sessions/${w.sessionId}/end`);
  const second = await w.agent.tool("forge_start_session", {});
  assert.notEqual(second.session_id, w.sessionId);
  const grant = await w.agent.request(w.secret.id, "POST", "two sessions");
  await api("POST", `/api/agent-sessions/grants/${grant.grant_id}/deny-and-end`);

  const context = await newContext();
  const page = await openPage(context, "/agent-sessions");
  const rows = (group) =>
    page.locator('aside[aria-label="Sessions"]').getByRole("region", { name: group }).getByRole("link", { name: new RegExp(`${w.label}(?!\\d)`) });
  await rows("Paused").first().waitFor();
  assert.equal(await rows("Paused").count(), 1, "one Paused entry per paused token");
  assert.equal(await rows("Paused").first().getAttribute("href"), `/agent-sessions/${second.session_id}`, "the latest session");
  assert.equal(await rows("Recent").count(), 1, "the older session is under Recent");
  assert.equal(await rows("Recent").first().getAttribute("href"), `/agent-sessions/${w.sessionId}`);
  assert.deepEqual(page.errors, []);
  await api("POST", `/api/agent-sessions/tokens/${w.token.id}/resume`);
  await context.close();
});

test("Settings saves the timeline retention, which the session page then shows", async () => {
  const w = await world();
  const context = await newContext();
  const page = await openPage(context, "/settings");
  const field = page.getByLabel("Keep timeline events for (days)");
  await page.getByText("Default from FORGE_AGENT_EVENT_RETENTION_DAYS").waitFor();
  const card = page.locator("form").filter({ has: field });

  await field.fill("7.5");
  await card.getByRole("button", { name: "Save" }).click();
  await page.getByText("Enter a whole number of days").waitFor();
  assert.equal(await field.getAttribute("aria-invalid"), "true");

  await field.fill("7");
  await card.getByRole("button", { name: "Save" }).click();
  await page.getByText("Saved here: events older than 7 days are deleted").waitFor();
  assert.equal((await api("GET", "/api/settings/agent-event-retention")).stored_days, 7);
  assert.equal((await api("GET", `/api/agent-sessions/${w.sessionId}`)).event_retention_days, 7);

  await card.getByRole("button", { name: "Use default" }).click();
  await page.getByText("Default from FORGE_AGENT_EVENT_RETENTION_DAYS").waitFor();
  const back = await api("GET", "/api/settings/agent-event-retention");
  assert.equal(back.stored_days, null);
  assert.equal(back.days, back.default_days);
  assert.equal(await field.inputValue(), String(back.default_days));
  assert.deepEqual(page.errors, []);
  await context.close();
});

test("a note deleted in the browser waits in the Trash: restore it, then delete it forever", async () => {
  const title = `Trash e2e ${Date.now()}`;
  // Off to the side: other flows leave notes at the board's origin, on top of it.
  const note = await api("POST", "/api/notes", { title, content: "restore me", pos_x: 640, pos_y: 360 });
  const context = await newContext();
  const page = await openPage(context, "/notes");
  const card = () => page.locator(`xpath=//input[@value="${title}"]/ancestor::div[contains(@class, "absolute")][1]`);
  const deleteFromBoard = async () => {
    await card().getByRole("button", { name: "Delete", exact: true }).click();
    const dialog = page.getByRole("alertdialog").or(page.getByRole("dialog"));
    await dialog.getByText("The note moves to the Trash").waitFor();
    await dialog.getByRole("button", { name: "Move to Trash" }).click();
    await eventually(async () => (await card().count()) === 0, { message: "the note leaves the board" });
  };

  await card().waitFor();
  await deleteFromBoard();
  assert.ok(!(await api("GET", "/api/notes")).some((n) => n.id === note.id), "a trashed note isn't listed");

  // Library -> Trash, from the sidebar.
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Trash" }).click();
  await page.waitForURL(/\/trash/);
  const row = page.locator(`#trash-note-${note.id}`);
  await row.getByText(title).waitFor();
  await row.getByText(/Deleted in Forge/).waitFor();

  await row.getByRole("button", { name: `Restore "${title}"` }).click();
  await page.getByText(`Restored "${title}"`).waitFor();
  await eventually(async () => (await row.count()) === 0, { message: "the row leaves the Trash" });
  assert.ok((await api("GET", "/api/notes")).some((n) => n.id === note.id), "the note is back");
  await page.goto(`${BASE}/notes`);
  await card().waitFor();

  await deleteFromBoard();
  await page.goto(`${BASE}/trash`);
  await row.getByText(/Deleted in Forge/).waitFor();
  await row.getByRole("button", { name: `Delete "${title}" forever` }).click();
  const confirm = page.getByRole("alertdialog").or(page.getByRole("dialog"));
  await confirm.getByText("can't be restored").waitFor();
  await confirm.getByRole("button", { name: "Delete forever" }).click();
  await page.getByText(`Deleted "${title}" for good`).waitFor();
  await eventually(async () => (await row.count()) === 0, { message: "the row is gone" });
  const trash = await api("GET", "/api/trash");
  assert.ok(!trash.items.some((i) => i.id === note.id), "gone from the Trash");
  assert.ok(!(await api("GET", "/api/notes")).some((n) => n.id === note.id), "and from the notes");
  assert.deepEqual(page.errors, []);
  await context.close();
});

test("the theme saved on the server wins over the browser's copy, without painting the app in the old one", async () => {
  await api("PUT", "/api/settings/theme", { theme: "light" });
  const context = await newContext();
  // This browser's own copy says dark. Record the theme the app shell first
  // renders with (the sidebar's first appearance).
  await context.addInitScript(() => {
    if (!localStorage.getItem("theme")) localStorage.setItem("theme", "dark");
    new MutationObserver((_, observer) => {
      if (document.querySelector('nav[aria-label="Primary"]')) {
        window.__firstShellClass = document.documentElement.className;
        observer.disconnect();
      }
    }).observe(document, { childList: true, subtree: true });
  });
  try {
    const page = await openPage(context, "/settings");
    await page.getByRole("navigation", { name: "Primary" }).waitFor();
    assert.match(await page.evaluate(() => window.__firstShellClass), /\blight\b/, "the shell's first paint is already light");
    assert.equal(await page.evaluate(() => localStorage.getItem("theme")), "light", "the local copy follows the server");

    // A choice here is saved and sticks: no switch back on reload.
    await page.getByRole("button", { name: "Dark", exact: true }).click();
    await eventually(async () => (await api("GET", "/api/settings/theme")).theme === "dark", { message: "the server saves dark" });
    await page.reload();
    await page.getByRole("navigation", { name: "Primary" }).waitFor();
    assert.match(await page.evaluate(() => window.__firstShellClass), /\bdark\b/);
    await sleep(500);
    assert.match(await page.evaluate(() => document.documentElement.className), /\bdark\b/);
    assert.deepEqual(page.errors, []);
  } finally {
    await api("PUT", "/api/settings/theme", { theme: "dark" });
    await context.close();
  }
});

test("the timeline pages back 50 at a time while live rows land on top", async () => {
  await clearQueue();
  const w = await world();
  for (let i = 0; i < 55; i += 1) await w.agent.tool("forge_search", { query: `probe ${i}` });
  const context = await newContext();
  const page = await openPage(context, `/agent-sessions/${w.sessionId}`);
  await eventually(async () => (await timelineRows(page).count()) === 50, { message: "the newest 50 rows" });
  await page.getByRole("button", { name: "Load 50 older" }).click();
  await eventually(async () => (await timelineRows(page).count()) === 56, { message: "all 56 rows" });
  assert.equal(await page.getByRole("button", { name: "Load 50 older" }).count(), 0);

  const before = await timelineRows(page).first().innerText();
  await w.agent.request(w.secret.id, "GET", "live row");
  await eventually(async () => (await timelineRows(page).count()) === 57, { message: "the live row" });
  const top = await timelineRows(page).first().innerText();
  assert.notEqual(top, before);
  assert.match(top, /Asked for key/);
  assert.ok(await page.locator('ol[aria-label^="Session timeline"] time[datetime]').count() >= 57);
  await context.close();
});

test("after a dropped connection the timeline catches up with what it missed", async () => {
  const restart = process.env.FORGE_E2E_RESTART_BACKEND;
  if (!restart) return "skipped: FORGE_E2E_RESTART_BACKEND not set (run via e2e/run.sh)";
  await clearQueue();
  const w = await world();
  const context = await newContext();
  const page = await openPage(context, `/agent-sessions/${w.sessionId}`);
  await eventually(async () => (await timelineRows(page).count()) === 1, { message: "the first row" });

  // The backend goes away: the stream drops and the page says so.
  try {
    execFileSync(restart, ["stop"]);
    // Through a proxy that keeps the browser's side open, only the silence
    // tells: the watchdog gives up on it after 25s (STALE_MS).
    await page.getByText("Reconnecting… updates every 5s").waitFor({ timeout: 45000 });
  } finally {
    execFileSync(restart, ["start"]);
  }
  // Three events right away, before the browser's stream retry lands.
  const agent = await new Agent(BACKEND, w.token.token).connect();
  for (let i = 0; i < 3; i += 1) await agent.tool("forge_search", { query: `during the drop ${i}` });
  await eventually(async () => (await timelineRows(page).count()) === 4, { timeout: 20000, message: "the 3 missed rows" });
  await page.getByText("Reconnecting… updates every 5s").waitFor({ state: "detached", timeout: 40000 });
  await context.close();
});

async function oneStreamAndTakeover(base) {
  await clearQueue();
  const w = await world();
  const context = await newContext({}, base);
  const opened = streamRequests(context);
  const first = await openPage(context, "/agent-sessions", base);
  const second = await openPage(context, "/secrets", base);
  // Several lease renewals (every 2s): a lease that lapsed while its holder
  // was alive would show up here as a second stream. The throttled-timer
  // test below watches past a full 25s lease.
  await sleep(8000);
  const holders = new Set(opened);
  assert.equal(holders.size, 1, `one tab holds the stream (got ${holders.size})`);
  const leader = [...holders][0];
  const follower = leader === first ? second : first;

  await w.agent.request(w.secret.id, "POST", "relayed");
  await follower.getByRole("region", CARD).getByText("relayed").waitFor();

  await leader.close();
  await eventually(() => opened.includes(follower), { timeout: 12000, message: "the other tab to take over" });
  await w.agent.request(w.secret.id, "PUT", "after takeover");
  await follower.getByRole("region", CARD).getByText(/relayed|after takeover/).first().waitFor();
  await eventually(async () => (await follower.getByRole("region", CARD).getByText(/of 2/).count()) === 1, {
    message: "the new leader to deliver the second request",
  });
  await context.close();
}

test("several tabs share one stream, and another tab takes over (Web Locks)", async () => {
  await oneStreamAndTakeover(BASE);
});

test("several tabs share one stream on a plain-HTTP LAN origin (lease)", async () => {
  if (!LAN_BASE) return "skipped: FORGE_E2E_LAN_BASE not set";
  const context = await newContext({}, LAN_BASE);
  const page = await openPage(context, "/agent-sessions", LAN_BASE);
  const env = await page.evaluate(() => ({ secure: window.isSecureContext, locks: !!navigator.locks }));
  assert.deepEqual(env, { secure: false, locks: false }, "this origin must exercise the lease path");
  await context.close();
  await oneStreamAndTakeover(LAN_BASE);
});

// Regression: ISSUE-003 — a hidden leader with throttled timers lost the 6s lease: a second stream opened
// Found by /qa on 2026-12-06
// Report: .gstack/qa-reports/qa-report-agent-sessions-2026-12-06.md
test("a leader tab whose timers are throttled keeps the stream on a LAN origin (lease)", async () => {
  if (!LAN_BASE) return "skipped: FORGE_E2E_LAN_BASE not set";
  await clearQueue();
  const context = await newContext({}, LAN_BASE);
  // Chrome runs a hidden tab's timers about once a minute; an EventSource in
  // that tab still delivers. Setting window.__throttle reproduces that.
  await context.addInitScript(() => {
    const real = window.setInterval.bind(window);
    window.setInterval = (fn, ms, ...args) => {
      let last = 0;
      return real(() => {
        if (window.__throttle) {
          if (Date.now() - last < 60000) return;
          last = Date.now();
        }
        fn(...args);
      }, ms);
    };
  });
  const opened = streamRequests(context);
  const first = await openPage(context, "/agent-sessions", LAN_BASE);
  const second = await openPage(context, "/secrets", LAN_BASE);
  await eventually(() => opened.length > 0, { message: "a tab to open the stream" });
  await sleep(3000);
  assert.equal(new Set(opened).size, 1, "one tab holds the stream");
  const leader = opened[0];
  // Let the throttled tab's one tick of the minute pass, then watch longer
  // than any lease: the server's 10s pings keep arriving the whole time.
  await leader.evaluate(() => {
    window.__throttle = true;
  });
  await sleep(30000);
  const holders = new Set(opened);
  assert.equal(holders.size, 1, `the stream stays with one tab (opened by ${holders.size})`);
  assert.equal(opened.length, 1, "no stream was reopened");
  assert.deepEqual([...first.errors, ...second.errors], []);
  await context.close();
});

// Regression: ISSUE-002 — every copy button failed on plain HTTP, where navigator.clipboard is undefined
// Found by /qa on 2026-12-06
// Report: .gstack/qa-reports/qa-report-agent-sessions-2026-12-06.md
test("copy buttons work on a plain-HTTP LAN origin (no Clipboard API)", async () => {
  if (!LAN_BASE) return "skipped: FORGE_E2E_LAN_BASE not set";
  const context = await newContext({}, LAN_BASE);
  const page = await openPage(context, "/converters", LAN_BASE);
  const env = await page.evaluate(() => ({ secure: window.isSecureContext, clipboard: !!navigator.clipboard }));
  assert.deepEqual(env, { secure: false, clipboard: false }, "this origin must lack the Clipboard API");
  // What a copy actually puts on the clipboard: the copy event's payload.
  await page.evaluate(() => {
    window.__copied = [];
    document.addEventListener("copy", () => {
      const active = document.activeElement;
      const text =
        active && "value" in active && typeof active.selectionStart === "number"
          ? active.value.slice(active.selectionStart, active.selectionEnd)
          : String(document.getSelection());
      window.__copied.push(text);
    });
  });
  const json = page.locator("textarea").first();
  await json.fill('{"agent": "probe", "n": 1}');
  await page.getByRole("button", { name: "Minify" }).first().click();
  await page.getByRole("button", { name: "Copy to clipboard" }).first().click();
  await page.getByText("Copied to clipboard").first().waitFor({ timeout: 3000 });
  assert.equal(await page.getByText("Couldn't copy to clipboard").count(), 0, "no failure toast");
  assert.deepEqual(await page.evaluate(() => window.__copied), ['{"agent":"probe","n":1}']);
  // The page keeps its focus where it was: the button, not a stray textarea.
  assert.equal(await page.evaluate(() => document.activeElement?.getAttribute("aria-label")), "Copied");
  assert.equal(await page.locator("body > textarea").count(), 0, "the helper textarea is removed");
  assert.deepEqual(page.errors, []);
  await context.close();
});

test("two tabs raise one notification per request, without the agent's words", async () => {
  await clearQueue();
  const w = await world();
  const context = await newContext();
  const shown = [];
  await context.exposeBinding("__recordNotification", (_source, title, body, tag) => shown.push({ title, body, tag }));
  await context.addInitScript(() => {
    Object.defineProperty(document, "visibilityState", { get: () => "hidden" });
    localStorage.setItem("forge-agent-notifications", "on");
    class RecordingNotification {
      constructor(title, options = {}) {
        window.__recordNotification(title, options.body ?? "", options.tag ?? "");
      }
      close() {}
      static get permission() {
        return "granted";
      }
      static requestPermission() {
        return Promise.resolve("granted");
      }
    }
    window.Notification = RecordingNotification;
  });
  await openPage(context, "/agent-sessions");
  await openPage(context, "/secrets");
  await sleep(2000);
  const grant = await w.agent.request(w.secret.id, "POST", "SECRET-PLAN do not show this");
  await eventually(() => shown.length >= 1, { message: "a notification" });
  await sleep(2000);
  assert.equal(shown.length, 1, `one notification across both tabs (got ${shown.length})`);
  assert.equal(shown[0].tag, grant.grant_id);
  assert.ok(!shown[0].body.includes("SECRET-PLAN"), "the agent's reason is never in a notification");
  await context.close();
});

test("on a phone the card is a bottom panel with 48px stacked buttons, Allow last", async () => {
  await clearQueue();
  const w = await world();
  const context = await newContext({ viewport: { width: 375, height: 740 } });
  const page = await openPage(context, "/agent-sessions");
  await w.agent.request(w.secret.id, "POST", "phone");
  const card = page.getByRole("region", CARD);
  await card.getByText("phone").waitFor();
  const box = await card.boundingBox();
  assert.ok(box.width >= 370 && box.y + box.height >= 735, `full-width bottom panel: ${JSON.stringify(box)}`);
  const allow = await card.getByRole("button", { name: "Allow" }).boundingBox();
  const brake = await card.getByRole("button", { name: "Deny & end session" }).boundingBox();
  assert.ok(allow.height >= 48 && brake.height >= 48, "48px buttons");
  assert.ok(allow.y >= brake.y + brake.height + 16, "Allow sits 16px below the deny buttons");
  await context.close();
});

// ------------------------------------------------------------------- main --

// Sends the header the app's own API client sends (the CSRF guard needs it).
admin = await playwrightRequest.newContext({ baseURL: BASE, extraHTTPHeaders: { "X-Forge-Request": "1" } });
await unlock(admin);
browser = await chromium.launch();
let failed = 0;
// FORGE_E2E_ONLY=<text> runs only the flows whose name contains it.
const only = process.env.FORGE_E2E_ONLY ?? "";
let ran = 0;
for (const { name, fn } of tests) {
  if (only && !name.includes(only)) continue;
  ran += 1;
  const began = Date.now();
  try {
    const note = await fn();
    console.log(`ok    ${name} (${Date.now() - began} ms)${typeof note === "string" ? ` — ${note}` : ""}`);
  } catch (err) {
    failed += 1;
    console.log(`FAIL  ${name}\n      ${String(err.stack ?? err).split("\n").slice(0, 4).join("\n      ")}`);
  }
}
await browser.close();
await admin.dispose();
console.log(`\n${ran - failed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
