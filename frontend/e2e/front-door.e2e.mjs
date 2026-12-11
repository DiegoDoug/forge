/**
 * Browser E2E for M1, the front door (docs/designs/forge-front-door.md):
 * Home detection and actions, the paste gate, the tool hand-off, the palette,
 * redirects, pins and the nav. Run by e2e/run.sh after agent-sessions.
 */
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const { chromium } = createRequire(import.meta.url)("playwright");

const BASE = process.env.FORGE_E2E_BASE ?? "http://localhost:3000";
const PASSWORD = "correct horse battery";
// A real HS256 token; its signature must not reach the DOM before Reveal.
const JWT =
  "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJlMmUiLCJleHAiOjE5OTk5OTk5OTl9.9pDEPk3bZb1xWjQ5u0qQOOXq3xQvYbq4x3mJ8nq3h0E";
const SIGNATURE = JWT.split(".")[2];

const tests = [];
const test = (name, fn) => tests.push({ name, fn });
let browser;

async function newPage(path) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const status = await (await context.request.get(`${BASE}/api/setup/status`)).json();
  const unlock = status.setup_completed ? "/api/auth/unlock" : "/api/setup";
  assert.ok((await context.request.post(`${BASE}${unlock}`, { data: { master_password: PASSWORD } })).ok());
  const page = await context.newPage();
  page.errors = [];
  page.searches = [];
  page.on("pageerror", (e) => page.errors.push(String(e)));
  page.on("request", (r) => {
    if (/\/api\/(search|notes\/search|documents\/search)/.test(r.url())) page.searches.push(r.url());
  });
  await page.goto(`${BASE}${path}`);
  // The auth gate renders first; shortcuts work once the shell is mounted.
  await page.getByRole("navigation", { name: "Primary" }).first().waitFor();
  return page;
}

test("the sidebar has five entries and a utility corner", async () => {
  const page = await newPage("/");
  const nav = page.getByRole("navigation", { name: "Primary" }).first();
  await nav.getByRole("link", { name: "Home" }).waitFor();
  for (const name of ["Home", "Secrets", "Notes", "Documents", "Knowledge", "Tools"]) {
    assert.equal(await nav.getByRole("link", { name, exact: true }).count(), 1, name);
  }
  // Agents may carry its pending-approval count ("Agents 1 pending approval").
  assert.equal(await nav.getByRole("link", { name: /^Agents\b/ }).count(), 1, "Agents");
  const utility = page.getByRole("navigation", { name: "Utility" }).first();
  for (const name of ["Trash", "Settings"]) {
    assert.equal(await utility.getByRole("link", { name, exact: true }).count(), 1, name);
  }
  for (const gone of ["Converter", "Developer Toolkit", "Prompt Studio", "Model Playground", "Workbench"]) {
    assert.equal(await page.getByRole("link", { name: gone }).count(), 0, gone);
  }
  assert.deepEqual(page.errors, []);
  await page.context().close();
});

test("a pasted JWT is detected, gated, masked, and opens the JWT tool with the token", async () => {
  const page = await newPage("/");
  const box = page.getByLabel("Paste or type");
  await box.focus();
  await page.keyboard.insertText(JWT); // one insert of many characters: gates like a paste
  const region = page.getByRole("region", { name: "Detected: JWT" });
  await region.waitFor();
  await page.getByText("Pasted input stays local · Clear to search").first().waitFor();
  // The box holds what was pasted; the answer must not show the signature until Reveal.
  assert.ok(!(await region.innerHTML()).includes(SIGNATURE), "the signature is not in the answer before Reveal");
  await region.getByRole("button", { name: "Reveal" }).click();
  await region.getByText(SIGNATURE).waitFor();
  assert.deepEqual(page.searches, [], "no search request for pasted input");

  await box.focus();
  await page.keyboard.press("Enter"); // the primary action: Open in JWT tool
  await page.waitForURL(`${BASE}/tools/jwt`);
  assert.ok(!page.url().includes("eyJ"), "the token is not in the URL");
  const tokenField = page.getByLabel("JWT");
  await page.waitForFunction(() => document.activeElement?.getAttribute("aria-label") === "JWT");
  assert.equal(await tokenField.inputValue(), JWT);
  await page.getByText('"sub": "e2e"').waitFor();

  // Read once: coming back to the tool starts empty.
  await page.goto(`${BASE}/tools/jwt`);
  await page.getByLabel("JWT").waitFor();
  assert.equal(await page.getByLabel("JWT").inputValue(), "");
  assert.deepEqual(page.errors, []);
  await page.context().close();
});

test("typed input matches tools; Esc clears back to the idle Home", async () => {
  const page = await newPage("/");
  await page.getByRole("heading", { name: "Pinned tools" }).waitFor();
  const box = page.getByLabel("Paste or type");
  await box.pressSequentially("epoch");
  await page.getByRole("heading", { name: "Matching tools" }).waitFor();
  await page.getByRole("button", { name: /Timestamp converter/ }).waitFor();
  assert.equal(await page.getByText("Pasted input stays local").count(), 0, "typing does not gate");
  await page.keyboard.press("Escape");
  await page.getByRole("heading", { name: "Pinned tools" }).waitFor();
  assert.equal(await box.inputValue(), "");
  await page.context().close();
});

test("example chips fill the box and detect", async () => {
  const page = await newPage("/");
  await page.getByRole("button", { name: "cron", exact: true }).click();
  await page.getByRole("region", { name: "Detected: Cron expression" }).waitFor();
  await page.context().close();
});

test("the overlay palette gates a paste and hands it to Home", async () => {
  const page = await newPage("/tools");
  await page.getByRole("heading", { name: "Tools" }).first().waitFor();
  await page.keyboard.press("Control+k");
  const input = page.getByPlaceholder("Search tools, secrets, notes, documents…");
  await input.waitFor();
  await page.keyboard.insertText(JWT);
  await page.getByRole("option", { name: "Inspect on Home" }).waitFor();
  assert.equal(await page.getByText(/View all results/).count(), 0);
  await page.waitForTimeout(400);
  assert.deepEqual(page.searches, [], "no search request for pasted input");
  await page.getByRole("option", { name: "Inspect on Home" }).click();
  await page.waitForURL(`${BASE}/`);
  await page.getByRole("region", { name: "Detected: JWT" }).waitFor();
  // It was pasted in the palette, so it stays gated on Home too.
  await page.getByText("Pasted input stays local").first().waitFor();
  assert.equal(await page.getByText("Matching tools").count(), 0, "no tool matches for pasted input");
  await page.context().close();
});

test("on Home the topbar search focuses the box instead of opening the overlay", async () => {
  const page = await newPage("/");
  await page.getByRole("heading", { name: "Pinned tools" }).waitFor();
  await page.getByRole("button", { name: /Search Forge/ }).click();
  assert.equal(await page.evaluate(() => document.activeElement?.id), "home-box");
  assert.equal(await page.getByRole("dialog").count(), 0, "no overlay on Home");
  await page.context().close();
});

test("typed palette queries still search, and list tools", async () => {
  const page = await newPage("/secrets");
  await page.keyboard.press("Control+k");
  await page.getByPlaceholder("Search tools, secrets, notes, documents…").pressSequentially("cron");
  await page.getByRole("option", { name: "Cron parser" }).waitFor();
  await page.getByText(/View all results/).waitFor();
  await page.context().close();
});

test("Ctrl+K on Home focuses the box", async () => {
  const page = await newPage("/");
  await page.getByRole("heading", { name: "Pinned tools" }).waitFor();
  await page.getByRole("link", { name: "Edit pins" }).or(page.getByRole("button", { name: "Edit pins" })).first().focus();
  await page.keyboard.press("Control+k");
  assert.equal(await page.evaluate(() => document.activeElement?.id), "home-box");
  assert.equal(await page.getByRole("dialog").count(), 0, "no overlay on Home");
  await page.context().close();
});

test("Notes search does not send pasted text", async () => {
  const page = await newPage("/notes");
  const search = page.getByPlaceholder("Search notes…");
  await search.focus();
  await page.keyboard.insertText("sk-live-0123456789abcdef");
  await page.getByText("Pasted input stays local · Clear to search").waitFor();
  await page.waitForTimeout(500);
  assert.deepEqual(page.searches, []);
  await search.fill("");
  await search.pressSequentially("todo");
  await page.waitForTimeout(600);
  assert.ok(page.searches.length > 0, "typed text still searches");
  await page.context().close();
});

test("old URLs redirect", async () => {
  const page = await newPage("/developer-toolkit?tab=crypto");
  await page.waitForURL(/\/tools\?category=crypto/);
  await page.getByRole("button", { name: "Crypto", pressed: true }).waitFor();
  await page.getByText("Converter and Developer Toolkit are now one Tools page.").waitFor();
  await page.goto(`${BASE}/converters`);
  await page.waitForURL(/\/tools/);
  await page.goto(`${BASE}/ingest`);
  await page.waitForURL(`${BASE}/tools/file-convert`);
  await page.goto(`${BASE}/prompt-studio`);
  await page.waitForURL(`${BASE}/`);
  await page.goto(`${BASE}/model-playground`);
  await page.waitForURL(`${BASE}/settings#ai-providers`);
  await page.getByText("AI providers").first().waitFor();
  await page.context().close();
});

test("the Tools filter opens the highlighted tool on Enter", async () => {
  const page = await newPage("/tools");
  const filter = page.getByPlaceholder("Filter tools…");
  await filter.pressSequentially("base64");
  await page.keyboard.press("Enter");
  await page.waitForURL(`${BASE}/tools/base64`);
  await page.getByRole("button", { name: "Try an example" }).click();
  await page.context().close();
});

test("pins: defaults, keyboard reorder saved, recent tools recorded", async () => {
  const page = await newPage("/");
  // Start from the defaults whatever an earlier run saved.
  assert.ok((await page.context().request.post(`${BASE}/api/workbench/layout/reset`, { headers: { "X-Forge-Request": "1" } })).ok());
  await page.reload();
  await page.getByRole("navigation", { name: "Primary" }).first().waitFor();
  const pins = page.getByRole("list", { name: "Pinned tools" });
  await pins.waitFor();
  const names = await pins.getByRole("link").allInnerTexts();
  assert.deepEqual(names.map((n) => n.trim()), ["Secrets", "Notes", "JWT decoder", "JSON", "Base64"]);
  await pins.getByRole("button", { name: /^Reorder Secrets/ }).focus();
  await page.keyboard.press("Alt+ArrowRight");
  await page.getByText("Moved Secrets to position 2").waitFor();
  await page.waitForResponse((r) => r.url().endsWith("/api/workbench/layout") && r.request().method() === "PUT");
  const saved = await (await page.context().request.get(`${BASE}/api/workbench`)).json();
  assert.deepEqual(saved.layout.pinned_tools.map((p) => p.key).slice(0, 2), ["notes", "secrets"]);
  assert.equal(
    await page.evaluate(() => document.activeElement?.getAttribute("aria-label")?.startsWith("Reorder Secrets")),
    true,
    "focus stays on the moved pin's handle",
  );

  await page.goto(`${BASE}/tools/cron`);
  await page.getByLabel("Cron expression").waitFor();
  await page.goto(`${BASE}/`);
  await page.getByRole("heading", { name: "Recent tools" }).waitFor();
  await page.getByRole("link", { name: "Cron parser" }).waitFor();
  await page.context().close();
});

test("locking clears recent tools", async () => {
  const page = await newPage("/tools/json");
  await page.waitForFunction(() => localStorage.getItem("forge.recentTools")?.includes("json"));
  await page.getByRole("button", { name: /lock/i }).first().click();
  await page.waitForURL(/\/unlock/);
  assert.equal(await page.evaluate(() => localStorage.getItem("forge.recentTools")), null);
  await page.context().close();
});

test("the Knowledge filter field keeps what you type and follows Clear filters", async () => {
  const page = await newPage("/knowledge");
  const field = page.getByPlaceholder("Filter by keyword…");
  await field.waitFor();
  await field.pressSequentially("zzqq");
  await page.waitForURL(/[?&]q=zzqq/);
  assert.equal(await field.inputValue(), "zzqq", "typing is not overwritten by the lagging URL");
  await page.getByRole("button", { name: "Clear filters" }).first().click();
  await page.waitForURL((url) => !url.searchParams.has("q"));
  await page.waitForFunction(() => document.querySelector('input[placeholder="Filter by keyword…"]')?.value === "");
  await page.context().close();
});

browser = await chromium.launch();
let failed = 0;
for (const { name, fn } of tests) {
  const started = Date.now();
  try {
    await fn();
    console.log(`ok - ${name} (${Date.now() - started} ms)`);
  } catch (error) {
    failed++;
    console.log(`not ok - ${name}\n  ${String(error?.stack ?? error).split("\n").slice(0, 6).join("\n  ")}`);
  }
}
await browser.close();
console.log(`# ${tests.length - failed}/${tests.length} passed`);
process.exit(failed ? 1 : 0);
