/**
 * Browser E2E for M1, the front door (docs/designs/forge-front-door.md):
 * Home detection and actions, the paste gate, the tool hand-off, the palette,
 * redirects, pins and the nav, plus M2's Notes space. Run by e2e/run.sh after
 * agent-sessions.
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
    if (/\/api\/(search|notes\/search|documents\/search|knowledge\?)/.test(r.url())) page.searches.push(r.url());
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
  for (const name of ["Home", "Secrets", "Notes", "Tools"]) {
    assert.equal(await nav.getByRole("link", { name, exact: true }).count(), 1, name);
  }
  // Agents may carry its pending-approval count ("Agents 1 pending approval").
  assert.equal(await nav.getByRole("link", { name: /^Agents\b/ }).count(), 1, "Agents");
  const utility = page.getByRole("navigation", { name: "Utility" }).first();
  for (const name of ["Trash", "Settings"]) {
    assert.equal(await utility.getByRole("link", { name, exact: true }).count(), 1, name);
  }
  for (const gone of ["Converter", "Developer Toolkit", "Prompt Studio", "Model Playground", "Workbench", "Documents", "Knowledge"]) {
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
  const search = page.getByPlaceholder("Search notes and documents…");
  await search.focus();
  await page.keyboard.insertText("sk-live-0123456789abcdef");
  await page.getByText("Pasted input stays local · Clear to search").waitFor();
  await page.waitForTimeout(500);
  assert.deepEqual(page.searches, []);
  await search.fill("");
  await search.pressSequentially("todo");
  await page.waitForTimeout(600);
  assert.ok(page.searches.length > 0, "typed text still searches");
  assert.ok(!new URL(page.url()).searchParams.has("q"), "the query stays out of the URL");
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

async function api(page, method, path, data) {
  const response = await page.context().request.fetch(`${BASE}${path}`, {
    method,
    data,
    headers: { "X-Forge-Request": "1" },
  });
  assert.ok(response.ok(), `${method} ${path}: ${response.status()}`);
  return response.status() === 204 ? null : response.json();
}

test("Notes space: one list, Board shows notes only, documents open in place", async () => {
  const page = await newPage("/notes");
  const stamp = Date.now();
  const note = await api(page, "POST", "/api/notes", { title: `Space note ${stamp}`, content: "", pos_x: 900, pos_y: 500 });
  const doc = await api(page, "POST", "/api/documents", { title: `Space doc ${stamp}`, content: "<p>hello</p>" });
  await page.reload();
  const list = page.getByRole("main");
  await list.getByRole("link", { name: new RegExp(`Space note ${stamp}`) }).waitFor();
  await list.getByRole("link", { name: new RegExp(`Space doc ${stamp}`) }).waitFor();

  // Type filter, then Board: Docs is disabled with a reason, and the hint shows.
  const show = page.getByRole("group", { name: "Show" });
  await show.getByRole("button", { name: "Docs" }).click();
  await page.waitForURL(/type=document/);
  await page.getByRole("group", { name: "View" }).getByRole("button", { name: "Board" }).click();
  await page.waitForURL(/view=board/);
  await page.getByText("Docs are hidden in Board view.").waitFor();
  const docsButton = show.getByRole("button", { name: "Docs" });
  assert.equal(await docsButton.getAttribute("aria-disabled"), "true");
  assert.equal(await docsButton.getAttribute("title"), "Board view shows notes only");
  assert.equal(await show.getByRole("button", { name: "Notes" }).getAttribute("aria-pressed"), "true");
  // Leaving Board restores the type held before.
  await page.getByRole("group", { name: "View" }).getByRole("button", { name: "List" }).click();
  await page.waitForURL(/type=document/);
  assert.equal(await show.getByRole("button", { name: "Docs" }).getAttribute("aria-pressed"), "true");

  // A document row opens the editor pane in place.
  await list.getByRole("link", { name: new RegExp(`Space doc ${stamp}`) }).click();
  await page.waitForURL(new RegExp(`doc=${doc.id}`));
  assert.equal(await page.getByLabel("Document title").inputValue(), `Space doc ${stamp}`);
  await page.getByRole("button", { name: "Back to list" }).click();
  await page.waitForURL((url) => !url.searchParams.has("doc"));

  // Filtered-empty, then Clear filters.
  const search = page.getByPlaceholder("Search notes and documents…");
  await search.pressSequentially(`nomatch${stamp}`);
  await page.getByText("Nothing matches these filters").waitFor();
  await page.getByRole("button", { name: "Clear filters" }).first().click();
  await list.getByRole("link", { name: new RegExp(`Space note ${stamp}`) }).waitFor();
  assert.equal(await search.inputValue(), "");

  // A note row opens it highlighted on the board.
  await list.getByRole("link", { name: new RegExp(`Space note ${stamp}`) }).click();
  await page.waitForURL(new RegExp(`view=board.*open=${note.id}`));
  assert.deepEqual(page.errors, []);
  await page.context().close();
});

test("old Documents and Knowledge URLs land in the Notes space without the query", async () => {
  const page = await newPage("/documents?open=abc&project_id=p1");
  await page.waitForURL(`${BASE}/notes?type=document&project_id=p1&doc=abc`);
  await page.goto(`${BASE}/knowledge?q=hunter2&type=note&tag_id=t1`);
  await page.waitForURL(`${BASE}/notes?type=note&tag_id=t1`);
  assert.ok(!page.url().includes("hunter2"));
  await page.context().close();
});

// M3 storage routing. Credential-shaped values are put together from pieces.
const pgUrl = (stamp) => "postgres" + "://app:" + `pw${stamp}x` + "@db.internal:5432/main";
const ghToken = (stamp) => "gh" + "p_" + `A1b2C3d4E5f6G7h8I9j0K1l2M3n4${stamp}`;

async function pasteInto(locator, text) {
  await locator.evaluate((el, value) => {
    const data = new DataTransfer();
    data.setData("text/plain", value);
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
  }, text);
}

test("edits made just before leaving a document are saved (regression)", async () => {
  // Final review: leaving inside the autosave window dropped the pending save,
  // and a content edit replaced a title edit still waiting to go out.
  const page = await newPage("/notes");
  const stamp = Date.now();
  const doc = await api(page, "POST", "/api/documents", { title: `Leave doc ${stamp}`, content: "<p>start</p>" });
  await page.goto(`${BASE}/notes?doc=${doc.id}`);
  await page.getByPlaceholder("Untitled document").fill(`Left doc ${stamp}`);
  const editor = page.locator(".forge-document-editor");
  await editor.click();
  await page.keyboard.press("End");
  await page.keyboard.type(" last words");
  await page.getByRole("button", { name: "Back to list" }).click();
  await page.waitForURL((url) => !url.search.includes("doc="));
  let saved = null;
  for (let i = 0; i < 20; i++) {
    saved = await api(page, "GET", `/api/documents/${doc.id}`);
    if (saved.content.includes("last words")) break;
    await page.waitForTimeout(150);
  }
  assert.ok(saved.content.includes("last words"), "the content edit is saved");
  assert.equal(saved.title, `Left doc ${stamp}`, "and so is the title edit made just before it");
  assert.deepEqual(page.errors, []);
});

test("a secret pasted into a document is held, then moved to the vault", async () => {
  const page = await newPage("/notes");
  const stamp = Date.now();
  const doc = await api(page, "POST", "/api/documents", { title: `Vault doc ${stamp}`, content: "<p>start</p>" });
  await page.goto(`${BASE}/notes?doc=${doc.id}`);
  const editor = page.locator(".forge-document-editor");
  await editor.click();
  await page.keyboard.press("End");
  await pasteInto(editor, `DB is ${pgUrl(stamp)} today`);

  const chip = page.getByRole("dialog", { name: /Looks like a secret: Connection string/ });
  await chip.waitFor();
  const name = chip.getByLabel("Name in the vault");
  assert.equal(await name.inputValue(), "postgres-url");
  assert.ok(!(await editor.innerText()).includes(`pw${stamp}x`), "nothing is inserted while the paste is held");
  await name.fill(`db-${stamp}`);
  await chip.getByRole("button", { name: "Move to vault" }).click();
  await chip.waitFor({ state: "detached" });
  await page.waitForFunction((n) => document.querySelector(".forge-document-editor")?.innerText.includes(`[secret: ${n}]`), `db-${stamp}`);
  const text = await editor.innerText();
  assert.ok(text.includes("DB is ") && text.includes(" today"), "the text around the secret is kept");

  const secrets = await api(page, "GET", `/api/secrets/secrets?q=db-${stamp}`);
  assert.equal(secrets.length, 1);
  await page.waitForTimeout(1200); // autosave
  const saved = await api(page, "GET", `/api/documents/${doc.id}`);
  assert.ok(!saved.content.includes(`pw${stamp}x`), "the password never reaches the document");

  // The same value under the same name: Use existing, never a second secret.
  await editor.click();
  await pasteInto(editor, pgUrl(stamp));
  await chip.waitFor();
  await chip.getByLabel("Name in the vault").fill(`db-${stamp}`);
  await chip.getByRole("button", { name: "Move to vault" }).click();
  await chip.getByRole("button", { name: "Use existing" }).click();
  await chip.waitFor({ state: "detached" });
  assert.equal((await api(page, "GET", `/api/secrets/secrets?q=db-${stamp}`)).length, 1);
  assert.deepEqual(page.errors, []);
  await page.context().close();
});

test("in a note, Esc cancels a held paste and Keep as text inserts it", async () => {
  const page = await newPage("/notes");
  const stamp = Date.now();
  const title = `Paste note ${stamp}`;
  await api(page, "POST", "/api/notes", { title, content: "", pos_x: 1200, pos_y: 700 });
  await page.goto(`${BASE}/notes?view=board`);
  const card = page.locator(`xpath=//input[@value="${title}"]/ancestor::div[contains(@class, "absolute")][1]`);
  await card.getByText("Click to write…").click();
  const textarea = card.locator("textarea");
  await textarea.waitFor();

  await pasteInto(textarea, ghToken(stamp));
  const chip = page.getByRole("dialog", { name: /Looks like a secret: API key/ });
  await chip.waitFor();
  assert.equal(await chip.getByLabel("Name in the vault").inputValue(), "github-token");
  await page.keyboard.press("Escape");
  await chip.waitFor({ state: "detached" });
  assert.equal(await textarea.inputValue(), "", "Esc inserts nothing");

  await textarea.focus();
  await pasteInto(textarea, ghToken(stamp));
  await chip.getByRole("button", { name: "Keep as text" }).click();
  await chip.waitFor({ state: "detached" });
  assert.equal(await textarea.inputValue(), ghToken(stamp));

  // A .env block opens the review table instead.
  await pasteInto(textarea, `\nAPI_${stamp}=${ghToken(stamp)}\nDEBUG=false`);
  const review = page.getByRole("dialog", { name: "Import secrets" });
  await review.waitFor();
  await review.getByRole("button", { name: "Cancel" }).click();
  await review.waitFor({ state: "detached" });
  assert.equal(await textarea.inputValue(), ghToken(stamp), "cancelling the review inserts nothing");
  assert.deepEqual(page.errors, []);
  await page.context().close();
});

test("a held paste survives a slow save, a failed import and empty values (regression)", async () => {
  // Ship review: cancelling mid-save inserted the marker anyway; closing the
  // review mid-import, or an import that brought nothing in, lost the paste;
  // one over-long name blanked every row's status; empty values looked masked.
  const page = await newPage("/notes");
  const stamp = Date.now();
  const title = `Race note ${stamp}`;
  await api(page, "POST", "/api/notes", { title, content: "", pos_x: 1400, pos_y: 900 });
  await api(page, "POST", "/api/secrets/secrets", { name: `EXIST_${stamp}`, type: "env_var", value: "old-value" });
  await page.goto(`${BASE}/notes?view=board`);
  const card = page.locator(`xpath=//input[@value="${title}"]/ancestor::div[contains(@class, "absolute")][1]`);
  await card.getByText("Click to write…").click();
  const textarea = card.locator("textarea");
  await textarea.waitFor();

  // Slow every vault write so Esc lands while one is in flight.
  await page.route("**/api/secrets/secrets", async (route) => {
    if (route.request().method() === "POST") await new Promise((resolve) => setTimeout(resolve, 1500));
    await route.continue();
  });

  await pasteInto(textarea, ghToken(stamp));
  const chip = page.getByRole("dialog", { name: /Looks like a secret: API key/ });
  await chip.getByLabel("Name in the vault").fill(`race-${stamp}`);
  await chip.getByRole("button", { name: "Move to vault" }).click();
  await chip.getByRole("button", { name: "Saving…" }).waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await chip.isVisible(), true, "Esc waits for the save in flight");
  // Typing or a second paste meanwhile would shift the text or take the first marker.
  await textarea.focus();
  await page.keyboard.press("x");
  await pasteInto(textarea, ghToken(stamp + 1));
  await chip.waitFor({ state: "detached" });
  assert.equal(await textarea.inputValue(), `[secret: race-${stamp}]`);

  // Now every vault write fails, slowly: the import brings nothing in.
  await page.unroute("**/api/secrets/secrets");
  await page.route("**/api/secrets/secrets", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    await new Promise((resolve) => setTimeout(resolve, 1500));
    await route.fulfill({ status: 500, contentType: "application/json", body: '{"error":{"code":"e2e","message":"refused"}}' });
  });
  const longName = `L${"x".repeat(205)}${stamp}`;
  const envText = `\nEXIST_${stamp}=new-value\nNEW_${stamp}=plain-value\n${longName}=x\nEMPTY_${stamp}=`;
  await pasteInto(textarea, envText);
  const review = page.getByRole("dialog", { name: "Import secrets" });
  await review.waitFor();
  await review.locator("select").waitFor(); // the existing name still gets its status
  assert.equal(await review.getByText("(empty)").count(), 1, "an empty value says so");
  assert.equal(await review.getByRole("checkbox", { name: `Import EMPTY_${stamp}` }).isChecked(), false, "and starts unchecked");
  await review.getByRole("button", { name: "Import 2 secrets" }).click();
  await review.getByRole("button", { name: "Importing…" }).waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await review.isVisible(), true, "Esc waits for the import");
  await review.getByText("2 failed").waitFor();

  // Nothing reached the vault: the paste can still go in as text.
  await review.getByRole("button", { name: "Keep as text" }).click();
  await review.waitFor({ state: "detached" });
  assert.equal(await textarea.inputValue(), `[secret: race-${stamp}]${envText}`);
  assert.equal((await api(page, "GET", `/api/secrets/secrets?q=NEW_${stamp}`)).length, 0);
  await page.unroute("**/api/secrets/secrets");
  assert.deepEqual(page.errors, []);
  await page.context().close();
});

test("Secrets imports a .env file through the review table, idempotently", async () => {
  const page = await newPage("/secrets");
  const stamp = Date.now();
  const envText = `# e2e\nIMPORT_A_${stamp}=${ghToken(stamp)}\nIMPORT_B_${stamp}=plain-value\n`;
  const openReview = async () => {
    await page.getByRole("button", { name: "Import .env" }).click();
    const dialog = page.getByRole("dialog", { name: "Import a .env file" });
    await dialog.getByLabel(".env contents").fill(envText);
    await dialog.getByRole("button", { name: "Review" }).click();
    return dialog;
  };

  let dialog = await openReview();
  await dialog.getByText("New").first().waitFor();
  assert.ok(!(await dialog.innerText()).includes(ghToken(stamp)), "values are masked until Reveal");
  await dialog.getByRole("button", { name: "Import 2 secrets" }).click();
  await dialog.getByText("2 created").waitFor();
  await dialog.getByRole("button", { name: "Done" }).click();
  const imported = await api(page, "GET", `/api/secrets/secrets?q=${stamp}`);
  assert.equal(imported.length, 2);
  assert.ok(imported.every((s) => s.type === "env_var"));

  // The same file again: both already there, nothing to import.
  dialog = await openReview();
  await dialog.getByText("Exists, same value").first().waitFor();
  assert.equal(await dialog.getByRole("button", { name: "Import 0 secrets" }).isDisabled(), true);
  await dialog.getByRole("button", { name: "Done" }).click();
  assert.equal((await api(page, "GET", `/api/secrets/secrets?q=${stamp}`)).length, 2);
  assert.deepEqual(page.errors, []);
  await page.context().close();
});

test("demo data status is reported, and Load is offered only on an empty Forge", async () => {
  const page = await newPage("/settings#demo-data");
  const status = await api(page, "GET", "/api/demo");
  const card = page.locator("#demo-data");
  await card.waitFor();
  if (!status.can_load) {
    await card.getByText(/No demo data loaded|Loaded:/).waitFor();
    await page.goto(`${BASE}/`);
    await page.getByRole("button", { name: "JWT" }).first().waitFor();
    assert.equal(await page.getByRole("button", { name: "Load demo data" }).count(), 0);
  }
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
